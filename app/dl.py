# -*- coding: utf-8 -*-
"""在线视频下载：按需下载 yt-dlp，子进程下载，进度/取消/自动建项目。

为什么用独立 yt-dlp.exe 而不是 import yt_dlp：
- 站点适配变得快，用户可以自己点「更新 yt-dlp」，不用重装整个软件；
- 不和主程序的依赖打架，也不会因为 yt-dlp 升级把程序搞崩。
"""
from __future__ import annotations

import html as _html
import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.parse
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional

from .common import DATA_DIR, ensure_dir, find_ffmpeg, log_error, probe_media

BIN_DIR = DATA_DIR / "bin"
DOWNLOADS = DATA_DIR / "downloads"
YTDLP = BIN_DIR / "yt-dlp.exe"
LUX = BIN_DIR / "lux.exe"
LUX_ASSETS = [
    "https://github.com/iawia002/lux/releases/download/v0.24.1/lux_0.24.1_Windows_x86_64.zip",
    "https://ghfast.top/https://github.com/iawia002/lux/releases/download/v0.24.1/lux_0.24.1_Windows_x86_64.zip",
]
LUX_HOSTS = ("douyin.com", "iesdouyin.com", "xiaohongshu.com", "xhslink.com",
             "xhslink.cn", "kuaishou.com")
# 这些站点 yt-dlp 支持不好（小红书会跳登录页、快手不支持），自动模式直接用 lux
LUX_DEFAULT_HOSTS = ("xiaohongshu.com", "xhslink.com", "xhslink.cn", "kuaishou.com")
INSTALL = {"running": False, "progress": 0.0, "message": "", "error": "",
           "version": ""}
_VERSION = {"value": "", "mtime": 0.0}
_LUX_VERSION = {"value": "", "mtime": 0.0}
LUX_INSTALL = {"running": False, "progress": 0.0, "message": "", "error": ""}

MIRRORS = [
    "https://ghfast.top/https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe",
    "https://gh-proxy.com/https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe",
    "https://mirror.ghproxy.com/https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe",
    "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe",
]

SUB_LANGS = {
    "auto": "zh.*,zh-Hans,zh-Hant,en.*,ja,ko",
    "zh": "zh.*,zh-Hans,zh-Hant",
    "en": "en.*",
    "ja": "ja.*",
    "ko": "ko.*",
    "all": "all",
}

QUALITY_FORMATS = {
    "best": "bv*+ba/b",
    "1080": "bv*[height<=1080]+ba/b[height<=1080]",
    "720": "bv*[height<=720]+ba/b[height<=720]",
    "audio": "ba/b",
}

_PROCS: Dict[str, subprocess.Popen] = {}
_JOBS: Dict[str, Dict[str, Any]] = {}
_ORDER: List[str] = []
_LOCK = threading.RLock()
_CANCEL: set = set()
_POOL: Optional[ThreadPoolExecutor] = None
_INSTALL_LOCK = threading.Lock()


def _pool() -> ThreadPoolExecutor:
    global _POOL
    with _LOCK:
        if _POOL is None:
            _POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="dl")
        return _POOL


def _subprocess_flags() -> Dict[str, Any]:
    if os.name == "nt":
        return {"creationflags": 0x08000000}  # CREATE_NO_WINDOW
    return {}


def ytdlp_version(force: bool = False) -> str:
    if not YTDLP.exists():
        return ""
    try:
        mtime = YTDLP.stat().st_mtime
        if not force and _VERSION["value"] and _VERSION["mtime"] == mtime:
            return _VERSION["value"]
        out = subprocess.run([str(YTDLP), "--version"], capture_output=True,
                             timeout=15, text=True, errors="replace",
                             **_subprocess_flags())
        ver = (out.stdout or "").strip().splitlines()[0] if out.stdout else ""
        _VERSION.update(value=ver, mtime=YTDLP.stat().st_mtime)
        return ver
    except Exception:
        return ""


def ready() -> bool:
    return YTDLP.exists() and YTDLP.stat().st_size > 1_000_000 and bool(ytdlp_version())


