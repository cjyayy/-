# -*- coding: utf-8 -*-
"""视频画面理解：关键帧 + 字幕 + 视觉模型 + 文本模型总结。"""
from __future__ import annotations

import base64
import json
import re
import shutil
from pathlib import Path
from typing import Any, Dict, List, Tuple

from .common import find_ffmpeg, load_settings, run_cmd
from .translate import http_json


def _cfg() -> Dict[str, Any]:
    return dict(load_settings().get("vision") or {})


def _pdir(pid: str) -> Path:
    from . import pipeline

    return pipeline.project_dir(pid)


def _fmt(sec: float) -> str:
    s = max(0, int(sec))
    return f"{s // 60:02d}:{s % 60:02d}"


def _segments(pid: str) -> List[Dict[str, Any]]:
    from . import store

    return store.get_segments(pid)


def _sub_text(segs: List[Dict[str, Any]], t0: float, t1: float) -> str:
    lines = []
    for s in segs:
        a = float(s.get("start_ms") or 0) / 1000.0
        b = float(s.get("end_ms") or 0) / 1000.0
        if b < t0 or a > t1:
            continue
        text = str(s.get("final") or s.get("source") or "").strip()
        if text:
            lines.append(f"[{_fmt(a)}] {text}")
    return "\n".join(lines)


def _context_prompt(pid: str) -> str:
    """项目/视频/全局翻译提示词 + Skill，作为视频内容/风格背景。"""
    from . import store

    proj = store.get_project(pid) or {}
    coll = store.get_collection(proj.get("collection_id") or "") or {}
    settings = load_settings()
    parts: List[str] = []
    base = str((settings.get("translate") or {}).get("prompt") or "").strip()
    if base:
        parts.append(base)
    coll_tr = dict((coll.get("options") or {}).get("translate") or {})
    vtr = dict((proj.get("options") or {}).get("translate") or {})
    if vtr.get("inherit_prompt", True):
        cp = str(coll_tr.get("prompt") or "").strip()
        if cp and cp not in parts:
            parts.append(cp)
    vp = str(vtr.get("prompt") or "").strip()
    if vp and vp not in parts:
        parts.append(vp)
    sid = str(vtr.get("skill") or "").strip() or str(coll_tr.get("skill") or "").strip()
    if sid:
        sk = store.get_skill(sid) or {}
        txt = str(sk.get("content") or "").strip()
        if txt and txt not in parts:
            parts.append(txt)
    return "\n".join(parts)


def _extract_frames(pid: str, video: str, duration: float,
                    cfg: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], Path]:
    # 关键帧按覆盖全片的均匀间隔抽取；比场景检测更稳，时间戳也可靠。
    vdir = _pdir(pid) / "vision"
    fdir = vdir / "frames"
    meta_path = vdir / "frames.json"
    try:
        st = Path(video).stat()
        stamp = f"{st.st_mtime:.0f}-{st.st_size}"
    except OSError:
        stamp = ""
    if meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if meta.get("stamp") == stamp and meta.get("frames"):
                return meta["frames"], fdir
        except Exception:
            pass
    shutil.rmtree(fdir, ignore_errors=True)
    fdir.mkdir(parents=True, exist_ok=True)
    max_frames = max(2, min(64, int(cfg.get("max_frames") or 16)))
    width = max(256, min(1600, int(cfg.get("frame_width") or 768)))
    ff = find_ffmpeg()
    try:
        dur = float(duration or 0)
    except (TypeError, ValueError):
        dur = 0.0
    if dur <= 0:
        try:
            from .common import probe_media
            dur = float(probe_media(video).get("duration") or 0)
        except Exception:
            dur = 0.0
    dur = max(1.0, dur)
    interval = max(1.0, dur / max_frames)
    try:
        run_cmd([ff, "-hide_banner", "-loglevel", "error", "-i", str(video),
                 "-vf", f"fps=1/{interval:.4f},scale={width}:-2",
                 "-frames:v", str(max_frames), "-q:v", "3",
                 str(fdir / "f_%03d.jpg")], timeout=180)
    except Exception:
        pass
    files = sorted(fdir.glob("f_*.jpg"))
    if not files:
        try:
            run_cmd([ff, "-hide_banner", "-loglevel", "error", "-i", str(video),
                     "-frames:v", "1", "-vf", f"scale={width}:-2", "-q:v", "3",
                     str(fdir / "f_001.jpg")], timeout=60)
            files = sorted(fdir.glob("f_*.jpg"))
        except Exception:
            files = []
    frames = []
    for i, f in enumerate(files[:max_frames]):
        frames.append({"time": round(i * interval, 2), "file": f.name,
                       "url": f"/api/projects/{pid}/vision/frames/{f.name}"})
    meta_path.write_text(json.dumps({"stamp": stamp, "frames": frames},
                                    ensure_ascii=False, indent=1), encoding="utf-8")
    return frames, fdir


