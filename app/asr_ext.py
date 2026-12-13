# -*- coding: utf-8 -*-
"""sherpa-onnx 里的另外两个识别模型：FireRedASR2 与 Dolphin。

* FireRedASR2（小红书，中 + 英，int8 约 740MB）：目前开源中文最准的一档；
* Dolphin（DataoceanAI，40 个东方语种 + 22 种中文方言，int8 约 100MB）：语种覆盖最广。

两者都是非流式模型，一次解码整段音频，直接给 token 级时间戳（秒），
所以断句、时间轴复用 SenseVoice 那套 `_split`。
"""
from __future__ import annotations

import io
import re
import shutil
import tarfile
import threading
import time
import urllib.error
import urllib.request
import wave
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import numpy as np

from .common import MODELS_DIR, ensure_dir

_RELEASE = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"

MODELS: Dict[str, Dict[str, Any]] = {
    "fireredasr2": {
        "label": "FireRedASR2（中/英，最准）",
        "dir_name": "fireredasr2",
        "tar": "sherpa-onnx-fire-red-asr2-zh_en-int8-2026-02-26.tar.bz2",
        "factory": "from_fire_red_asr",
        "mb": 740,
        "langs": "zh, en",
    },
    "dolphin": {
        "label": "Dolphin（多语种/方言）",
        "dir_name": "dolphin",
        "tar": "sherpa-onnx-dolphin-base-ctc-multi-lang-int8-2025-04-02.tar.bz2",
        "factory": "from_dolphin_ctc",
        "mb": 100,
        "langs": "zh/en/ja/ko/th/vi/id + 方言",
    },
}

FILES = ("model.int8.onnx", "tokens.txt")


def _onnx(d: Path) -> Dict[str, Path]:
    """找出模型里的 onnx 文件：CTC 是 model*.onnx，FireRed-AED 是 encoder/decoder。"""
    out: Dict[str, Path] = {}
    for pat, key in (("model*.onnx", "model"), ("encoder*.onnx", "encoder"),
                     ("decoder*.onnx", "decoder")):
        found = sorted(d.glob(pat))
        if found:
            out[key] = found[0]
    return out


def model_dir(key: str) -> Path:
    # 每次现算，别在 import 时固化：测试或切换数据目录时才不会找错地方
    return Path(MODELS_DIR) / str(MODELS[key]["dir_name"])


def _files_dir(key: str) -> Path:
    """模型文件所在目录：tar 解开后可能多包一层，往下找一级。"""
    d = model_dir(key)
    if d.exists():
        cands = [d] + [p for p in d.iterdir() if p.is_dir()]
        for c in cands:
            files = _onnx(c)
            if ("model" in files or ("encoder" in files and "decoder" in files)) \
                    and (c / "tokens.txt").exists():
                return c
    return d


def ready(key: str) -> bool:
    d = _files_dir(key)
    try:
        files = _onnx(d)
        has_model = "model" in files or ("encoder" in files and "decoder" in files)
        return bool(has_model and (d / "tokens.txt").exists())
    except OSError:
        return False


_MIRRORS = ("https://ghproxy.net/", "https://gh-proxy.com/")


