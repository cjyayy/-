# -*- coding: utf-8 -*-
"""语音识别：faster-whisper（本地、免费、支持词级时间戳）。

模型按需下载到 data/models 下，下载源默认走 HuggingFace，
国内网络会自动回退到 hf-mirror.com 镜像。
"""
from __future__ import annotations

import os
import re
import threading
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional

from .common import MODELS_DIR, ensure_dir


def _patch_av_open() -> None:
    """PyAV 19 removed the ``metadata_errors`` keyword.

    faster-whisper 1.2.x still passes it when decoding a file.  Pinning
    ``av<19`` is the primary fix; this shim also keeps older/frozen
    environments working if they happen to have PyAV 19 installed.
    """
    try:
        import av  # type: ignore

        original = av.open
        if getattr(original, "_substudio_compat", False):
            return

        def compat_open(*args, **kwargs):
            if "metadata_errors" in kwargs:
                try:
                    return original(*args, **kwargs)
                except TypeError as exc:
                    if "metadata_errors" not in str(exc):
                        raise
                    kwargs.pop("metadata_errors", None)
            return original(*args, **kwargs)

        compat_open._substudio_compat = True  # type: ignore[attr-defined]
        av.open = compat_open  # type: ignore[assignment]
    except Exception:
        # 没有安装 av 时，让后续导入给出真正的错误，不要在这里吞掉。
        return


_patch_av_open()

# 只有语气词的句子（Whisper 在音乐/喘气上容易生成这种幻觉）
_INTERJ_ONLY = re.compile(
    r"^[\s.!?…,，。~\-]*(uh|um|oh|ah|eh|hmm|mmm|huh|ahh|ohh|mm)[\s.!?…,，。~\-]*$",
    re.IGNORECASE)

ProgressCB = Optional[Callable[[float, str], None]]

MODELS: Dict[str, Dict[str, object]] = {
    "tiny":   {"repo": "Systran/faster-whisper-tiny",   "mb": 75,   "label": "极快 · 精度低",
               "ms": "pengzhendong/faster-whisper-tiny"},
    "base":   {"repo": "Systran/faster-whisper-base",   "mb": 145,  "label": "较快 · 精度一般",
               "ms": "pengzhendong/faster-whisper-base"},
    "small":  {"repo": "Systran/faster-whisper-small",  "mb": 484,  "label": "均衡（推荐入门）",
               "ms": "pengzhendong/faster-whisper-small"},
    "medium": {"repo": "Systran/faster-whisper-medium", "mb": 1530, "label": "较准 · 较慢",
               "ms": "pengzhendong/faster-whisper-medium"},
    "large-v3": {"repo": "Systran/faster-whisper-large-v3", "mb": 3090, "label": "最准 · 需显卡",
                 "ms": "keepitsimple/faster-whisper-large-v3"},
    "large-v3-turbo": {"repo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
                       "mb": 1620, "label": "大模型加速版（推荐）",
                       "ms": "pengzhendong/faster-whisper-large-v3-turbo"},
}

_MODEL_LOCK = threading.Lock()
_ENGINE_CACHE: Dict[str, object] = {}
_ENGINE_CACHE_LOCK = threading.Lock()


def model_dir(key: str) -> Path:
    return MODELS_DIR / f"fw-{key}"


def _model_files_ok(d: Path) -> bool:
    """模型目录里加载所必需的文件是否齐全（词表新老格式二选一）。"""
    if not (d / "model.bin").exists():
        return False
    for name in ("config.json", "tokenizer.json"):
        if not (d / name).exists():
            return False
    return (d / "vocabulary.txt").exists() or (d / "vocabulary.json").exists()


def is_ready(key: str) -> bool:
    d = model_dir(key)
    return (d / ".complete").exists() and _model_files_ok(d)


def _human(n: float) -> str:
    return f"{n / 1024 / 1024:.0f} MB"


def _wav_seconds(path) -> float:
    """读 wav 头算时长（秒）；读不出来返回 0。"""
    try:
        import wave

        with wave.open(str(path)) as w:
            rate = w.getframerate() or 1
            return w.getnframes() / float(rate)
    except Exception:
        return 0.0


