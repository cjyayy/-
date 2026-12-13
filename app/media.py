# -*- coding: utf-8 -*-
"""媒体处理：抽音轨、抽帧、字幕区域检测。

字幕区域检测是本软件的关键细节：当视频本身已经带有（烧录的）外文字幕时，
中文字幕必须让位到原有字幕上方，而不是和它叠在一起。
"""
from __future__ import annotations

import math
import re
import shutil
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np

from .common import ensure_dir, find_ffmpeg, run_cmd


# ---------------------------------------------------------------- 音视频
_LANG_TAGS = {
    "en": ("eng",), "zh": ("chi", "zho", "cmn", "zh"), "ja": ("jpn",), "ko": ("kor",),
    "fr": ("fre", "fra"), "de": ("ger", "deu"), "es": ("spa",), "ru": ("rus",),
    "pt": ("por",), "it": ("ita",), "ar": ("ara",), "th": ("tha",), "vi": ("vie",),
    "tr": ("tur",), "id": ("ind",), "hi": ("hin",),
}


def pick_audio_stream(info: Dict[str, object], src_lang: str = "auto") -> Optional[int]:
    """多音轨时挑一条最适合识别的（按语言标签），挑不出来就返回 None（用默认轨）。

    典型场景：片子带了「原声(eng)」和「国语配音(chi)」两条轨，用户选了原语言 en，
    默认轨却是配音版——用配音版识别英文等于白跑。
    """
    streams = info.get("audio_streams") or []
    if len(streams) <= 1 or not src_lang or src_lang == "auto":
        return None
    want = _LANG_TAGS.get(str(src_lang).lower())
    if not want:
        return None
    for s in streams:
        if str(s.get("lang") or "").lower() in want:
            return int(s.get("sub_index") or 0)
    return None


def detect_scenes(video: str | Path, threshold: float = 0.32,
                  timeout: int = 900) -> List[float]:
    """检测镜头切换时间点（秒）。用于给翻译提供「同一场景」上下文。"""
    try:
        cmd = [find_ffmpeg(), "-hide_banner", "-nostats", "-i", str(video),
               "-vf", f"select='gt(scene,{threshold})',showinfo", "-an",
               "-f", "null", "-"]
        p = run_cmd(cmd, timeout=timeout)
        text = (p.stderr or "") + (p.stdout or "")
        out: List[float] = []
        for m in re.finditer(r"pts_time:\s*([\d.]+)", text):
            t = float(m.group(1))
            if t > 0.2 and (not out or t - out[-1] > 0.3):
                out.append(round(t, 2))
        return out[:2000]
    except Exception:
        return []


def extract_audio(video: str | Path, out_wav: str | Path, sample_rate: int = 16000,
                  audio_index: Optional[int] = None) -> Path:
    out_wav = Path(out_wav)
    ensure_dir(out_wav.parent)
    # 识别前做一遍轻处理：响度归一化 + 去低频嗡嗡 + 轻降噪。
    # 对手机远场、会议、老片提升明显，对干净录音基本无损。
    af = "highpass=f=80,loudnorm=I=-16:TP=-1.5:LRA=11"
    cmd = [
        find_ffmpeg(), "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(video),
        "-vn", "-sn", "-dn",
    ]
    if audio_index is not None:
        cmd += ["-map", f"0:a:{int(audio_index)}"]
    cmd += [
        "-af", af,
        "-ac", "1", "-ar", str(sample_rate),
        "-c:a", "pcm_s16le",
        str(out_wav),
    ]
    try:
        run_cmd(cmd, check=True)
    except Exception as exc:
        # 只有“缺 loudnorm 滤镜”才降级；其它错误（音轨损坏等）原样抛，别掩盖
        err = str(exc).lower()
        if "loudnorm" not in err and "no such filter" not in err:
            raise
        cmd2 = list(cmd)
        i = cmd2.index("-af")
        del cmd2[i:i + 2]
        run_cmd(cmd2, check=True)
    return out_wav