def _download_tar(url: str, dest: Path,
                  progress: Optional[Callable[[float, str], None]] = None) -> Path:
    """带断点续传的 tar.bz2 下载。

    GitHub 直连在国内经常被限速/拒绝，所以轮换用两个 GitHub 代理镜像；
    断点续传按字节续，换镜像也能接着下。
    """
    tmp = dest / "_dl.tar.bz2"
    if tmp.exists() and tmp.stat().st_size == 0:
        tmp.unlink(missing_ok=True)
    sources = [url] + [m + url for m in _MIRRORS]
    deadline = time.time() + 300
    for attempt in range(10):
        src = sources[attempt % len(sources)]
        have = tmp.stat().st_size if tmp.exists() else 0
        headers = {"User-Agent": "Mozilla/5.0"}
        if have:
            headers["Range"] = f"bytes={have}-"
        try:
            if time.time() > deadline:
                raise TimeoutError("模型下载超时（5 分钟）")
            if progress:
                progress(0.05, "连接模型下载源")
            req = urllib.request.Request(src, headers=headers)
            with urllib.request.urlopen(req, timeout=20) as r:
                total = int(r.headers.get("Content-Length") or 0)
                if have and getattr(r, "status", 200) == 206:
                    total += have
                    mode = "ab"
                else:
                    have, mode = 0, "wb"
                with open(tmp, mode) as f:
                    while True:
                        if time.time() > deadline:
                            raise TimeoutError("模型下载超时（5 分钟）")
                        chunk = r.read(1 << 20)
                        if not chunk:
                            break
                        f.write(chunk)
                        have += len(chunk)
                        if progress and total:
                            progress(0.05 + 0.85 * have / total,
                                     f"下载中 {have // 1048576}/{total // 1048576} MB")
            size = tmp.stat().st_size
            if not total or size >= total:
                return tmp
        except urllib.error.HTTPError as exc:
            # 416：本地文件已经和远端一样大（上一次刚好下完），直接当完成
            if exc.code == 416 and tmp.exists() and tmp.stat().st_size > 0:
                return tmp
            if tmp.exists() and tmp.stat().st_size == 0:
                tmp.unlink(missing_ok=True)
            if attempt >= 9:
                raise
            time.sleep(2 + min(10, attempt))
        except Exception as exc:
            if exc.__class__.__name__ == "CancelledError":
                if tmp.exists() and tmp.stat().st_size == 0:
                    tmp.unlink(missing_ok=True)
                raise
            if tmp.exists() and tmp.stat().st_size == 0:
                tmp.unlink(missing_ok=True)
            if attempt >= 9:
                raise
            time.sleep(2 + min(10, attempt))
    raise RuntimeError("模型下载失败（网络不稳定），稍后重试或换网络环境")


_DL_LOCKS: Dict[str, threading.Lock] = {}
_DL_LOCKS_GUARD = threading.Lock()


def _dl_lock(key: str) -> threading.Lock:
    with _DL_LOCKS_GUARD:
        lk = _DL_LOCKS.get(key)
        if lk is None:
            lk = threading.Lock()
            _DL_LOCKS[key] = lk
        return lk


def _check_disk(dest: Path, need_mb: int) -> None:
    try:
        import shutil as _sh

        free = _sh.disk_usage(str(dest)).free / 1048576
        if free < need_mb * 1.15 + 200:
            raise RuntimeError(
                f"磁盘空间不足：下载/解压 {need_mb} MB 的模型大约需要 "
                f"{int(need_mb * 1.15 + 200)} MB，但数据目录只剩 {free:.0f} MB。"
                "请清理空间后重试。")
    except RuntimeError:
        raise
    except Exception:
        pass


def download(key: str, progress: Optional[Callable[[float, str], None]] = None) -> Path:
    if key not in MODELS:
        raise ValueError(f"未知模型：{key}")
    # 同一模型只允许一个下载任务，避免两个视频同时下同一个模型把文件写坏
    with _dl_lock(key):
        return _download_locked(key, progress)


def _download_locked(key: str, progress: Optional[Callable[[float, str], None]] = None) -> Path:
    d = model_dir(key)
    ensure_dir(d)
    if ready(key):
        return d
    info = MODELS[key]
    _check_disk(d, int(info.get("mb") or 800))
    if progress:
        progress(0.02, f"准备下载 {info['label']}")
    tmp = _download_tar(_RELEASE + str(info["tar"]), d, progress)

    def _extract(fp: Path) -> None:
        with tarfile.open(fp, "r:bz2") as tf:
            tf.extractall(d, filter="data")

    if progress:
        progress(0.93, "解压模型")
    try:
        _extract(tmp)
    except Exception:
        # 下载到一半断掉/镜像返回了错误页：删掉重下一次
        tmp.unlink(missing_ok=True)
        tmp = _download_tar(_RELEASE + str(info["tar"]), d, progress)
        _extract(tmp)
    tmp.unlink(missing_ok=True)
    # tar 里通常带一层目录，把模型文件提到目标目录
    for f in list(d.rglob("*")):
        if f.is_file() and (f.suffix == ".onnx" or f.name == "tokens.txt") and f.parent != d:
            shutil.copy2(f, d / f.name)
    for sub in [p for p in d.iterdir() if p.is_dir()]:
        shutil.rmtree(sub, ignore_errors=True)
    if not ready(key):
        raise RuntimeError(f"{info['label']} 解压后缺少模型文件")
    if progress:
        progress(1.0, "模型就绪")
    return d