def _fetch(url: str, dest: Path, progress=None, base: float = 0.0) -> None:
    have = dest.stat().st_size if dest.exists() else 0
    headers = {"User-Agent": "SubStudio/1.0"}
    if have:
        headers["Range"] = f"bytes={have}-"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=60) as r:
        total = int(r.headers.get("Content-Length") or 0)
        if have and getattr(r, "status", 200) == 206:
            mode, done = "ab", have
            total += have
        else:
            mode, done, have = "wb", 0, 0
            total = total or 0
        with open(dest, mode) as f:
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                if progress and total:
                    progress(base + 0.98 * done / total,
                             f"下载 yt-dlp {done // 1048576}/{max(1, total // 1048576)} MB")


def install(force: bool = False, progress=None) -> str:
    """下载/更新 yt-dlp.exe；返回版本号。"""
    ensure_dir(BIN_DIR)
    with _LOCK:
        busy = [j for j, p in _PROCS.items() if p.poll() is None]
    if busy:
        raise RuntimeError("有下载任务正在进行，等它结束或先取消再更新 yt-dlp")
    with _INSTALL_LOCK:
        INSTALL.update(running=True, progress=0.0, message="准备下载", error="")
        try:
            if YTDLP.exists() and not force:
                ver = ytdlp_version()
                if ver:
                    INSTALL.update(running=False, progress=1.0, message="已就绪",
                                   version=ver)
                    return ver
            tmp = BIN_DIR / "yt-dlp.new.exe"
            tmp.unlink(missing_ok=True)
            last = None
            for url in MIRRORS:
                try:
                    if progress:
                        progress(0.02, "下载 yt-dlp（约 18MB）")
                    _fetch(url, tmp, progress)
                    with open(tmp, "rb") as fh:
                        magic = fh.read(2)
                    if tmp.stat().st_size > 5_000_000 and magic == b"MZ":
                        break
                    last = RuntimeError("下载到的不是有效的 exe")
                    # 别留着错误页让下一个镜像按 Range 续写成更大的坏文件
                    tmp.unlink(missing_ok=True)
                except Exception as exc:
                    last = exc
                    tmp.unlink(missing_ok=True)
            else:
                raise last or RuntimeError("下载失败")
            if YTDLP.exists():
                YTDLP.unlink(missing_ok=True)
            tmp.replace(YTDLP)
            if progress:
                progress(0.99, "检查版本")
            ver = ytdlp_version()
            if not ver:
                raise RuntimeError("yt-dlp 已下载但无法运行（可能被安全软件拦截）")
            INSTALL.update(running=False, progress=1.0, message="已就绪",
                           version=ver, error="")
            return ver
        except Exception as exc:
            INSTALL.update(running=False, error=str(exc)[:300], message="下载失败")
            raise


def _in_batch(batch_id: str) -> List[Dict[str, Any]]:
    with _LOCK:
        return [dict(_JOBS[j]) for j in _ORDER if _JOBS.get(j, {}).get("batch") == batch_id]


def start(urls: List[str], quality: str = "best", cookies: str = "",
          dst_lang: str = "", auto_project: bool = True,
          playlist: bool = False, subs: bool = True,
          sub_langs: str = "auto", engine: str = "auto",
          cookie_browser: str = "") -> Dict[str, Any]:
    ensure_dir(DOWNLOADS)
    batch = "b" + uuid.uuid4().hex[:8]
    cid = ""
    if auto_project:
        from . import store

        coll = store.create_collection(time.strftime("在线视频 %m-%d %H:%M"))
        cid = coll["id"]
    ids = []
    with _LOCK:
        for raw in urls[:50]:
            url = str(raw or "").strip()
            if not url:
                continue
            jid = "d" + uuid.uuid4().hex[:8]
            job = {
                "id": jid, "batch": batch, "url": url, "title": "", "status": "queued",
                "quality": quality, "cookies": cookies, "dst_lang": dst_lang,
                "playlist": bool(playlist), "auto_project": bool(auto_project),
                "subs": bool(subs), "sub_langs": sub_langs or "auto",
                "engine": engine or "auto", "cookie_browser": cookie_browser or "",
                "progress": 0.0, "speed": "", "eta": "", "file": "",
                "error": "", "project_id": "", "collection_id": cid,
                "created_at": time.time(), "finished_at": 0,
                "run_id": uuid.uuid4().hex,
            }
            _JOBS[jid] = job
            _ORDER.append(jid)
            ids.append(jid)
            _pool().submit(_run, jid, quality, cookies, dst_lang,
                           bool(auto_project), bool(playlist), bool(subs),
                           str(sub_langs or "auto"), str(engine or "auto"),
                           str(cookie_browser or ""))
    return {"batch": batch, "ids": ids, "collection_id": cid}