def extract_subtitle_stream(video: str | Path, sub_index: int, out_srt: str | Path) -> Path:
    """把内嵌字幕轨转换为 srt。sub_index 是 ffmpeg 的 subtitle 相对序号。"""
    out_srt = Path(out_srt)
    ensure_dir(out_srt.parent)
    cmd = [
        find_ffmpeg(), "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(video),
        "-map", f"0:s:{sub_index}",
        "-c:s", "srt",
        str(out_srt),
    ]
    run_cmd(cmd, check=True)
    return out_srt


def grab_frame(video: str | Path, t: float, out_png: str | Path, width: int = 720) -> Path:
    out_png = Path(out_png)
    ensure_dir(out_png.parent)
    cmd = [
        find_ffmpeg(), "-y", "-hide_banner", "-loglevel", "error",
        "-ss", f"{max(0.0, t):.3f}", "-i", str(video),
        "-frames:v", "1", "-vf", f"scale={width}:-1",
        "-q:v", "3",
        str(out_png),
    ]
    run_cmd(cmd, timeout=60)
    return out_png


def _sample_frames(video: str | Path, duration: float, out_dir: Path, count: int = 24,
                   width: int = 480) -> List[Path]:
    """均匀抽帧，用于分析字幕区域。

    用 -ss 在整段视频上等间隔抽帧。旧实现用 fps 滤镜，速率被钳到最低 0.02，
    长视频（>20 分钟）只覆盖到前 1200 秒，后半段的字幕会漏检。
    """
    ensure_dir(out_dir)
    for old in out_dir.glob("f_*.png"):
        old.unlink(missing_ok=True)
    count = max(6, min(40, count))
    duration = max(duration, 1.0)
    # 一秒钟最多一帧，避免短视频在同一个时刻重复抽帧
    count = min(count, max(6, int(duration * 2)))
    out: List[Path] = []
    for i in range(count):
        t = min(duration - 0.5, duration * i / count)
        if t < 0.0:
            t = 0.0
        p = out_dir / f"f_{i:03d}.png"
        cmd = [
            find_ffmpeg(), "-y", "-hide_banner", "-loglevel", "error",
            "-ss", f"{t:.3f}", "-i", str(video),
            "-frames:v", "1", "-vf", f"scale={width}:-1",
            "-q:v", "5", str(p),
        ]
        try:
            run_cmd(cmd, timeout=60)
        except Exception:
            continue
        if p.exists():
            out.append(p)
    return sorted(out)


# ---------------------------------------------------------------- 字幕区域
def _load_gray(path: Path) -> Optional[np.ndarray]:
    try:
        from PIL import Image

        with Image.open(path) as im:
            return np.asarray(im.convert("L"), dtype=np.float32)
    except Exception:
        return None


def _row_scores(frames: List[np.ndarray]) -> np.ndarray:
    """逐行打分：时间变化（字幕切换）+ 边缘密度（文字笔画）。"""
    if not frames:
        return np.zeros(0, dtype=np.float32)
    h = min(f.shape[0] for f in frames)
    stack = np.stack([f[:h, :] for f in frames], axis=0)

    # 时间维度：文字出现/消失的位置方差大；静止背景、台标方差小
    temporal = stack.std(axis=0)
    temporal_score = temporal.mean(axis=1)

    # 空间维度：水平方向梯度强的地方更像文字
    gx = np.abs(np.diff(stack, axis=2)).mean(axis=(0, 2))
    gy = np.abs(np.diff(stack, axis=1))
    edge = gy.mean(axis=(0, 2))
    if edge.shape[0] == h - 1:            # diff 少一行，补齐
        edge = np.concatenate([edge, edge[-1:]])

    def norm(a: np.ndarray) -> np.ndarray:
        lo, hi = float(np.percentile(a, 5)), float(np.percentile(a, 98))
        if hi - lo < 1e-6:
            return np.zeros_like(a)
        return np.clip((a - lo) / (hi - lo), 0, 1)

    return (0.65 * norm(temporal_score) + 0.35 * norm(edge) +
            0.15 * norm(gx)).astype(np.float32)