def _read_wav_pcm(path):
    """把 16k 单声道 16bit wav 读成 float32 [-1,1]，用来切片复核。"""
    import numpy as np

    try:
        import wave

        with wave.open(str(path)) as w:
            if w.getsampwidth() != 2:
                return np.zeros(0, np.float32)
            frames = w.readframes(w.getnframes())
        return np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    except Exception:
        return np.zeros(0, np.float32)


MODEL_FILES = ("config.json", "model.bin", "tokenizer.json",
               "preprocessor_config.json", "vocabulary.txt", "vocabulary.json")

# 下载源按顺序尝试：ModelScope 国内最快 → HF 主站 → HF 镜像
_SOURCES = (
    ("ms", "https://www.modelscope.cn/models/{repo}/resolve/master/{name}"),
    ("hf", "https://huggingface.co/{repo}/resolve/main/{name}"),
    ("hf", "https://hf-mirror.com/{repo}/resolve/main/{name}"),
)


def _remote_size(url: str) -> int:
    import urllib.request

    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "SubStudio/1.0"})
    with urllib.request.urlopen(req, timeout=8) as r:
        return int(r.headers.get("Content-Length") or 0)


def _fetch_file(url: str, dest: Path, progress=None, base: float = 0.0,
                span: float = 1.0, label: str = "") -> None:
    """支持断点续传的单文件下载。

    先写 ``.part``，完成后原子替换到目标文件。这样取消或断网时，
    目标文件名不会出现半截模型；下次可以继续下载 ``.part``。
    """
    import urllib.request
    import time

    part = dest.with_name(dest.name + ".part")
    if dest.exists() and not part.exists():
        if dest.stat().st_size > 0:
            return
        dest.unlink(missing_ok=True)
    for attempt in range(6):
        try:
            if progress:
                progress(base, f"{label} 连接下载源")
            have = part.stat().st_size if part.exists() else 0
            headers = {"User-Agent": "SubStudio/1.0"}
            if have:
                headers["Range"] = f"bytes={have}-"
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=20) as r:
                content_len = int(r.headers.get("Content-Length") or 0)
                if have and r.status == 206:
                    total = content_len + have
                    mode, done = "ab", have
                else:
                    # 服务器忽略 Range 返回 200（或首次下载），从头写
                    total = content_len
                    mode, done, have = "wb", 0, 0
                with open(part, mode) as f:
                    while True:
                        chunk = r.read(1 << 20)
                        if not chunk:
                            break
                        f.write(chunk)
                        done += len(chunk)
                        if progress and total:
                            progress(base + span * done / total,
                                     f"{label} {done / 1048576:.0f}/{total / 1048576:.0f} MB")
                if total and done < total:
                    raise IOError(f"incomplete {done}/{total}")
                if part.exists() and part.stat().st_size > 0:
                    os.replace(part, dest)
                return
        except Exception as exc:
            # 用户点取消时进度回调会抛 CancelledError，别当网络错误重试
            if exc.__class__.__name__ == "CancelledError":
                if part.exists() and part.stat().st_size == 0:
                    part.unlink(missing_ok=True)
                raise
            # 可选文件（例如部分模型没有 vocabulary.json）404 时没必要
            # 重试 6 次，直接把控制权还给 download_model 去试下一个文件/源。
            import urllib.error
            if isinstance(exc, urllib.error.HTTPError) and exc.code == 404:
                if part.exists() and part.stat().st_size == 0:
                    part.unlink(missing_ok=True)
                raise
            # 416：本地文件和远端一样大（只是 .complete 丢了），直接算完成
            try:
                import urllib.error
                if isinstance(exc, urllib.error.HTTPError) and exc.code == 416:
                    cr = str(exc.headers.get("Content-Range") or "") if exc.headers else ""
                    m = re.search(r"/(\d+)\s*$", cr)
                    if m and part.exists() and part.stat().st_size == int(m.group(1)):
                        os.replace(part, dest)
                        return
                    part.unlink(missing_ok=True)
            except Exception:
                pass
            if part.exists() and part.stat().st_size == 0:
                part.unlink(missing_ok=True)
            if attempt == 5:
                raise
            time.sleep(1.5 + attempt)