_TIME_RE = re.compile(
    r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})\s*-->\s*"
    r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})")


def parse_srt(path: Path) -> List[Dict[str, Any]]:
    """把 SRT 解析成字幕段；清掉 HTML/ASS 标签，空行和纯音乐标记丢掉。"""
    try:
        raw = path.read_text(encoding="utf-8-sig", errors="replace")
    except Exception:
        return []
    cues: List[Dict[str, Any]] = []
    for block in re.split(r"\n\s*\n", raw.replace("\r\n", "\n").replace("\r", "\n")):
        lines = [x.strip() for x in block.split("\n") if x.strip()]
        ti = next((i for i, x in enumerate(lines) if "-->" in x), -1)
        if ti < 0:
            continue
        m = _TIME_RE.search(lines[ti])
        if not m:
            continue
        h1, m1, s1, ms1, h2, m2, s2, ms2 = (int(x) for x in m.groups())
        start = ((h1 * 60 + m1) * 60 + s1) * 1000 + ms1
        end = ((h2 * 60 + m2) * 60 + s2) * 1000 + ms2
        text = " ".join(lines[ti + 1:])
        text = re.sub(r"<[^>]+>", "", text)
        text = re.sub(r"\{\\[^}]*\}", "", text)
        text = _html.unescape(text)
        text = re.sub(r"\s+", " ", text).strip()
        if not text or end <= start + 80:
            continue
        cues.append({"start_ms": start, "end_ms": end, "source": text,
                     "final": "", "status": "machine", "flags": "", "note": ""})
    cues.sort(key=lambda c: c["start_ms"])
    return cues


def find_srt(video: Path, prefer: str = "auto") -> Optional[Path]:
    if not video.parent.exists():
        return None
    # 精确匹配 ep1.srt / ep1.zh.srt，绝不能用 ep1* 把 ep10.srt 挂过来
    stem = video.stem.lower()
    cands = [p for p in video.parent.glob("*.srt")
             if p.is_file() and (p.stem.lower() == stem
                                 or p.stem.lower().startswith(stem + "."))]
    if not cands:
        return None
    order = {"auto": ["zh", "en", "ja", "ko"], "zh": ["zh", "en"],
             "en": ["en"], "ja": ["ja"], "ko": ["ko"], "all": []}.get(prefer, [])
    for lang in order:
        for p in cands:
            if f".{lang}" in p.name.lower():
                return p
    return max(cands, key=lambda p: p.stat().st_mtime)


def _make_project(video: Path, cid: str, dst_lang: str, subs: bool,
                  sub_langs: str = "auto") -> Dict[str, Any]:
    """建项目；不翻译且找到官方字幕时直接导入，跳过 ASR。"""
    from . import store

    info: Dict[str, Any] = {}
    try:
        info = probe_media(str(video))
    except Exception:
        pass
    opts = {"mode": "translate" if dst_lang else "transcribe",
            "src_lang": "auto", "dst_lang": dst_lang or "zh",
            "use_embedded": "no"}
    proj = store.create_project(
        str(video), name=video.stem, collection_id=cid,
        position=int(time.time() * 1000) % 1000000,
        duration=float(info.get("duration") or 0),
        width=int(info.get("width") or 0), height=int(info.get("height") or 0),
        fps=float(info.get("fps") or 0),
        has_soft_subs=1 if info.get("subtitle_streams") else 0,
        options=opts,
    )
    pid = proj["id"]
    used = False
    if subs:
        srt = find_srt(video, sub_langs)
        if srt:
            cues = parse_srt(srt)
            if cues:
                layout = {"sub_imported": True, "sub_file": srt.name,
                          "sub_mode": "none", "band_top": None, "band_bottom": None,
                          "soft_tracks": [], "text_tracks": [], "use_embedded": False}
                if dst_lang:
                    # 有官方字幕 + 要翻译：导入后直接排翻译，不跑 ASR
                    for c in cues:
                        c["mt"] = ""
                        c["final"] = ""
                        c["status"] = "pending"
                    store.replace_segments(pid, cues)
                    store.update_project(
                        pid, status="translating", progress=0.70, stage="等待翻译",
                        message=f"已导入官方字幕，共 {len(cues)} 条，开始翻译",
                        layout=layout)
                    try:
                        from . import pipeline as _pl
                        _pl.enqueue_translate(pid)
                    except Exception as exc:
                        log_error(f"官方字幕翻译入队失败 {pid}", exc)
                else:
                    for c in cues:
                        c["final"] = c["source"]
                    store.replace_segments(pid, cues)
                    store.update_project(
                        pid, status="review", progress=1.0, stage="待审核",
                        message=f"已导入官方字幕，共 {len(cues)} 条（未翻译，未跑识别）",
                        layout=layout)
                used = True
    return {"pid": pid, "subs": used, "count": (len(cues) if used else 0)}



