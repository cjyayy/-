# -*- coding: utf-8 -*-
"""中文识别引擎：SenseVoice（sherpa-onnx），中英日韩粤多语言。

whisper 对中文较弱，SenseVoice 是阿里 FunAudioLLM 的多语言模型，中文表现更好。
模型从 GitHub release 下载原始 int8 包（opset 兼容 sherpa-onnx 内置的 onnxruntime）。
"""
from __future__ import annotations

import io
import re
import shutil
import tarfile
import threading
import urllib.request
import wave
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import numpy as np

from .common import MODELS_DIR, ensure_dir

MODEL_DIR = MODELS_DIR / "sense-voice"
TAR_URL = ("https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"
           "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.tar.bz2")

# SenseVoice 的语言标签 -> 软件里的语言码
_LANG_MAP = {"zh": "zh", "en": "en", "ja": "ja", "ko": "ko", "yue": "zh"}

_SENT_END = "。！？!?…"


def sense_ready() -> bool:
    return (MODEL_DIR / "model.int8.onnx").exists() and (MODEL_DIR / "tokens.txt").exists()


_DL_LOCK = threading.Lock()


def download_sense_model(progress: Optional[Callable[[float, str], None]] = None) -> Path:
    """下载并解压 SenseVoice int8 模型（model.int8.onnx + tokens.txt）。"""
    with _DL_LOCK:
        return _download_sense_locked(progress)


def _download_sense_locked(progress: Optional[Callable[[float, str], None]] = None) -> Path:
    ensure_dir(MODEL_DIR)
    if sense_ready():
        return MODEL_DIR
    try:
        import shutil as _sh
        free = _sh.disk_usage(str(MODEL_DIR)).free / 1048576
        if free < 260 + 200:
            raise RuntimeError(
                f"磁盘空间不足：SenseVoice 模型需要约 460 MB，只剩 {free:.0f} MB。")
    except RuntimeError:
        raise
    except Exception:
        pass

    def cb(frac: float, msg: str) -> None:
        if progress:
            progress(frac, msg)

    cb(0.0, "下载 SenseVoice 模型")
    req = urllib.request.Request(TAR_URL, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=180) as r:
        total = int(r.headers.get("Content-Length") or 0)
        buf = bytearray()
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            buf.extend(chunk)
            if total:
                cb(0.05 + 0.85 * len(buf) / total,
                   f"下载中 {len(buf) // 1048576}/{total // 1048576} MB")
    cb(0.95, "解压模型")
    tmp = MODEL_DIR / "_tmp"
    ensure_dir(tmp)
    with tarfile.open(fileobj=io.BytesIO(bytes(buf)), mode="r:bz2") as tf:
        tf.extractall(tmp, filter="data")
    for f in tmp.rglob("*"):
        if f.is_file() and f.name in ("model.int8.onnx", "tokens.txt"):
            shutil.copy(f, MODEL_DIR / f.name)
    shutil.rmtree(tmp, ignore_errors=True)
    cb(1.0, "模型就绪")
    return MODEL_DIR


_ENGINE = None
_ENGINE_LOCK = threading.Lock()


def get_engine(device: str = "cpu", use_itn: bool = True) -> "SenseVoiceEngine":
    """常驻缓存：批量处理时不重复加载模型。"""
    global _ENGINE
    with _ENGINE_LOCK:
        if _ENGINE is None or _ENGINE.device != device or _ENGINE.use_itn != use_itn:
            _ENGINE = SenseVoiceEngine(device=device, use_itn=use_itn)
        return _ENGINE