_ENGINE = None
_ENGINE_LOCK = threading.Lock()


def sherpa_gpu_build() -> bool:
    """当前 sherpa-onnx 是否是带 CUDA 的构建（官方 pip 版通常是 CPU 版）。"""
    try:
        import sherpa_onnx
        from pathlib import Path as _P

        lib = _P(sherpa_onnx.__file__).parent / "lib"
        for name in ("sherpa-onnx-c-api.dll", "libsherpa-onnx-c-api.so",
                     "libsherpa-onnx-c-api.dylib"):
            p = lib / name
            if p.exists():
                try:
                    return b"CUDAExecutionProvider" in p.read_bytes()
                except Exception:
                    return False
    except Exception:
        pass
    return False


def get_engine(key: str, device: str = "cpu") -> "SherpaEngine":
    """常驻缓存：FireRed/Dolphin 模型加载要 5~6 秒，批量时不必每次重载。"""
    global _ENGINE
    with _ENGINE_LOCK:
        if _ENGINE is None or _ENGINE.key != key or _ENGINE.device != device:
            if _ENGINE is not None:
                try:
                    _ENGINE.unload()
                except Exception:
                    pass
            _ENGINE = SherpaEngine(key, device=device)
        return _ENGINE


class SherpaEngine:
    """和 asr.ASREngine/SenseVoiceEngine 对齐的接口。"""

    def __init__(self, key: str, device: str = "cpu"):
        self.key = key
        self.device = device
        self.compute_type = "int8"
        self.vad_used = True
        self.speech_ratio = 1.0
        self.rechecked = 0
        self.dropped = 0
        self._rec = None
        self._lock = threading.RLock()

    def unload(self) -> None:
        with self._lock:
            self._rec = None
            try:
                import gc
                gc.collect()
            except Exception:
                pass

    def load(self):
        if self._rec is not None:
            return self._rec
        import sherpa_onnx

        d = _files_dir(self.key)
        factory = getattr(sherpa_onnx.OfflineRecognizer, MODELS[self.key]["factory"])
        files = _onnx(d)
        want_gpu = self.device == "cuda" and sherpa_gpu_build()
        providers = ["cuda", "cpu"] if want_gpu else ["cpu"]
        last: Optional[Exception] = None
        for provider in providers:
            try:
                if "model" in files:
                    self._rec = factory(model=str(files["model"]),
                                        tokens=str(d / "tokens.txt"),
                                        num_threads=4, provider=provider)
                elif "encoder" in files and "decoder" in files:
                    self._rec = factory(encoder=str(files["encoder"]),
                                        decoder=str(files["decoder"]),
                                        tokens=str(d / "tokens.txt"),
                                        num_threads=4, provider=provider)
                else:
                    raise RuntimeError(
                        f"{MODELS[self.key]['label']} 模型文件缺失，请在设置里重新下载")
                self.device = provider
                return self._rec
            except Exception as exc:
                last = exc
                self._rec = None
        raise RuntimeError(f"{MODELS[self.key]['label']} 加载失败：{last}")

    def transcribe(self, wav, language=None, progress=None, duration: float = 0.0,
                   hotwords=None, initial_prompt=None) -> Dict[str, Any]:
        with self._lock:
            return self._transcribe(wav, language, progress, duration)

    def _transcribe(self, wav, language=None, progress=None, duration: float = 0.0,
                    hotwords=None, initial_prompt=None) -> Dict[str, Any]:
        rec = self.load()
        with wave.open(str(wav), "rb") as f:
            sr = f.getframerate()
            nch = f.getnchannels()
            raw = f.readframes(f.getnframes())
        samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        if nch > 1:
            samples = samples.reshape(-1, nch).mean(axis=1)
        if progress:
            progress(0.1, "解码中")

        # FireRedASR2 的 AED 不返回 token 时间戳。按整片字符均分会把 1 分钟的
        # 视频摊成几十秒一条字幕。这里先按能量 VAD 切出人声段，逐段识别并加偏移。
        if self.key == "fireredasr2":
            spans = _speech_spans(samples, sr)
            if not spans:
                raise RuntimeError(
                    "FireRedASR2 没有检测到人声（或音量太低）。"
                    "这类素材建议改用 Whisper / SenseVoice。")
            from .asr_sense import SenseVoiceEngine

            all_segs: List[Dict[str, Any]] = []
            texts: List[str] = []
            for idx, (a, b) in enumerate(spans):
                if progress:
                    progress(0.1 + 0.85 * (idx / max(1, len(spans))),
                             f"识别 {idx + 1}/{len(spans)} 段")
                ss = rec.create_stream()
                ss.accept_waveform(sr, samples[int(a * sr):int(b * sr)])
                rec.decode_stream(ss)
                rr = ss.result
                part = (rr.text or "").strip()
                if not part:
                    continue
                texts.append(part)
                fixed = _fix_case(part)
                dur = max(0.2, float(b - a))
                if punct_ready():
                    pt = add_punct(fixed)
                    sent_spans = _spans_from_punct(fixed, pt)
                    segs = _split_by_spans(fixed, sent_spans,
                                           list(getattr(rr, "timestamps", None) or []),
                                           getattr(rr, "tokens", None), dur)
                else:
                    segs = SenseVoiceEngine._split(
                        fixed, [], getattr(rr, "tokens", None), dur)
                if not segs:
                    segs = [{"start": 0.0, "end": dur, "text": fixed, "words": []}]
                for seg in segs:
                    st = float(seg.get("start") or 0.0) + a
                    en = float(seg.get("end") or 0.0) + a
                    seg["start"] = round(max(a, min(st, b)), 3)
                    seg["end"] = round(max(seg["start"] + 0.2, min(en, b)), 3)
                    for w in (seg.get("words") or []):
                        w["start"] = round(float(w.get("start") or 0.0) + a, 3)
                        w["end"] = round(float(w.get("end") or 0.0) + a, 3)
                    all_segs.append(seg)
            if not all_segs:
                raise RuntimeError("FireRedASR2 没有识别出内容（可能是纯音乐/无对白）。")
            text = " ".join(texts).strip()
            lang = language if language and language != "auto" else _guess_lang(text)
            if progress:
                progress(1.0, "识别完成")
            return {"segments": all_segs, "language": lang,
                    "language_probability": 1.0,
                    "duration": duration or (len(samples) / float(sr)),
                    "device": self.device, "compute_type": "int8",
                    "rechecked": 0, "dropped": 0}

        s = rec.create_stream()
        s.accept_waveform(sr, samples)
        rec.decode_stream(s)
        r = s.result

        from .asr_sense import SenseVoiceEngine

        text = (r.text or "").strip()
        ts = list(r.timestamps or [])
        toks = getattr(r, "tokens", None)
        if text:
            text = _fix_case(text)
            if punct_ready():
                pt = add_punct(text)
                spans = _spans_from_punct(text, pt)
                segs = _split_by_spans(text, spans, ts, toks, duration)
            else:
                segs = SenseVoiceEngine._split(text, ts, toks, duration)
        else:
            segs = []
        if progress:
            progress(1.0, "识别完成")
        if not segs:
            if self.key == "dolphin":
                raise RuntimeError(
                    "Dolphin 没有识别出内容：它主要面向中文/方言，英语等语种效果很差。"
                    "这段音频建议换 FireRedASR2 或 Whisper 识别。")
            raise RuntimeError(
                f"{MODELS[self.key]['label']} 没有识别出内容"
                "（可能是纯音乐/无对白，或语种与模型不匹配）。")
        # FireRed/Dolphin 不自带语种判定，按字数粗判一下，避免下游「原语言=auto」没法翻译
        lang = language if language and language != "auto" else _guess_lang(text)
        return {"segments": segs, "language": lang,
                "language_probability": 1.0, "duration": duration,
                "device": self.device, "compute_type": "int8",
                "rechecked": 0, "dropped": 0}