def lux_version(force: bool = False) -> str:
    if not LUX.exists():
        return ""
    try:
        mtime = LUX.stat().st_mtime
        if not force and _LUX_VERSION["value"] and _LUX_VERSION["mtime"] == mtime:
            return _LUX_VERSION["value"]
        out = subprocess.run([str(LUX), "-v"], capture_output=True, timeout=15,
                             text=True, errors="replace", **_subprocess_flags())
        ver = (out.stdout or out.stderr or "").strip().splitlines()[0] if (out.stdout or out.stderr) else ""
        _LUX_VERSION.update(value=ver, mtime=LUX.stat().st_mtime)
        return ver
    except Exception:
        return ""


def lux_ready() -> bool:
    return LUX.exists() and LUX.stat().st_size > 1_000_000 and bool(lux_version())


def default_lux(url: str) -> bool:
    try:
        host = (urllib.parse.urlparse(url).hostname or "").lower()
    except Exception:
        return False
    return any(host == h or host.endswith("." + h) for h in LUX_DEFAULT_HOSTS)


def is_lux_url(url: str) -> bool:
    try:
        host = (urllib.parse.urlparse(url).hostname or "").lower()
    except Exception:
        return False
    return any(host == h or host.endswith("." + h) for h in LUX_HOSTS)


def install_lux(force: bool = False, progress=None) -> str:
    ensure_dir(BIN_DIR)
    with _INSTALL_LOCK:
        LUX_INSTALL.update(running=True, progress=0.0, message="准备下载", error="")
        try:
            if LUX.exists() and not force:
                ver = lux_version()
                if ver:
                    LUX_INSTALL.update(running=False, progress=1.0, message="已就绪")
                    return ver
            import zipfile

            tmp = BIN_DIR / "lux.zip"
            tmp.unlink(missing_ok=True)
            last = None
            for url in LUX_ASSETS:
                try:
                    if progress:
                        progress(0.02, "下载 lux（约 8MB）")
                    _fetch(url, tmp, progress)
                    with zipfile.ZipFile(tmp) as zf:
                        name = next((n for n in zf.namelist() if n.lower().endswith("lux.exe")), "")
                        if not name:
                            raise RuntimeError("lux 压缩包里没有 lux.exe")
                        with zf.open(name) as src, open(BIN_DIR / "lux.new.exe", "wb") as dst:
                            shutil.copyfileobj(src, dst)
                    break
                except Exception as exc:
                    last = exc
            else:
                raise last or RuntimeError("lux 下载失败")
            (BIN_DIR / "lux.new.exe").replace(LUX)
            tmp.unlink(missing_ok=True)
            ver = lux_version(force=True)
            if not ver:
                raise RuntimeError("lux 已下载但无法运行（可能被安全软件拦截）")
            LUX_INSTALL.update(running=False, progress=1.0, message="已就绪", error="")
            return ver
        except Exception as exc:
            LUX_INSTALL.update(running=False, error=str(exc)[:300], message="下载失败")
            raise


def _cookie_header(path: str) -> str:
    """cookies.txt（Netscape 格式）转成 Cookie 请求头字符串。"""
    p = Path(str(path)).expanduser()
    if not p.exists():
        return str(path or "").strip()
    out = []
    try:
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            # 浏览器导出的 HttpOnly cookie 行是 "#HttpOnly_.douyin.com\t..."，
            # 不能当注释丢掉，否则 sessionid 这类关键 cookie 全部失效。
            if line.startswith("#HttpOnly_"):
                line = line[len("#HttpOnly_"):]
            elif not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            if len(parts) >= 7 and parts[6]:
                out.append(f"{parts[5]}={parts[6]}")
            elif "=" in line:
                out.append(line)
    except Exception:
        pass
    return "; ".join(out)


