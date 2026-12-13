# -*- coding: utf-8 -*-
"""硬字幕 OCR：直接把画面里烧死的字幕读成文本 + 时间轴。

不需要音轨，适合「原片已经烧了中文字幕、又没有字幕文件」的短剧/影片。
用 RapidOCR（onnxruntime，自带 PP-OCR 中英文模型），按帧取样、按条带裁剪识别，
再把相邻相同文本合并成一条字幕。
"""
from __future__ import annotations

import subprocess
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional

import numpy as np

from .common import find_ffmpeg

_OCR = None
_LAST_ERR = ""


def ready() -> bool:
    try:
        import rapidocr_onnxruntime  # noqa: F401

        return True
    except Exception:
        return False


def _engine():
    global _OCR
    if _OCR is None:
        from rapidocr_onnxruntime import RapidOCR

        _OCR = RapidOCR()
    return _OCR


def _norm(s: str) -> str:
    return "".join(str(s or "").split())


def _similar(a: str, b: str) -> float:
    import difflib

    if not a or not b:
        return 0.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def _iter_frames(video: str, width: int, height: int, top: int, bottom: int,
                 fps: float):
    """按 fps 取样、裁剪字幕条带，逐帧产出 (时间秒, RGB ndarray)。"""
    # 裁剪高度必须偶数：yuv420p 的色度是 2x2 下采样，奇数高度会被 ffmpeg 圆整，
    # 导致读出的帧大小和预期不一致、整条流水线错位（表现为字幕整体延迟一条）
    top = max(0, int(top) // 2 * 2)
    h = max(8, ((int(bottom) - top) // 2) * 2)
    w = max(8, (int(width) // 2) * 2)
    vf = f"fps={fps},crop={w}:{h}:0:{top}"
    cmd = [find_ffmpeg(), "-hide_banner", "-loglevel", "error", "-i", str(video),
           "-an", "-sn", "-vf", vf, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    size = w * h * 3
    idx = 0
    err = b""
    try:
        while True:
            buf = proc.stdout.read(size)
            if not buf or len(buf) < size:
                break
            frame = np.frombuffer(buf, dtype=np.uint8).reshape(h, w, 3)
            yield idx / fps, frame
            idx += 1
    finally:
        try:
            proc.stdout.close()
        except Exception:
            pass
        try:
            proc.kill()
        except Exception:
            pass
        try:
            err = proc.stderr.read() if proc.stderr else b""
            proc.stderr.close()
        except Exception:
            pass
        if idx == 0:
            msg = err[:300].decode("utf-8", "replace").strip()
            raise RuntimeError("读取字幕区域失败" + (f"：{msg}" if msg else "（没有解码出画面）"))


def read_hardsubs(video: str | Path, band_top: int, band_bottom: int,
                  width: int, height: int, fps: float = 2.0,
                  progress: Optional[Callable[[float, str], None]] = None,
                  min_score: float = 0.55) -> List[Dict[str, object]]:
    """返回 [{start, end, text}]（秒 / 文本）。识别不到返回空列表。"""
    if not ready():
        raise RuntimeError("OCR 组件没装好（缺少 rapidocr_onnxruntime）")
    top = max(0, int(band_top))
    bottom = min(int(height), int(band_bottom))
    top = min(top, max(0, bottom - 2))
    if bottom - top < 12:
        raise RuntimeError("字幕区域太小，无法读取")
    ocr = _engine()
    step = 1.0 / max(0.5, float(fps))
    raw: List[Dict[str, object]] = []       # 每帧的结果
    t0 = time.time()
    for t, frame in _iter_frames(str(video), int(width), int(height), top, bottom, fps):
        if progress and int(t) % 5 == 0:
            progress(min(0.95, t / max(1.0, float(t) + 30.0)), f"读字 {t:.0f}s")
        try:
            # RapidOCR 吃 BGR
            res, _ = ocr(frame[:, :, ::-1])
        except Exception:
            res = None
        texts = []
        for line in (res or []):
            try:
                txt = _norm(line[1])
                score = float(line[2])
            except Exception:
                continue
            if txt and score >= min_score:
                texts.append(txt)
        text = " ".join(texts).strip()
        raw.append({"t": round(t, 3), "text": text})
    if progress:
        progress(0.97, "整理字幕")
    return _merge(raw, step)


def _merge(raw: List[Dict[str, object]], step: float) -> List[Dict[str, object]]:
    """把逐帧文本合并成字幕条。

    规则很朴素：**文本完全相同**才算同一条；中间允许 1 帧空/抖动。
    不用模糊相似度——「第一句」和「第二句」这种只差一个字的，容易被误合并。
    """
    cues: List[Dict[str, object]] = []
    i, n = 0, len(raw)
    while i < n:
        text = str(raw[i]["text"] or "")
        if not text:
            i += 1
            continue
        j = i + 1
        misses = 0
        while j < n:
            nt = str(raw[j]["text"] or "")
            if nt == text:
                misses = 0
                j += 1
            elif misses == 0 and (not nt):
                misses = 1
                j += 1
            else:
                break
        end_idx = j - 1
        start_t = max(0.0, float(raw[i]["t"]) - step * 0.5)
        end_t = float(raw[end_idx]["t"]) + step * 0.5
        cues.append({"start": round(start_t, 3), "end": round(end_t, 3), "text": text})
        i = j
    # 太短的条（OCR 抖动）直接丢掉
    cues = [c for c in cues if float(c["end"]) - float(c["start"]) >= 0.6]
    # 时间轴兜底：至少 0.4 秒、不重叠
    for k, c in enumerate(cues):
        if float(c["end"]) - float(c["start"]) < 0.4:
            c["end"] = round(float(c["start"]) + 0.4, 3)
        if k and float(c["start"]) < float(cues[k - 1]["end"]):
            c["start"] = float(cues[k - 1]["end"])
            if float(c["end"]) <= float(c["start"]):
                c["end"] = round(float(c["start"]) + 0.4, 3)
    return cues