def _speech_spans(samples: np.ndarray, sr: int, max_len: float = 25.0) -> List[tuple]:
    """轻量能量 VAD：把有人声的时间段切出来（FireRed 没有 token 时间戳）。

    不做完美 VAD，只保证时间轴不再按整片均分：静音/纯音乐段跳过，
    人声段内部再按字数分配。返回 [(start_sec, end_sec), ...]。
    """
    if sr <= 0 or samples is None or len(samples) == 0:
        return []
    frame = max(1, int(sr * 0.03))
    n = len(samples) // frame
    if n < 3:
        return [(0.0, len(samples) / float(sr))]
    rms = np.sqrt(np.mean(samples[:n * frame].reshape(n, frame).astype(np.float32) ** 2, axis=1) + 1e-12)
    noise = float(np.percentile(rms, 20))
    peak = float(np.percentile(rms, 95))
    thr = max(0.0035, noise * 2.2, peak * 0.055)
    active = rms > thr
    gap_frames = max(1, int(0.45 / 0.03))
    runs = []
    start = None
    for i, v in enumerate(active):
        if v and start is None:
            start = i
        elif not v and start is not None:
            if i - start >= 2:
                runs.append([start, i])
            start = None
    if start is not None and n - start >= 2:
        runs.append([start, n])
    merged = []
    for a, b in runs:
        if merged and a - merged[-1][1] <= gap_frames:
            merged[-1][1] = b
        else:
            merged.append([a, b])
    pad = int(0.18 / 0.03)
    out = []
    for a, b in merged:
        a = max(0, a - pad)
        b = min(n, b + pad)
        t0, t1 = a * 0.03, b * 0.03
        if t1 - t0 < 0.35:
            continue
        while t1 - t0 > max_len:
            out.append((t0, t0 + max_len))
            t0 += max_len
        out.append((t0, min(t1, len(samples) / float(sr))))
    return out


