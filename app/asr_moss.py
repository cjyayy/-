# -*- coding: utf-8 -*-
"""MOSS 外部识别适配器（只留接口，不安装/不下载模型）。

本机不直接依赖 MOSS 的 Python 包。用户在设置里指定：
  moss_python  : 运行 MOSS 的 Python（留空用当前 Python）
  moss_runner  : 一个按约定接收 WAV、输出 JSON 的脚本
  moss_model   : 模型目录或模型 ID（原样传给 runner）
  moss_device  : cuda / cpu / auto

runner 调用约定：
  <python> <runner> --wav <input.wav> --model <model> --language <auto|zh|en|...>
                    --device <cuda|cpu|auto> --output <result.json>

runner 输出 JSON（也允许直接输出到 stdout）：
{
  "language": "zh",
  "segments": [
    {"start": 0.0, "end": 2.5, "text": "第一句",
     "speaker": "A",
     "words": [{"start": 0.0, "end": 0.4, "word": "第一"}]}
  ]
}

start/end 默认单位是秒；如果 runner 用毫秒，请输出 start_ms/end_ms。
speaker 可省略；有的话会用于说话人分轨。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from .common import BASE_DIR, run_cmd


def _as_seconds(seg: Dict[str, Any], key: str) -> float:
    if key + "_ms" in seg:
        try:
            return float(seg[key + "_ms"]) / 1000.0
        except Exception:
            return 0.0
    try:
        v = float(seg.get(key) or 0)
    except Exception:
        return 0.0
    # 有些 runner 会直接给毫秒但没有写 _ms；大于 10000 视为毫秒
    return v / 1000.0 if v > 10000 else v


class MossRunnerEngine:
    """把任意 MOSS 运行脚本包装成和 Whisper 引擎相同的 transcribe 接口。"""

    def __init__(self, cfg: Dict[str, Any]):
        self.cfg = cfg or {}
        try:
            from . import moss_pack
            managed = moss_pack.defaults()
        except Exception:
            managed = {}
        self.python = str(self.cfg.get("moss_python") or "").strip() or managed.get("moss_python") or sys.executable
        self.runner = str(self.cfg.get("moss_runner") or "").strip() or managed.get("moss_runner", "")
        self.model = str(self.cfg.get("moss_model") or "").strip() or managed.get("moss_model", "")
        self.device = str(self.cfg.get("moss_device") or "auto").strip() or "auto"
        self.timeout = max(30, int(self.cfg.get("moss_timeout") or 3600))
        self.vad_used = True
        self.speech_ratio = 1.0

    def load(self, progress=None, model_path=None):
        # 内置 MOSS：运行时随安装包，模型由模型管理下载。
        if not self.runner:
            raise RuntimeError(
                "MOSS 运行时未安装：请到 设置 → 视频项目配置 → 语音识别 → 模型管理，"
                "点「下载 MOSS」，或重启软件让内置运行时生效。")
        if not Path(self.runner).exists():
            raise RuntimeError(f"MOSS runner 不存在：{self.runner}")
        if self.python and not Path(self.python).exists() and self.python != sys.executable:
            raise RuntimeError(f"MOSS Python 不存在：{self.python}")
        if self.model and not Path(self.model).exists():
            raise RuntimeError(
                "MOSS 模型还没有下载：请到 设置 → 视频项目配置 → 语音识别 → 模型管理，"
                "点「下载 MOSS」（约 941MB）。")

    def transcribe(self, wav: str, language: Optional[str] = None,
                   progress=None, duration: Optional[float] = None,
                   hotwords=None, initial_prompt=None):
        self.load()
        fd, out_name = tempfile.mkstemp(prefix="moss-", suffix=".json")
        os.close(fd)
        out = Path(out_name)
        cmd = [self.python, self.runner, "--wav", str(wav),
               "--language", language or "auto", "--device", self.device,
               "--output", str(out)]
        if self.model:
            cmd += ["--model", self.model]
        if progress:
            progress(0.2, "MOSS 外部识别")
        try:
            p = run_cmd(cmd, cwd=str(BASE_DIR), timeout=self.timeout)
            raw = ""
            if out.exists():
                raw = out.read_text(encoding="utf-8", errors="replace").strip()
            if not raw:
                raw = (p.stdout or "").strip()
            if not raw:
                raise RuntimeError((p.stderr or "外部 ASR runner 没有输出结果")[-1200:])
            data = json.loads(raw)
        finally:
            try:
                out.unlink()
            except Exception:
                pass
        if isinstance(data, list):
            data = {"segments": data}
        segs: List[Dict[str, Any]] = []
        for item in (data.get("segments") or []):
            if not isinstance(item, dict):
                continue
            text = str(item.get("text") or item.get("source") or "").strip()
            if not text:
                continue
            st = _as_seconds(item, "start")
            en = _as_seconds(item, "end")
            if en <= st:
                en = st + 0.5
            words = []
            for w in (item.get("words") or []):
                if not isinstance(w, dict):
                    continue
                wt = str(w.get("word") or w.get("text") or "").strip()
                if not wt:
                    continue
                words.append({
                    "start": _as_seconds(w, "start"),
                    "end": _as_seconds(w, "end"),
                    "word": wt,
                })
            seg = {
                "start": round(st, 3), "end": round(en, 3),
                "text": text,
                "avg_logprob": float(item.get("avg_logprob") or 0),
                "no_speech_prob": float(item.get("no_speech_prob") or 0),
                "words": words,
            }
            if item.get("speaker") not in (None, ""):
                seg["speaker"] = str(item.get("speaker"))
            segs.append(seg)
        if not segs:
            raise RuntimeError("外部 ASR 没有识别出有效语音。")
        if progress:
            progress(0.9, f"MOSS 识别完成 {len(segs)} 段")
        return {
            "segments": segs,
            "language": str(data.get("language") or language or "auto"),
            "language_probability": float(data.get("language_probability") or 1.0),
            "duration": float(data.get("duration") or duration or 0.0),
            "device": "moss-external",
            "rechecked": 0,
            "dropped": 0,
        }
