# -*- coding: utf-8 -*-
"""本地 TTS 配音：sherpa-onnx 的 VITS 中文模型 + ZipVoice 声音克隆，离线合成。"""
from __future__ import annotations

import io
import shutil
import tarfile
import threading
import urllib.request
from pathlib import Path
from typing import Callable, Optional

import numpy as np

from .common import MODELS_DIR, ensure_dir

_LOCK = threading.RLock()
_ENGINES = {}


def get_engine(kind: str = "vits") -> "TTSEngine":
    """复用同一个 TTS 引擎实例（试听、配音共用，避免反复加载模型）。"""
    kind = "zipvoice" if str(kind).lower() == "zipvoice" else "vits"
    with _LOCK:
        eng = _ENGINES.get(kind)
        if eng is None:
            eng = TTSEngine(provider="cpu", kind=kind)
            eng.load()
            _ENGINES[kind] = eng
        return eng

TTS_MODEL_DIR = MODELS_DIR / "vits-zh"
ZIPVOICE_DIR = MODELS_DIR / "zipvoice"
VOCOS_PATH = MODELS_DIR / "vocos_24khz.onnx"
ZIPVOICE_TAR_URL = ("https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/"
                    "sherpa-onnx-zipvoice-distill-int8-zh-en-emilia.tar.bz2")
VOCOS_URL = ("https://github.com/k2-fsa/sherpa-onnx/releases/download/vocoder-models/"
             "vocos_24khz.onnx")
TTS_TAR_URL = ("https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/"
               "sherpa-onnx-vits-zh-ll.tar.bz2")


def tts_ready() -> bool:
    return (TTS_MODEL_DIR / "model.onnx").exists() and (TTS_MODEL_DIR / "tokens.txt").exists()


def zipvoice_ready() -> bool:
    return ((ZIPVOICE_DIR / "encoder.int8.onnx").exists()
            and (ZIPVOICE_DIR / "decoder.int8.onnx").exists()
            and (ZIPVOICE_DIR / "tokens.txt").exists()
            and (ZIPVOICE_DIR / "lexicon.txt").exists()
            and (ZIPVOICE_DIR / "espeak-ng-data").is_dir()
            and VOCOS_PATH.exists())


def _fetch(url: str, dest: Path, progress=None, base: float = 0.0, span: float = 1.0) -> None:
    """断点续传下载。"""
    ensure_dir(dest.parent)
    have = dest.stat().st_size if dest.exists() else 0
    headers = {"User-Agent": "Mozilla/5.0"}
    if have:
        headers["Range"] = f"bytes={have}-"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=120) as r:
        total = int(r.headers.get("Content-Length") or 0)
        if have and getattr(r, "status", 200) == 206:
            mode, done = "ab", have
            total += have
        else:
            mode, done, have = "wb", 0, 0
        with open(dest, mode) as f:
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                if progress and total:
                    progress(base + span * done / total,
                             f"下载中 {done // 1048576}/{total // 1048576} MB")


def download_zipvoice(progress=None) -> Path:
    """下载 ZipVoice 声音克隆模型 + vocoder（约 156MB）。"""
    ensure_dir(ZIPVOICE_DIR)
    tar = ZIPVOICE_DIR / "_zipvoice.tar.bz2"
    need_tar = not (
        (ZIPVOICE_DIR / "encoder.int8.onnx").exists()
        and (ZIPVOICE_DIR / "decoder.int8.onnx").exists()
        and (ZIPVOICE_DIR / "tokens.txt").exists()
        and (ZIPVOICE_DIR / "lexicon.txt").exists()
        and (ZIPVOICE_DIR / "espeak-ng-data").is_dir())
    if need_tar:
        if progress:
            progress(0.01, "下载声音克隆模型（约 104MB）")
        _fetch(ZIPVOICE_TAR_URL, tar, progress, 0.02, 0.55)
        if progress:
            progress(0.60, "解压声音克隆模型")
        tmp = ZIPVOICE_DIR / "_tmp"
        ensure_dir(tmp)
        try:
            with tarfile.open(tar, "r:bz2") as tf:
                tf.extractall(tmp, filter="data")
            # 摊平到 ZIPVOICE_DIR（espeak-ng-data 这类子目录保留层级）
            for root in list(tmp.iterdir()):
                if root.is_dir():
                    for f in root.rglob("*"):
                        rel = f.relative_to(root)
                        dest = ZIPVOICE_DIR / rel
                        if f.is_file():
                            dest.parent.mkdir(parents=True, exist_ok=True)
                            shutil.copy2(f, dest)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
            tar.unlink(missing_ok=True)
    if not VOCOS_PATH.exists():
        if progress:
            progress(0.65, "下载 vocoder（约 52MB）")
        _fetch(VOCOS_URL, VOCOS_PATH, progress, 0.65, 0.33)
    if progress:
        progress(1.0, "声音克隆模型就绪")
    if not zipvoice_ready():
        missing = [n for n in ("encoder.int8.onnx", "decoder.int8.onnx",
                               "tokens.txt", "lexicon.txt", "espeak-ng-data")
                   if not (ZIPVOICE_DIR / n).exists()]
        raise RuntimeError("ZipVoice 模型不完整，缺少：" + "、".join(missing or ["vocos_24khz.onnx"]))
    return ZIPVOICE_DIR