def _guess_lang(text: str) -> str:
    t = text or ""
    if not t:
        return "auto"
    n = max(1, len(t))
    kana = sum(1 for c in t if "\u3040" <= c <= "\u30ff")
    hangul = sum(1 for c in t if "\uac00" <= c <= "\ud7af")
    thai = sum(1 for c in t if "\u0e00" <= c <= "\u0e7f")
    arabic = sum(1 for c in t if "\u0600" <= c <= "\u06ff")
    cyrillic = sum(1 for c in t if "\u0400" <= c <= "\u04ff")
    cjk = sum(1 for c in t if "\u4e00" <= c <= "\u9fff")
    if kana >= max(1, n * 0.1):
        return "ja"
    if hangul >= max(1, n * 0.1):
        return "ko"
    if thai >= max(1, n * 0.1):
        return "th"
    if arabic >= max(1, n * 0.1):
        return "ar"
    if cyrillic >= max(1, n * 0.1):
        return "ru"
    # 越南语用拉丁字母 + 大量附加符号，靠这些字符和中文区分
    viet = sum(1 for c in t if "\u0100" <= c <= "\u1ef9")
    if viet >= max(1, n * 0.04) and cjk < n * 0.1:
        return "vi"
    return "zh" if cjk >= max(1, n * 0.2) else "en"


# ---------------------------------------------------------------- 标点 / 大小写
# FireRed 和 Dolphin 都是「无标点 + 英文全大写」的输出，直接用会很难看，
# 也影响断句。这里挂一个 sherpa 的标点模型（中英通用，约 266MB）。
PUNCT_DIR = MODELS_DIR / "punct"
_PUNCT_TAR = ("https://github.com/k2-fsa/sherpa-onnx/releases/download/punctuation-models/"
              "sherpa-onnx-punct-ct-transformer-zh-en-vocab272727-2024-04-12.tar.bz2")
_PUNCT = None


def punct_ready() -> bool:
    d = Path(MODELS_DIR) / "punct"
    if not d.exists():
        return False
    for sub in [d] + [p for p in d.iterdir() if p.is_dir()]:
        if list(sub.glob("*.onnx")):
            return True
    return False


