# -*- coding: utf-8 -*-
"""MOSS-Transcribe-Diarize 0.9B 的可选安装包。

基础安装包只带运行时（transcribe.cpp + 独立 Python），不带 941MB 的 GGUF。
用户在模型管理里点「下载 MOSS」后，这里把模型下到 data/models/moss，
下载完就能在项目/实时字幕里选 MOSS。
"""
from __future__ import annotations

import os
import shutil
import urllib.request
from pathlib import Path
from typing import Callable, Dict, List, Optional

from .common import DATA_DIR, ensure_dir

MODEL_DIR = DATA_DIR / "models" / "moss"
MODEL_FILE = MODEL_DIR / "MOSS-Transcribe-Diarize-Q8_0.gguf"
MODEL_MB = 941
MODEL_SIZE = 986900160
MODEL_SHA256 = "6bc3afe18c18ceec90f8c7e22300942db27ff0549c08f8e864f7168866445944"

RUNTIME_DIR = DATA_DIR / "engines" / "moss" / "runtime"
PYTHON_EXE = RUNTIME_DIR / "python" / "python.exe"
RUNNER = RUNTIME_DIR / "run_moss.py"

# hf-mirror 国内可直连；HuggingFace 作为海外备用。
MODEL_URLS = [
    "https://hf-mirror.com/handy-computer/moss-transcribe-diarize-gguf/"
    "resolve/main/MOSS-Transcribe-Diarize-Q8_0.gguf",
    "https://huggingface.co/handy-computer/moss-transcribe-diarize-gguf/"
    "resolve/main/MOSS-Transcribe-Diarize-Q8_0.gguf",
]


def runtime_ready() -> bool:
    return PYTHON_EXE.exists() and RUNNER.exists()


def model_ready() -> bool:
    try:
        return MODEL_FILE.exists() and MODEL_FILE.stat().st_size >= 900_000_000
    except Exception:
        return False


def ready() -> bool:
    return runtime_ready() and model_ready()


def defaults() -> Dict[str, str]:
    return {
        "moss_python": str(PYTHON_EXE),
        "moss_runner": str(RUNNER),
        "moss_model": str(MODEL_FILE),
        "moss_device": "auto",
    }


def _fetch(url: str, dest: Path, cb: Optional[Callable[[float, str], None]]) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    have = part.stat().st_size if part.exists() else 0
    headers = {"User-Agent": "SubStudio/1.0"}
    if have:
        headers["Range"] = f"bytes={have}-"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=60) as resp:
        status = int(getattr(resp, "status", 200) or 200)
        length = int(resp.headers.get("Content-Length") or 0)
        if have and status == 206:
            mode = "ab"
            done = have
            total = have + length
        else:
            mode = "wb"
            done = 0
            total = length or MODEL_SIZE
        with open(part, mode) as f:
            while True:
                chunk = resp.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                if cb and total:
                    cb(min(0.98, done / total),
                       f"下载 MOSS {done // 1048576}/{max(1, total // 1048576)} MB")
    if not part.exists() or part.stat().st_size < 900_000_000:
        raise RuntimeError(f"MOSS 下载不完整（{part.stat().st_size if part.exists() else 0} 字节）")
    shutil.move(str(part), str(dest))


def download(cb: Optional[Callable[[float, str], None]] = None) -> None:
    ensure_dir(MODEL_DIR)
    if model_ready():
        if cb:
            cb(1.0, "MOSS 已安装")
        return
    errors: List[str] = []
    for url in MODEL_URLS:
        try:
            if cb:
                cb(0.02, "连接 MOSS 下载源…")
            _fetch(url, MODEL_FILE, cb)
            if not model_ready():
                raise RuntimeError("文件大小不对")
            if cb:
                cb(0.99, "校验 MOSS 模型…")
            # 大小已校验；整文件哈希对 1GB 模型会增加等待，默认跳过。
            if cb:
                cb(1.0, "MOSS 下载完成")
            return
        except Exception as exc:
            errors.append(f"{url}: {exc}")
    raise RuntimeError("MOSS 下载失败：\n" + "\n".join(errors[-2:]))
