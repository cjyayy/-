# -*- coding: utf-8 -*-
"""显卡加速包：从 PyPI 镜像下载 cuBLAS / cuDNN 的 wheel 并解出 DLL。

用户机器上装了 NVIDIA 显卡但没有 CUDA 运行时时，识别只能跑 CPU（慢 20 倍）。
这里不需要自建服务器——直接用官方 wheel，镜像站免费且快。
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import threading
import time
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from .common import DATA_DIR, RUNTIME_DIR, register_runtime_dlls

MIRRORS = [
    "https://mirrors.huaweicloud.com/repository/pypi/simple/{pkg}/",
    "https://pypi.org/simple/{pkg}/",
]
PACKAGES = ["nvidia-cublas-cu12", "nvidia-cudnn-cu12"]
# 只选兼容 CUDA 12 / cuDNN 9 的大版本，避免镜像更新到 CUDA 13 后装错
PACKAGE_MAJOR = {"nvidia-cublas-cu12": "12", "nvidia-cudnn-cu12": "9"}
WHEEL_DIR = DATA_DIR / "cache" / "wheels"

GPU_JOB: Dict[str, Any] = {"running": False, "progress": 0.0,
                           "message": "", "error": "", "cancel_requested": False}
_lock = threading.Lock()
_CANCEL = threading.Event()


class CancelledError(Exception):
    pass


def _has_nvidia() -> bool:
    try:
        p = shutil.which("nvidia-smi")
        if p:
            return True
        return Path(r"C:\Windows\System32\nvidia-smi.exe").exists()
    except Exception:
        return False


def _ready() -> bool:
    d = RUNTIME_DIR
    if not d.exists():
        return False
    names = {f.name.lower() for f in d.glob("*.dll")}
    return any(n.startswith("cublas64") for n in names) and \
        any(n.startswith("cudnn64") for n in names)


def status() -> Dict[str, Any]:
    return {"gpu": _has_nvidia(), "ready": _ready(),
            "size_mb": 1770, **GPU_JOB}


def _wheel_version(href: str) -> tuple:
    """从 wheel 文件名抽出数字版本号，用于选最新版（字符串排序会把 12.10 排在 12.6 前）。"""
    m = re.search(r"-(\d+(?:\.\d+)+)-", href)
    if not m:
        return ()
    return tuple(int(x) for x in m.group(1).split("."))


def _pick_wheel(pkg: str) -> Optional[tuple]:
    """在索引页里找最新的 win_amd64 wheel；返回 (绝对 URL, sha256)。"""
    for tpl in MIRRORS:
        url = tpl.format(pkg=pkg)
        try:
            with urllib.request.urlopen(url, timeout=30) as r:
                html = r.read().decode("utf-8", "replace")
        except Exception:
            continue
        hits = re.findall(r'href="([^"]+\.whl[^"]*)"', html)
        cands = [h for h in hits if "win_amd64" in h]
        major = PACKAGE_MAJOR.get(pkg)
        if major:
            cands = [h for h in cands if re.search(r"-" + major + r"\.", h)] or cands
        if not cands:
            continue
        cands.sort(key=_wheel_version)
        best = cands[-1]
        parts = urllib.parse.urlsplit(best)
        frag = parts.fragment or ""
        sha = frag.split("sha256=", 1)[1].split("&", 1)[0] if "sha256=" in frag else ""
        clean = urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path,
                                         parts.query, ""))
        return urllib.parse.urljoin(url, clean), sha
    return None


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _download(url: str, dest: Path, base: float, span: float, sha256: str = "") -> None:
    for attempt in range(5):
        try:
            have = dest.stat().st_size if dest.exists() else 0
            headers = {"User-Agent": "SubStudio/1.0"}
            if have:
                headers["Range"] = f"bytes={have}-"
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=60) as r:
                content_len = int(r.headers.get("Content-Length") or 0)
                if have and r.status == 206:
                    total, mode, done = content_len + have, "ab", have
                else:
                    total, mode, done, have = content_len or 1, "wb", 0, 0
                with open(dest, mode) as f:
                    while True:
                        if _CANCEL.is_set():
                            raise CancelledError()
                        chunk = r.read(1 << 20)
                        if not chunk:
                            break
                        f.write(chunk)
                        done += len(chunk)
                        GPU_JOB["progress"] = round(base + span * done / max(1, total), 3)
                        GPU_JOB["message"] = f"下载中 {done // 1048576}/{max(1, total) // 1048576} MB"
                if total > 1 and done < total:
                    raise IOError(f"incomplete {done}/{total}")
                if sha256:
                    h = _sha256_file(dest)
                    if h.lower() != sha256.lower():
                        dest.unlink(missing_ok=True)
                        raise IOError("wheel 校验失败（sha256 不匹配）")
                return
        except CancelledError:
            dest.unlink(missing_ok=True)
            raise
        except Exception:
            if _CANCEL.is_set():
                dest.unlink(missing_ok=True)
                raise CancelledError()
            if attempt == 4:
                dest.unlink(missing_ok=True)      # 别留半截 wheel 卡住下次安装
                raise
            time.sleep(2 + attempt * 2)


def _extract(wheel: Path) -> int:
    n = 0
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(wheel) as z:
        for name in z.namelist():
            if not name.lower().endswith(".dll"):
                continue
            target = RUNTIME_DIR / Path(name).name
            with z.open(name) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
            n += 1
    return n


def _verify() -> bool:
    """用 1 秒静音在显卡上跑一次，确认 DLL 真的能用。"""
    try:
        register_runtime_dlls()
        import numpy as np
        from faster_whisper import WhisperModel

        model_dir = None
        for d in (DATA_DIR / "models").glob("fw-*"):
            if (d / ".complete").exists():
                model_dir = d
                break
        if not model_dir:
            return True        # 还没有模型，先认成功，等跑项目时再验
        m = WhisperModel(str(model_dir), device="cuda", compute_type="float16")
        audio = np.zeros(16000, dtype=np.float32)
        list(m.transcribe(audio, language="en", beam_size=1)[0])
        return True
    except Exception:
        return False


def install() -> None:
    def _run() -> None:
        try:
            if not _has_nvidia():
                raise RuntimeError("没有检测到 NVIDIA 显卡")
            # 上次卸载/安装如果被正在运行的 DLL 挡住，先尝试清理；
            # 清不掉就立刻提示重启，避免先下 1.2GB 再在最后一步失败。
            if RUNTIME_DIR.exists():
                try:
                    shutil.rmtree(RUNTIME_DIR)
                except Exception as exc:
                    raise RuntimeError(
                        "显卡运行库正被软件占用，无法替换。请完全退出字幕工坊，"
                        f"重新打开后再安装。（{exc}）")
            WHEEL_DIR.mkdir(parents=True, exist_ok=True)
            wheels: List[Path] = []
            for i, pkg in enumerate(PACKAGES):
                if _CANCEL.is_set():
                    raise CancelledError()
                GPU_JOB["message"] = f"解析 {pkg}"
                picked = _pick_wheel(pkg)
                if not picked:
                    raise RuntimeError(f"镜像里找不到 {pkg} 的 Windows 包")
                url, sha = picked
                dest = WHEEL_DIR / Path(urllib.parse.urlsplit(url).path).name
                if dest.exists():
                    if sha:
                        h = _sha256_file(dest)
                        if h.lower() != sha.lower():
                            dest.unlink(missing_ok=True)
                    if not dest.exists():
                        _download(url, dest, 0.05 + i * 0.45, 0.45, sha)
                else:
                    _download(url, dest, 0.05 + i * 0.45, 0.45, sha)
                wheels.append(dest)
            if _CANCEL.is_set():
                raise CancelledError()
            GPU_JOB["message"] = "解压 DLL"
            GPU_JOB["progress"] = 0.95
            for w in wheels:
                _extract(w)
            GPU_JOB["message"] = "验证显卡加速"
            ok = _verify()
            for w in wheels:
                w.unlink(missing_ok=True)
            if not ok:
                shutil.rmtree(RUNTIME_DIR, ignore_errors=True)
                raise RuntimeError("加速包装上了但显卡验证失败，已回退 CPU")
            GPU_JOB.update(progress=1.0, message="已启用显卡加速，重启软件生效", error="")
        except CancelledError:
            for w in WHEEL_DIR.glob("nvidia_*.whl"):
                w.unlink(missing_ok=True)
            GPU_JOB.update(progress=0.0, message="已取消下载", error="",
                           cancel_requested=True)
        except Exception as exc:
            GPU_JOB["error"] = str(exc)[:200]
            GPU_JOB["message"] = "安装失败"
        finally:
            GPU_JOB["running"] = False
            _CANCEL.clear()

    with _lock:
        if GPU_JOB["running"]:
            return
        _CANCEL.clear()
        GPU_JOB.update(running=True, progress=0.0, message="准备下载", error="",
                       cancel_requested=False)
    threading.Thread(target=_run, daemon=True).start()


def cancel() -> Dict[str, Any]:
    if GPU_JOB.get("running"):
        _CANCEL.set()
        GPU_JOB.update(message="正在取消…", cancel_requested=True)
    return status()


def remove() -> Dict[str, Any]:
    _CANCEL.set()
    try:
        if RUNTIME_DIR.exists():
            shutil.rmtree(RUNTIME_DIR)
        GPU_JOB.update(progress=0.0, message="已移除加速包", error="",
                       cancel_requested=False)
    except Exception as exc:
        # DLL 被正在运行的软件占用时，Windows 不允许删除。
        # 不能谎报“已移除”，否则用户会以为空间释放了。
        GPU_JOB.update(progress=0.0,
                       message="部分显卡文件正在使用，重启软件后再卸载",
                       error=f"卸载未完成：{exc}", cancel_requested=False)
    return status()