def download_punct(progress: Optional[Callable[[float, str], None]] = None) -> Path:
    with _dl_lock("punct"):
        return _download_punct_locked(progress)


def _download_punct_locked(progress: Optional[Callable[[float, str], None]] = None) -> Path:
    d = Path(MODELS_DIR) / "punct"
    ensure_dir(d)
    if punct_ready():
        return d
    _check_disk(d, 281)
    tmp = _download_tar(_PUNCT_TAR, d, progress)
    if progress:
        progress(0.93, "解压标点模型")
    try:
        with tarfile.open(tmp, "r:bz2") as tf:
            tf.extractall(d, filter="data")
    except Exception:
        tmp.unlink(missing_ok=True)
        tmp = _download_tar(_PUNCT_TAR, d, progress)
        with tarfile.open(tmp, "r:bz2") as tf:
            tf.extractall(d, filter="data")
    tmp.unlink(missing_ok=True)
    for f in list(d.rglob("*.onnx")):
        if f.parent != d:
            shutil.copy2(f, d / f.name)
    for sub in [p for p in d.iterdir() if p.is_dir()]:
        shutil.rmtree(sub, ignore_errors=True)
    if not punct_ready():
        raise RuntimeError("标点模型解压后缺少 model.onnx，请重试")
    return d
    return d


def _punct_model() -> Optional[str]:
    d = Path(MODELS_DIR) / "punct"
    if not d.exists():
        return None
    for f in sorted(d.glob("*.onnx")):
        return str(f)
    return None


def add_punct(text: str) -> str:
    """给无标点文本加标点（中英通用）；模型没下或出错就原样返回。"""
    global _PUNCT
    if not text.strip():
        return text
    model = _punct_model()
    if not model:
        return text
    try:
        import sherpa_onnx

        if _PUNCT is None:
            cfg = sherpa_onnx.OfflinePunctuationConfig()
            # 这个接口的配置里 ct_transformer 直接是模型路径字符串
            cfg.model.ct_transformer = model
            cfg.model.num_threads = 2
            cfg.model.provider = "cpu"
            _PUNCT = sherpa_onnx.OfflinePunctuation(cfg)
        out = (_PUNCT.add_punctuation(text) or "").strip()
        return _localize_punct(out) if out else text
    except Exception:
        return text


def _localize_punct(text: str) -> str:
    """标点模型只输出中文标点；纯英文文本换成英文标点并修大小写。"""
    t = text or ""
    if any("\u4e00" <= c <= "\u9fff" for c in t):
        return t
    t = (t.replace("，", ", ").replace("。", ". ").replace("？", "? ")
          .replace("！", "! ").replace("；", "; ").replace("：", ": ")
          .replace("、", ", ").replace("…", "..."))
    t = re.sub(r"\s+", " ", t).strip()
    out, cap = [], True
    for ch in t:
        if cap and ch.isalpha():
            out.append(ch.upper())
            cap = False
        else:
            out.append(ch)
        if ch in ".!?":
            cap = True
    return "".join(out)


def _fix_case(text: str) -> str:
    """FireRed 的英文是全大写：转成正常句子大小写（中文不动）。"""
    t = text or ""
    if not t or any("\u4e00" <= c <= "\u9fff" for c in t):
        return t
    letters = [c for c in t if c.isalpha()]
    if not letters:
        return t
    upper = sum(1 for c in letters if c.isupper()) / len(letters)
    if upper < 0.8:
        return t
    low = t.lower()
    # 句首、问号/句号/感叹号之后大写
    out = []
    cap = True
    for ch in low:
        if cap and ch.isalpha():
            out.append(ch.upper())
            cap = False
        else:
            out.append(ch)
        if ch in ".!?。！？":
            cap = True
    return "".join(out)