def _run_lux(jid: str, job: Dict[str, Any], quality: str, cookies: str,
             dst_lang: str, auto_project: bool, playlist: bool) -> None:
    install_lux()
    ensure_dir(DOWNLOADS)
    outdir = DOWNLOADS / ("lux_" + jid)
    ensure_dir(outdir)
    cmd = [str(LUX), "-o", str(outdir)]
    if playlist:
        cmd.append("-p")
    if quality == "audio":
        cmd.append("--audio-only")
    if cookies:
        ck = _cookie_header(cookies)
        if ck:
            cmd += ["-c", ck]
    cmd.append(job["url"])
    before = {p for p in DOWNLOADS.glob("*") if p.is_file()}
    started = time.time()
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                            text=True, encoding="utf-8", errors="replace", bufsize=1,
                            **_subprocess_flags())
    with _LOCK:
        _PROCS[jid] = proc
    tail: List[str] = []
    assert proc.stderr is not None
    for line in proc.stderr:
        line = line.strip()
        if not line:
            continue
        m = re.search(r"(\d+(?:\.\d+)?)%", line)
        if m:
            with _LOCK:
                job["progress"] = max(0.02, min(0.98, float(m.group(1)) / 100.0))
        tail.append(line[-160:])
        if len(tail) > 20:
            tail.pop(0)
        with _LOCK:
            if jid in _CANCEL:
                try:
                    proc.terminate()
                except Exception:
                    pass
    rc = proc.wait()
    with _LOCK:
        _PROCS.pop(jid, None)
    if jid in _CANCEL:
        shutil.rmtree(outdir, ignore_errors=True)
        with _LOCK:
            job.update(status="cancelled", error="已取消", finished_at=time.time())
        return
    got = sorted([p for p in outdir.glob("*") if p.is_file()],
                 key=lambda p: p.stat().st_mtime)
    if rc != 0 or not got:
        raise RuntimeError(("lux 下载失败：" + " | ".join(tail[-3:]))[:400])
    # 从临时目录搬到 downloads，重名时加序号，避免覆盖已有文件
    files = []
    for src in got:
        dst = DOWNLOADS / src.name
        n = 2
        while dst.exists():
            dst = DOWNLOADS / f"{src.stem} ({n}){src.suffix}"
            n += 1
        shutil.move(str(src), str(dst))
        files.append(dst)
    shutil.rmtree(outdir, ignore_errors=True)
    cid = job.get("collection_id") or ""
    if auto_project and not cid:
        from . import store
        cid = store.create_collection(time.strftime("在线视频 %m-%d %H:%M"))["id"]
        job["collection_id"] = cid
    pids = []
    for f in files[:30]:
        if auto_project:
            pids.append(_make_project(f, cid, dst_lang, False, "auto")["pid"])
    with _LOCK:
        job.update(status="done", progress=1.0, file=str(files[0]),
                   files=[str(x) for x in files],
                   title=(files[0].stem if len(files) == 1 else f"{len(files)} 个视频"),
                   count=len(files), project_id=(pids[0] if pids else ""),
                   project_ids=pids, finished_at=time.time(), error="")