def download_model(key: str, progress: ProgressCB = None) -> Path:
    """下载（或复用）CTranslate2 格式的 whisper 模型。

    直接用 HTTP + 断点续传拉取，不依赖 huggingface_hub。
    源顺序：ModelScope（国内最快）→ HuggingFace → hf-mirror。
    """
    if key not in MODELS:
        raise ValueError(f"未知模型：{key}")
    with _MODEL_LOCK:
        target = model_dir(key)
        if is_ready(key):
            return target
        ensure_dir(target)
        # 旧版下载直接写最终文件名，崩溃/取消后可能留下无法识别的半截
        # model.bin，而没有 .complete 标记。重新下载时先清掉这个不完全目录，
        # 否则 _fetch_file 会把已存在的文件当成“已完成”而永远不修复。
        if target.exists() and not (target / ".complete").exists():
            for _f in target.iterdir():
                if _f.is_file():
                    try:
                        _f.unlink()
                    except OSError:
                        pass
        # 磁盘不够就别开始下，避免下到一半失败还占着空间
        try:
            import shutil as _sh

            need = int(MODELS[key].get("mb") or 1500)
            free = _sh.disk_usage(str(target)).free / 1048576
            if free < need * 1.15 + 300:
                raise RuntimeError(
                    f"磁盘空间不足：{MODELS[key]['label']} 需要约 "
                    f"{int(need * 1.15 + 300)} MB，数据目录只剩 {free:.0f} MB。")
        except RuntimeError:
            raise
        except Exception:
            pass

        repo = str(MODELS[key]["repo"])
        ms_repo = str(MODELS[key].get("ms") or repo)
        for kind, tpl in _SOURCES:
            r = ms_repo if kind == "ms" else repo
            try:
                main_url = tpl.format(repo=r, name="model.bin")
                # HEAD 只用来提前判断大小；HEAD 被墙/超时时也必须继续尝试 GET，
                # 不能因为拿不到 Content-Length 就把整个下载源跳过。
                try:
                    size = _remote_size(main_url)
                except Exception:
                    size = 0
                label = "下载模型" if kind != "ms" else "下载模型(国内源)"
                _fetch_file(main_url, target / "model.bin", progress, 0.0, 0.94, label)
                for name in MODEL_FILES:
                    if name == "model.bin":
                        continue
                    try:
                        _fetch_file(tpl.format(repo=r, name=name), target / name,
                                    progress, 0.95, 0.05, name)
                    except Exception as exc:
                        if exc.__class__.__name__ == "CancelledError":
                            raise
                        continue
                _bin = target / "model.bin"
                if _model_files_ok(target) and _bin.exists() and \
                        _bin.stat().st_size >= max(1_000_000, int(size * 0.99)):
                    (target / ".complete").write_text("ok", encoding="utf-8")
                    if progress:
                        progress(1.0, "模型就绪")
                    return target
            except Exception as exc:
                if exc.__class__.__name__ == "CancelledError":
                    raise
                # 保留已下载部分，下次从断点继续
                continue

        raise RuntimeError("模型下载失败，请检查网络后在设置里换个模型或重试。")


def cuda_available() -> bool:
    try:
        import ctranslate2

        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


# Whisper 在音乐/静音段经常自己"编"出这些套话（尤其是字幕组片头、片尾曲）
_HALLUCINE_RE = re.compile(
    r"(字幕由.{0,24}(提供|制作|翻译)|字幕組|本字幕.{0,12}(仅供|由)|"
    r"请不吝点赞|点赞.{0,6}订阅|訂閱.{0,8}(頻道|频道)|"
    r"谢谢观看|謝謝觀看|感谢收看|感謝收看|"
    r"Thanks?\s+for\s+watching|Subtitles?\s+by|Amara\.org|"
    r"明镜与点点|人人影视|YYeTs|请勿用于商业)", re.I)