def _b64(path: Path) -> str:
    return base64.b64encode(path.read_bytes()).decode("ascii")


def _vlm(prompt: str, images: List[str], cfg: Dict[str, Any]) -> str:
    provider = str(cfg.get("provider") or "ollama").lower()
    base = str(cfg.get("base_url") or "http://127.0.0.1:11434").rstrip("/")
    model = str(cfg.get("model") or "")
    key = str(cfg.get("api_key") or "")
    try:
        timeout = max(5, min(600, int(cfg.get("timeout") or 300)))
    except (TypeError, ValueError):
        timeout = 300
    if provider == "ollama":
        root = base[:-3] if base.endswith("/v1") else base
        body = {"model": model,
                "messages": [{"role": "user", "content": prompt, "images": images}],
                "stream": False, "options": {"num_ctx": 4096}}
        data = http_json(root + "/api/chat", body, {}, timeout=timeout)
        return str(((data.get("message") or {}).get("content")) or "").strip()
    url = base + "/chat/completions" if not base.endswith("/chat/completions") else base
    content: List[Dict[str, Any]] = [{"type": "text", "text": prompt}]
    for b in images:
        content.append({"type": "image_url",
                        "image_url": {"url": "data:image/jpeg;base64," + b}})
    data = http_json(url, {"model": model, "temperature": 0.2,
                           "messages": [{"role": "user", "content": content}]},
                     {"Authorization": f"Bearer {key}"} if key else {}, timeout=timeout)
    return str((((data.get("choices") or [{}])[0].get("message") or {}).get("content")) or "").strip()


def _check(cfg: Dict[str, Any]) -> None:
    if not cfg.get("enabled"):
        raise RuntimeError("视频画面理解没启用：设置 → 视频画面理解")
    if not cfg.get("model"):
        raise RuntimeError("视频画面理解没有配置模型")


