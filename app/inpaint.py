"""AI 无痕擦除：用 LaMa（ONNX Runtime）逐帧修复字幕区域。

和 delogo（周边像素插值）的区别：LaMa 是生成式修复，能"猜"出被字幕挡住的纹理，
复杂/运动背景也不会留下横向拖影。代价是慢——按字幕条的大小算，1080p 一般
0.05~0.3 秒/帧，一部 20 分钟的片子要几十分钟。

只在真的要用「无痕擦除」时才加载模型，平时不占内存。
"""
from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

import numpy as np
from PIL import Image, ImageFilter

from .common import DATA_DIR, MODELS_DIR, ensure_dir, register_runtime_dlls

MODEL_FILE = "lama_fp32.onnx"
MODEL_MB = 208
# 国内优先镜像，其次其它源
_SOURCES = (
    "https://hf-mirror.com/Carve/LaMa-ONNX/resolve/main/lama_fp32.onnx",
    "https://www.modelscope.cn/models/Carve/LaMa-ONNX/resolve/master/lama_fp32.onnx",
    "https://huggingface.co/Carve/LaMa-ONNX/resolve/main/lama_fp32.onnx",
)

_LOCK = threading.Lock()
_SESSION = None
_IN_IMAGE = ""
_IN_MASK = ""
_OUT = ""
_ORT = None
DEVICE = "cpu"          # 实际用上的执行设备：cuda / cpu
ORT_PACK = DATA_DIR / "runtime" / "ort-gpu"
_RGB_ORDER: Optional[bool] = True      # 该导出模型输入是 RGB（已实测）
JOB: Dict[str, Any] = {"running": False, "done": False, "progress": 0.0,
                       "message": "", "error": None}


def model_dir() -> Path:
    return MODELS_DIR / "lama"


def model_path() -> Path:
    return model_dir() / MODEL_FILE


def is_ready() -> bool:
    p = model_path()
    try:
        return p.exists() and p.stat().st_size > 100 * 1024 * 1024
    except OSError:
        return False


def download(progress: Optional[Callable[[float, str], None]] = None) -> Path:
    """下载 LaMa 模型（断点续传，多源回退）。"""
    from .asr import _fetch_file

    with _LOCK:
        if is_ready():
            return model_path()
        ensure_dir(model_dir())
        last: Optional[Exception] = None
        for url in _SOURCES:
            try:
                _fetch_file(url, model_path(), progress=progress,
                            label="无痕擦除模型")
                if is_ready():
                    return model_path()
            except Exception as exc:      # noqa: BLE001 逐个源试
                last = exc
        raise RuntimeError(f"无痕擦除模型下载失败：{last}")


def _ort():
    """优先用下载的 GPU 版 onnxruntime（data/runtime/ort-gpu）。"""
    global _ORT
    if _ORT is not None:
        return _ORT
    try:
        register_runtime_dlls()          # cuBLAS / cuDNN / cuFFT 进 DLL 搜索路径
    except Exception:
        pass
    if (ORT_PACK / "onnxruntime").is_dir():
        p = str(ORT_PACK)
        import sys
        if p not in sys.path:
            sys.path.insert(0, p)        # 打包的 CPU 版在 _internal 下，这里排前面就能覆盖
    import onnxruntime as ort
    _ORT = ort
    return _ORT


def reset_session() -> None:
    """换了 onnxruntime（刚下完 GPU 包）后让下次重新建会话。"""
    global _SESSION, _ORT, DEVICE
    _SESSION = None
    _ORT = None
    DEVICE = "cpu"


def device_label() -> str:
    """还没建会话时也能告诉前端有没有显卡可用。"""
    if _SESSION is not None:
        return "GPU (CUDA)" if DEVICE == "cuda" else "CPU"
    try:
        if "CUDAExecutionProvider" in _ort().get_available_providers():
            return "GPU (CUDA)"
    except Exception:
        pass
    return "CPU"