def _norm_text(t: str) -> str:
    return re.sub(r"[\s\W_]+", "", (t or "").lower())


def _drop_hallucinations(out: List[Dict[str, object]]) -> int:
    """清掉 Whisper 在音乐/静音段「编」出来的内容。

    两类最常见：
    1. 套话——「字幕由 XX 提供」「请不吝点赞订阅」「Thanks for watching」；
       只有在模型自己也不确定（no_speech 高或置信度低）时才删，避免误删剧情台词。
    2. 死循环——同一句连续出现四次以上（音乐段常见），只保留开头几条。
    """
    if not out:
        return 0
    removed = 0
    kept: List[Dict[str, object]] = []
    prev = None
    run = 0
    for s in out:
        text = str(s.get("text") or "").strip()
        norm = _norm_text(text)
        if not norm:                       # 纯标点/空白
            removed += 1
            continue
        nsp = float(s.get("no_speech_prob") or 0)
        lp = float(s.get("avg_logprob") or 0)
        if _HALLUCINE_RE.search(text) and (nsp >= 0.35 or lp <= -0.7):
            removed += 1
            continue
        if norm == prev:
            run += 1
            if run >= 3:                   # 第 4 条起丢掉
                removed += 1
                continue
        else:
            run = 0
        prev = norm
        kept.append(s)
    out[:] = kept
    return removed


def cuda_runtime_ok() -> bool:
    """显卡能用不代表 cuBLAS 已装。缺 DLL 时直接走 CPU，避免长时间卡住。

    这里只检查文件是否存在，不把 DLL 加载进软件进程：
    否则只是打开首页/健康检查就会锁住 cuda 目录，用户无法卸载显卡加速包。
    真正跑识别时 CTranslate2 会自己加载并验证。
    """
    if not cuda_available():
        return False
    if os.name != "nt":
        return True

    # 先看软件自带的 data/runtime/cuda。
    try:
        from .common import RUNTIME_DIR
        required = ("cublas64_12.dll", "cublasLt64_12.dll", "cudnn64_9.dll")
        if all((Path(RUNTIME_DIR) / dll).exists() for dll in required):
            return True
    except Exception:
        pass

    # 再看系统 CUDA 安装目录。
    for dll in ("cublas64_12.dll", "cublasLt64_12.dll", "cudnn64_9.dll"):
        found = False
        roots = [os.environ.get("CUDA_PATH", ""),
                 r"C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA"]
        for root in filter(None, roots):
            for sub in ("bin", "bin\\x64", "lib\\x64"):
                if (Path(root) / sub / dll).exists():
                    found = True
                    break
            if found:
                break
        if not found:
            return False
    return True