class SenseVoiceEngine:
    """SenseVoice 识别引擎，接口与 asr.ASREngine.transcribe 对齐。"""

    def __init__(self, device: str = "cpu", use_itn: bool = True):
        self.device = device
        self.use_itn = use_itn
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
        if self._rec is None:
            import sherpa_onnx

            try:
                self._rec = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                    model=str(MODEL_DIR / "model.int8.onnx"),
                    tokens=str(MODEL_DIR / "tokens.txt"),
                    num_threads=4,
                    provider="cuda" if self.device == "cuda" else "cpu",
                    language="",
                    use_itn=self.use_itn,
                )
            except Exception:
                self.device = "cpu"
                self._rec = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                    model=str(MODEL_DIR / "model.int8.onnx"),
                    tokens=str(MODEL_DIR / "tokens.txt"),
                    num_threads=4,
                    provider="cpu",
                    language="",
                    use_itn=self.use_itn,
                )
        return self._rec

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

        s = rec.create_stream()
        s.accept_waveform(sr, samples)
        rec.decode_stream(s)
        r = s.result

        text = (r.text or "").strip()
        lang_raw = (r.lang or "").strip().strip("<|>")
        lang = _LANG_MAP.get(lang_raw, lang_raw or "auto")
        segs = self._split(text, list(r.timestamps or []),
                           getattr(r, "tokens", None), duration)
        return {"segments": segs, "language": lang, "language_probability": 1.0,
                "duration": duration, "device": self.device, "compute_type": "int8"}

    @staticmethod
    def _chunk_sentence(text: str, max_chars: int = 18) -> List[str]:
        """把过长的句子切成若干块，避免一句字幕在屏幕上停十几秒。

        SenseVoice 只给整段文字，很多时候一句里没有任何标点（英文尤其常见），
        断句算法就无从下刀。这里先按标点切，再按字数切，切点尽量落在
        空格/标点处；英文长单词找不到断点就保持原样，不硬劈。
        """
        pieces = [p for p in re.split(r"(?<=[，,、；;：:。！？!?…])\s*", text) if p.strip()]
        out: List[str] = []
        for piece in pieces:
            piece = piece.strip()
            while len(piece) > max_chars:
                cut = 0
                lo = max(2, int(max_chars * 0.55))
                for i in range(max_chars, lo - 1, -1):
                    if piece[i - 1] in "，,、；;：: " or piece[i] == " ":
                        cut = i
                        break
                if not cut:
                    # 中文可以在任意字间断开；拉丁文找不到空格就别硬切
                    if any("\u4e00" <= c <= "\u9fff" for c in piece[:max_chars]):
                        cut = max_chars
                    else:
                        break
                out.append(piece[:cut].strip())
                piece = piece[cut:].strip()
            if piece:
                out.append(piece)
        return out or [text]

    @staticmethod
    def _split(text: str, ts: List[float], tokens: Optional[List[str]] = None,
               duration: float = 0.0) -> List[Dict[str, Any]]:
        """把全文按句子结束标点切开，并用 token 级时间戳定位每一句。

        旧实现只在首尾时间之间按字数均分，遇到停顿/音乐就会整片漂移。
        现在优先把 token 时间戳映射到字符位置；映射不可靠（ITN 改写、
        token 数对不上）时才退化成均分，且均分区间用真实时长兜底，
        不会出现「整部片子挤进 1 秒」这种事故。
        """
        text = (text or "").strip()
        if not text:
            return []
        parts = [p.strip() for p in re.split(r"(?<=[。！？!?…])\s*", text) if p.strip()]
        if not parts:
            parts = [text]

        # 每句在整段文本里的字符区间
        spans = []
        cum = 0
        for p in parts:
            spans.append((cum, cum + len(p)))
            cum += len(p)
        total_chars = max(1, cum)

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
            # token 拼出来的字数要跟文本差不多，否则说明映射不可信
            if chars and abs(chars - len(text)) <= max(3, int(len(text) * 0.35)):
                char_times = (positions, chars, times)

        start_time = times[0] if times else 0.0
        end_time = float(duration) if duration and duration > 0 else \
            (times[-1] if times else 0.0)
        if end_time <= start_time:
            end_time = start_time + max(1.0, total_chars * 0.25)
        span = max(0.5, end_time - start_time)

        def start_at(pos: int) -> float:
            """字符位置 -> 该位置所在 token 的开始时间。"""
            if not char_times:
                return start_time + span * min(pos, total_chars) / total_chars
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
            """字符位置 -> 该位置之前那个 token 的结束时间。

            sherpa 只给每个 token 的开始时间，句末 token 用「下一个 token 的
            开始时间」会跨过整段静音（于是出现 0~10 秒的巨长字幕），
            所以这里把间距钳在 0.6 秒以内。
            """
            if not char_times:
                return start_time + span * min(pos, total_chars) / total_chars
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

        segs: List[Dict[str, Any]] = []
        for idx, (s0, s1) in enumerate(spans):
            st = max(0.0, start_at(s0))
            en = end_at(s1)
            if en <= st:
                en = st + 0.35
            en = min(en, max(st + 0.2, end_time))
            part = parts[idx]
            # 句内再切几块：让断句算法能拆开过长的句子，
            # 但 seg 标记统一用句子号，跨句仍然不合并。
            chunks = SenseVoiceEngine._chunk_sentence(part, 18)
            words: List[Dict[str, Any]] = []
            pos = s0
            for ch in chunks:
                w_st = start_at(pos)
                pos += len(ch)
                w_en = end_at(pos)
                if w_en <= w_st:
                    w_en = w_st + 0.2
                words.append({"start": round(w_st, 3), "end": round(w_en, 3), "word": ch})
            segs.append({"start": round(st, 3), "end": round(en, 3),
                         "text": part, "words": words})
        return segs