def _band_candidates(scores: np.ndarray, y0: int, y1: int) -> List[Tuple[int, int, float]]:
    """在一段行范围内找候选字幕带，返回 [(起始行, 结束行, 分数)]。"""
    region = scores[y0:y1]
    if region.size == 0 or float(region.max()) <= 0:
        return []
    thresh = max(0.18, float(np.percentile(region, 88)) * 0.55)
    mask = region >= thresh
    runs: List[Tuple[int, int]] = []
    run_start = None
    gap = 0
    for k, v in enumerate(mask):
        if v:
            if run_start is None:
                run_start = k
            gap = 0
        elif run_start is not None:
            gap += 1
            if gap > 4:
                runs.append((run_start, k - gap))
                run_start, gap = None, 0
    if run_start is not None:
        runs.append((run_start, len(mask) - 1))
    line_gap = max(8, int((y1 - y0) * 0.09))
    merged: List[Tuple[int, int]] = []
    for a, b in runs:
        if merged and a - merged[-1][1] <= line_gap:
            merged[-1] = (merged[-1][0], b)
        else:
            merged.append((a, b))
    out: List[Tuple[int, int, float]] = []
    for a, b in merged:
        if b - a < 2:
            continue
        mean = float(region[a:b + 1].mean())
        out.append((y0 + a, y0 + b, mean * (b - a + 1)))
    out.sort(key=lambda x: -x[2])
    return out