def summarize(project_id: str, style: str = "brief") -> Dict[str, Any]:
    from . import store
    from .assistant import _assistant_cfg, _chat

    cfg = _cfg()
    _check(cfg)
    proj = store.get_project(project_id)
    if not proj:
        raise RuntimeError("项目不存在")
    video = proj.get("video_path") or ""
    if not video or not Path(video).exists():
        raise RuntimeError("找不到视频文件")
    segs = _segments(project_id)
    if not segs:
        raise RuntimeError("这个项目还没有字幕，先识别/导入字幕再总结")
    dur = float(proj.get("duration") or 0)
    frames, fdir = _extract_frames(project_id, video, dur, cfg)
    if not frames:
        raise RuntimeError("没有抽出可用画面")
    ctx = _context_prompt(project_id)
    detailed = str(style or "").lower() == "detailed"
    parts: List[str] = []
    for i in range(0, len(frames), 4):
        group = frames[i:i + 4]
        t0 = float(group[0]["time"])
        t1 = float(group[-1]["time"]) + max(2.0, (dur / max(1, len(frames))) if dur else 4.0)
        sub = _sub_text(segs, t0, t1)
        prompt = (
            "你是视频画面分析助手。以下是视频的关键帧，以及这些时间附近的字幕。\n"
            f"关键帧时间：{', '.join(_fmt(float(f['time'])) for f in group)}\n"
            f"字幕：\n{sub or '（这一段没有字幕）'}\n"
            + (f"视频内容/风格/翻译要求（只作理解背景，不要照搬）：\n{ctx}\n" if ctx else "")
            + "请只根据画面和字幕，简洁描述：场景、人物、人物动作、画面中的文字、"
              "以及画面和字幕是否一致。不要编造画面里没有的东西，不确定就写“不确定”。"
        )
        images = [_b64(fdir / f["file"]) for f in group]
        try:
            desc = _vlm(prompt, images, cfg)
        except Exception as exc:
            raise RuntimeError(f"视觉模型调用失败：{str(exc)[:200]}")
        if desc:
            parts.append(f"[{_fmt(t0)}-{_fmt(t1)}] {desc}")
    if not parts:
        raise RuntimeError("视觉模型没有返回画面描述")
    joined = "\n\n".join(parts)
    want = ("请综合成一份详细的视频内容总结：先用一段话概括，再列 5-8 个关键场景/事件；"
            "如果字幕和画面有矛盾要指出。" if detailed else
            "请综合成一份简短的视频内容总结：一句话概括，再列 3-5 个要点；"
            "如果字幕和画面有矛盾要指出。")
    text_prompt = (
        "下面是按时间排列的画面描述和对应字幕摘要。\n"
        + (f"视频风格/内容背景：{ctx}\n" if ctx else "")
        + joined + "\n\n" + want
        + "只依据这些材料，不要编造；总结里保留关键时间点。"
    )
    try:
        reply = _chat(_assistant_cfg(), [{"role": "user", "content": text_prompt}]).strip()
    except Exception:
        reply = "画面分析（文本总结模型不可用）：\n\n" + joined
    return {"reply": reply, "frames": frames, "segments": len(segs),
            "chunks": len(parts), "mode": "detailed" if detailed else "brief"}


def analyze_at(project_id: str, at: float, window: float = 8.0) -> Dict[str, Any]:
    from . import store
    from .assistant import _assistant_cfg, _chat

    cfg = _cfg()
    _check(cfg)
    proj = store.get_project(project_id)
    if not proj:
        raise RuntimeError("项目不存在")
    video = proj.get("video_path") or ""
    if not video or not Path(video).exists():
        raise RuntimeError("找不到视频文件")
    at = max(0.0, float(at))
    fdir = _pdir(project_id) / "vision" / "frames"
    fdir.mkdir(parents=True, exist_ok=True)
    out = fdir / "current.jpg"
    ff = find_ffmpeg()
    run_cmd([ff, "-hide_banner", "-loglevel", "error", "-ss", f"{at:.3f}",
             "-i", str(video), "-frames:v", "1",
             "-vf", f"scale={max(256, min(1600, int(cfg.get('frame_width') or 768)))}:-2",
             "-q:v", "3", "-y", str(out)], timeout=60)
    if not out.exists():
        raise RuntimeError("当前画面抽取失败")
    segs = _segments(project_id)
    sub = _sub_text(segs, max(0.0, at - window), at + window)
    ctx = _context_prompt(project_id)
    prompt = (
        f"这是视频 {_fmt(at)} 处的画面，附近字幕：\n{sub or '（附近没有字幕）'}\n"
        + (f"视频内容/风格/翻译要求：{ctx}\n" if ctx else "")
        + "请结合画面和字幕，说明这一刻发生了什么、人物在做什么、画面文字是什么，"
          "并指出字幕与画面是否一致；只描述可见内容，不确定就说不确定。"
    )
    desc = _vlm(prompt, [_b64(out)], cfg)
    if not desc:
        raise RuntimeError("视觉模型没有返回描述")
    return {"reply": desc, "time": round(at, 2),
            "frame": {"time": round(at, 2), "file": out.name,
                      "url": f"/api/projects/{project_id}/vision/frames/{out.name}"}}
