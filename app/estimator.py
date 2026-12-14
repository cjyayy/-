# -*- coding: utf-8 -*-
"""处理时间预估。

思路：每个环节都有一个「每秒钟素材大概要处理多少秒」的系数，跑完真实任务后
用实测耗时反过来修正系数（指数滑动平均），估得越用越准。
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, Optional

from .common import DATA_DIR

_RATIO_PATH = DATA_DIR / "estimates.json"
_RATIO: Optional[Dict[str, float]] = None
_CUDA: Optional[bool] = None

# 每秒素材的处理耗时（秒），单位：秒/秒
_ASR = {
    "whisper": {"cuda": 0.09, "cpu": 0.9},
    "sensevoice": {"cuda": 0.06, "cpu": 0.045},
    "fireredasr2": {"cuda": 0.25, "cpu": 0.9},
    "dolphin": {"cuda": 0.03, "cpu": 0.02},
}
# 每条字幕的翻译耗时（秒）
_TR = {"mymemory": 0.35, "google_free": 0.35, "microsoft_free": 0.3,
       "openai": 0.3, "deepseek": 0.3, "custom": 0.3,
       "siliconflow": 0.3, "ollama": 2.6, "mock": 0.01,
       "baidu": 1.05, "youdao": 0.5, "tencent": 0.35, "aliyun": 0.35,
       "xfyun": 0.35, "azure": 0.3, "google": 0.3, "deepl": 0.35}


def _cuda_ok() -> bool:
    global _CUDA
    if _CUDA is None:
        try:
            from .common import register_runtime_dlls
            register_runtime_dlls()      # 不先注册 cuBLAS/cuDNN 会把有显卡的机器误判成 CPU
            from .asr import cuda_available, cuda_runtime_ok

            _CUDA = bool(cuda_available() and cuda_runtime_ok())
        except Exception:
            _CUDA = False
    return _CUDA


def effective_device(settings: Dict[str, Any]) -> str:
    asr = (settings or {}).get("asr") or {}
    return "cuda" if _cuda_ok() and str(asr.get("device") or "auto") != "cpu" else "cpu"


def asr_engine(settings: Dict[str, Any]) -> str:
    """把 engine=auto 映射成实际会选的引擎，否则预估和实测键永远对不上。"""
    engine = str(((settings or {}).get("asr") or {}).get("engine") or "whisper")
    if engine not in ("", "auto"):
        return engine
    if _cuda_ok():
        return "whisper"
    try:
        from .asr_sense import sense_ready
        if sense_ready():
            return "sensevoice"
    except Exception:
        pass
    return "whisper"


def _load_ratios() -> Dict[str, float]:
    global _RATIO
    if _RATIO is None:
        try:
            _RATIO = json.loads(_RATIO_PATH.read_text(encoding="utf-8"))
            if not isinstance(_RATIO, dict):
                _RATIO = {}
        except Exception:
            _RATIO = {}
    return _RATIO


def _save_ratios() -> None:
    try:
        _RATIO_PATH.parent.mkdir(parents=True, exist_ok=True)
        _RATIO_PATH.write_text(json.dumps(_RATIO or {}, ensure_ascii=False, indent=1),
                               encoding="utf-8")
    except Exception:
        pass


def record(stage: str, actual: float, expected: float) -> None:
    """用实测值修正系数：新系数向 actual/expected 靠 30%。"""
    if actual <= 0 or expected <= 0 or actual > expected * 20:
        return
    r = _load_ratios()
    old = float(r.get(stage, 1.0))
    new = old * 0.7 + (actual / expected) * 0.3
    r[stage] = round(max(0.2, min(5.0, new)), 3)
    _save_ratios()


def _ratio(stage: str) -> float:
    return float(_load_ratios().get(stage, 1.0) or 1.0)


def _tr_per_cue(settings: Dict[str, Any],
                opts: Optional[Dict[str, Any]] = None) -> float:
    tr = dict((settings or {}).get("translate") or {})
    tr.update((opts or {}).get("translate") or {})
    provider = str(tr.get("provider") or "mymemory").lower()
    base = _TR.get(provider, 0.35)
    model = str(tr.get("model") or "").lower()
    if provider == "ollama":
        # 7B 以上每大一级慢一点
        if "32b" in model or "30b" in model:
            base *= 2.2
        elif "14b" in model or "13b" in model:
            base *= 1.5
        elif "3b" in model or "1.5b" in model:
            base *= 0.45
        conc = int(tr.get("concurrency") or 1)
        if conc > 1:
            base /= min(3.0, 1 + (conc - 1) * 0.45)
    bc = str(tr.get("backcheck") or "auto").lower()
    if bc == "on" or (bc == "auto" and provider == "ollama"):
        base *= 1.8
    # 翻译记忆命中后大部分条目不请求接口，预估要明显下调
    if tr.get("use_memory", True):
        base *= 0.6
    return base


def estimate(proj: Dict[str, Any], settings: Dict[str, Any],
             coll_options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """返回 {asr, translate, render, total}（秒）。duration 为 0 时按 0 处理。"""
    opts = dict(coll_options or {})
    opts.update(proj.get("options") or {})
    dur = float(proj.get("duration") or 0)
    if dur <= 0:
        return {"asr": 0, "translate": 0, "render": 0, "total": 0, "known": False}

    asr = (settings or {}).get("asr") or {}
    engine = asr_engine(settings)
    dev = effective_device(settings)
    f = _ASR.get(engine, _ASR["whisper"]).get(dev, 1.0)
    asr_sec = dur * f * _ratio(f"asr|{engine}|{dev}")
    if asr.get("diarize", True):
        asr_sec += dur * 0.03
    if asr.get("scenes", True):
        asr_sec += dur * 0.01
    if asr.get("recheck", True) and engine == "whisper":
        asr_sec += dur * 0.05

    mode = str(opts.get("mode") or "translate")
    cues = max(1.0, dur / 3.2)
    tr_sec = 0.0
    if mode != "transcribe":
        tr_sec = cues * _tr_per_cue(settings, opts) * _ratio("translate")
        if asr.get("correct"):
            tr_sec += cues * 0.5

    render_sec = dur * 0.12
    sub_mode = str(opts.get("use_embedded") or "auto")
    if sub_mode == "hard" or opts.get("erase"):
        render_sec += dur * 0.05
        if opts.get("erase"):
            ai = str(opts.get("erase_mode") or "fast") == "ai"
            render_sec += dur * (2.8 if (ai and _cuda_ok()) else (11.0 if ai else 0.05))

    total = asr_sec + tr_sec + render_sec + 20 + dur * 0.05
    return {"asr": round(asr_sec, 1), "translate": round(tr_sec, 1),
            "render": round(render_sec, 1), "total": round(total, 1), "known": True,
            "cues": int(cues)}


def estimate_collection(videos, settings: Dict[str, Any],
                        coll_options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """项目级预估：全部视频加起来，并给出已完成/剩余。"""
    total = 0.0
    remain = 0.0
    done = 0
    for v in videos:
        e = estimate(v, settings, coll_options)
        total += float(e["total"] or 0)
        if v.get("status") in ("done", "review"):
            done += 1
        else:
            remain += float(e["total"] or 0)
    return {"total": round(total, 1), "remaining": round(remain, 1),
            "videos": len(videos), "finished": done,
            "done": done >= len(videos) and bool(videos)}


def fmt(seconds: float) -> str:
    """把秒数说成人话：45 秒 / 3 分 20 秒 / 1 小时 12 分。"""
    s = int(max(0, round(float(seconds or 0))))
    if s < 60:
        return f"{s} 秒"
    if s < 3600:
        m, sec = divmod(s, 60)
        return f"{m} 分 {sec} 秒" if sec else f"{m} 分"
    h, rem = divmod(s, 3600)
    m = rem // 60
    return f"{h} 小时 {m} 分" if m else f"{h} 小时"