def _run(jid: str, quality: str, cookies: str, dst_lang: str,
         auto_project: bool, playlist: bool, subs: bool = True,
         sub_langs: str = "auto", engine: str = "auto",
         cookie_browser: str = "") -> None:
    with _LOCK:
        job = _JOBS.get(jid)
        if not job or job["status"] == "cancelled":
            return
        job["status"] = "downloading"
        job["progress"] = 0.01
        _CANCEL.discard(jid)
    try:
        _eng = str(job.get("engine") or "auto")
        if _eng == "lux" or (_eng == "auto" and default_lux(job["url"])):
            _run_lux(jid, job, quality, cookies, dst_lang, auto_project, playlist)
            return
        install()
        fmt = QUALITY_FORMATS.get(str(quality), QUALITY_FORMATS["best"])
        outdir = DOWNLOADS / ("yt_" + jid)
        ensure_dir(outdir)
        out_tpl = outdir / "%(title).80s [%(id)s].%(ext)s"
        cmd = [
            str(YTDLP), "--newline", "--no-colors", "--no-warnings", "--no-mtime",
            "--force-overwrites",
            "-o", str(out_tpl), "-f", fmt, "--merge-output-format", "mp4",
            "--ffmpeg-location", find_ffmpeg(),
            "--concurrent-fragments", "4", "--retries", "5", "--fragment-retries", "5",
            "--print", "after_move:FILE %(filepath)s",
            "--progress-template",
            "download:PROG %(progress._percent_str)s|%(progress._speed_str)s|"
            "%(progress._eta_str)s|%(progress.downloaded_bytes)s|"
            "%(progress.total_bytes_estimate)s",
        ]
        if not playlist:
            cmd.append("--no-playlist")
        if subs:
            cmd += ["--write-subs", "--write-auto-subs",
                    "--sub-langs", SUB_LANGS.get(str(sub_langs), SUB_LANGS["auto"]),
                    "--convert-subs", "srt", "--sub-format", "srt"]
        if cookies:
            p = Path(str(cookies)).expanduser()
            if p.exists():
                cmd += ["--cookies", str(p)]
        elif cookie_browser in ("edge", "chrome", "firefox", "brave", "opera"):
            cmd += ["--cookies-from-browser", cookie_browser]
        cmd.append(job["url"])
        before = {p for p in DOWNLOADS.glob("*") if p.is_file()}
        started = time.time()
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        with _LOCK:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    text=True, encoding="utf-8", errors="replace",
                                    bufsize=1, env=env, **_subprocess_flags())
            _PROCS[jid] = proc
        # 取消可能发生在 Popen 之前：子进程起来后立刻补一刀
        if jid in _CANCEL:
            try:
                proc.terminate()
            except Exception:
                pass
        file_paths: List[str] = []
        tail: List[str] = []
        assert proc.stdout is not None
        for line in proc.stdout:
            line = line.rstrip("\r\n")
            if not line:
                continue
            with _LOCK:
                if jid in _CANCEL:
                    try:
                        proc.terminate()
                    except Exception:
                        pass
            m = re.match(r"^PROG\s+([\d.]+)%\|([^|]*)\|([^|]*)\|", line)
            if m:
                with _LOCK:
                    pct = max(0.0, min(100.0, float(m.group(1))))
                    job["progress"] = 0.02 + 0.96 * pct / 100.0
                    job["speed"] = m.group(2).strip()
                    job["eta"] = m.group(3).strip()
                continue
            if line.startswith("FILE "):
                file_paths.append(line[5:].strip())
                continue
            tail.append(line)
            if len(tail) > 30:
                tail.pop(0)
        rc = proc.wait()
        with _LOCK:
            _PROCS.pop(jid, None)
        if jid in _CANCEL:
            for _d in ("yt_" + jid, "lux_" + jid):
                shutil.rmtree(DOWNLOADS / _d, ignore_errors=True)
            with _LOCK:
                job.update(status="cancelled", error="已取消", finished_at=time.time())
            return

        # 每个任务独立临时目录：中文路径下 yt-dlp 的 FILE 行可能是乱码，
        # 扫描整个 downloads 会误把别的任务文件算进来；只看自己的目录最稳。
        sub_exts = (".srt", ".vtt", ".ass", ".json")
        got = sorted([p for p in outdir.glob("*") if p.is_file()],
                     key=lambda p: p.stat().st_mtime)
        files: List[Path] = []
        for src in got:
            if src.suffix.lower() in (".part", ".ytdl", ".temp"):
                continue
            dst = DOWNLOADS / src.name
            n = 2
            while dst.exists():
                dst = DOWNLOADS / f"{src.stem} ({n}){src.suffix}"
                n += 1
            shutil.move(str(src), str(dst))
            if dst.suffix.lower() not in sub_exts:
                files.append(dst)
        shutil.rmtree(outdir, ignore_errors=True)
        if rc != 0 or not files:
            err = "\n".join([x for x in tail if "ERROR" in x][-3:]) or "\n".join(tail[-3:])
            raise RuntimeError((err or f"yt-dlp 退出码 {rc}")[:400])

        cid = job.get("collection_id") or ""
        if auto_project and not cid:
            from . import store

            cid = store.create_collection(time.strftime("在线视频 %m-%d %H:%M"))["id"]
            job["collection_id"] = cid
        pids: List[str] = []
        used_subs = False
        seg_count = 0
        for f in files[:30]:
            with _LOCK:
                job["progress"] = 0.99
                job["title"] = f.stem if len(files) == 1 else f"{len(files)} 个视频"
            if auto_project:
                r = _make_project(f, cid, dst_lang, subs, sub_langs)
                pids.append(r["pid"])
                used_subs = used_subs or bool(r["subs"])
                seg_count += int(r["count"] or 0)
        with _LOCK:
            job.update(status="done", progress=1.0,
                       project_id=(pids[0] if pids else ""), project_ids=pids,
                       file=str(files[0]), files=[str(x) for x in files],
                       title=(files[0].stem if len(files) == 1 else f"{len(files)} 个视频"),
                       count=len(files), subtitle_used=used_subs,
                       subtitle_count=seg_count, subtitle_translated=bool(used_subs and dst_lang),
                       finished_at=time.time(), error="")
    except Exception as exc:
        for _d in ("yt_" + jid, "lux_" + jid):
            shutil.rmtree(DOWNLOADS / _d, ignore_errors=True)
        log_error(f"在线视频下载失败 {jid}", exc)
        with _LOCK:
            job = _JOBS.get(jid) or {}
            if jid in _CANCEL:
                job.update(status="cancelled", error="已取消", finished_at=time.time())
            else:
                job.update(status="failed", error=str(exc)[:400], finished_at=time.time())