def _split_by_spans(raw: str, spans, ts, tokens, duration: float):
    """按「原文里的字符区间」切句，时间用 token 时间戳定位。

    标点模型会插字符，不能直接在加标点后的文本上算位置；这里把每个句子
    映射回原文区间，再用原来的 token→字符对齐算法取时间。
    """
    from .asr_sense import SenseVoiceEngine

    if not spans:
        return SenseVoiceEngine._split(raw, ts, tokens, duration)
    times = [float(t) for t in (ts or [])]
    toks = [str(t) for t in (tokens or [])]
    char_times = None
    if times and toks and len(times) == len(toks) and \
            all(b >= a - 1e-6 for a, b in zip(times, times[1:])):
        positions, chars = [], 0
        for tk in toks:
            positions.append(chars)
            piece = tk.lstrip("▁ ").replace("▁", "")
            chars += max(1, len(piece))
        if chars and abs(chars - len(raw)) <= max(3, int(len(raw) * 0.35)):
            char_times = (positions, chars, times)

    start_time = times[0] if times else 0.0
    end_time = float(duration) if duration and duration > 0 else (times[-1] if times else 0.0)
    if end_time <= start_time:
        end_time = start_time + max(1.0, len(raw) * 0.25)
    span_all = max(0.5, end_time - start_time)

    def start_at(pos: int) -> float:
        if not char_times:
            return start_time + span_all * min(pos, len(raw)) / max(1, len(raw))
        positions, chars, tms = char_times
        if pos >= chars:
            return tms[-1]
        lo, hi, ans = 0, len(positions) - 1, len(positions) - 1
        while lo <= hi:
            mid = (lo + hi) // 2
            if positions[mid] >= pos:
                ans = mid
                hi = mid - 1
            else:
                lo = mid + 1
        return tms[ans]

    def end_at(pos: int) -> float:
        if not char_times:
            return start_time + span_all * min(pos, len(raw)) / max(1, len(raw))
        positions, _chars, tms = char_times
        idx = -1
        for i, p in enumerate(positions):
            if p < pos:
                idx = i
            else:
                break
        if idx < 0:
            return tms[0] + 0.3
        if idx + 1 < len(tms):
            gap = max(0.15, min(0.6, tms[idx + 1] - tms[idx]))
            return tms[idx] + gap
        return tms[idx] + 0.3

    segs = []
    for item in spans:
        if len(item) >= 3:
            s0, s1, tail = item[0], item[1], item[2]
        else:
            s0, s1 = item[0], item[1]
            tail = ""
        text = raw[s0:s1].strip()
        if not text:
            continue
        if tail and not text.endswith(tuple(tail)):
            text = text + tail
        st = max(0.0, start_at(s0))
        en = end_at(s1)
        if en <= st:
            en = st + 0.35
        if duration and duration > 0:
            en = min(en, max(st + 0.2, end_time))
        from .asr_sense import SenseVoiceEngine as _SV
        chunks = _SV._chunk_sentence(text, 18)
        words, pos = [], s0
        for ch in chunks:
            w_st = start_at(pos)
            pos += len(ch)
            w_en = end_at(pos)
            if w_en <= w_st:
                w_en = w_st + 0.2
            words.append({"start": round(w_st, 3), "end": round(w_en, 3), "word": ch})
        segs.append({"start": round(st, 3), "end": round(en, 3), "text": text, "words": words})
    return segs


def _spans_from_punct(raw: str, punctuated: str):
    """把加过标点的句子映射回原文的字符区间，并带上句尾标点。

    标点模型的输出不能直接拿去切片（它会插字符），所以先映射回原文区间；
    但句尾的「。，！？」要单独记住，最后补回字幕里，否则 FireRed/Dolphin
    出来的字幕会完全没有标点。
    """
    parts = [p for p in re.split(r"(?<=[。！？!?…，,；;：:])", punctuated or "") if p.strip()]
    spans, cursor = [], 0
    for p in parts:
        m = re.search(r"([。！？!?…，,；;：:]+)\s*$", p)
        tail = m.group(1) if m else ""
        core = re.sub(r"[。！？!?…，,；;：:\s]+", "", p)
        if not core:
            continue
        idx = raw.find(core, cursor)
        if idx < 0:
            idx = cursor
        cursor = idx + len(core)
        spans.append((idx, min(len(raw), cursor), tail))
    return spans