class ASREngine:
    """封装 faster-whisper，提供带词级时间戳的转写结果。"""

    def __init__(self, key: str = "small", device: str = "auto",
                 compute_type: str = "auto", beam_size: int = 5,
                 vad_mode: str = "auto", recheck: bool = True):
        self.key = key
        self.device_pref = device
        self.compute_pref = compute_type
        self.beam_size = beam_size
        self.vad_mode = vad_mode or "auto"
        self.recheck = bool(recheck)
        self.rechecked = 0
        self.dropped = 0
        self.vad_used = True
        self.speech_ratio = 1.0
        self._model = None
        self._batched = None
        self._lock = threading.RLock()
        self.device = "cpu"
        self.compute_type = "int8"
        self.error: Optional[str] = None

    def _decide_vad(self, wav: str | Path) -> tuple:
        """自动模式：先看 VAD 认为多少时长是语音。

        音乐、动作片、环境声重的片子，VAD 常把对白判成噪声，
        结果就是“很多话没识别到”。这种情况直接关掉过滤。
        """
        mode = self.vad_mode
        if isinstance(mode, bool):
            return mode, 1.0
        if mode == "on":
            return True, 1.0
        if mode == "off":
            return False, 0.0
        try:
            import numpy as np
            from faster_whisper.audio import decode_audio
            from faster_whisper.vad import VadOptions, get_speech_timestamps

            audio = decode_audio(str(wav), sampling_rate=16000)
            if not isinstance(audio, np.ndarray) or audio.size == 0:
                return True, 1.0
            ts = get_speech_timestamps(audio, VadOptions())
            total = float(audio.size)
            ratio = sum(float(t["end"]) - float(t["start"]) for t in ts) / max(1.0, total)
            return ratio >= 0.28, round(ratio, 3)
        except Exception:
            return True, 1.0

    def load(self, progress: ProgressCB = None, model_path: Optional[Path] = None):
        if self._model is not None:
            return self            # 模型常驻缓存：同一个模型不用反复加载（每次省 3~6 秒）
        from faster_whisper import WhisperModel

        try:
            from .common import register_runtime_dlls
            register_runtime_dlls()          # data\runtime\cuda 里的 cuBLAS / cuDNN
        except Exception:
            pass

        path = model_path or download_model(self.key, progress)
        if progress:
            progress(0.99, "加载模型到内存…")

        attempts: List[tuple] = []
        pref = str(self.compute_pref or "auto")
        if self.device_pref in ("auto", "cuda"):
            if cuda_runtime_ok():
                if pref != "auto":
                    attempts.append(("cuda", pref))
                else:
                    attempts.append(("cuda", "float16"))
                    attempts.append(("cuda", "int8_float16"))
            elif self.device_pref == "cuda":
                raise RuntimeError(
                    "设置了 CUDA 识别，但检测不到可用的 CUDA 运行库"
                    "（缺 cuBLAS / cuDNN）。请改回 CPU，或安装显卡加速包。")
        if self.device_pref in ("auto", "cpu"):
            if pref != "auto":
                attempts.append(("cpu", pref))
            else:
                attempts.append(("cpu", "int8"))
                attempts.append(("cpu", "float32"))

        if not attempts:
            raise RuntimeError(
                f"没有可用的识别设备（device={self.device_pref}, compute={pref}）")
        last: Optional[Exception] = None
        for dev, ct in attempts:
            try:
                model = WhisperModel(str(path), device=dev, compute_type=ct,
                                     cpu_threads=max(2, (os.cpu_count() or 4) - 1))
                if dev == "cuda":
                    ok = {"v": False}

                    def _probe() -> None:
                        try:
                            self._warmup(model)
                            ok["v"] = True
                        except Exception:
                            ok["v"] = False

                    t = threading.Thread(target=_probe, daemon=True)
                    t.start()
                    t.join(timeout=25)
                    if not ok["v"]:
                        raise RuntimeError("CUDA 初始化失败（缺少 cuBLAS / cuDNN？）")
                self._model = model
                self.device, self.compute_type = dev, ct
                self.error = None
                return self
            except Exception as exc:
                last = exc
                self._model = None
                continue
        raise RuntimeError(f"模型加载失败：{last}")

    def unload(self) -> None:
        """释放模型（切换模型/退出时调用）。"""
        with self._lock:
            self._batched = None
            self._model = None
            try:
                import gc
                gc.collect()
            except Exception:
                pass

    def _warmup(self, model) -> None:
        """用 1 秒静音跑一次，提前暴露缺少 cuBLAS / cuDNN 的问题。"""
        import wave

        import numpy as np

        # 每个线程用自己的临时文件：并行跑两个项目时共用一个 _warmup.wav
        # 会互相删写，导致显卡初始化被误判成失败
        tmp = MODELS_DIR / f"_warmup_{os.getpid()}_{threading.get_ident()}.wav"
        try:
            with wave.open(str(tmp), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(16000)
                w.writeframes(np.zeros(16000, dtype=np.int16).tobytes())
            segs, _info = model.transcribe(str(tmp), beam_size=1, vad_filter=False)
            for _ in segs:
                pass
        finally:
            tmp.unlink(missing_ok=True)

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def transcribe(self, wav: str | Path, language: Optional[str] = None,
                   progress: ProgressCB = None, duration: float = 0.0,
                   hotwords: Optional[List[str]] = None,
                   initial_prompt: Optional[str] = None) -> Dict[str, object]:
        with self._lock:
            return self._transcribe(wav, language, progress, duration, hotwords, initial_prompt)

    def _transcribe(self, wav: str | Path, language: Optional[str] = None,
                    progress: ProgressCB = None, duration: float = 0.0,
                    hotwords: Optional[List[str]] = None,
                    initial_prompt: Optional[str] = None) -> Dict[str, object]:
        if self._model is None:
            self.load()

        # 先判断该不该用静音过滤：音乐/环境声很重的片子，VAD 会把对白整段丢掉
        use_vad, ratio = self._decide_vad(wav)
        self.vad_used = use_vad
        self.speech_ratio = ratio
        if progress and self.vad_mode == "auto":
            msg = ("检测到对白较密集，启用静音过滤" if use_vad
                   else f"对白稀疏（VAD 仅识别 {ratio * 100:.0f}%），已关闭静音过滤")
            progress(0.0, msg)

        # faster-whisper 1.2 的批处理管线（GPU 走这条）在「没给 clip_timestamps +
        # 关掉 VAD + 音频 ≥ 30 秒」时会直接抛：
        #   No clip timestamps found. Set 'vad_filter' to True or provide 'clip_timestamps'.
        # 关 VAD 时自己按 30 秒一段切好窗口传进去（单位是秒）。
        wav_sec = _wav_seconds(wav)
        if wav_sec and wav_sec < 0.05:
            raise RuntimeError("这段音频解码出来是空的（0 秒），检查片源的音轨是否正常。")
        clip_windows = None
        single_clip = None
        if not use_vad:
            total = wav_sec or float(duration or 0)
            if total >= 30:
                starts = list(range(0, int(total) + 1, 30))
                # batched 管线要 [{start,end}]；单模型要 [秒, 秒...]
                clip_windows = [{"start": float(s), "end": float(min(s + 30.0, total))}
                                for s in starts]
                single_clip = [float(s) for s in starts]

        kwargs = dict(
            language=None if not language or language == "auto" else language,
            beam_size=self.beam_size,
            word_timestamps=True,
            vad_filter=use_vad,
            condition_on_previous_text=False,
            temperature=[0.0, 0.2, 0.4],
            no_speech_threshold=0.55 if not use_vad else 0.6,
        )
        if initial_prompt:
            kwargs["initial_prompt"] = initial_prompt
        # 自动识别语言时多看几段（默认只看 1 段）：片头是音乐/片头曲时，
        # 只靠开头 30 秒很容易判错语言，一错整片都跟着错
        if not kwargs["language"]:
            kwargs["language_detection_segments"] = 3
        if hotwords:
            # 术语表里的词作为热词（faster-whisper 按空格分词，用空格拼接）
            words = [str(h).strip() for h in hotwords[:30] if str(h).strip()]
            if words:
                kwargs["hotwords"] = " ".join(words)
        # 显卡上批处理能把速度拉高一个数量级（实测 55x 实时 vs 3.7x）
        batched = None
        if self.device == "cuda":
            try:
                from faster_whisper import BatchedInferencePipeline
                if getattr(self, "_batched", None) is None:
                    self._batched = BatchedInferencePipeline(model=self._model)
                batched = self._batched
            except Exception:
                batched = None          # 老版本没有批处理管线，退回单条
        try:
            if batched is not None:
                segments_iter, info = batched.transcribe(
                    str(wav), batch_size=8, clip_timestamps=clip_windows, **kwargs)
            else:
                if single_clip is not None:
                    kwargs["clip_timestamps"] = single_clip
                segments_iter, info = self._model.transcribe(str(wav), **kwargs)
        except TypeError:
            kwargs.pop("temperature", None)
            kwargs.pop("no_speech_threshold", None)
            kwargs.pop("hotwords", None)
            kwargs.pop("initial_prompt", None)
            kwargs.pop("language_detection_segments", None)
            if single_clip is not None:
                kwargs["clip_timestamps"] = single_clip
            segments_iter, info = self._model.transcribe(str(wav), **kwargs)
        except RuntimeError as exc:
            # 兜底：万一还有哪条路径没传 clip_timestamps，用普通管线（默认整段）再跑一次
            if "clip timestamps" not in str(exc):
                raise
            if single_clip is not None:
                kwargs["clip_timestamps"] = single_clip
            segments_iter, info = self._model.transcribe(str(wav), **kwargs)
        out: List[Dict[str, object]] = []
        duration = duration or float(getattr(info, "duration", 0) or 0)
        for seg in segments_iter:
            nsp = float(getattr(seg, "no_speech_prob", 0) or 0)
            seg_text = (seg.text or "").strip()
            # 关掉 VAD 时，靠 no_speech_prob 丢掉纯音乐段，避免“呜…”“啊…”这类幻觉
            if not use_vad and nsp > 0.62 and float(getattr(seg, "avg_logprob", 0) or 0) < -0.75:
                continue
            # 只由语气词构成的短段（uh… / oh…）通常是噪声幻觉
            if _INTERJ_ONLY.match(seg_text) and (float(seg.end) - float(seg.start)) < 2.5:
                continue
            words = []
            for w in (getattr(seg, "words", None) or []):
                raw = w.word or ""
                if not raw.strip():
                    continue
                words.append({"start": round(float(w.start), 3),
                              "end": round(float(w.end), 3),
                              "word": raw})
            out.append({
                "start": round(float(seg.start), 3),
                "end": round(float(seg.end), 3),
                "text": (seg.text or "").strip(),
                "words": words,
                "avg_logprob": round(float(getattr(seg, "avg_logprob", 0) or 0), 3),
                "no_speech_prob": round(float(getattr(seg, "no_speech_prob", 0) or 0), 3),
            })
            if progress and duration > 0:
                progress(min(0.88 if self.recheck else 0.99, float(seg.end) / duration),
                         f"识别中… {seg.end:.0f}s / {duration:.0f}s")

        lang = getattr(info, "language", None) or language or "auto"
        prob = float(getattr(info, "language_probability", 0) or 0)

        # 去掉音乐段编出来的套话和重复循环，再做低置信度复核
        self.dropped = _drop_hallucinations(out)

        # 低置信度片段复核：整片识别完，挑几句「模型自己都没把握」的单独重听一遍
        if self.recheck and out:
            try:
                self.rechecked = self._recheck_low_confidence(
                    wav, out, lang, hotwords, initial_prompt, progress)
            except Exception:
                self.rechecked = 0
            if progress:
                progress(1.0, "识别完成")
        elif progress:
            progress(1.0, "识别完成")
        return {"segments": out, "language": lang, "language_probability": prob,
                "duration": duration, "device": self.device, "compute_type": self.compute_type,
                "rechecked": self.rechecked, "dropped": self.dropped}

    def _recheck_low_confidence(self, wav, out, language, hotwords=None,
                                initial_prompt=None, progress=None) -> int:
        """挑出「模型自己没把握」的句子，单独切出来重听一遍。

        整片识别完再逐个复核，比整片重跑便宜得多；新结果只有在置信度明显更高时
        才替换，避免越改越差。
        """
        if self._model is None:
            return 0
        cand = [i for i, s in enumerate(out)
                if float(s.get("avg_logprob") or 0) < -1.0
                and 0.3 <= float(s["end"]) - float(s["start"]) <= 20.0]
        if not cand:
            return 0
        cand = cand[:80]                     # 上限，避免长片被拖太久
        audio = _read_wav_pcm(wav)
        if audio.size == 0:
            return 0
        beam = max(8, int(self.beam_size or 5))
        kw = dict(language=None if not language or language == "auto" else language,
                  beam_size=beam, word_timestamps=True, vad_filter=False,
                  condition_on_previous_text=False, temperature=0.0)
        if initial_prompt:
            kw["initial_prompt"] = initial_prompt
        fixed = 0
        for k, i in enumerate(cand):
            s = out[i]
            a = max(0, int((float(s["start"]) - 0.2) * 16000))
            b = min(int(audio.shape[0]), int((float(s["end"]) + 0.3) * 16000))
            if b - a < 1600:                 # 少于 0.1 秒，重听也没意义
                continue
            try:
                segs, _info = self._model.transcribe(audio[a:b], **kw)
                best = None
                for x in segs:
                    if not (x.text or "").strip():
                        continue
                    if best is None or float(x.avg_logprob) > float(best.avg_logprob):
                        best = x
                if best is None:
                    continue
                old = float(s.get("avg_logprob") or 0)
                new = float(best.avg_logprob)
                if new <= old + 0.08:        # 没有明显变好就不动
                    continue
                old_text = str(s.get("text") or "").strip()
                new_text = str(best.text or "").strip()
                if not new_text or not old_text:
                    continue
                # 短输出天然 avg_logprob 更高：长度差太多、字符相似度太低，
                # 说明模型只是把后半句删了，不能替换。
                ratio = len(new_text) / max(1, len(old_text))
                if ratio < 0.8 or ratio > 1.25:
                    continue
                import difflib
                if difflib.SequenceMatcher(None, old_text, new_text).ratio() < 0.5:
                    continue
                offset = a / 16000.0
                words = [{"start": round(float(w.start) + offset, 3),
                          "end": round(float(w.end) + offset, 3),
                          "word": w.word}
                         for w in (best.words or []) if (w.word or "").strip()]
                if s.get("words") and not words:
                    continue
                out[i] = {**s, "text": new_text,
                          "avg_logprob": round(new, 3),
                          "words": words}
                fixed += 1
            except Exception:
                continue
            if progress and k % 3 == 0:
                progress(0.88 + 0.11 * (k + 1) / len(cand),
                         f"复核低置信片段 {k + 1}/{len(cand)}")
        return fixed

def get_engine(key: str = "small", device: str = "auto", compute_type: str = "auto",
               beam_size: int = 5, vad_mode: str = "auto", recheck: bool = True) -> ASREngine:
    """取一个常驻内存的识别引擎。

    Whisper 模型加载一次要 3~6 秒，批量处理时每个视频都重新加载很亏；
    这里按参数缓存一个实例（只保留 1 个 Whisper 模型，避免显存被占满）。
    """
    ident = f"{key}|{device}|{compute_type}|{beam_size}|{vad_mode}|{int(bool(recheck))}"
    with _ENGINE_CACHE_LOCK:
        eng = _ENGINE_CACHE.get(ident)
        if eng is None:
            for old in list(_ENGINE_CACHE.values()):
                try:
                    old.unload()          # type: ignore[attr-defined]
                except Exception:
                    pass
            _ENGINE_CACHE.clear()
            eng = ASREngine(key, device, compute_type, beam_size, vad_mode, recheck)
            _ENGINE_CACHE[ident] = eng
        return eng                     # type: ignore[return-value]


def clear_engine_cache() -> None:
    with _ENGINE_CACHE_LOCK:
        for old in list(_ENGINE_CACHE.values()):
            try:
                old.unload()              # type: ignore[attr-defined]
            except Exception:
                pass
        _ENGINE_CACHE.clear()


_LANG_ENGINE = None
_LANG_LOCK = threading.Lock()


def detect_language_quick(wav: str | Path, seconds: float = 30.0) -> str:
    """用 tiny 模型快速判断语言（自动选模型用），失败返回空串。

    语言检测器单独缓存，不走 get_engine 的「只留一个模型」逻辑——
    否则它和正在用的识别模型会互相把对方挤掉，每个视频都重新加载一遍。
    """
    global _LANG_ENGINE
    try:
        if not is_ready("tiny"):
            return ""
        audio = _read_wav_pcm(wav)
        if audio.size == 0:
            return ""
        audio = audio[: max(16000, int(16000 * seconds))]
        with _LANG_LOCK:
            if _LANG_ENGINE is None:
                _LANG_ENGINE = ASREngine("tiny", "cpu", "int8", 1, "off", False)
            _LANG_ENGINE.load()
            model = getattr(_LANG_ENGINE, "_model", None)
            if model is None:
                return ""
            lang, _prob, _all = model.detect_language(audio, language_detection_segments=2)
            return str(lang or "")
    except Exception:
        return ""
