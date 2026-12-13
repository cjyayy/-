# -*- coding: utf-8 -*-
"""软件更新：检查 update.json → 下载安装包 → 启动安装程序。

update.json 可以放在任意 HTTP 地址，格式：
{
  "version": "1.19.0",
  "url": "https://.../字幕工坊-Setup-1.19.0.exe",
  "sha256": "可选，强烈建议",
  "notes": "更新说明",
  "size": 123456789
}
也兼容 GitHub Releases API（tag_name + assets）。
"""
from __future__ import annotations

import hashlib
import json
import os
import ssl
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional

from .common import APP_VERSION, DATA_DIR, ensure_dir, load_settings, log_error

UPDATE_DIR = DATA_DIR / "cache" / "updates"
JOB: Dict[str, Any] = {"running": False, "progress": 0.0, "message": "",
                       "error": "", "path": ""}
_LOCK = threading.Lock()
_READY: set = set()


def _ssl_context() -> ssl.SSLContext:
    """优先用打包进来的 certifi CA；冻结环境里默认证书库经常是空的。"""
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _safe_http_url(url: str) -> str:
    """更新地址只允许 http/https，避免 file:// 读本机文件。"""
    p = urllib.parse.urlparse(str(url or ""))
    if p.scheme.lower() not in ("http", "https") or not p.netloc:
        raise RuntimeError("更新地址只能是 http/https 链接")
    return str(url)


def _ver_tuple(v: str) -> tuple:
    out = []
    for part in str(v or "").lstrip("vV").split("."):
        num = ""
        for ch in part:
            if ch.isdigit():
                num += ch
            else:
                break
        out.append(int(num or 0))
    while len(out) < 3:
        out.append(0)
    return tuple(out)


def _http_json(url: str, timeout: int = 20) -> Dict[str, Any]:
    url = _safe_http_url(url)
    req = urllib.request.Request(url, headers={"User-Agent": "SubStudio/1.0",
                                               "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context()) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def check(url: str = "") -> Dict[str, Any]:
    if not url:
        url = str((load_settings().get("app") or {}).get("update_url") or "").strip()
    if not url:
        raise RuntimeError("还没有配置更新地址（设置 → 软件更新 → 更新地址）")
    data = _http_json(url)
    # GitHub Releases API 兼容
    if "tag_name" in data and "version" not in data:
        assets = data.get("assets") or []
        exe = next((a for a in assets if str(a.get("name", "")).lower().endswith(".exe")), None)
        info = {
            "version": str(data.get("tag_name") or "").lstrip("vV"),
            "url": (exe or {}).get("browser_download_url") or "",
            "notes": data.get("body") or "",
            "size": int((exe or {}).get("size") or 0),
            "sha256": "",
        }
    else:
        info = {
            "version": str(data.get("version") or "").lstrip("vV"),
            "url": str(data.get("url") or ""),
            "notes": str(data.get("notes") or data.get("body") or ""),
            "size": int(data.get("size") or 0),
            "sha256": str(data.get("sha256") or ""),
        }
    if not info["version"] or not info["url"]:
        raise RuntimeError("update.json 缺少 version 或 url")
    has = _ver_tuple(info["version"]) > _ver_tuple(APP_VERSION)
    return {"current": APP_VERSION, "latest": info["version"], "has_update": has,
            "url": info["url"], "notes": info["notes"], "size": info["size"],
            "sha256": info["sha256"]}


def _fetch(url: str, dest: Path, progress=None, sha256: str = "") -> Path:
    url = _safe_http_url(url)
    ensure_dir(dest.parent)
    tmp = dest.with_suffix(dest.suffix + ".part")
    have = tmp.stat().st_size if tmp.exists() else 0
    headers = {"User-Agent": "SubStudio/1.0"}
    if have:
        headers["Range"] = f"bytes={have}-"
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60, context=_ssl_context()) as r:
            total = int(r.headers.get("Content-Length") or 0)
            if have and getattr(r, "status", 200) == 206:
                mode, done = "ab", have
                total += have
            else:
                mode, done = "wb", 0
                have = 0
            with open(tmp, mode) as f:
                while True:
                    chunk = r.read(1 << 20)
                    if not chunk:
                        break
                    f.write(chunk)
                    done += len(chunk)
                    if progress and total:
                        progress(min(0.99, done / total),
                                 f"下载更新 {done // 1048576}/{total // 1048576} MB")
    except urllib.error.HTTPError as exc:
        if exc.code == 416 and tmp.exists():
            pass
        else:
            raise
    if sha256:
        h = hashlib.sha256()
        with open(tmp, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        if h.hexdigest().lower() != sha256.lower():
            tmp.unlink(missing_ok=True)
            raise RuntimeError("更新包校验失败（sha256 不匹配），已删除")
    tmp.replace(dest)
    return dest


def download(url: str, sha256: str = "", filename: str = "") -> Path:
    url = _safe_http_url(url)
    with _LOCK:
        JOB.update(running=True, progress=0.0, message="准备下载", error="", path="")
    try:
        # 只取文件名，绝不允许 ../ 跳出更新缓存目录
        raw = filename or Path(urllib.parse.urlparse(url).path).name or "SubStudio-Setup.exe"
        name = Path(str(raw)).name.strip() or "SubStudio-Setup.exe"
        if not name.lower().endswith(".exe"):
            name = "SubStudio-Setup.exe"
        dest = (UPDATE_DIR / name).resolve()
        if UPDATE_DIR.resolve() not in dest.parents:
            raise RuntimeError("更新包文件名不合法")
        if dest.exists() and dest.stat().st_size > 1_000_000:
            _READY.add(str(dest))
            JOB.update(running=False, progress=1.0, message="已下载", path=str(dest))
            return dest
        _fetch(url, dest, progress=lambda f, m: JOB.update(progress=f, message=m),
               sha256=sha256)
        _READY.add(str(dest))
        JOB.update(running=False, progress=1.0, message="下载完成", path=str(dest))
        return dest
    except Exception as exc:
        JOB.update(running=False, error=str(exc)[:300], message="下载失败")
        raise


def install(path: str) -> bool:
    p = Path(str(path or "")).resolve()
    if not p.exists() or p.suffix.lower() != ".exe":
        raise RuntimeError("安装包不存在或不是 exe")
    # 只允许运行本程序本次下载、并且落在更新缓存目录里的文件；
    # 否则这个接口等于「运行本机任意 exe」。
    if UPDATE_DIR.resolve() not in p.parents:
        raise RuntimeError("只允许安装更新缓存目录里的安装包")
    if str(p) not in _READY:
        raise RuntimeError("这个安装包不是本程序刚下载的，请先点「下载更新」")
    # Inno Setup 静默参数；关掉本程序由调用方负责
    subprocess.Popen([str(p), "/SILENT", "/CLOSEAPPLICATIONS", "/NORESTART"],
                     close_fds=True)
    return True


def status() -> Dict[str, Any]:
    return {"current": APP_VERSION, "job": dict(JOB),
            "update_url": str((load_settings().get("app") or {}).get("update_url") or "")}