def download_tts_model(progress: Optional[Callable[[float, str], None]] = None) -> Path:
    ensure_dir(TTS_MODEL_DIR)

    def cb(frac: float, msg: str) -> None:
        if progress:
            progress(frac, msg)

    cb(0.0, "下载配音模型")
    tar = TTS_MODEL_DIR / "_tts.tar.bz2"
    _fetch(TTS_TAR_URL, tar, cb, 0.02, 0.9)
    cb(0.95, "解压模型")
    tmp = TTS_MODEL_DIR / "_tmp"
    ensure_dir(tmp)
    try:
        with tarfile.open(tar, "r:bz2") as tf:
            tf.extractall(tmp, filter="data")
        # 把解压出来的模型文件摊平到 TTS_MODEL_DIR（dict 目录保留）
        for root in list(tmp.rglob("*")):
            if root.is_dir() and root.name != "_tmp":
                for f in root.rglob("*"):
                    rel = f.relative_to(root)
                    dest = TTS_MODEL_DIR / rel
                    if f.is_file():
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy(f, dest)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        tar.unlink(missing_ok=True)
    cb(1.0, "配音模型就绪")
    return TTS_MODEL_DIR


class TTSEngine:
    """VITS 中文配音引擎。"""

    def __init__(self, provider: str = "cpu", kind: str = "vits"):
        self.provider = provider
        self.kind = "zipvoice" if kind == "zipvoice" else "vits"
        self._tts = None
        self.sample_rate = 22050

    def load(self):
        if self._tts is None:
            import sherpa_onnx

            if self.kind == "zipvoice":
                if not zipvoice_ready():
                    raise RuntimeError("声音克隆模型没下载：设置 → 配音 → 下载声音克隆模型")
                cfg = sherpa_onnx.OfflineTtsConfig(
                    model=sherpa_onnx.OfflineTtsModelConfig(
                        zipvoice=sherpa_onnx.OfflineTtsZipvoiceModelConfig(
                            tokens=str(ZIPVOICE_DIR / "tokens.txt"),
                            encoder=str(ZIPVOICE_DIR / "encoder.int8.onnx"),
                            decoder=str(ZIPVOICE_DIR / "decoder.int8.onnx"),
                            vocoder=str(VOCOS_PATH),
                            data_dir=str(ZIPVOICE_DIR / "espeak-ng-data"),
                            lexicon=str(ZIPVOICE_DIR / "lexicon.txt"),
                        ),
                        num_threads=4,
                        provider=self.provider,
                    ),
                    max_num_sentences=1,
                )
            else:
                cfg = sherpa_onnx.OfflineTtsConfig(
                    model=sherpa_onnx.OfflineTtsModelConfig(
                        vits=sherpa_onnx.OfflineTtsVitsModelConfig(
                            model=str(TTS_MODEL_DIR / "model.onnx"),
                            tokens=str(TTS_MODEL_DIR / "tokens.txt"),
                            lexicon=str(TTS_MODEL_DIR / "lexicon.txt"),
                            dict_dir=str(TTS_MODEL_DIR / "dict"),
                        ),
                        num_threads=4,
                        provider=self.provider,
                    ),
                    max_num_sentences=2,
                )
            self._tts = sherpa_onnx.OfflineTts(cfg)
            self.sample_rate = int(self._tts.sample_rate)
        return self._tts

    def synth(self, text: str, sid: int = 0, speed: float = 1.0,
              ref_audio: str = "", ref_text: str = "") -> np.ndarray:
        """合成一段语音，返回 float32 一维数组。ZipVoice 用参考音频克隆音色。"""
        with _LOCK:
            tts = self.load()
            if self.kind == "zipvoice":
                if not ref_audio or not Path(ref_audio).exists():
                    raise RuntimeError("声音克隆需要先选一个参考音频（wav）")
                import wave

                with wave.open(str(ref_audio), "rb") as f:
                    sr = f.getframerate()
                    raw = f.readframes(f.getnframes())
                    ch = f.getnchannels()
                    sw = f.getsampwidth()
                # 参考音频不一定是 16-bit：24-bit/32-bit/8-bit 都要按真实位深解码，
                # 否则波形是噪声，克隆出来会爆音/嘶嘶声。
                if sw == 1:
                    x = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
                elif sw == 2:
                    x = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
                elif sw == 3:
                    b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3).astype(np.int32)
                    v = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
                    v = (v << 8) >> 8
                    x = v.astype(np.float32) / 8388608.0
                elif sw == 4:
                    x = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
                else:
                    raise RuntimeError(f"参考音频位深 {sw * 8}-bit 暂不支持，请转成 16/24-bit wav")
                if ch > 1:
                    x = x.reshape(-1, ch).mean(axis=1)
                audio = tts.generate(text, ref_text or "参考音频", x, sr,
                                      speed=speed, num_steps=4)
            else:
                audio = tts.generate(text, sid=sid, speed=speed)
            samples = getattr(audio, "samples", None)
            if samples is None:
                samples = audio
            if not isinstance(samples, np.ndarray):
                samples = np.asarray(samples, dtype=np.float32)
            return samples.astype(np.float32)