def _session():
    global _SESSION, _IN_IMAGE, _IN_MASK, _OUT, DEVICE
    if _SESSION is not None:
        return _SESSION
    ort = _ort()

    path = model_path()
    if not path.exists():
        raise RuntimeError("还没下载无痕擦除模型（设置里「无痕擦除」那一栏可以下载）")
    so = ort.SessionOptions()
    so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    so.intra_op_num_threads = 0
    avail = list(ort.get_available_providers())
    wanted = (["CUDAExecutionProvider"] if "CUDAExecutionProvider" in avail else []) + \
             ["CPUExecutionProvider"]
    sess = ort.InferenceSession(str(path), sess_options=so, providers=wanted)
    DEVICE = "cuda" if "CUDAExecutionProvider" in sess.get_providers() else "cpu"
    ins = sess.get_inputs()
    outs = sess.get_outputs()
    img_in = next((i for i in ins if "mask" not in i.name.lower()), ins[0])
    mask_in = next((i for i in ins if "mask" in i.name.lower()), ins[1])
    _SESSION, _IN_IMAGE, _IN_MASK, _OUT = sess, img_in.name, mask_in.name, outs[0].name
    return _SESSION


def _check_channels(crop: np.ndarray, mask: np.ndarray) -> bool:
    """第一次跑时判断模型要 RGB 还是 BGR：拿字幕带上下两侧的平均色做参照，
    哪个通道顺序拼出来的颜色更接近就用哪个。"""
    global _RGB_ORDER
    if _RGB_ORDER is not None:
        return _RGB_ORDER
    try:
        h = crop.shape[0]
        strip = max(4, h // 4)
        top = crop[:strip].reshape(-1, 3).mean(axis=0)
        bot = crop[-strip:].reshape(-1, 3).mean(axis=0)
        ref = (top + bot) / 2.0
        best, best_err = True, None
        for rgb in (True, False):
            out = _infer(crop, mask, rgb)
            got = out.reshape(-1, 3).mean(axis=0)
            err = float(np.abs(got - ref).mean())
            if best_err is None or err < best_err:
                best, best_err = rgb, err
        _RGB_ORDER = best
    except Exception:
        _RGB_ORDER = True
    return _RGB_ORDER


MODEL_INPUT = 512


def _fit_size(w: int, h: int, size: int = MODEL_INPUT):
    if w >= h:
        return size, max(1, int(round(h * size / max(1, w))))
    return max(1, int(round(w * size / max(1, h)))), size


def _fit_square(img: np.ndarray, size: int = MODEL_INPUT) -> np.ndarray:
    """等比缩放到一条边 = size，另一条边补到 size（边缘延展，别补黑边）。"""
    h, w = img.shape[:2]
    nw, nh = _fit_size(w, h, size)
    small = np.asarray(Image.fromarray(img).resize((nw, nh), Image.BILINEAR))
    py, px = size - nh, size - nw
    return np.pad(small, ((py // 2, py - py // 2), (px // 2, px - px // 2), (0, 0)),
                  mode="edge")


def _fit_mask(mask: np.ndarray, size: int = MODEL_INPUT) -> np.ndarray:
    h, w = mask.shape[:2]
    nw, nh = _fit_size(w, h, size)
    small = np.asarray(Image.fromarray((mask * 255).astype(np.uint8), "L")
                       .resize((nw, nh), Image.NEAREST))
    py, px = size - nh, size - nw
    return np.pad(small, ((py // 2, py - py // 2), (px // 2, px - px // 2)),
                  mode="constant", constant_values=0)


def _unfit_square(img: np.ndarray, w: int, h: int, size: int = MODEL_INPUT):
    """_fit_square 的逆操作：裁掉补齐部分，再缩回原尺寸。"""
    nw, nh = _fit_size(w, h, size)
    px, py = size - nw, size - nh
    x0, y0 = px // 2, py // 2
    core = img[y0:y0 + nh, x0:x0 + nw]
    return np.asarray(Image.fromarray(core).resize((w, h), Image.BILINEAR))


def _infer(crop: np.ndarray, mask: np.ndarray, rgb: bool,
           work_width: int = 640) -> np.ndarray:
    sess = _session()
    h, w = crop.shape[:2]
    src = crop[..., ::-1] if rgb else crop
    big = _fit_square(np.ascontiguousarray(src))
    mfit = _fit_mask(mask)
    arr = big.astype(np.float32) / 255.0
    feeds = {
        _IN_IMAGE: arr.transpose(2, 0, 1)[None].astype(np.float32),
        _IN_MASK: (mfit.astype(np.float32) / 255.0)[None, None].astype(np.float32),
    }
    out = sess.run([_OUT], feeds)[0][0].transpose(1, 2, 0)
    # 这个导出模型的输出是 0~255（不是 0~1），照 0~1 处理会得到一张黑图
    back = _unfit_square(np.clip(out, 0, 255).astype(np.uint8), w, h)
    return back[..., ::-1] if rgb else back


def _text_mask(gray: np.ndarray, thr: int = 22) -> np.ndarray:
    """粗提字幕像素：和局部背景差得多的点，再膨胀一圈把描边包住。"""
    im = Image.fromarray(gray, "L")
    bg = np.asarray(im.filter(ImageFilter.BoxBlur(12)), dtype=np.float32)
    diff = np.abs(gray.astype(np.float32) - bg)
    m = ((diff > thr).astype(np.uint8)) * 255
    m = np.asarray(Image.fromarray(m, "L").filter(ImageFilter.MaxFilter(7)))
    return (m > 127).astype(np.uint8)


def inpaint_crop(crop: np.ndarray, work_width: int = 640,
                 mask: Optional[np.ndarray] = None) -> np.ndarray:
    """修复 crop 里的字幕区域，返回修好的图。

    默认整块修：字幕带本身很窄，让模型按上下文的画面补一条比"猜哪些像素是字"
    可靠得多（细笔画漏掉一个就会留半个字）。给了 mask 就只补 mask 的区域。
    """
    h, w = crop.shape[:2]
    if mask is None:
        mask = np.ones((h, w), np.uint8)
    if not mask.any():
        return crop
    res = _infer(crop, mask, True, work_width=work_width)
    # 只在洞内替换，边界做 2px 羽化，避免拼缝
    soft = Image.fromarray((mask * 255).astype(np.uint8), "L").filter(ImageFilter.GaussianBlur(2))
    a = (np.asarray(soft, dtype=np.float32) / 255.0)[..., None]
    return (res.astype(np.float32) * a + crop.astype(np.float32) * (1 - a)).astype(np.uint8)


def _clamp_rect(rect: Tuple[int, int, int, int], w: int, h: int,
                margin: int = 16) -> Tuple[int, int, int, int]:
    x, y, rw, rh = [int(v) for v in rect]
    x0 = max(0, x - margin)
    y0 = max(0, y - margin)
    x1 = min(w, x + rw + margin)
    y1 = min(h, y + rh + margin)
    return x0, y0, max(2, x1 - x0), max(2, y1 - y0)


def erase_video(src: str, dst: str, rect: Tuple[int, int, int, int],
                size: Tuple[int, int], fps: float,
                total: Optional[int] = None,
                progress: Optional[Callable[[float, str], None]] = None,
                cancel: Optional[Callable[[], bool]] = None,
                work_width: int = 640) -> str:
    """把 src 里 rect 区域逐帧修好，输出 dst（只保留画面，音轨在下一步再合）。"""
    import subprocess
    from .common import CREATE_NO_WINDOW, find_ffmpeg

    w, h = int(size[0]), int(size[1])
    x, y, rw, rh = _clamp_rect(rect, w, h)
    fps = fps or 25.0
    ff = find_ffmpeg()
    dec = subprocess.Popen(
        [ff, "-v", "error", "-i", src, "-f", "rawvideo", "-pix_fmt", "bgr24", "-"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW)
    enc = subprocess.Popen(
        [ff, "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "bgr24",
         "-s", f"{w}x{h}", "-r", f"{fps}", "-i", "-",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "16",
         "-pix_fmt", "yuv420p", str(dst)],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        creationflags=CREATE_NO_WINDOW)
    frame_bytes = w * h * 3
    n = 0
    reused = 0
    t0 = time.time()
    prev_ref = None          # 上一帧原始画面（用来判断背景有没有变）
    prev_patch = None        # 上一帧修好的结果
    reuse_run = 0            # 连续复用帧数：超过 2 秒就强制重跑，避免慢动作贴旧补丁
    try:
        while True:
            if cancel and cancel():
                raise RuntimeError("已取消")
            buf = dec.stdout.read(frame_bytes)
            if not buf or len(buf) < frame_bytes:
                break
            frame = np.frombuffer(buf, dtype=np.uint8).reshape(h, w, 3).copy()
            crop = frame[y:y + rh, x:x + rw]
            # 静止镜头（口播、固定机位）里背景几乎不动：直接复用上一帧修好的补丁，
            # 不用每帧都跑模型（模型一次要 1~2 秒，这能省掉大部分时间）
            if prev_ref is not None and prev_patch is not None and reuse_run < 60:
                diff = float(np.abs(crop.astype(np.int16) - prev_ref).mean())
                if diff < 2.5:
                    frame[y:y + rh, x:x + rw] = prev_patch
                    try:
                        enc.stdin.write(frame.tobytes())
                    except (BrokenPipeError, OSError) as exc:
                        raise RuntimeError(f"写出修复帧失败（{exc}）") from exc
                    n += 1
                    reused += 1
                    reuse_run += 1
                    if progress and (n % 5 == 0):
                        sp = (time.time() - t0) / max(1, n)
                        frac = (n / float(total)) if total else 0.0
                        progress(min(0.99, frac),
                                 f"无痕擦除 {n}/{total or '?'} 帧（复用 {reused}，{sp * 1000:.0f}ms/帧）")
                    continue
            try:
                fixed = inpaint_crop(np.ascontiguousarray(crop), work_width=work_width)
            except Exception as exc:      # noqa: BLE001
                raise RuntimeError(f"第 {n + 1} 帧修复失败：{exc}") from exc
            prev_ref = crop.copy()
            prev_patch = fixed.copy()
            reuse_run = 0
            frame[y:y + rh, x:x + rw] = fixed
            try:
                enc.stdin.write(frame.tobytes())
            except (BrokenPipeError, OSError) as exc:
                err = (enc.stderr.read() if enc.stderr else b"")[:200].decode("utf-8", "replace")
                raise RuntimeError(f"写出修复帧失败（{exc}）{('：' + err) if err else ''}") from exc
            n += 1
            if progress and (n % 5 == 0):
                sp = (time.time() - t0) / max(1, n)
                frac = (n / float(total)) if total else 0.0
                progress(min(0.99, frac),
                         f"无痕擦除 {n}/{total or '?'} 帧（复用 {reused}，{sp * 1000:.0f}ms/帧）")
    finally:
        try:
            if enc.stdin:
                enc.stdin.close()
        except Exception:
            pass
        try:
            rc = enc.wait(timeout=30)
        except Exception:
            enc.kill()
            rc = -1
        try:
            dec.kill()
        except Exception:
            pass
    if n <= 0:
        Path(dst).unlink(missing_ok=True)
        raise RuntimeError("无痕擦除没有解码出任何画面（源文件/分辨率/裁剪区域可能不对）")
    if rc != 0:
        Path(dst).unlink(missing_ok=True)
        raise RuntimeError(f"无痕擦除编码失败（ffmpeg 退出码 {rc}）")
    try:
        if not Path(dst).exists() or Path(dst).stat().st_size < 1024:
            raise RuntimeError("无痕擦除输出为空")
    except OSError:
        raise RuntimeError("无痕擦除输出文件不存在")
    return str(dst)


def start_download_job() -> bool:
    """后台下载模型（供 HTTP 接口用）。已经在跑就返回 False。"""
    if JOB.get("running"):
        return False
    if is_ready():
        JOB.update(running=False, done=True, progress=1.0, message="已下载", error=None)
        return False

    def _run():
        JOB.update(running=True, done=False, progress=0.0, message="准备下载", error=None)
        try:
            download(lambda f, m: JOB.update(progress=f, message=m))
            JOB.update(running=False, done=True, progress=1.0, message="下载完成")
        except Exception as exc:          # noqa: BLE001
            JOB.update(running=False, error=str(exc), message="下载失败")

    threading.Thread(target=_run, daemon=True).start()
    return True