def _kill_proc(proc) -> None:
    # Windows 上 PyInstaller 打包的 yt-dlp 可能还有子进程，必须连进程树一起结束
    if os.name == "nt":
        try:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                           capture_output=True, timeout=10)
            return
        except Exception:
            pass
    try:
        proc.terminate()
    except Exception:
        return
    for _ in range(10):
        if proc.poll() is not None:
            return
        time.sleep(0.1)
    try:
        proc.kill()
    except Exception:
        pass


def _cleanup_job(jid: str, run_id: str = "") -> None:
    if run_id:
        with _LOCK:
            if (_JOBS.get(jid) or {}).get("run_id") != run_id:
                return
    for d in ("yt_" + jid, "lux_" + jid):
        shutil.rmtree(DOWNLOADS / d, ignore_errors=True)


def cancel(jid: str) -> bool:
    with _LOCK:
        job = _JOBS.get(jid)
        if not job:
            return False
        run_id = str(job.get("run_id") or "")
        job["status"] = "cancelled"
        job["error"] = "已取消"
        _CANCEL.add(jid)
        proc = _PROCS.get(jid)
    if proc:
        _kill_proc(proc)
    else:
        # 取消赶在 Popen 之前：等子进程注册后补杀，别让它继续下
        def _kill_when_ready():
            for _ in range(50):
                with _LOCK:
                    if (_JOBS.get(jid) or {}).get("run_id") != run_id:
                        return
                p2 = _PROCS.get(jid)
                if p2:
                    _kill_proc(p2)
                    break
                time.sleep(0.1)
            threading.Timer(2.0, lambda: _cleanup_job(jid, run_id)).start()
        threading.Thread(target=_kill_when_ready, daemon=True).start()
    # 不依赖 worker 一定从阻塞读里退出来：稍后强制清掉临时目录
    threading.Timer(3.5, lambda: _cleanup_job(jid, run_id)).start()
    return True


def retry(jid: str) -> bool:
    with _LOCK:
        job = _JOBS.get(jid)
        if not job or job["status"] not in ("failed", "cancelled"):
            return False
        job.update(status="queued", progress=0.0, error="", speed="", eta="",
                   finished_at=0, run_id=uuid.uuid4().hex)
        _CANCEL.discard(jid)
        args = (jid, job.get("quality") or "best", job.get("cookies") or "",
                job.get("dst_lang") or "", bool(job.get("auto_project", True)),
                bool(job.get("playlist")), bool(job.get("subs", True)),
                str(job.get("sub_langs") or "auto"), str(job.get("engine") or "auto"),
                str(job.get("cookie_browser") or ""))
    _pool().submit(_run, *args)
    return True


def clear_done() -> int:
    with _LOCK:
        victims = [j for j in _ORDER
                   if _JOBS.get(j, {}).get("status") in ("done", "failed", "cancelled")]
        for j in victims:
            _JOBS.pop(j, None)
        _ORDER[:] = [j for j in _ORDER if j in _JOBS]
    return len(victims)


def status() -> Dict[str, Any]:
    with _LOCK:
        jobs = [dict(_JOBS[j]) for j in _ORDER if j in _JOBS]
    return {
        "ready": ready() if YTDLP.exists() else False,
        "version": INSTALL.get("version") or (ytdlp_version() if YTDLP.exists() else ""),
        "install": dict(INSTALL),
        "lux_ready": lux_ready() if LUX.exists() else False,
        "lux_version": lux_version() if LUX.exists() else "",
        "lux_install": dict(LUX_INSTALL),
        "jobs": jobs,
    }