def _ocr_band_stats(frames: List[Path], top: int, bottom: int,
                    width: int, height: int, max_frames: int = 8) -> Optional[Dict[str, object]]:
    """在候选带里跑 OCR：统计「文字出现频率 / 内容是否变化 / 文字大小」。

    这一层是为了区分「字幕」和「台标、招牌、片头字」：
    字幕几乎贯穿全片且内容不断变化；台标/招牌长期静止或偶尔出现。
    """
    try:
        from . import ocr as ocr_mod

        if not ocr_mod.ready():
            return None
        engine = ocr_mod._engine()
    except Exception:
        return None
    try:
        from PIL import Image
    except Exception:
        return None

    picks = frames
    if len(picks) > max_frames:
        step = max(1, len(picks) // max_frames)
        picks = picks[::step][:max_frames]
    texts: List[str] = []
    heights: List[float] = []
    tops: List[float] = []
    bots: List[float] = []
    lefts: List[float] = []
    rights: List[float] = []
    present = 0
    for fp in picks:
        try:
            with Image.open(fp) as im:
                im = im.convert("RGB")
                sx = im.width / float(max(1, width))
                sy = im.height / float(max(1, height))
                pad = max(4, int((bottom - top) * 0.15))
                y0 = max(0, int((top - pad) * sy))
                y1 = min(im.height, int((bottom + pad) * sy))
                crop = np.array(im.crop((0, y0, im.width, y1)))
                res, _ = engine(crop[:, :, ::-1])      # RapidOCR 吃 BGR，返回 (结果, 耗时)
        except Exception:
            continue
        found = []
        for item in (res or []):
            try:
                box, txt, score = item[0], str(item[1]), float(item[2])
            except Exception:
                continue
            if score < 0.6 or not txt.strip():
                continue
            ys = [float(pt[1]) for pt in box]
            xs = [float(pt[0]) for pt in box]
            found.append((txt.strip(), (min(ys) + max(ys)) / 2.0,
                          min(ys), max(ys), min(xs), max(xs)))
        if not found:
            continue
        present += 1
        texts.append(" ".join(f[0] for f in found)[:80])
        for _t, cy, ty, by, lx, rx in found:
            heights.append((by - ty) / sy)
            tops.append(y0 / sy + ty / sy)
            bots.append(y0 / sy + by / sy)
            lefts.append(lx / sx)
            rights.append(rx / sx)
    total = max(1, len(picks))
    if not texts:
        return {"frames": total, "present": 0, "ratio": 0.0, "distinct": 0,
                "dominant": 1.0, "avg_h": 0.0, "samples": []}
    from collections import Counter

    counter = Counter(texts)
    dominant = counter.most_common(1)[0][1] / float(len(texts))
    med = lambda arr: float(np.median(arr)) if arr else 0.0
    return {
        "frames": total,
        "present": present,
        "ratio": present / float(total),
        "distinct": len(counter),
        "dominant": dominant,
        "avg_h": med(heights),
        "top": med(tops),
        "bottom": med(bots),
        "left": med(lefts),
        "right": med(rights),
        "center_frac": (med(lefts) + med(rights)) / 2.0 / max(1.0, float(width)),
        "samples": texts[:6],
    }


def _subtitle_like(stats: Dict[str, object], height: int) -> Optional[str]:
    """判断 OCR 统计像不像字幕；像返回 None，不像返回原因。"""
    if not stats:
        return "no_ocr"
    if float(stats.get("ratio") or 0) < 0.2:
        return "appears_rarely"          # 偶尔出现的招牌/片头字/字幕组水印
    if int(stats.get("distinct") or 0) < 3:
        # 短片 / 只有一两句台词：允许「居中 + 字号够大 + 高频出现」，否则按台标/固定标语处理
        centered = abs(float(stats.get("center_frac") or 0.5) - 0.5) <= 0.18
        if (float(stats.get("ratio") or 0) >= 0.5
                and float(stats.get("avg_h") or 0) >= height * 0.02
                and centered):
            return None
        return "static_text"             # 全片同一行字：台标、固定标语
    if float(stats.get("dominant") or 1) > 0.7:
        return "mostly_static"
    if float(stats.get("avg_h") or 0) < max(6.0, height * 0.012):
        return "too_small"               # 角标/水印
    return None


def detect_subtitle_band(video: str | Path, duration: float, width: int, height: int,
                         workdir: Path, force: bool = False) -> Dict[str, object]:
    """检测画面里是否有「真字幕」，并给出纵向范围（原始视频像素坐标）。

    只看「像不像字幕带」不够：台标、招牌、片头字也会被当成字幕。
    这里再跑一层 OCR，要求文字在整段视频里反复出现、且内容不断变化，
    才算真字幕；同时给出上下两个候选区域，供用户单独调整位置。
    """
    result: Dict[str, object] = {
        "detected": False, "top": None, "bottom": None,
        "confidence": 0.0, "samples": 0, "candidates": [],
        "ocr_checked": False,
    }
    try:
        frames_path = _sample_frames(
            video, duration, Path(workdir),
            count=min(48, max(24, int(float(duration) * 2))))
    except Exception:
        return result

    frames = [g for g in (_load_gray(p) for p in frames_path) if g is not None]
    if len(frames) < 5:
        return result

    scores = _row_scores(frames)
    h = len(scores)
    if h == 0:
        return result
    scale = height / float(h)

    raw: List[Dict[str, object]] = []
    for region, (a, b) in (("bottom", (int(h * 0.42), h)),
                           ("top", (0, int(h * 0.40)))):
        for ta, tb, sc in _band_candidates(scores, a, b)[:2]:
            raw.append({"region": region, "a": ta, "b": tb, "score": sc,
                        "top": int(ta * scale), "bottom": int((tb + 1) * scale)})
    if not raw:
        return result

    # OCR 复核（最多 3 个候选，控制耗时）
    evaluated = []
    for cand in raw[:3]:
        stats = _ocr_band_stats(frames_path, int(cand["top"]), int(cand["bottom"]),
                                width, height)
        cand = dict(cand)
        cand["stats"] = stats
        cand["reject"] = _subtitle_like(stats, height) if stats else "no_ocr"
        evaluated.append(cand)
    result["ocr_checked"] = bool(evaluated and evaluated[0].get("stats"))

    valid = [c for c in evaluated if c.get("stats") and not c.get("reject")]
    if result["ocr_checked"] and not valid:
        result["rejected"] = min(
            (c.get("reject") for c in evaluated if c.get("stats")),
            key=lambda x: {"appears_rarely": 0, "static_text": 1,
                           "mostly_static": 2, "too_small": 3}.get(x, 9))
        result["candidates"] = [
            {"region": c["region"], "top": c["top"], "bottom": c["bottom"],
             "ratio": round(float(c["stats"].get("ratio") or 0), 2),
             "distinct": int(c["stats"].get("distinct") or 0),
             "rejected": c.get("reject")}
            for c in evaluated if c.get("stats")]
        return result

    if valid:
        best = max(valid, key=lambda c: (float(c["stats"].get("ratio") or 0),
                                         int(c["stats"].get("distinct") or 0)))
        st = best["stats"]
        top = int(st.get("top") or best["top"])
        bottom = int(st.get("bottom") or best["bottom"])
        left = int(st.get("left") or 0)
        right = int(st.get("right") or width)
        pad_y = max(2, int((bottom - top) * 0.25))
        pad_x = max(8, int(width * 0.02))
        top = max(0, top - pad_y)
        bottom = min(height, bottom + pad_y)
        left = max(0, left - pad_x)
        right = min(width, right + pad_x)
        conf = min(1.0, 0.35 + float(st.get("ratio") or 0) * 0.45
                   + min(8, int(st.get("distinct") or 0)) / 8.0 * 0.2)
        result.update({
            "detected": True, "top": top, "bottom": bottom,
            "left": left, "right": right,
            "confidence": round(conf, 3), "samples": len(frames),
            "ocr_ratio": round(float(st.get("ratio") or 0), 2),
            "ocr_distinct": int(st.get("distinct") or 0),
            "candidates": [
                {"region": c["region"], "top": c["top"], "bottom": c["bottom"],
                 "ratio": round(float(c["stats"].get("ratio") or 0), 2),
                 "distinct": int(c["stats"].get("distinct") or 0)}
                for c in evaluated if c.get("stats")],
        })
        return result

    # OCR 不可用：退回原来的启发式（至少比完全不检测好）
    best = evaluated and max(evaluated, key=lambda c: float(c["score"]))
    if not best:
        return result
    top = int(best["top"])
    bottom = int(best["bottom"])
    if bottom - top < max(3, int(height * 0.015)) or bottom - top > int(height * 0.35):
        return result
    result.update({
        "detected": True,
        "top": max(0, top - 4),
        "bottom": min(height, bottom + 4),
        "left": 0, "right": width,
        "confidence": 0.35, "samples": len(frames),
        "candidates": [{"region": c["region"], "top": c["top"], "bottom": c["bottom"]}
                       for c in evaluated],
    })
    return result


def analyze_layout(video: str | Path, info: Dict[str, object], proj_dir: Path,
                   force: bool = False) -> Dict[str, object]:
    """综合判断：内嵌软字幕 / 烧录字幕 / 无字幕。"""
    subs = info.get("subtitle_streams") or []
    height = int(info.get("height") or 0)
    duration = float(info.get("duration") or 0)

    out: Dict[str, object] = {
        "has_soft_subs": bool(subs),
        "soft_tracks": subs,
        "hard_band": None,
        "mode": "none",
    }
    if subs:
        out["mode"] = "soft"
        return out

    band = detect_subtitle_band(video, duration, int(info.get("width") or 0), height,
                                Path(proj_dir) / "analysis", force=force)
    if band.get("detected"):
        out["hard_band"] = band
        out["mode"] = "hard"
    return out

