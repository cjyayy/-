# -*- coding: utf-8 -*-
"""本地 HTTP 服务 + JSON API。前端是纯静态页面，用浏览器打开。"""
from __future__ import annotations

import json
import mimetypes
import os
import re
import secrets
import shutil
import base64
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
import ipaddress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import glossary as glossary_mod
from . import estimator, pipeline, store
from . import team as team_mod
from .live import LIVE
from .asr import MODELS, is_ready
from .common import (log_error, APP_NAME, APP_VERSION, BASE_DIR, DATA_DIR, PROJECTS_DIR,
                     RESOURCE_DIR, find_ffmpeg, load_settings, probe_media,
                     run_cmd, safe_filename, save_settings, valid_bind_host)

WEB_DIR = (RESOURCE_DIR / "web") if (RESOURCE_DIR / "web").exists() else (BASE_DIR / "web")

# 支持的输入格式（展示用；实际由 ffmpeg 决定，比这个列表更宽）
SUPPORTED_EXTS = ["mp4", "m4v", "mkv", "mov", "avi", "wmv", "flv", "webm", "ts",
                  "m2ts", "mpg", "mpeg", "3gp", "ogv", "asf", "rm", "rmvb",
                  "f4v", "vob", "divx", "mts"]

MODEL_JOBS: Dict[str, Dict[str, Any]] = {}
MODEL_CANCEL: Dict[str, threading.Event] = {}
BATCH_PAUSE: Dict[str, threading.Event] = {}
# 原生窗口外壳注册的“显示主界面”回调；第二实例/托盘复用同一窗口。
UI_SHOW = None


def _model_dir_for(key: str):
    from .common import DATA_DIR as _data
    if key in MODELS:
        return _data / "models" / f"fw-{key}"
    return _data / "models" / {
        "sensevoice": "sense-voice", "fireredasr2": "fireredasr2",
        "dolphin": "dolphin", "punct": "punct",
        "diar": "diar", "moss": "moss",
    }.get(key, key)


def _model_ready_now(key: str) -> bool:
    try:
        from . import diarize as _diar
        from . import moss_pack as _moss
        from .asr_ext import punct_ready as _pr, ready as _er
        from .asr_sense import sense_ready as _sr
        if key in MODELS:
            return is_ready(key)
        if key == "sensevoice":
            return _sr()
        if key == "punct":
            return _pr()
        if key == "diar":
            return _diar.ready()
        if key == "moss":
            return _moss.ready()
        return _er(key)
    except Exception:
        return False


def _cleanup_model(key: str) -> None:
    try:
        d = _model_dir_for(key).resolve()
        root = (DATA_DIR / "models").resolve()
        if root in d.parents and d.exists():
            shutil.rmtree(d, ignore_errors=True)
    except Exception:
        pass


class CancelledError(Exception):
    """下载回调抛出；下载器内部按类名识别并停止重试。"""
TTS_JOB: Dict[str, Any] = {}

_RENDER_LOCK = threading.Lock()
_RENDERING: set = set()
_DUBBING: set = set()

_AUTH_PASSWORD = ""      # 为空 = 不需要登录
_TOKENS: set = set()


def _single_user() -> bool:
    try:
        return bool((load_settings().get("app") or {}).get("single_user"))
    except Exception:
        return False


def _team_enabled() -> bool:
    # 单机版（app.single_user=true）不需要登录；团队版启动即登录。
    return not _single_user()


_LOCAL_USER_LOCK = threading.Lock()


def _local_user() -> Dict[str, Any]:
    u = store.get_user_by_login("local")
    if u:
        return u
    with _LOCAL_USER_LOCK:
        u = store.get_user_by_login("local")
        if u:
            return u
        pwd = team_mod.hash_password(secrets.token_urlsafe(24))
        return store.create_user("local", "local@studio.local", "本地用户", pwd, "owner")


_DEMO_LOCK = threading.Lock()


def _demo_cleanup() -> None:
    """清掉上一次没有正常结束的演示项目；只动标记了 demo 的项目。"""
    try:
        for c in store.list_collections(500):
            if (c.get("options") or {}).get("demo"):
                store.delete_collection(c["id"])
    except Exception:
        pass
    shutil.rmtree(DATA_DIR / "demo", ignore_errors=True)


def _demo_create() -> Dict[str, Any]:
    """生成一个真实但临时的演示项目，供真实 UI 导览使用。"""
    with _DEMO_LOCK:
        _demo_cleanup()
        ddir = DATA_DIR / "demo"
        ddir.mkdir(parents=True, exist_ok=True)
        video = ddir / "tour-demo.mp4"
        ff = find_ffmpeg()
        if not ff:
            raise RuntimeError("演示需要 ffmpeg，但当前没有找到 ffmpeg")
        p = run_cmd([
            ff, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "color=c=0x0e2745:s=960x540:d=12:r=25",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=12",
            "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", str(video),
        ], timeout=90)
        if p.returncode != 0 or not video.exists():
            raise RuntimeError((p.stderr or "演示视频生成失败")[-800:])
        coll = store.create_collection("演示项目（自动清理）", {"demo": True})
        proj = store.create_project(
            str(video), "演示项目（自动清理）",
            collection_id=coll["id"], status="review", duration=12.0,
            width=960, height=540, fps=25,
            created_by=str(_local_user().get("id") or ""),
            options={"demo": True},
            layout={"tracks": ["说话人1", "说话人2"]},
        )
        rows = [
            (0, 1800, "欢迎来到字幕工坊的演示。",
             "Welcome to the Subtitle Studio demo.", "0", "", ""),
            (1900, 3600, "这段字幕会自动识别并翻译。",
             "This subtitle is transcribed and translated automatically.", "1", "", ""),
            (3700, 5400, "你可以在这里检查原文和译文。",
             "You can review the source and translation here.", "0", "low", ""),
            (5500, 7200, "需要复核的句子会集中显示。",
             "Sentences that need review are collected here.", "1", "", "cps"),
            (7300, 9000, "时间轴可以按说话人分轨。",
             "The timeline can split tracks by speaker.", "0", "", ""),
            (9100, 10800, "最后导出字幕或带字幕视频。",
             "Finally, export subtitles or a captioned video.", "1", "", ""),
        ]
        tracks = {"0": "说话人1", "1": "说话人2"}
        for a, b, src, fin, spk, flags, flag2 in rows:
            seg = store.insert_segment(
                proj["id"], a, b, source=src, final=fin,
                status="machine", speaker=spk, track=tracks.get(spk, "主轨"))
            fl = ",".join(x for x in (flags, flag2) if x)
            if fl:
                store.update_segment(seg["id"], flags=fl)
        return {"collection_id": coll["id"], "project_id": proj["id"], "duration": 12}



def _global_admin(user) -> bool:
    return team_mod.role_of(user) in ("owner", "admin")


def _can_access_project(pid: str, user) -> bool:
    if _single_user():
        return True
    if not user:
        return False
    return store.can_access_project(pid, str(user.get("id") or ""))


def _can_access_collection(cid: str, user) -> bool:
    if _single_user():
        return True
    try:
        vids = store.list_videos(cid)
    except Exception:
        return False
    return any(_can_access_project(v["id"], user) for v in vids)


def _can_manage_project(pid: str, proj, user) -> bool:
    if _single_user():
        return True
    uid = str((user or {}).get("id") or "")
    if str((proj or {}).get("created_by") or "") == uid:
        return True
    return store.project_role(pid, uid) in ("pm", "owner")


def _request_token(headers, path: str) -> str:
    tok = headers.get("X-Auth-Token") or ""
    if tok:
        return tok
    try:
        q = urllib.parse.parse_qs(urllib.parse.urlparse(path).query)
        return (q.get("token") or [""])[0]
    except Exception:
        return ""

# 登录失败限速：同一 IP 5 分钟最多 10 次，防止局域网里暴力猜密码
_LOGIN_FAILS: Dict[str, List[float]] = {}
_LOGIN_LOCK = threading.Lock()

# 本地服务也不能裸奔：禁止被 iframe、禁止 MIME 嗅探、限制脚本来源。
_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; media-src 'self' blob:; "
        "style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; "
        "font-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; "
        "object-src 'none'; form-action 'self'"
    ),
}

# 这些扩展名不是视频，别让「粘贴路径」把它们带进 ffmpeg / 浏览器
_BLOCKED_PATH_EXTS = {
    ".exe", ".dll", ".bat", ".cmd", ".ps1", ".msi", ".scr", ".com", ".vbs",
    ".js", ".jar", ".py", ".pyw", ".lnk", ".reg", ".hta", ".cpl", ".sys",
}

_FONTS_CACHE: Optional[List[str]] = None


def _uploads_dir() -> Path:
    return DATA_DIR / "uploads"


def _unused_uploads() -> List[Path]:
    """上传目录里没有被任何项目引用的文件。"""
    up = _uploads_dir()
    if not up.exists():
        return []
    used = set()
    for p in store.all_project_paths():
        v = str(p.get("video_path") or "")
        if not v:
            continue
        try:
            used.add(str(Path(v).resolve()).lower())
        except Exception:
            used.add(v.lower())

    victims: List[Path] = []
    now = time.time()
    for f in up.iterdir():
        if not f.is_file():
            continue
        try:
            key = str(f.resolve()).lower()
        except Exception:
            key = str(f).lower()
        if key in used:
            continue
        # 跳过刚上传、可能还在写入的文件
        try:
            if now - f.stat().st_mtime < 300:
                continue
        except OSError:
            continue
        victims.append(f)
    return victims


def _orphan_project_dirs() -> List[Path]:
    """data/projects 下没有对应项目记录的残留目录（老版本删项目留下的）。"""
    ids = {p["id"] for p in store.all_project_paths()}
    out: List[Path] = []
    if not PROJECTS_DIR.exists():
        return out
    now = time.time()
    for d in PROJECTS_DIR.iterdir():
        if not d.is_dir() or d.name in ids:
            continue
        try:
            if now - d.stat().st_mtime < 600:      # 太新的可能正在创建
                continue
        except OSError:
            continue
        out.append(d)
    return out


def _dir_size(p: Path) -> int:
    total = 0
    try:
        for f in p.rglob("*"):
            if f.is_file():
                try:
                    total += f.stat().st_size
                except OSError:
                    pass
    except OSError:
        pass
    return total


def uploads_stats() -> Dict[str, Any]:
    up = _uploads_dir()
    files = [f for f in up.iterdir() if f.is_file()] if up.exists() else []
    total = 0
    for f in files:
        try:
            total += f.stat().st_size
        except OSError:
            pass
    unused = _unused_uploads()
    unused_bytes = 0
    for f in unused:
        try:
            unused_bytes += f.stat().st_size
        except OSError:
            pass
    orphans = _orphan_project_dirs()
    orphan_bytes = sum(_dir_size(d) for d in orphans)
    return {"ok": True, "count": len(files), "bytes": total,
            "unused_count": len(unused), "unused_bytes": unused_bytes,
            "orphan_count": len(orphans), "orphan_bytes": orphan_bytes}


def list_system_fonts() -> List[str]:
    """列出系统已安装的字体族名（供字幕选字体用）。"""
    global _FONTS_CACHE
    if _FONTS_CACHE is not None:
        return _FONTS_CACHE
    names: set = set()
    try:
        import winreg
        keys = [
            (winreg.HKEY_LOCAL_MACHINE,
             r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts"),
            (winreg.HKEY_CURRENT_USER,
             r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts"),
        ]
        for root, path in keys:
            try:
                with winreg.OpenKey(root, path) as k:
                    i = 0
                    while True:
                        try:
                            name, _val, _typ = winreg.EnumValue(k, i)
                        except OSError:
                            break
                        i += 1
                        fam = re.sub(
                            r"\s*\((TrueType|OpenType|Type 1|All res|PostScript).*?\)\s*$",
                            "", str(name), flags=re.IGNORECASE).strip()
                        fam = fam.split("&")[0].strip()      # "Arial & Arial Black"
                        if fam and not fam.startswith("@"):
                            names.add(fam)
            except OSError:
                continue
    except Exception:
        pass
    _FONTS_CACHE = sorted(names, key=lambda s: s.lower())
    return _FONTS_CACHE


def _json_default(o: Any):
    if isinstance(o, Path):
        return str(o)
    return str(o)


_LANG_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,19}$")


def _norm_lang(value: Any, default: str) -> str:
    """语言码只允许 en / zh / zh-TW / auto 这种，别把奇怪的东西写进数据库。"""
    v = str(value or "").strip()
    return v if _LANG_RE.match(v) else default


def _list_drives() -> List[str]:
    import string

    return [f"{d}:\\" for d in string.ascii_uppercase if Path(f"{d}:\\").exists()]


def _busy_jobs() -> int:
    """还有多少项目在排队/处理/渲染（退出前用来提示）。"""
    n = 0
    try:
        for p in store.list_videos_all() if hasattr(store, "list_videos_all") else []:
            if p.get("status") in ("running", "queued", "translating", "rendering", "pausing", "paused"):
                n += 1
    except Exception:
        n = 0
    if not n:
        try:
            with store._conn() as c:
                row = c.execute(
                    "SELECT COUNT(*) FROM projects WHERE status IN "
                    "('running','queued','translating','rendering','pausing','paused')").fetchone()
                n = int(row[0] if row else 0)
        except Exception:
            n = 0
    return n


def _browse_dir(p: str) -> Dict[str, Any]:
    """给应用内的文件夹浏览器用：列出子文件夹、视频数量、上级目录。"""
    if not p:
        return {"path": "", "parent": "", "dirs": [], "drives": _list_drives(),
                "videos": 0, "names": []}
    cur = Path(p)
    if not cur.is_dir():
        return {"error": "文件夹不存在或没有权限", "path": p}
    dirs: List[Dict[str, str]] = []
    try:
        for child in sorted(cur.iterdir(), key=lambda x: x.name.lower()):
            try:
                if not child.is_dir() or child.name.startswith((".", "$")):
                    continue
            except OSError:
                continue
            dirs.append({"name": child.name, "path": str(child)})
    except PermissionError:
        return {"error": "没有权限读取这个文件夹", "path": str(cur)}
    except OSError as exc:
        return {"error": f"读不了：{exc}", "path": str(cur)}
    videos = 0
    try:
        for f in cur.iterdir():
            if f.is_file() and f.suffix.lower() in VIDEO_EXTS:
                videos += 1
    except OSError:
        pass
    parent = str(cur.parent) if cur.parent != cur else ""
    return {"path": str(cur), "parent": parent, "dirs": dirs[:400],
            "drives": [], "videos": videos}


VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".avi", ".wmv", ".flv", ".webm", ".ts", ".m2ts",
              ".rmvb", ".m4v", ".mpg", ".mpeg", ".3gp", ".vob", ".rm", ".ogv", ".mp3",
              ".wav", ".m4a", ".flac", ".aac", ".ogg"}


def _scan_folder(folder: str, limit: int = 500) -> List[str]:
    """递归找文件夹里的视频（最多 500 个，按名字排序）。"""
    out: List[str] = []
    try:
        for root, _dirs, files in os.walk(folder):
            for f in sorted(files):
                if Path(f).suffix.lower() in VIDEO_EXTS:
                    out.append(str(Path(root) / f))
                    if len(out) >= limit:
                        return out
    except Exception:
        pass
    return out


def _sanitize_options(opts: Dict[str, Any]) -> Dict[str, Any]:
    """只保留认识的选项，防止前端把脏数据写进库。"""
    allow = {"mode", "src_lang", "dst_lang", "use_embedded", "erase", "erase_mode",
             "asr_prompt", "asr_skill", "translate", "bilingual", "asr_model",
             "sub_style", "subtitle", "name"}
    return {k: v for k, v in (opts or {}).items() if k in allow}


_LIST_PROJECT_KEYS = (
    "id", "name", "status", "stage", "progress", "message", "src_lang", "dst_lang",
    "duration", "width", "height", "fps", "sub_mode", "collection_id", "position",
    "seg_count", "error", "created_at", "updated_at",
)


def _strip_layout_heavy(proj: Dict[str, Any]) -> Dict[str, Any]:
    """列表/进度接口不需要 speaker_turns（单项目上千条），别每次轮询都传。"""
    out = dict(proj)
    lay = out.get("layout")
    if isinstance(lay, dict):
        out["layout"] = {k: v for k, v in lay.items()
                         if k not in ("speaker_turns", "scenes")}
    return out


def _slim_project(proj: Dict[str, Any]) -> Dict[str, Any]:
    out = {k: proj.get(k) for k in _LIST_PROJECT_KEYS if k in proj}
    # 进度页会显示源文件路径，保留；但列表接口不传视频路径和完整 options/layout
    return out


class Handler(BaseHTTPRequestHandler):
    server_version = f"SubStudio/{APP_VERSION}"
    sys_version = ""
    protocol_version = "HTTP/1.1"

    # ------------------------------------------------------------ 基础
    def log_message(self, fmt, *args):  # 静音
        pass

    def _host_ok(self) -> bool:
        """只接受 IP / localhost / 本机名。

        这是挡 DNS rebinding 的关键：恶意域名解析到 127.0.0.1 时，
        Host 会是 evil.com，直接拒绝。局域网用 IP 访问不受影响。
        """
        raw = str(self.headers.get("Host") or "").strip()
        if not raw:
            return False
        host = raw
        if host.startswith("["):
            end = host.find("]")
            if end < 0:
                return False
            host = host[1:end]
        elif host.count(":") == 1:
            host = host.split(":", 1)[0]
        host = host.strip().lower().rstrip(".")
        if not host:
            return False
        if host in ("localhost", "localhost.localdomain"):
            return True
        try:
            ipaddress.ip_address(host)
            return True
        except ValueError:
            pass
        allowed = set()
        for name in (socket.gethostname(), socket.getfqdn()):
            if name:
                allowed.add(str(name).lower().rstrip("."))
        try:
            cfg = load_settings().get("app") or {}
            for name in (cfg.get("allowed_hosts") or []):
                if str(name).strip():
                    allowed.add(str(name).strip().lower().rstrip("."))
        except Exception:
            pass
        return host in allowed

    def _origin_ok(self) -> bool:
        """写操作校验 Origin，挡住跨站表单/脚本。"""
        origin = str(self.headers.get("Origin") or "").strip()
        if not origin:
            return True
        if origin == "null":
            return False
        try:
            p = urllib.parse.urlparse(origin)
        except Exception:
            return False
        if p.scheme not in ("http", "https") or not p.netloc:
            return False
        return p.netloc.lower() == str(self.headers.get("Host") or "").lower()

    def _is_local_client(self) -> bool:
        try:
            return ipaddress.ip_address(self.client_address[0]).is_loopback
        except Exception:
            return self.client_address[0] in ("127.0.0.1", "::1")

    def _require_local(self) -> bool:
        """文件夹浏览、打开资源管理器这类能力只给本机用。"""
        if self._is_local_client():
            return True
        self._err("这个操作只允许在本机执行", 403)
        return False

    def _require_local_or_admin(self) -> bool:
        """设置等敏感能力：本机，或团队版管理员。"""
        if self._is_local_client():
            return True
        if _team_enabled() and team_mod.is_admin(getattr(self, "user", None)):
            return True
        self._err("这个操作只允许在本机或团队管理员执行", 403)
        return False

    def _login_allowed(self) -> bool:
        ip = self.client_address[0]
        now = time.time()
        with _LOGIN_LOCK:
            arr = [t for t in _LOGIN_FAILS.get(ip, []) if now - t < 300]
            _LOGIN_FAILS[ip] = arr
            return len(arr) < 10

    def _login_failed(self) -> None:
        ip = self.client_address[0]
        with _LOGIN_LOCK:
            _LOGIN_FAILS.setdefault(ip, []).append(time.time())

    def _send(self, code: int, body: bytes, ctype: str = "application/json; charset=utf-8",
              extra: Optional[Dict[str, str]] = None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in _SECURITY_HEADERS.items():
            self.send_header(k, v)
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, obj: Any, code: int = 200, extra: Optional[Dict[str, str]] = None):
        data = json.dumps(obj, ensure_ascii=False, default=_json_default).encode("utf-8")
        self._send(code, data, extra=extra)

    def _err(self, msg: str, code: int = 400, extra: Optional[Dict[str, str]] = None):
        self._json({"ok": False, "error": msg}, code, extra)

    def _auth_ok(self, path: str) -> bool:
        """团队模式用账号会话；单机版完全不需要登录。"""
        self.user = None
        if _single_user():
            self.user = _local_user()
            return True
        team = _team_enabled()
        public = (path in ("/", "/index.html") or path.startswith("/static/")
                  or path.startswith("/invite/")
                  or path in ("/api/login", "/api/team/status",
                              "/api/team/accept", "/api/team/enable"))
        if public:
            return True
        if path in ("/api/quit", "/api/ui/show") and self._is_local_client():
            return True          # 托盘/第二实例必须能在本机无会话执行
        if team:
            tok = _request_token(self.headers, self.path)
            user = store.user_by_session(team_mod.token_hash(tok)) if tok else None
            if user:
                self.user = user
                return True
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if 0 < n <= 8 * 1024 * 1024:
                    self.rfile.read(n)
            except Exception:
                pass
            self.close_connection = True
            self._err("需要登录", 401, extra={"Connection": "close"})
            return False
        if not _AUTH_PASSWORD:
            return True
        tok = _request_token(self.headers, self.path)
        if tok in _TOKENS:
            return True
        # 401 之前必须把请求体读掉并断开连接：HTTP/1.1 keep-alive 下
        # 残留的 body 会被当成下一个请求行，前端只会收到莫名其妙的 400
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if 0 < n <= 8 * 1024 * 1024:
                self.rfile.read(n)
        except Exception:
            pass
        self.close_connection = True
        self._err("需要登录", 401, extra={"Connection": "close"})
        return False

    def _body(self) -> Dict[str, Any]:
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0:
                return {}
            raw = self.rfile.read(n)
            return json.loads(raw.decode("utf-8"))
        except Exception:
            return {}

    # ------------------------------------------------------------ 路由
    def do_GET(self):
        try:
            if not self._host_ok():
                return self._err("forbidden host", 403)
            if not self._auth_ok(urllib.parse.urlparse(self.path).path):
                return
            self._route_get()
        except Exception as exc:
            traceback.print_exc()
            self._err(f"{exc}", 500)

    def do_POST(self):
        try:
            if not self._host_ok():
                self.close_connection = True
                return self._err("forbidden host", 403)
            if not self._origin_ok():
                self.close_connection = True
                return self._err("forbidden origin", 403)
            if not self._auth_ok(urllib.parse.urlparse(self.path).path):
                return
            self._route_post()
        except Exception as exc:
            traceback.print_exc()
            self._err(f"{exc}", 500)

    def do_PATCH(self):
        self.do_POST()

    def do_DELETE(self):
        try:
            if not self._host_ok():
                return self._err("forbidden host", 403)
            if not self._origin_ok():
                return self._err("forbidden origin", 403)
            path = urllib.parse.urlparse(self.path).path
            if not self._auth_ok(path):
                return
            m = re.match(r"^/api/projects/([\w-]+)$", path)
            if m:
                pid = m.group(1)
                if not _can_access_project(pid, getattr(self, "user", None)):
                    return self._err("没有权限", 403)
                # 先叫停后台任务再删，否则线程醒过来还会往库里写回字幕
                try:
                    pipeline.cancel(pid)
                except Exception:
                    pass
                store.delete_project(pid)
                # 连磁盘上的项目文件夹一起删掉，否则音频/预览/成片会一直堆着
                try:

                    from .common import PROJECTS_DIR
                    target = (PROJECTS_DIR / pid).resolve()
                    if target.exists() and PROJECTS_DIR.resolve() in target.parents:
                        shutil.rmtree(target, ignore_errors=True)
                except Exception:
                    pass
                return self._json({"ok": True})
            self._err("not found", 404)
        except Exception as exc:
            self._err(str(exc), 500)

    def do_HEAD(self):
        try:
            if not self._host_ok():
                return self._err("forbidden host", 403)
            if not self._auth_ok(urllib.parse.urlparse(self.path).path):
                return
            self._send(200, b"", "text/html; charset=utf-8")
        except Exception:
            pass

    def do_OPTIONS(self):
        try:
            if not self._host_ok():
                return self._err("forbidden host", 403)
            self._send(204, b"", "text/plain; charset=utf-8",
                       {"Allow": "GET, POST, DELETE, OPTIONS"})
        except Exception:
            pass

    # ------------------------------------------------------------ GET
    def _handle_upload(self, parsed):
        qs = urllib.parse.parse_qs(parsed.query)
        name = (qs.get("name") or ["video.mp4"])[0]
        safe = re.sub(r"[^\w.\- ()\u4e00-\u9fff]+", "_", name) or "video.mp4"
        if safe in (".", "..") or len(safe) > 180:
            return self._err("文件名不合法", 400)
        if Path(safe).suffix.lower() in _BLOCKED_PATH_EXTS:
            return self._err("不能上传可执行文件，请选择视频 / 音频 / 字幕文件", 400)
        n = int(self.headers.get("Content-Length") or 0)

        # 先看磁盘够不够，别等传完了才发现写不下
        try:
            free = shutil.disk_usage(str(DATA_DIR)).free
        except Exception:
            free = 0
        if n and free and n > free * 0.9:
            body = json.dumps({
                "ok": False,
                "error": f"磁盘空间不足：要写入 {n / 1024 ** 3:.1f} GB，"
                         f"数据目录只剩 {free / 1024 ** 3:.1f} GB",
            }, ensure_ascii=False).encode("utf-8")
            self.send_response(413)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            for k, v in _SECURITY_HEADERS.items():
                self.send_header(k, v)
            self.end_headers()
            try:
                self.wfile.write(body)
            except Exception:
                pass
            return

        upload_dir = DATA_DIR / "uploads"
        upload_dir.mkdir(parents=True, exist_ok=True)
        dest = upload_dir / safe
        # 独占创建：同名文件（尤其是同一秒内重复拖入）绝不能互相覆盖写坏
        handle = None
        for _ in range(5):
            try:
                handle = open(dest, "xb")
                break
            except FileExistsError:
                dest = upload_dir / (f"{dest.stem}-{int(time.time())}-"
                                     f"{secrets.token_hex(3)}{dest.suffix}")
        if handle is None:
            return self._err("上传失败：同名文件太多，请改个名字再试", 500)
        remaining = n
        try:
            with handle as f:
                while remaining > 0:
                    chunk = self.rfile.read(min(1 << 20, remaining))
                    if not chunk:
                        break
                    f.write(chunk)
                    remaining -= len(chunk)
        except OSError as exc:
            dest.unlink(missing_ok=True)
            return self._err(f"写入失败：{exc}", 500)
        if remaining > 0:
            # 客户端提前断开 / 没传完，别留半成品
            dest.unlink(missing_ok=True)
            return self._err("上传被中断，文件不完整，请重试。", 400)
        self._json({"ok": True, "path": str(dest)})

    def _route_get(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path == "/api/team/status":
            users = store.count_users()
            mode = _team_enabled()
            if not mode:
                user = _local_user()
                return self._json({
                    "ok": True, "team_mode": False, "needs_setup": False,
                    "can_enable": False,
                    "user": team_mod.public_user(user),
                    "roles": [{"key": k, **v} for k, v in team_mod.ROLES.items()],
                })
            tok = _request_token(self.headers, self.path)
            user = store.user_by_session(team_mod.token_hash(tok)) if (mode and tok) else None
            return self._json({
                "ok": True,
                "team_mode": mode,
                "needs_setup": mode and users == 0,
                "can_enable": users == 0,
                "user": team_mod.public_user(user) if user else None,
                "roles": [{"key": k, **v} for k, v in team_mod.ROLES.items()],
            })

        if path == "/api/live/devices":
            if not _single_user():
                return self._err("实时字幕只在单机版可用", 403)
            try:
                mode = str((qs.get("mode") or ["system"])[0] or "system")
                return self._json({"ok": True, "devices": LIVE.devices(mode)})
            except Exception as exc:
                return self._err(str(exc), 500)

        if path == "/api/live/state":
            if not _single_user():
                return self._err("实时字幕只在单机版可用", 403)
            try:
                after = int((qs.get("after") or ["0"])[0] or 0)
            except Exception:
                after = 0
            return self._json(LIVE.state(after))

        if path == "/api/live/export":
            if not _single_user():
                return self._err("实时字幕只在单机版可用", 403)
            st = LIVE.state(0)
            caps = st.get("captions") or []
            fmt = str((qs.get("format") or ["srt"])[0] or "srt").lower()
            def _ts(sec: float) -> str:
                ms = int(round(sec * 1000))
                h, ms = divmod(ms, 3600000)
                m, ms = divmod(ms, 60000)
                s, ms = divmod(ms, 1000)
                return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"
            if fmt == "txt":
                lines = []
                for c in caps:
                    t = str(c.get("time") or "")
                    o = str(c.get("original") or "")
                    tr = str(c.get("translated") or "")
                    lines.append(f"[{t}] {o}")
                    if tr:
                        lines.append(tr)
                    lines.append("")
                body = "\n".join(lines).encode("utf-8")
                fname = "live-subtitles.txt"
                ctype = "text/plain; charset=utf-8"
            else:
                lines = []
                for i, c in enumerate(caps, 1):
                    start = (i - 1) * 2.5
                    end = start + 2.4
                    o = str(c.get("original") or "").strip()
                    tr = str(c.get("translated") or "").strip()
                    lines.append(str(i))
                    lines.append(f"{_ts(start)} --> {_ts(end)}")
                    if tr:
                        lines.append(tr)
                        if o and st.get("mode") == "translate" and st.get("bilingual"):
                            lines.append(o)
                    else:
                        lines.append(o)
                    lines.append("")
                body = "\n".join(lines).encode("utf-8")
                fname = "live-subtitles.srt"
                ctype = "application/x-subrip; charset=utf-8"
            return self._send(200, body, ctype, {"Content-Disposition": f'attachment; filename="{fname}"'})

        if path == "/api/team/members":
            if not team_mod.can_manage_team(getattr(self, "user", None)):
                return self._err("只有拥有者/管理员可以查看成员", 403)
            return self._json({"ok": True, "members": store.list_users(),
                               "roles": [{"key": k, **v} for k, v in team_mod.ROLES.items()]})

        if path == "/api/tts-preview.wav":
            p = DATA_DIR / "cache" / "tts_preview.wav"
            if not p.exists():
                return self._err("预览不存在", 404)
            return self._serve_file(p, "audio/wav")

        if path == "/api/gpu-pack":
            if not self._origin_ok() or not self._require_local():
                return
            from . import gpupack
            action = (qs.get("action") or [""])[0]
            if action == "install":
                gpupack.install()
            elif action == "cancel":
                gpupack.cancel()
            elif action == "remove":
                gpupack.remove()
            return self._json(gpupack.status())

        if path == "/api/uploads-stats":
            return self._json(uploads_stats())

        if path == "/api/queue":
            return self._json(pipeline.queue_snapshot())

        if path in ("/", "/index.html") or path.startswith("/invite/"):
            return self._serve_file(WEB_DIR / "index.html")
        if path.startswith("/static/"):
            rel = path[len("/static/"):]
            target = (WEB_DIR / rel).resolve()
            if WEB_DIR.resolve() not in target.parents and target != WEB_DIR.resolve():
                return self._err("forbidden", 403)
            return self._serve_file(target)

        if path == "/api/health":
            return self._json(self._health())
        if path == "/api/settings":
            if not self._require_local_or_admin():
                return
            s = load_settings()
            if _team_enabled() and not team_mod.is_admin(getattr(self, "user", None)):
                s = json.loads(json.dumps(s, ensure_ascii=False))
                for sec, keys in (("translate", ("api_key",)),
                                  ("assistant", ("api_key",)),
                                  ("vision", ("api_key",)),
                                  ("app", ("password",))):
                    node = s.get(sec) or {}
                    for k in keys:
                        if k in node:
                            node[k] = ""
            return self._json(s)
        if path == "/api/download":
            from . import dl
            return self._json(dl.status())

        m = __import__("re").match(r"^/api/projects/([\w-]+)/semantic$", path)
        if m:
            pid = m.group(1)
            if not store.get_project(pid):
                return self._err("项目不存在", 404)
            if not _can_access_project(pid, getattr(self, "user", None)):
                return self._err("没有权限", 403)
            f = pipeline.project_dir(pid) / "semantic_original.json"
            if not f.exists():
                return self._json({"ok": True, "has_backup": False})
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                cues = data.get("cues") or []
            except Exception:
                cues = []
            return self._json({"ok": True, "has_backup": bool(cues),
                               "original_count": len(cues),
                               "current_count": len(store.get_segments(pid))})

        if path == "/api/update":
            from . import update
            return self._json(update.status())

        if path == "/api/tts":
            from .tts import tts_ready, zipvoice_ready
            return self._json({"vits_ready": tts_ready(),
                               "zipvoice_ready": zipvoice_ready(),
                               "job": TTS_JOB})

        if path == "/api/mcp":
            from .common import BASE_DIR

            exe = BASE_DIR / "SubStudio-mcp.exe"
            return self._json({
                "path": str(exe),
                "exists": exe.exists(),
                "config": {"mcpServers": {"substudio": {
                    "command": str(exe), "args": []}}},
            })

        if path == "/api/models":
            from . import diarize as _diar
            from . import moss_pack as _moss
            from .asr_ext import punct_ready as _punct_ready, ready as _ext_ready
            from .asr_sense import sense_ready as _sv_ready

            engines = [
                {"key": "sensevoice", "label": "SenseVoice（中/日/韩/粤）",
                 "mb": 228, "ready": _sv_ready()},
                {"key": "fireredasr2", "label": "FireRedASR2（中/英，最准）",
                 "mb": 1177, "ready": _ext_ready("fireredasr2")},
                {"key": "dolphin", "label": "Dolphin（多语种/方言）",
                 "mb": 100, "ready": _ext_ready("dolphin")},
                {"key": "punct", "label": "标点模型（FireRed/Dolphin 用）",
                 "mb": 281, "ready": _punct_ready()},
                {"key": "diar", "label": "说话人分离模型",
                 "mb": 43, "ready": _diar.ready()},
                {"key": "moss", "label": "MOSS 0.9B（中/英 + 说话人分离）",
                 "mb": _moss.MODEL_MB, "ready": _moss.ready()},
            ]
            return self._json({
                "current": load_settings()["asr"]["model"],
                "models": [
                    {"key": k, "label": v["label"], "mb": v["mb"], "ready": is_ready(k)}
                    for k, v in MODELS.items()
                ],
                "engines": engines,
                "jobs": MODEL_JOBS,
            })

        if path == "/api/inpaint":
            from . import inpaint as _inp, ortpack as _ort
            return self._json({"ready": _inp.is_ready(), "job": _inp.JOB,
                               "mb": _inp.MODEL_MB, "device": _inp.device_label(),
                               "pack": _ort.status()})

        if path == "/api/inpaint/pack":
            from . import ortpack as _ort
            return self._json(_ort.status())

        if path == "/api/formats":
            return self._json({"extensions": SUPPORTED_EXTS})

        if path == "/api/fonts":
            return self._json({"fonts": list_system_fonts()})
        if path == "/api/browse":
            if not self._require_local():
                return
            target = (qs.get("path") or [""])[0].strip()
            return self._json(_browse_dir(target))

        if path == "/api/skills":
            kind = (qs.get("kind") or [""])[0]
            return self._json({"skills": store.list_skills(kind)})

        if path == "/api/collections":
            cols = [c for c in store.list_collections()
                    if not (c.get("options") or {}).get("demo")]
            settings = load_settings()
            user = getattr(self, "user", None)
            uid = str((user or {}).get("id") or "")
            out = []
            for c in cols:
                vids = store.list_videos(c["id"])
                if not _single_user():
                    vids = [v for v in vids if str(v.get("created_by") or "") == uid
                            or store.can_access_project(v["id"], uid)]
                if not vids:
                    continue
                c["count"] = len(vids)
                e = estimator.estimate_collection(vids, settings, c.get("options"))
                c["estimate"] = e
                c["estimate_text"] = estimator.fmt(e["total"])
                c["remain_text"] = estimator.fmt(e["remaining"])
                out.append(c)
            return self._json({"collections": out})

        m = re.match(r"^/api/collections/([\w-]+)$", path)
        if m:
            cid = m.group(1)
            coll = store.get_collection(cid)
            if not coll:
                return self._err("项目不存在", 404)
            vids = store.list_videos(cid)
            user = getattr(self, "user", None)
            uid = str((user or {}).get("id") or "")
            if not _single_user():
                vids = [v for v in vids if str(v.get("created_by") or "") == uid
                        or store.can_access_project(v["id"], uid)]
            if not vids:
                return self._err("没有可访问的视频", 403)
            settings = load_settings()
            for v in vids:
                v.update(_strip_layout_heavy(v))
                outp = str(v.get("out_path") or "").strip()
                v["exported"] = bool(outp and Path(outp).exists())
                e = estimator.estimate(v, settings, coll.get("options"))
                v["estimate"] = e
                v["estimate_text"] = estimator.fmt(e["total"])
            e = estimator.estimate_collection(vids, settings, coll.get("options"))
            return self._json({"collection": coll, "videos": vids, "estimate": e,
                               "estimate_text": estimator.fmt(e["total"]),
                               "remain_text": estimator.fmt(e["remaining"]),
                               "queue": pipeline.queue_snapshot()})

        if path == "/api/projects":
            user = getattr(self, "user", None)
            return self._json({"projects": [_slim_project(p) for p in
                                            store.list_projects_for(
                                                str((user or {}).get("id") or ""),
                                                _single_user())]})

        m = re.match(r"^/api/projects/([\w-]+)/status$", path)
        if m:
            pid = m.group(1)
            proj = store.get_project(pid)
            if not proj:
                return self._err("项目不存在", 404)
            if not _can_access_project(pid, getattr(self, "user", None)):
                return self._err("没有访问这个项目的权限", 403)
            data = _slim_project(proj)
            data["video_path"] = proj.get("video_path")   # 进度页要显示
            data["options"] = proj.get("options") or {}    # 「改设置后重试」要用
            return self._json({"ok": True, "project": data,
                               "stats": store.stats(pid),
                               "live": pipeline.RUNNING.get(pid) or {}})

        m = re.match(r"^/api/projects/([\w-]+)$", path)
        if m:
            if not store.get_project(m.group(1)):
                return self._err("项目不存在", 404)
            if not _can_access_project(m.group(1), getattr(self, "user", None)):
                return self._err("没有访问这个项目的权限", 403)
            return self._json(self._project_payload(m.group(1)))

        m = re.match(r"^/api/projects/([\w-]+)/members$", path)
        if m:
            pid = m.group(1)
            proj = store.get_project(pid)
            if not proj:
                return self._err("项目不存在", 404)
            if not _can_access_project(pid, getattr(self, "user", None)):
                return self._err("没有访问这个项目的权限", 403)
            return self._json({"ok": True, "members": store.project_members(pid),
                               "can_manage": _can_manage_project(
                                   pid, proj, getattr(self, "user", None))})

        m = re.match(r"^/api/projects/([\w-]+)/vision/frames/([\w.\-]+)$", path)
        if m:
            from . import pipeline as _pipe
            name = m.group(2)
            if not name.lower().endswith((".jpg", ".jpeg")):
                return self._err("文件不存在", 404)
            fp = _pipe.project_dir(m.group(1)) / "vision" / "frames" / name
            if not fp.exists():
                return self._err("文件不存在", 404)
            return self._serve_file(fp, "image/jpeg")

        m = re.match(r"^/api/projects/([\w-]+)/video$", path)
        if m:
            proj = store.get_project(m.group(1))
            if not proj:
                return self._err("项目不存在", 404)
            if not _can_access_project(m.group(1), getattr(self, "user", None)):
                return self._err("没有访问这个视频的权限", 403)
            if (qs.get("preview") or [""])[0] == "1":
                pv = (proj.get("layout") or {}).get("preview_path")
                if pv and Path(pv).exists():
                    return self._serve_video(Path(pv))
                return self._err("预览版还没生成", 404)
            return self._serve_video(Path(proj["video_path"]))

        m = re.match(r"^/api/projects/([\w-]+)/download$", path)
        if m:
            proj = store.get_project(m.group(1))
            if not proj:
                return self._err("项目不存在", 404)
            if not _can_access_project(m.group(1), getattr(self, "user", None)):
                return self._err("没有下载权限", 403)
            lay = proj.get("layout") or {}
            kind = (qs.get("kind") or ["render"])[0]
            cand = {
                "render": proj.get("out_path"),
                "mux": lay.get("mux_path"),
                "dub": lay.get("dub_path"),
            }.get(kind)
            # 老版本把软字幕封装写进了 out_path，这里兜一下
            if kind == "mux" and not cand and \
                    str(proj.get("out_path") or "").lower().endswith(".mkv"):
                cand = proj.get("out_path")
            if not cand:
                return self._err("还没有这个文件", 404)
            target = Path(cand)
            if not target.exists():
                return self._err("文件已经不在了（可能被移动或删除）", 404)
            return self._serve_video(target, download=True)

        m = re.match(r"^/api/projects/([\w-]+)/glossary/export$", path)
        if m:
            pid = m.group(1)
            if not _can_access_project(pid, getattr(self, "user", None)):
                return self._err("没有权限", 403)
            proj = store.get_project(pid)
            if not proj:
                return self._err("项目不存在", 404)
            items = store.get_glossary(pid)
            text = glossary_mod.to_csv(items)
            name = f"{safe_filename(proj.get('name') or '项目')}-术语表.csv"
            tmp = DATA_DIR / "cache" / name
            tmp.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(text, encoding="utf-8")
            return self._serve_file(tmp, "text/csv; charset=utf-8", download=True)

        self._err("not found", 404)

    # ------------------------------------------------------------ POST
    def _route_post(self):
        global _AUTH_PASSWORD
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if _team_enabled() and getattr(self, "user", None):
            role = team_mod.role_of(self.user)
            if role == "viewer" and path not in ("/api/team/logout", "/api/team/profile",
                                                  "/api/team/password"):
                return self._err("查看者只能查看，不能修改", 403)
            if path == "/api/settings" and not team_mod.can_manage_settings(self.user):
                return self._err("只有拥有者/管理员可以修改设置", 403)
            if path in ("/api/projects", "/api/collections") and not team_mod.can_create_project(self.user):
                return self._err("当前角色不能新建项目", 403)
            if re.match(r"^/api/projects/[\w-]+/(delete|render|dub|mux)$", path) \
                    and not team_mod.can_render(self.user):
                return self._err("当前角色不能删除/渲染/配音", 403)
            if path.startswith("/api/models/download") and not team_mod.is_admin(self.user):
                return self._err("只有拥有者/管理员可以下载模型", 403)

        # 上传走原始字节流，不能按 JSON 读 body
        if path == "/api/upload":
            return self._handle_upload(parsed)

        body = self._body()

        if path == "/api/demo/tour":
            if not _single_user():
                return self._err("真实 UI 导览只在单机版可用", 403)
            try:
                return self._json({"ok": True, **_demo_create()})
            except Exception as exc:
                return self._err(f"演示项目创建失败：{exc}", 500)

        if path == "/api/demo/tour/cleanup":
            if not _single_user():
                return self._err("真实 UI 导览只在单机版可用", 403)
            _demo_cleanup()
            return self._json({"ok": True})

        if path == "/api/live/start":
            if not _single_user():
                return self._err("实时字幕只在单机版可用", 403)
            try:
                return self._json(LIVE.start(body or {}))
            except Exception as exc:
                return self._err(str(exc), 400)

        if path == "/api/live/stop":
            if not _single_user():
                return self._err("实时字幕只在单机版可用", 403)
            return self._json(LIVE.stop())

        if path == "/api/live/overlay":
            if not _single_user():
                return self._err("实时字幕只在单机版可用", 403)
            try:
                from .overlay import launch as launch_overlay
                ok = launch_overlay()
                return self._json({"ok": bool(ok)})
            except Exception as exc:
                return self._err(str(exc), 500)

        if path == "/api/login":
            if not self._login_allowed():
                return self._err("尝试次数过多，请 5 分钟后再试", 429)
            if _team_enabled():
                login = str(body.get("username") or body.get("email") or "").strip().lower()
                user = store.get_user_by_login(login)
                if not user or not team_mod.verify_password(str(body.get("password") or ""),
                                                            str(user.get("password_hash") or "")):
                    self._login_failed()
                    return self._err("用户名或密码错误", 401)
                tok = secrets.token_urlsafe(32)
                days = 30 if bool(body.get("remember", True)) else 1
                store.create_session(team_mod.token_hash(tok), user["id"], days)
                with _LOGIN_LOCK:
                    _LOGIN_FAILS.pop(self.client_address[0], None)
                return self._json({"ok": True, "auth": True, "token": tok,
                                   "user": team_mod.public_user(user)})
            if not _AUTH_PASSWORD:
                return self._json({"ok": True, "auth": False})
            if not secrets.compare_digest(str(body.get("password") or ""), _AUTH_PASSWORD):
                self._login_failed()
                return self._err("密码错误", 401)
            tok = secrets.token_urlsafe(32)
            _TOKENS.add(tok)
            with _LOGIN_LOCK:
                _LOGIN_FAILS.pop(self.client_address[0], None)
            return self._json({"ok": True, "auth": True, "token": tok})

        if path == "/api/team/enable":
            if not self._is_local_client():
                return self._err("首次初始化请在本机操作", 403)
            if store.count_users() > 0:
                return self._err("团队已经初始化", 409)
            email = str(body.get("email") or "").strip().lower()
            username = str(body.get("username") or "owner").strip().lower()
            name = str(body.get("name") or "").strip() or "拥有者"
            password = str(body.get("password") or "")
            if not username or len(password) < 6:
                return self._err("请填写用户名，密码至少 6 位")
            if not email:
                email = username + "@local"
            user = store.create_user(username, email, name,
                                     team_mod.hash_password(password), "owner")
            s = load_settings()
            s.setdefault("app", {})["team_mode"] = True
            save_settings(s)
            tok = secrets.token_urlsafe(32)
            store.create_session(team_mod.token_hash(tok), user["id"])
            return self._json({"ok": True, "token": tok,
                               "user": team_mod.public_user(user)})

        if path == "/api/team/accept":
            return self._err("账号列表已固定，不能新增账号；请让项目负责人把你加入项目", 403)

        if path == "/api/team/invite":
            return self._err("账号列表已固定，不能生成新账号邀请；请使用项目成员邀请", 403)

        if path == "/api/team/profile":
            if not getattr(self, "user", None):
                return self._err("需要登录", 401)
            name = str(body.get("name") or "").strip()
            if "name" in body and (not name or len(name) > 40):
                return self._err("昵称不能为空，最多 40 个字")
            email = str(body.get("email") or "").strip().lower()
            if "email" in body:
                if not email or "@" not in email or len(email) > 120:
                    return self._err("邮箱格式不正确")
                other = store.get_user_by_email(email)
                if other and other["id"] != self.user["id"]:
                    return self._err("这个邮箱已经被其他账号使用", 409)
            avatar = str(body.get("avatar") or "")
            if avatar:
                if len(avatar) > 400_000:
                    return self._err("头像太大，请换一张小于 300KB 的图片")
                if not re.match(r"^data:image/(png|jpeg|webp);base64,", avatar):
                    return self._err("头像只支持 PNG / JPEG / WebP")
                try:
                    raw = avatar.split(",", 1)[1]
                    base64.b64decode(raw + "===", validate=False)
                except Exception:
                    return self._err("头像数据不合法")
            fields = {}
            if "name" in body:
                fields["name"] = name
            if "email" in body:
                fields["email"] = email
            if "avatar" in body:
                fields["avatar"] = avatar
            if fields:
                store.update_user(self.user["id"], **fields)
            user = store.get_user(self.user["id"])
            return self._json({"ok": True, "user": team_mod.public_user(user)})

        if path == "/api/team/password":
            if not getattr(self, "user", None):
                return self._err("需要登录", 401)
            current = str(body.get("current") or "")
            new = str(body.get("new") or "")
            if len(new) < 8:
                return self._err("新密码至少 8 位")
            if not team_mod.verify_password(current, str(self.user.get("password_hash") or "")):
                return self._err("当前密码不正确", 403)
            if new == current:
                return self._err("新密码不能和当前密码相同")
            store.update_user(self.user["id"], password_hash=team_mod.hash_password(new))
            keep = team_mod.token_hash(_request_token(self.headers, self.path))
            store.delete_user_sessions(self.user["id"], keep)
            return self._json({"ok": True})

        if path == "/api/team/logout":
            tok = _request_token(self.headers, self.path)
            if tok:
                store.delete_session(team_mod.token_hash(tok))
            return self._json({"ok": True})

        if path == "/api/team/disable":
            if team_mod.role_of(getattr(self, "user", None)) != "owner":
                return self._err("只有拥有者可以关闭团队协作", 403)
            store.clear_team_accounts()
            s = load_settings()
            # _team_enabled() 的单一事实来源是 single_user；只把 team_mode
            # 设为 False 会让账号被清空后仍要求登录，owner 被完全锁死。
            app = s.setdefault("app", {})
            app["team_mode"] = False
            app["single_user"] = True
            save_settings(s)
            return self._json({"ok": True})

        m = re.match(r"^/api/team/member/([\w-]+)/password$", path)
        if m:
            if not team_mod.can_manage_team(getattr(self, "user", None)):
                return self._err("只有拥有者/管理员可以重置密码", 403)
            target = store.get_user(m.group(1))
            if not target:
                return self._err("成员不存在", 404)
            if target.get("role") == "owner":
                return self._err("不能重置拥有者密码", 403)
            if team_mod.role_of(self.user) == "admin" and target.get("role") != "user":
                return self._err("管理员只能重置普通用户密码，不能重置其他管理员", 403)
            new = str(body.get("password") or "")
            generated = False
            if not new:
                alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789"
                new = "".join(secrets.choice(alphabet) for _ in range(12))
                generated = True
            if len(new) < 8:
                return self._err("临时密码至少 8 位")
            store.update_user(target["id"], password_hash=team_mod.hash_password(new))
            store.delete_user_sessions(target["id"])
            return self._json({"ok": True, "password": new if generated else "",
                               "username": target.get("username")})

        m = re.match(r"^/api/team/member/([\w-]+)$", path)
        if m:
            if team_mod.role_of(getattr(self, "user", None)) != "owner":
                return self._err("只有拥有者可以调整账号角色", 403)
            target = store.get_user(m.group(1))
            if not target:
                return self._err("成员不存在", 404)
            if target.get("role") == "owner":
                return self._err("不能修改拥有者账号", 403)
            if body.get("delete"):
                return self._err("账号是固定的 500 个，不能删除", 403)
            role = str(body.get("role") or "")
            if role not in team_mod.ROLES or role == "owner":
                return self._err("角色不合法")
            store.update_user(target["id"], role=role)
            return self._json({"ok": True})

        if path == "/api/download/install":
            from . import dl
            force = bool((body or {}).get("force"))
            if dl.INSTALL.get("running"):
                return self._json({"ok": True, "already": True})
            def _run_install():
                try:
                    dl.install(force=force)
                except Exception:
                    pass
            threading.Thread(target=_run_install, daemon=True).start()
            return self._json({"ok": True})

        if path == "/api/download":
            from . import dl
            urls = (body or {}).get("urls") or []
            if isinstance(urls, str):
                urls = [urls]
            urls = [str(u).strip() for u in urls if str(u).strip()]
            urls = [u for u in urls if re.match(r"^https?://", u, re.I)]
            if not urls:
                return self._err("没有有效的视频链接（需要 http/https 开头）")
            quality = str((body or {}).get("quality") or "best")
            if quality not in ("best", "1080", "720", "audio"):
                quality = "best"
            cookies = str((body or {}).get("cookies") or "").strip()
            if cookies and not Path(cookies).expanduser().exists():
                return self._err(f"Cookie 文件不存在：{cookies}")
            dst_lang = str((body or {}).get("dst_lang") or "").strip()
            res = dl.start(urls, quality=quality, cookies=cookies,
                           dst_lang=dst_lang,
                           auto_project=bool((body or {}).get("auto_project", True)),
                           playlist=bool((body or {}).get("playlist")),
                           subs=bool((body or {}).get("subs", True)),
                           sub_langs=str((body or {}).get("sub_langs") or "auto"),
                           engine=str((body or {}).get("engine") or "auto"),
                           cookie_browser=str((body or {}).get("cookie_browser") or ""))
            return self._json({"ok": True, **res})

        if path == "/api/download/cancel":
            from . import dl
            ok = dl.cancel(str((body or {}).get("id") or ""))
            return self._json({"ok": ok})

        if path == "/api/download/retry":
            from . import dl
            ok = dl.retry(str((body or {}).get("id") or ""))
            return self._json({"ok": ok})

        if path == "/api/download/clear":
            from . import dl
            return self._json({"ok": True, "cleared": dl.clear_done()})

        if path == "/api/tts-download":
            from . import tts
            kind = "zipvoice" if str((body or {}).get("kind") or "").lower() == "zipvoice" else "vits"
            if (kind == "zipvoice" and tts.zipvoice_ready()) or (kind == "vits" and tts.tts_ready()):
                return self._json({"ok": True, "ready": True})
            if TTS_JOB.get("running"):
                return self._json({"ok": True, "already": True})
            def _run_tts():
                TTS_JOB.update(running=True, progress=0.0, message="准备下载", error="")
                try:
                    if kind == "zipvoice":
                        tts.download_zipvoice(
                            lambda f, m: TTS_JOB.update(progress=f, message=m))
                    else:
                        tts.download_tts_model(
                            lambda f, m: TTS_JOB.update(progress=f, message=m))
                    TTS_JOB.update(running=False, progress=1.0, message="下载完成")
                except Exception as exc:
                    TTS_JOB.update(running=False, error=str(exc)[:300], message="下载失败")
            threading.Thread(target=_run_tts, daemon=True).start()
            return self._json({"ok": True})

        if path == "/api/update/check":
            if not self._require_local():
                return
            from . import update
            try:
                return self._json(update.check(str((body or {}).get("url") or "")))
            except Exception as exc:
                return self._err(f"检查更新失败：{exc}")

        if path == "/api/update/download":
            if not self._require_local():
                return
            from . import update
            if update.JOB.get("running"):
                return self._json({"ok": True, "already": True})
            url = str((body or {}).get("url") or "")
            if not url:
                return self._err("缺少更新地址")
            if not re.match(r"^https?://", url, re.I):
                return self._err("更新地址只能是 http/https 链接")
            sha = str((body or {}).get("sha256") or "")
            threading.Thread(target=lambda: update.download(url, sha),
                             daemon=True).start()
            return self._json({"ok": True})

        if path == "/api/update/install":
            if not self._require_local():
                return
            from . import update
            try:
                update.install(str((body or {}).get("path") or ""))
                return self._json({"ok": True})
            except Exception as exc:
                return self._err(f"启动安装程序失败：{exc}")

        if path == "/api/assistant/chat":
            from .assistant import AssistantError, chat as assistant_chat
            project_id = str((body or {}).get("project_id") or "")
            if not project_id:
                return self._err("先打开一个项目再问 AI 助手")
            messages = (body or {}).get("messages") or []
            if not isinstance(messages, list):
                return self._err("messages 格式不对")
            try:
                return self._json(assistant_chat(project_id, messages,
                                                 (body or {}).get("selected_ids") or []))
            except AssistantError as exc:
                return self._err(str(exc))
            except Exception as exc:
                return self._err(f"AI 助手出错：{str(exc)[:300]}")

        if path == "/api/assistant/summary":
            from .assistant import AssistantError, summarize as assistant_summarize
            pid = str((body or {}).get("project_id") or "")
            if not pid:
                return self._err("先打开一个项目再总结")
            if not store.get_project(pid):
                return self._err("项目不存在", 404)
            try:
                r = assistant_summarize(pid, str((body or {}).get("style") or "brief"))
                return self._json({"ok": True, **r})
            except AssistantError as exc:
                return self._err(str(exc))
            except Exception as exc:
                return self._err(f"总结失败：{str(exc)[:300]}")

        if path == "/api/assistant/vision-summary":
            from . import vision
            pid = str((body or {}).get("project_id") or "")
            if not pid:
                return self._err("先打开一个项目再总结")
            if not store.get_project(pid):
                return self._err("项目不存在", 404)
            try:
                return self._json({"ok": True, **vision.summarize(
                    pid, str((body or {}).get("style") or "brief"))})
            except Exception as exc:
                return self._err(f"画面总结失败：{str(exc)[:400]}")

        if path == "/api/assistant/vision-analyze":
            from . import vision
            pid = str((body or {}).get("project_id") or "")
            if not pid:
                return self._err("先打开一个项目再分析")
            if not store.get_project(pid):
                return self._err("项目不存在", 404)
            try:
                at = float((body or {}).get("time") or 0)
                return self._json({"ok": True, **vision.analyze_at(pid, at)})
            except Exception as exc:
                return self._err(f"画面分析失败：{str(exc)[:400]}")

        if path == "/api/assistant/test":
            from .assistant import AssistantError, test as assistant_test
            cfg = (body or {}).get("assistant")
            if not isinstance(cfg, dict):
                cfg = body if isinstance(body, dict) else {}
            try:
                reply = assistant_test(cfg)
                return self._json({"ok": True, "reply": reply})
            except AssistantError as exc:
                return self._err(str(exc))
            except Exception as exc:
                return self._err(f"AI 助手接口测试失败：{str(exc)[:300]}")

        if path == "/api/translate-test":
            if not self._require_local():
                return
            cfg = (body or {}).get("translate")
            if not isinstance(cfg, dict):
                return self._err("参数格式不对：translate 应该是对象")
            provider = str(cfg.get("provider") or "").strip().lower()
            allowed = {"mymemory", "google_free", "microsoft_free",
                       "auto", "deepseek", "custom", "siliconflow", "bing", "free",
                       "openai", "ollama", "baidu", "youdao",
                       "tencent", "aliyun", "xfyun", "azure", "google",
                       "deepl", "mock", "doubao", "qwen", "gemini",
                       "deeplx"}
            if provider not in allowed:
                return self._err("未知翻译服务")
            try:
                from .translate import build_translator
                tr = build_translator(cfg)
                out = tr.translate([{"id": 1, "text": "Hello, this is a test.", "max": 80}],
                                   "en", "zh")
                text = str(out.get(1) or "").strip()
                if not text:
                    return self._err("接口没有返回译文：请检查 Key、权限或余额")
                return self._json({"ok": True, "text": text})
            except Exception as exc:
                return self._err(f"测试失败：{str(exc)[:300]}")

        if path == "/api/settings":
            if not self._require_local_or_admin():
                return
            body = body or {}
            app = body.get("app")
            if isinstance(app, dict):
                if app.get("host") is not None:
                    host = str(app.get("host") or "").strip()
                    if not valid_bind_host(host):
                        return self._err(
                            "监听地址无效：请填 127.0.0.1（只允许本机）、0.0.0.0（局域网）"
                            "或本机的具体 IP，不要带空格。")
                    if _single_user() and host not in ("127.0.0.1", "localhost", "::1"):
                        return self._err("单机版没有账号保护，只允许监听 127.0.0.1；局域网请使用团队版")
                    app["host"] = host      # 顺手去掉首尾空格，别存进去再炸一次
                if "port" in app:
                    try:
                        port = int(app.get("port") or 0)
                    except (TypeError, ValueError, OverflowError):
                        return self._err("端口要填数字")
                    if port != 0 and not (1024 <= port <= 65535):
                        return self._err("端口要在 1024–65535 之间（0 表示自动选）")
                    app["port"] = port
                if "max_parallel" in app:
                    try:
                        app["max_parallel"] = max(1, min(3, int(app.get("max_parallel") or 2)))
                    except (TypeError, ValueError):
                        return self._err("并行数量要填数字")
                if "staged" in app:
                    app["staged"] = bool(app.get("staged"))
            asr = body.get("asr")
            if isinstance(asr, dict):
                if asr.get("model") and str(asr["model"]) not in MODELS:
                    return self._err(f"未知的语音模型：{asr['model']}")
                if asr.get("device") and str(asr["device"]) not in ("auto", "cpu", "cuda"):
                    return self._err("识别设备只能是 auto / cpu / cuda")
                if asr.get("vad") and str(asr["vad"]) not in ("auto", "on", "off"):
                    return self._err("语音检测设置不合法")
                if "beam_size" in asr:
                    try:
                        asr["beam_size"] = max(1, min(10, int(asr.get("beam_size") or 5)))
                    except (TypeError, ValueError):
                        return self._err("beam 要填数字")
            tr = body.get("translate")
            if isinstance(tr, dict):
                providers = {"mymemory", "google_free", "microsoft_free",
                             "auto", "free", "google", "bing", "ollama", "openai", "deepseek",
                             "custom", "siliconflow", "mock", "baidu", "tencent", "aliyun",
                             "xfyun", "azure", "deepl", "doubao", "qwen",
                             "gemini", "deeplx", "external"}
                if tr.get("provider") and str(tr["provider"]).strip().lower() not in providers:
                    return self._err(f"未知的翻译接口：{tr['provider']}")
                if "concurrency" in tr:
                    try:
                        tr["concurrency"] = max(1, min(8, int(tr.get("concurrency") or 2)))
                    except (TypeError, ValueError):
                        return self._err("翻译并发要填数字")
                if "batch" in tr:
                    try:
                        tr["batch"] = max(1, min(32, int(tr.get("batch") or 8)))
                    except (TypeError, ValueError):
                        return self._err("每批条数要填数字")
                if "timeout" in tr:
                    try:
                        tr["timeout"] = max(5, min(600, int(tr.get("timeout") or 300)))
                    except (TypeError, ValueError):
                        return self._err("超时要填数字")
            saved = save_settings(body)
            # 密码改了要立刻生效：旧 token 全部作废，但保留当前会话，
            # 否则用户一保存设置就被自己踢下线。
            new_pw = str((saved.get("app") or {}).get("password") or "")
            if new_pw != _AUTH_PASSWORD:
                _AUTH_PASSWORD = new_pw
                cur_tok = self.headers.get("X-Auth-Token") or ""
                _TOKENS.clear()
                if cur_tok:
                    _TOKENS.add(cur_tok)
            return self._json(saved)

        if path == "/api/cleanup-uploads":
            if not self._require_local():
                return
            victims = _unused_uploads()
            orphans = _orphan_project_dirs()
            total = 0
            for f in victims:
                try:
                    total += f.stat().st_size
                except OSError:
                    pass
            orphan_bytes = sum(_dir_size(d) for d in orphans)
            if body.get("dry_run", True):
                return self._json({"ok": True, "dry_run": True,
                                   "count": len(victims), "bytes": total,
                                   "orphan_count": len(orphans),
                                   "orphan_bytes": orphan_bytes})
            freed = 0
            removed = 0
            for f in victims:
                try:
                    sz = f.stat().st_size
                    f.unlink()
                    freed += sz
                    removed += 1
                except OSError:
                    continue
            removed_dirs = 0
            for d in orphans:
                sz = _dir_size(d)
                shutil.rmtree(d, ignore_errors=True)
                if not d.exists():
                    freed += sz
                    removed_dirs += 1
            return self._json({"ok": True, "dry_run": False,
                               "count": removed, "bytes": freed,
                               "orphan_count": removed_dirs})

        if path == "/api/memory-clear":
            n = store.clear_memory()
            return self._json({"ok": True, "cleared": n})

        if path == "/api/tts-preview":
            import numpy as np
            import wave

            from .tts import (download_tts_model, download_zipvoice, get_engine,
                              tts_ready, zipvoice_ready)

            kind = "zipvoice" if str(body.get("kind") or "").lower() == "zipvoice" else "vits"
            sid = max(0, min(799, int(body.get("sid") or 0)))
            speed = max(0.5, min(2.0, float(body.get("speed") or 1.0)))
            text = str(body.get("text") or "你好，这是配音试听。")[:60]
            ref_audio = str(body.get("ref_audio") or "")
            ref_text = str(body.get("ref_text") or "")
            if kind == "zipvoice":
                if not zipvoice_ready():
                    return self._err("声音克隆模型还没下载：请先点「下载声音克隆模型」")
                if not ref_audio or not Path(ref_audio).exists():
                    return self._err("声音克隆需要先填参考音频路径（wav）")
            elif not tts_ready():
                return self._err("VITS 配音模型还没下载：请先点「下载配音模型」（约 144MB）")
            eng = get_engine(kind)
            audio = eng.synth(text, sid=sid, speed=speed,
                              ref_audio=ref_audio, ref_text=ref_text)
            p = DATA_DIR / "cache" / "tts_preview.wav"
            p.parent.mkdir(parents=True, exist_ok=True)
            pcm = np.clip(audio, -1.0, 1.0)
            with wave.open(str(p), "wb") as f:
                f.setnchannels(1)
                f.setsampwidth(2)
                f.setframerate(int(eng.sample_rate))
                f.writeframes((pcm * 32767).astype(np.int16).tobytes())
            return self._json({"ok": True, "url": "/api/tts-preview.wav"})

        if path == "/api/ui/show":
            cb = UI_SHOW
            ok = False
            try:
                if cb:
                    ok = bool(cb())
            except Exception:
                ok = False
            return self._json({"ok": ok})

        if path == "/api/quit":
            if not self._require_local():
                return
            busy = _busy_jobs()
            if busy and not bool((body or {}).get("force")):
                return self._err(f"还有 {busy} 个任务在运行，确定要退出吗？", 409)
            # 退出时正在跑的项目必须明确落成“失败”，下次打开不能显示还在处理。
            # 先取消 pipeline，再写失败状态，最后才 os._exit。
            try:
                pipeline.begin_exit()
                active = []
                for _p in store.list_projects(1000):
                    _st = str(_p.get("status") or "")
                    if _st in ("running", "queued", "translating", "rendering", "pausing", "paused"):
                        active.append(_p["id"])
                        try:
                            pipeline.cancel(_p["id"])
                        except Exception:
                            pass
                # 先让取消线程把“已取消/渲染已取消”等收尾状态写完，
                # 最后再统一覆盖成失败；否则退出后看起来像正常取消/完成。
                deadline = time.time() + 2.5
                while active and time.time() < deadline:
                    still = False
                    for _pid in active:
                        try:
                            _st = str((store.get_project(_pid) or {}).get("status") or "")
                            if _st in ("running", "queued", "translating", "rendering", "pausing", "paused"):
                                still = True
                                break
                        except Exception:
                            pass
                    if not still:
                        break
                    time.sleep(0.1)
                for _pid in active:
                    try:
                        store.update_project(
                            _pid, status="failed", stage="已退出", progress=0.0,
                            message="程序退出，任务已中断",
                            error="程序已退出，任务中断；可重新处理")
                    except Exception:
                        pass
            except Exception:
                pass
            self._json({"ok": True})
            # os._exit 不会走 main() 的 finally，实例文件要自己删，
            # 否则下次启动可能拿着一个已被别的程序占用的端口去开浏览器
            try:
                (DATA_DIR / "instance.json").unlink(missing_ok=True)
            except Exception:
                pass
            threading.Timer(0.2, lambda: os._exit(0)).start()
            return

        if path == "/api/open-data":
            if not self._require_local():
                return
            try:
                if sys.platform == "win32":
                    os.startfile(str(DATA_DIR))  # type: ignore[attr-defined]
            except Exception:
                pass
            return self._json({"ok": True})

        if path == "/api/check-path":
            if not self._require_local():
                return
            raw = str(body.get("path") or "").strip().strip('"').strip("'")
            if not raw:
                return self._err("请输入文件路径")
            p = os.path.expandvars(os.path.expanduser(raw))
            fp = Path(p)
            if not fp.exists():
                return self._err(f"找不到这个文件：{p}")
            if not fp.is_file():
                return self._err("这是个文件夹，请选择具体的视频文件")
            if fp.suffix.lower() in _BLOCKED_PATH_EXTS:
                return self._err("这不是视频 / 音频文件，不能作为项目输入")
            try:
                fp = fp.resolve()
            except Exception:
                pass
            return self._json({"ok": True, "path": str(fp), "name": fp.name,
                               "size": fp.stat().st_size})

        if path == "/api/pick-file":
            if not self._require_local():
                return
            from .dialogs import pick_video
            start_dir = str(body.get("dir") or load_settings()["app"].get("last_dir") or "")
            p, err = pick_video(start_dir)
            if p:
                save_settings({"app": {"last_dir": str(Path(p).parent)}})
            return self._json({"path": p, "error": err})

        if path == "/api/models/download":
            key = str(body.get("key") or "")
            engine_keys = ("sensevoice", "fireredasr2", "dolphin", "punct", "diar", "moss")
            if key not in MODELS and key not in engine_keys:
                return self._err("未知模型")
            if MODEL_JOBS.get(key, {}).get("running"):
                return self._json({"ok": True, "already": True})
            try:
                from . import diarize as _diar
                from . import moss_pack as _moss
                from .asr_ext import punct_ready as _pr, ready as _er
                from .asr_sense import sense_ready as _sr
                ready_now = (
                    is_ready(key) if key in MODELS else
                    _sr() if key == "sensevoice" else
                    _pr() if key == "punct" else
                    _diar.ready() if key == "diar" else
                    _moss.ready() if key == "moss" else _er(key)
                )
            except Exception:
                ready_now = False
            if ready_now:
                return self._json({"ok": True, "ready": True})

            def _run():
                cancel_evt = threading.Event()
                MODEL_CANCEL[key] = cancel_evt
                MODEL_JOBS[key] = {"running": True, "progress": 0.0,
                                   "message": "准备下载", "done": False, "error": None,
                                   "cancel_requested": False, "paused": False,
                                   "reason": ""}

                def cb(f, m):
                    if cancel_evt.is_set():
                        raise CancelledError()
                    MODEL_JOBS[key].update(progress=f, message=m)

                try:
                    if key in MODELS:
                        from .asr import download_model
                        download_model(key, cb)
                    elif key == "sensevoice":
                        from .asr_sense import download_sense_model
                        download_sense_model(cb)
                    elif key == "punct":
                        from .asr_ext import download_punct
                        download_punct(cb)
                    elif key == "diar":
                        from . import diarize
                        diarize.download(cb)
                    elif key == "moss":
                        from . import moss_pack
                        moss_pack.download(cb)
                    else:
                        from .asr_ext import download as _ext_download
                        _ext_download(key, cb)
                    MODEL_JOBS[key].update(running=False, done=True, progress=1.0, message="下载完成")
                except CancelledError:
                    j = MODEL_JOBS.get(key) or {}
                    if j.get("cancel_requested"):
                        _cleanup_model(key)
                        MODEL_JOBS[key].update(running=False, done=False, message="已取消，已清理下载内容",
                                               progress=0.0, paused=False)
                    else:
                        MODEL_JOBS[key].update(running=False, done=False, message="已中断，可继续下载",
                                               paused=True, cancel_requested=False)
                except Exception as exc:
                    j = MODEL_JOBS.get(key) or {}
                    if j.get("cancel_requested"):
                        _cleanup_model(key)
                        MODEL_JOBS[key].update(running=False, done=False, message="已取消，已清理下载内容",
                                               progress=0.0, paused=False)
                    elif cancel_evt.is_set():
                        # 这是“中断”不是“取消”：保留已下载部分，允许继续。
                        MODEL_JOBS[key].update(running=False, done=False, message="已中断，可继续下载",
                                               paused=True, cancel_requested=False)
                    else:
                        MODEL_JOBS[key].update(running=False, error=str(exc), message="下载失败")
            threading.Thread(target=_run, daemon=True).start()
            return self._json({"ok": True})

        if path == "/api/models/interrupt":
            key = str(body.get("key") or "")
            evt = MODEL_CANCEL.get(key)
            j = MODEL_JOBS.get(key) or {}
            if evt and j.get("running"):
                j.update(message="正在中断…", paused=False, cancel_requested=False)
                evt.set()
                return self._json({"ok": True, "interrupting": True})
            return self._json({"ok": True, "interrupting": False})

        if path == "/api/models/cancel":
            key = str(body.get("key") or "")
            reason = str(body.get("reason") or "").strip()
            cleanup = bool(body.get("cleanup", True))
            evt = MODEL_CANCEL.get(key)
            j = MODEL_JOBS.get(key) or {}
            if j.get("paused") and not j.get("running"):
                if not _model_ready_now(key):
                    _cleanup_model(key)
                MODEL_JOBS[key] = {"running": False, "done": False, "progress": 0.0,
                                   "message": "已取消，已清理下载内容", "error": None,
                                   "cancel_requested": True, "paused": False,
                                   "reason": reason}
                return self._json({"ok": True, "cancelling": False})
            if evt and (j.get("running") or j.get("paused")):
                j.update(message="正在取消…", cancel_requested=True,
                         paused=False, reason=reason)
                evt.set()
                return self._json({"ok": True, "cancelling": True})
            if cleanup:
                if not _model_ready_now(key):
                    _cleanup_model(key)
                MODEL_JOBS[key] = {"running": False, "done": False, "progress": 0.0,
                                   "message": "已取消，已清理下载内容", "error": None,
                                   "cancel_requested": True, "paused": False,
                                   "reason": reason}
            return self._json({"ok": True, "cancelling": False})

        if path == "/api/models/remove":
            key = str(body.get("key") or "")
            if key in MODELS:
                rel = f"models/fw-{key}"
            elif key in ("sensevoice", "fireredasr2", "dolphin", "punct", "diar", "moss"):
                rel = {"sensevoice": "models/sense-voice", "fireredasr2": "models/fireredasr2",
                       "dolphin": "models/dolphin", "punct": "models/punct",
                       "diar": "models/diar", "moss": "models/moss"}[key]
            else:
                return self._err("未知模型")
            if MODEL_JOBS.get(key, {}).get("running"):
                return self._err("这个模型正在下载，请先取消下载再卸载")
            target = (DATA_DIR / rel).resolve()
            models_root = (DATA_DIR / "models").resolve()
            if models_root not in target.parents:
                return self._err("模型路径不合法")
            try:
                if target.exists():
                    shutil.rmtree(target)
                MODEL_JOBS.pop(key, None)
                MODEL_CANCEL.pop(key, None)
                return self._json({"ok": True, "removed": True})
            except Exception as exc:
                return self._err(f"卸载失败（可能模型正在使用，重启软件后再试）：{exc}")

        if path == "/api/inpaint/download":
            from . import inpaint as _inp
            if _inp.is_ready():
                return self._json({"ok": True, "ready": True, "already": True})
            started = _inp.start_download_job()
            return self._json({"ok": True, "ready": False, "started": started})

        if path == "/api/inpaint/pack/download":
            from . import ortpack as _ort
            if _ort.ready():
                return self._json({"ok": True, "ready": True, "already": True})
            started = _ort.start_download_job()
            return self._json({"ok": True, "ready": False, "started": started})

        if path == "/api/queue":
            action = str(body.get("action") or "").lower()
            if action in ("pause", "resume"):
                pipeline.set_paused(action == "pause")
                return self._json({"ok": True, "queue": pipeline.queue_snapshot()})
            if action in ("move", "front"):
                pid = str(body.get("id") or "")
                raw_delta = body.get("delta")
                try:
                    if raw_delta is None:
                        delta = -999 if action == "front" else -1
                    else:
                        delta = int(raw_delta)
                except (TypeError, ValueError):
                    return self._err("delta 参数不合法")
                ok = pipeline.move_in_queue(pid, delta)
                return self._json({"ok": ok, "queue": pipeline.queue_snapshot()})
            return self._err("未知的队列操作")

        if path == "/api/skills/import":
            items = body.get("items") or []
            if not isinstance(items, list) or not items:
                return self._err("没有可导入的 Skill")
            added = updated = 0
            for it in items[:200]:
                if not isinstance(it, dict):
                    continue
                name = str(it.get("name") or "").strip()[:60]
                content = str(it.get("content") or "").strip()
                if not name or not content:
                    continue
                kind = "asr" if str(it.get("kind") or "").lower() == "asr" else "translate"
                existing = next((x for x in store.list_skills() if x["name"] == name), None)
                if existing:
                    store.update_skill(existing["id"], content=content, kind=kind)
                    updated += 1
                else:
                    store.create_skill(name, content, kind)
                    added += 1
            return self._json({"ok": True, "added": added, "updated": updated,
                               "skills": store.list_skills()})

        if path == "/api/skills":
            name = str(body.get("name") or "").strip()
            content = str(body.get("content") or "").strip()
            kind = str(body.get("kind") or "translate")
            if not name or not content:
                return self._err("名称和内容都要填")
            return self._json({"ok": True, "skill": store.create_skill(name, content, kind)})

        m = re.match(r"^/api/skills/([\w-]+)/(update|delete)$", path)
        if m:
            sid, op = m.group(1), m.group(2)
            if op == "delete":
                store.delete_skill(sid)
                return self._json({"ok": True})
            fields = {}
            if body.get("name"):
                fields["name"] = str(body["name"]).strip()[:60]
            if "content" in body:
                fields["content"] = str(body.get("content") or "")
            if body.get("kind"):
                fields["kind"] = "asr" if str(body["kind"]) == "asr" else "translate"
            store.update_skill(sid, **fields)
            return self._json({"ok": True, "skill": store.get_skill(sid)})

        if path == "/api/collections":
            name = str(body.get("name") or "").strip() or "新建项目"
            opts = body.get("options") if isinstance(body.get("options"), dict) else {}
            coll = store.create_collection(name, opts)
            return self._json({"ok": True, "collection": coll})

        m = re.match(r"^/api/collections/([\w-]+)/batch$", path)
        if m:
            cid = m.group(1)
            if not store.get_collection(cid):
                return self._err("项目不存在", 404)
            if not _can_access_collection(cid, getattr(self, "user", None)):
                return self._err("没有权限", 403)
            op = str(body.get("op") or "").strip()
            ids = body.get("ids")
            vids = store.list_videos(cid)
            if isinstance(ids, list) and ids:
                want = set(str(x) for x in ids)
                vids = [v for v in vids if v["id"] in want]
            started: List[str] = []
            skipped: List[Dict[str, str]] = []

            if op in ("pause", "resume"):
                evt = BATCH_PAUSE.setdefault(cid, threading.Event())
                if op == "pause":
                    evt.set()
                    pipeline.set_paused(True)
                else:
                    evt.clear()
                    pipeline.set_paused(False)
                return self._json({"ok": True, "paused": evt.is_set()})

            def _skip(v, reason: str) -> None:
                skipped.append({"id": str(v.get("id") or ""),
                                "name": str(v.get("name") or ""),
                                "reason": reason})
            if op == "cancel":
                for v in vids:
                    if v.get("status") in ("running", "queued", "rendering", "translating"):
                        try:
                            pipeline.cancel(v["id"])
                            started.append(v["id"])
                        except Exception:
                            pass
                return self._json({"ok": True, "started": started})

            if op == "retranslate":
                def _retrans(vid: str) -> None:
                    try:
                        store.update_project(vid, status="running", stage="翻译",
                                             progress=0.05, message="批量重新翻译", error=None)
                        r = pipeline.retranslate(
                            vid, None,
                            progress=lambda f, m: pipeline._progress(
                                vid, 0.05 + 0.9 * f, "翻译", m))
                        store.update_project(vid, status="review", progress=1.0,
                                             stage="待审核",
                                             message=(f"重译完成：更新 {r.get('updated', 0)} 条"
                              if r.get('updated') else "重译完成：没有需要更新的条目"),
                                             error=None)
                    except pipeline.CancelledError:
                        if not pipeline.is_exiting():
                            store.update_project(vid, status="cancelled", stage="已取消",
                                                 progress=0.0, message="已取消", error=None)
                    except Exception as exc:
                        log_error(f"批量重新翻译失败 pid={vid}", exc)
                        store.update_project(vid, status="review",
                                             error=f"翻译失败：{exc}")

                for v in vids:
                    if pipeline.is_busy(v["id"]) or str(v.get("status") or "") in (
                            "running", "queued", "translating", "rendering", "pausing", "paused"):
                        _skip(v, "正在处理中")
                        continue
                    if not int(v.get("seg_count") or 0):
                        _skip(v, "还没处理，没有字幕可重译")
                        continue
                    threading.Thread(target=_retrans, args=(v["id"],), daemon=True).start()
                    started.append(v["id"])
                return self._json({"ok": True, "started": started, "skipped": skipped})

            if op == "render":
                todo: List[str] = []
                for v in vids:
                    if pipeline.is_busy(v["id"]) or str(v.get("status") or "") in (
                            "running", "queued", "translating", "rendering", "pausing", "paused"):
                        _skip(v, "正在处理中")
                    elif not int(v.get("seg_count") or 0):
                        _skip(v, "还没处理，没有字幕，不能导出")
                    else:
                        todo.append(v["id"])
                if not todo:
                    return self._json({"ok": True, "started": [], "skipped": skipped})

                def _batch_render(ids: List[str]) -> None:
                    pause_evt = BATCH_PAUSE.setdefault(cid, threading.Event())
                    for vid in ids:
                        while pause_evt.is_set():
                            time.sleep(0.5)
                        try:
                            with _RENDER_LOCK:
                                if vid in _RENDERING:
                                    continue
                                _RENDERING.add(vid)
                            store.update_project(vid, status="rendering", stage="渲染中",
                                                 progress=0.02, message="批量生成视频", error=None)
                            pipeline.render(
                                vid,
                                progress=lambda f, m, _v=vid: pipeline._progress(_v, f, "渲染中", m))
                            store.update_project(vid, status="done", stage="已完成",
                                                 progress=1.0, message="渲染完成", error=None)
                        except pipeline.CancelledError:
                            if not pipeline.is_exiting():
                                store.update_project(vid, status="review", stage="已取消渲染",
                                                     progress=1.0, message="渲染已取消")
                        except Exception as exc:
                            msg = str(exc).strip() or "未知错误"
                            store.update_project(vid, status="review", stage="渲染失败",
                                                 progress=1.0, message="渲染失败",
                                                 error=f"渲染失败：{msg}")
                        finally:
                            with _RENDER_LOCK:
                                _RENDERING.discard(vid)

                threading.Thread(target=_batch_render, args=(todo,), daemon=True).start()
                return self._json({"ok": True, "started": todo, "skipped": skipped})

            if op == "regenerate":
                for v in vids:
                    if pipeline.is_busy(v["id"]) or str(v.get("status") or "") in (
                            "running", "queued", "translating", "rendering", "pausing", "paused"):
                        _skip(v, "正在处理中")
                        continue
                    try:
                        store.replace_segments(v["id"], [])
                        pdir = pipeline.project_dir(v["id"])
                        for old_f in (v.get("out_path"), v.get("ass_path"),
                                      pdir / "preview.mp4"):
                            if old_f:
                                try:
                                    Path(old_f).unlink(missing_ok=True)
                                except Exception:
                                    pass
                        store.update_project(v["id"], status="created", error=None,
                                             progress=0.0, stage="排队中",
                                             message="等待处理", out_path=None)
                        pipeline.enqueue(v["id"])
                        started.append(v["id"])
                    except Exception:
                        _skip(v, "提交失败")
                return self._json({"ok": True, "started": started, "skipped": skipped})

            return self._err("未知的批量操作")

        m = re.match(r"^/api/collections/([\w-]+)/(videos|run|update|delete)$", path)
        if m and m.group(2) in ("run", "update", "delete") and \
                not _can_access_collection(m.group(1), getattr(self, "user", None)):
            return self._err("没有权限", 403)
        if m and m.group(2) == "videos":
            if not self._require_local():
                return
            cid = m.group(1)
            coll = store.get_collection(cid)
            if not coll:
                return self._err("项目不存在", 404)
            paths = body.get("paths") or []
            folder = str(body.get("folder") or "").strip()
            if folder:
                if not Path(folder).is_dir():
                    return self._err("文件夹不存在")
                paths = list(paths) + _scan_folder(folder)
            if folder and not paths:
                # 文件夹里没有视频：不算错误，前端会把这个空项目删掉
                return self._json({"ok": True, "added": [], "failed": [], "empty": True})
            if not isinstance(paths, list) or not paths:
                return self._err("没有可添加的视频")
            added, failed = [], []
            for raw in paths[:500]:
                p = str(raw or "").strip()
                if not p or not Path(p).exists():
                    failed.append({"path": p, "error": "文件不存在"})
                    continue
                if Path(p).suffix.lower() not in VIDEO_EXTS:
                    continue
                try:
                    info = probe_media(p)
                except Exception as exc:
                    failed.append({"path": p, "error": f"无法读取：{exc}"})
                    continue
                if not info.get("width") and not info.get("has_audio"):
                    failed.append({"path": p, "error": "既没有画面也没有音轨"})
                    continue
                proj = store.create_project(
                    p, name="", collection_id=cid,
                    position=int(time.time() * 1000) % 1000000 + len(added),
                    src_lang=str(coll.get("options", {}).get("src_lang") or "auto"),
                    dst_lang=str(coll.get("options", {}).get("dst_lang") or "zh"),
                    duration=float(info.get("duration") or 0),
                    width=int(info.get("width") or 0), height=int(info.get("height") or 0),
                    fps=float(info.get("fps") or 0),
                    has_soft_subs=1 if info.get("subtitle_streams") else 0,
                    created_by=str(getattr(self, "user", None)["id"])
                    if getattr(self, "user", None) else "",
                    options={})
                if _team_enabled() and getattr(self, "user", None):
                    store.add_project_member(proj["id"], str(self.user["id"]), "pm")
                added.append(proj)
            return self._json({"ok": True, "added": added, "failed": failed})

        if m and m.group(2) == "run":
            cid = m.group(1)
            if not store.get_collection(cid):
                return self._err("项目不存在", 404)
            ids = body.get("ids")
            vids = store.list_videos(cid)
            active_status = ("running", "queued", "translating", "rendering", "pausing", "paused")
            if isinstance(ids, list) and ids:
                want = set(str(x) for x in ids)
                vids = [v for v in vids if v["id"] in want]
                # 显式点了某个视频的「重跑」：review/done 也允许重跑，
                # 但正在跑/排队中的不能再入队，否则会排成“跑完再跑一遍”。
                vids = [v for v in vids if v.get("status") not in active_status]
            else:
                # 「批量处理」：只处理还没完成的
                vids = [v for v in vids if v.get("status") not in
                        ("done", "review") + active_status]
            started = []
            for v in vids:
                try:
                    if pipeline.enqueue(v["id"]):
                        started.append(v["id"])
                except Exception:
                    pass
            return self._json({"ok": True, "started": started,
                               "queue": pipeline.queue_snapshot()})

        if m and m.group(2) == "update":
            cid = m.group(1)
            if not store.get_collection(cid):
                return self._err("项目不存在", 404)
            fields = {}
            if "name" in body:
                fields["name"] = str(body.get("name") or "未命名").strip()[:120]
            if isinstance(body.get("options"), dict):
                cur = (store.get_collection(cid) or {}).get("options") or {}
                cur.update(_sanitize_options(body["options"]))
                fields["options"] = cur
            store.update_collection(cid, **fields)
            return self._json({"ok": True, "collection": store.get_collection(cid)})

        if m and m.group(2) == "delete":
            cid = m.group(1)
            ids = store.delete_collection(cid)
            try:

                from .common import PROJECTS_DIR
                for pid in ids:
                    t = (PROJECTS_DIR / pid).resolve()
                    if t.exists() and PROJECTS_DIR.resolve() in t.parents:
                        shutil.rmtree(t, ignore_errors=True)
            except Exception:
                pass
            return self._json({"ok": True, "deleted": ids})

        if path == "/api/pick-folder":
            if not self._require_local():
                return
            from .dialogs import pick_folder
            start_dir = str(body.get("dir") or load_settings()["app"].get("last_dir") or "")
            p, err = pick_folder(start_dir)
            return self._json({"path": p, "error": err})

        if path == "/api/projects/batch":
            if not self._require_local():
                return
            paths = body.get("paths")
            opts = body.get("options") or {}
            if not isinstance(paths, list) or not paths:
                return self._err("请先选择要处理的文件")
            if not isinstance(opts, dict):
                return self._err("参数格式不对：options 应该是对象")
            coll = store.create_collection(
                str(body.get("name") or "批量项目"), _sanitize_options(opts))
            creator = getattr(self, "user", None)
            created: List[Dict[str, Any]] = []
            failed: List[Dict[str, str]] = []
            for raw in paths[:50]:
                p = str(raw or "").strip()
                if not p:
                    continue
                if not Path(p).exists():
                    failed.append({"path": p, "error": "文件不存在"})
                    continue
                try:
                    info = probe_media(p)
                except Exception as exc:
                    failed.append({"path": p, "error": f"无法读取：{exc}"})
                    continue
                if (not info.get("width") or not info.get("height")) and not info.get("has_audio"):
                    failed.append({"path": p, "error": "既没有画面也没有音轨"})
                    continue
                proj = store.create_project(
                    p, name="", collection_id=coll["id"],
                    src_lang=_norm_lang(opts.get("src_lang"), "auto"),
                    dst_lang=_norm_lang(opts.get("dst_lang"), "zh"),
                    created_by=str(creator["id"]) if creator else "",
                    options=opts)
                if _team_enabled() and creator:
                    store.add_project_member(proj["id"], str(creator["id"]), "pm")
                created.append(proj)
            return self._json({"ok": True, "created": created, "failed": failed,
                               "queue": pipeline.queue_snapshot()})

        if path == "/api/projects":
            if not self._require_local():
                return
            video = str(body.get("video_path") or "").strip()
            if not video or not Path(video).exists():
                return self._err("视频文件不存在")
            # 纯音频没有画面，做不了视频字幕，提前拦下来
            try:
                info = probe_media(video)
            except Exception as exc:
                return self._err(f"无法读取这个文件：{exc}")
            if (not info.get("width") or not info.get("height")) and not info.get("has_audio"):
                return self._err("这个文件既没有画面也没有音轨，无法处理。")
            opts = body.get("options") or {}
            if not isinstance(opts, dict):
                return self._err("参数格式不对：options 应该是对象")
            cid = str(body.get("collection_id") or "").strip()
            if not cid or not store.get_collection(cid):
                coll = store.create_collection(Path(video).stem or "新建项目",
                                               _sanitize_options(opts))
                cid = coll["id"]
            proj = store.create_project(
                video, name=str(body.get("name") or ""), collection_id=cid,
                src_lang=_norm_lang(opts.get("src_lang"), "auto"),
                dst_lang=_norm_lang(opts.get("dst_lang"), "zh"),
                options=opts, created_by=str((self.user or {}).get("id") or ""))
            if self.user:
                store.add_project_member(proj["id"], str(self.user["id"]), "pm")
            return self._json({"ok": True, "project": proj})

        m = re.match(r"^/api/projects/([\w-]+)/settings$", path)
        if m:
            pid = m.group(1)
            proj = store.get_project(pid)
            if not proj:
                return self._err("项目不存在", 404)
            if not _can_access_project(pid, getattr(self, "user", None)):
                return self._err("没有权限", 403)
            fields: Dict[str, Any] = {}
            if body.get("options") is not None and not isinstance(body.get("options"), dict):
                return self._err("设置格式不对：options 应该是对象")
            if isinstance(body.get("options"), dict):
                cur = dict(proj.get("options") or {})
                cur.update(_sanitize_options(body["options"]))
                fields["options"] = cur
            for k in ("name", "src_lang", "dst_lang"):
                if body.get(k):
                    fields[k] = str(body[k])
            if fields:
                store.update_project(pid, **fields)
            return self._json({"ok": True, "project": store.get_project(pid)})

        m = re.match(r"^/api/projects/([\w-]+)/segments/(save|delete)$", path)
        if m:
            pid, op = m.group(1), m.group(2)
            if not store.get_project(pid):
                return self._err("项目不存在", 404)
            if not _can_access_project(pid, getattr(self, "user", None)):
                return self._err("没有访问这个项目的权限", 403)
            if (store.project_role(pid, str((self.user or {}).get("id") or "")) == "viewer"):
                return self._err("项目查看者只能查看", 403)
            if op == "delete":
                try:
                    sid = int(body.get("id") or 0)
                except (TypeError, ValueError, OverflowError):
                    return self._err("字幕 id 参数不合法")
                if sid:
                    store.delete_segment(pid, sid)
                return self._json({"ok": True, "segments": store.get_segments(pid)})

            try:
                start = int(float(body.get("start_ms") or 0))
                end = int(float(body.get("end_ms") or 0))
            except (TypeError, ValueError, OverflowError):
                return self._err("字幕时间必须是数字")
            if end <= start:
                return self._err("结束时间要晚于开始时间")
            if end - start < 300:
                end = start + 500
            src = str(body.get("source") or "").strip()
            txt = str(body.get("final") or "").strip()
            if not src and not txt:
                return self._err("原文和译文至少填一个")
            style = body.get("style")
            if not isinstance(style, dict):
                style = None
            sid = body.get("id")
            if sid not in (None, "", 0):
                try:
                    sid = int(sid)
                except (TypeError, ValueError):
                    return self._err("字幕 id 参数不合法")
                old = store.get_segment(sid)
                # 必须校验归属：否则拿别的项目的 id 也能改到别人的字幕；
                # id 不存在时也不能悄悄当新增，否则用户的修改会「保存了但没了」
                if not old or old.get("project_id") != pid:
                    return self._err("这条字幕已经不在了（可能在别的窗口被删除），请刷新后重试", 404)
                if not src:
                    src = old.get("source") or ""
                fields = dict(start_ms=start, end_ms=end, source=src, final=txt, status="edited")
                if style is not None:
                    fields["style"] = style
                if "speaker" in body:
                    fields["speaker"] = str(body.get("speaker") or "").strip()
                if "track" in body:
                    fields["track"] = str(body.get("track") or "").strip()
                store.update_segment(sid, **fields)
            else:
                store.insert_segment(pid, start, end, src, txt, style=style,
                                     speaker=str(body.get("speaker") or "").strip(),
                                     track=str(body.get("track") or "").strip())
            # 翻译记忆：人工改过译文（且有原文）时存下来（全局，跨项目生效）
            if src and txt and bool(load_settings()["translate"].get("use_memory")):
                store.save_memory("", src, txt,
                                  str((store.get_project(pid) or {}).get("dst_lang") or ""))
            store.reindex(pid)
            segs = store.get_segments(pid)
            # 重新算一遍长度/语速标记
            sub_cfg = load_settings()["subtitle"]
            for s in segs:
                flags = pipeline._flags({"start_ms": s["start_ms"], "end_ms": s["end_ms"]},
                                        s["final"] or "", sub_cfg)
                if flags != (s.get("flags") or ""):
                    store.update_segment(s["id"], flags=flags)
            return self._json({"ok": True, "segments": store.get_segments(pid)})

        m = re.match(r"^/api/projects/([\w-]+)/glossary/import$", path)
        if m:
            pid = m.group(1)
            if not _can_access_project(pid, getattr(self, "user", None)):
                return self._err("没有权限", 403)
            if not store.get_project(pid):
                return self._err("项目不存在", 404)
            text = str(body.get("text") or "")
            if not text.strip():
                return self._err("文件是空的，或者读不出文字内容")
            items, errors = glossary_mod.parse_text(text)
            if not items:
                return self._err("没解析出任何条目：每行写「原文,译文」或「原文=译文」")
            mode = str(body.get("mode") or "merge").lower()
            # 导入预览（dry_run）：只解析、不入库；用户在弹窗里点「保存」才真正写入
            if bool(body.get("dry_run")):
                cur = store.get_glossary(pid)
                if mode == "replace":
                    glob = store.get_glossary("")
                    preview = list(glob) + list(items)
                else:
                    merged: Dict[str, str] = {}
                    for g in cur:
                        merged[str(g.get("src") or "")] = str(g.get("dst") or "")
                    for it in items:
                        merged[str(it.get("src") or "")] = str(it.get("dst") or "")
                    preview = [{"src": k, "dst": v} for k, v in merged.items() if k]
                return self._json({"ok": True, "dry_run": True, "parsed": len(items),
                                   "skipped": len(errors), "mode": mode,
                                   "sample_skipped": errors[:5],
                                   "glossary": preview})
            if mode == "replace":
                store.set_glossary(pid, items)
                stats = {"added": len(items), "updated": 0}
            else:
                stats = store.merge_glossary(pid, items)
            return self._json({"ok": True, "parsed": len(items), "skipped": len(errors),
                               "mode": mode, "sample_skipped": errors[:5],
                               **stats, "glossary": store.get_glossary(pid)})

        m = re.match(r"^/api/projects/([\w-]+)/members$", path)
        if m:
            pid = m.group(1)
            proj = store.get_project(pid)
            if not proj:
                return self._err("项目不存在", 404)
            if not _can_access_project(pid, getattr(self, "user", None)):
                return self._err("没有访问这个项目的权限", 403)
            if not _can_manage_project(pid, proj, getattr(self, "user", None)):
                return self._err("只有项目负责人/管理员可以管理成员", 403)
            if body.get("remove"):
                uid = str(body.get("user_id") or "")
                if uid and uid != str(proj.get("created_by") or ""):
                    store.remove_project_member(pid, uid)
                return self._json({"ok": True})
            login = str(body.get("username") or body.get("user") or "").strip().lower()
            target = store.get_user_by_login(login) if login else None
            if not target:
                return self._err("账号不存在；这 500 个账号是固定的，不能新增", 404)
            role = str(body.get("role") or "translator")
            if role not in ("pm", "translator", "proofreader", "reviewer", "viewer"):
                return self._err("项目角色不合法")
            store.add_project_member(pid, target["id"], role)
            return self._json({"ok": True, "member": {"username": target.get("username"),
                                                       "role": role}})

        m = re.match(r"^/api/projects/([\w-]+)/(\w[\w-]*)$", path)
        if not m:
            return self._err("not found", 404)
        pid, action = m.group(1), m.group(2)
        if not _can_access_project(pid, getattr(self, "user", None)):
            return self._err("没有访问这个项目的权限", 403)
        if (store.project_role(pid, str((self.user or {}).get("id") or "")) == "viewer"):
            return self._err("项目查看者只能查看", 403)
        if action == "delete":
            # 兼容 POST /delete（和 DELETE /api/projects/{id} 一样：连项目目录一起清掉）
            try:
                pipeline.cancel(pid)
            except Exception:
                pass
            store.delete_project(pid)
            try:
                import shutil as _sh

                from .common import PROJECTS_DIR as _PD
                target = (_PD / pid).resolve()
                if target.exists() and _PD.resolve() in target.parents:
                    _sh.rmtree(target, ignore_errors=True)
            except Exception:
                pass
            return self._json({"ok": True})
        proj = store.get_project(pid)
        if not proj:
            return self._err("项目不存在", 404)

        if action == "proxy":
            lay = proj.get("layout") or {}
            if lay.get("preview_ready") or lay.get("previewing"):
                return self._json({"ok": True, "already": True})

            # 先把 previewing 落库，前端才有稳定的状态可判断（否则会一直空转）
            lay["previewing"] = True
            lay.pop("preview_error", None)
            store.update_project(pid, layout=lay)

            def _run():
                try:
                    pipeline.make_preview(pid)
                except Exception as exc:
                    l2 = dict(store.get_project(pid).get("layout") or {})
                    l2.pop("previewing", None)
                    l2["preview_error"] = str(exc)[:200]
                    store.update_project(pid, layout=l2)
            threading.Thread(target=_run, daemon=True).start()
            return self._json({"ok": True})

        if action == "regenerate":
            opts = body.get("options") or {}
            if not isinstance(opts, dict):
                return self._err("参数格式不对：options 应该是对象")
            # 刚点取消时 worker 可能还在释放；短暂等它收尾，避免用户
            # 立刻点“重新生成”却得到 409。
            if pipeline.is_busy(pid) and str(proj.get("status") or "") == "cancelled":
                for _ in range(60):
                    if not pipeline.is_busy(pid):
                        break
                    time.sleep(0.1)
                proj = store.get_project(pid) or proj
            if pipeline.is_busy(pid) or str(proj.get("status") or "") in (
                    "running", "queued", "translating", "rendering", "pausing", "paused"):
                return self._err("这个项目正在处理中，等它结束（或先取消）再重新生成", 409)
            keep_source = bool(body.get("keep_source"))
            force = bool(body.get("force"))

            if keep_source:
                # 保留已识别/已校对的原文，只重跑翻译
                merged = {**(proj.get("options") or {}), **opts}
                merged["mode"] = "translate"
                store.update_project(
                    pid, options=merged, status="running", stage="翻译",
                    progress=0.05, message="重新翻译中", error=None,
                    src_lang=_norm_lang(merged.get("src_lang") or proj.get("src_lang"), "auto"),
                    dst_lang=_norm_lang(merged.get("dst_lang"), "zh"))

                def _retrans():
                    try:
                        r = pipeline.retranslate(
                            pid, None, force=force,
                            progress=lambda f, m: store.update_project(
                                pid, progress=0.05 + 0.9 * f, message=m))
                        store.update_project(
                            pid, status="review", progress=1.0, stage="待审核",
                            message=f"重译完成：更新 {r.get('updated', 0)} 条")
                    except Exception as exc:
                        store.update_project(pid, status="review",
                                             error=f"翻译失败：{exc}")
                threading.Thread(target=_retrans, daemon=True).start()
                return self._json({"ok": True, "kept_source": True})

            store.replace_segments(pid, [])
            # 清理上一次的成片/字幕/预览，避免换语言或换参数后旧文件残留占磁盘
            _pdir = pipeline.project_dir(pid)
            for _old in (proj.get("out_path"), proj.get("ass_path"), _pdir / "preview.mp4"):
                if _old:
                    try:
                        Path(_old).unlink(missing_ok=True)
                    except OSError:
                        pass
            store.update_project(
                pid, options=opts, status="created", progress=0.0, stage="准备",
                message="", error=None, band_top=None, band_bottom=None,
                out_path=None, ass_path=None, layout={}, _layout_replace=True,
                src_lang=_norm_lang(opts.get("src_lang"), "auto"),
                dst_lang=_norm_lang(opts.get("dst_lang"), "zh"))
            pipeline.enqueue(pid)
            return self._json({"ok": True, "project": store.get_project(pid)})

        if action == "clear-error":
            store.update_project(pid, error=None, message="", stage="待审核")
            return self._json({"ok": True})

        if action == "cancel":
            pipeline.cancel(pid)
            return self._json({"ok": True})

        if action == "pause":
            ok, msg = pipeline.pause_project(pid)
            if not ok:
                return self._err(msg, 409)
            return self._json({"ok": True, "message": msg,
                               "project": store.get_project(pid)})

        if action == "resume":
            ok, msg = pipeline.resume_project(pid)
            if not ok:
                return self._err(msg, 409)
            return self._json({"ok": True, "message": msg,
                               "project": store.get_project(pid)})

        if action == "import-subtitle":
            if not self._require_local():
                return
            raw_path = str(body.get("path") or "").strip()
            if not raw_path:
                return self._err("没有收到字幕文件")
            src = Path(raw_path)
            if not src.exists() or not src.is_file():
                return self._err("字幕文件不存在，请重新上传")
            if src.suffix.lower() not in (".srt", ".ass", ".ssa"):
                return self._err("只支持 .srt / .ass 字幕文件")
            mode = "replace" if str(body.get("mode") or "merge").lower() == "replace" else "merge"
            do_translate = bool(body.get("translate"))
            if do_translate and mode == "merge":
                return self._err("合并模式不支持自动翻译：请先合并，再手动重新翻译")
            if pipeline.is_busy(pid):
                return self._err("这个项目正在处理，等它结束或先取消再导入", 409)
            from . import subtitle as subtitle_mod
            try:
                parsed = subtitle_mod.parse_any(src)
            except Exception as exc:
                return self._err(f"字幕解析失败：{exc}")
            cues = []
            for c in parsed:
                text = str(c.get("source") or "").strip()
                st = int(c.get("start_ms") or 0)
                en = int(c.get("end_ms") or 0)
                if not text or en <= st:
                    continue
                cues.append({"start_ms": st, "end_ms": en, "source": text})
            if not cues:
                return self._err("这个字幕文件里没有解析出有效条目")
            cues.sort(key=lambda c: c["start_ms"])
            sub_cfg = load_settings()["subtitle"]
            for c in cues:
                c["mt"] = ""
                c["final"] = c["source"] if not do_translate else ""
                c["status"] = "machine" if not do_translate else "pending"
                c["flags"] = (pipeline._flags(
                    {"start_ms": c["start_ms"], "end_ms": c["end_ms"]},
                    c["final"] or "", sub_cfg) if not do_translate else "")
            if mode == "merge":
                # 合并时保留已有条目的译文/样式/状态，只补新条目
                existing = []
                for seg in store.get_segments(pid):
                    existing.append({
                        "start_ms": seg["start_ms"], "end_ms": seg["end_ms"],
                        "source": seg.get("source") or "",
                        "mt": seg.get("mt") or "", "final": seg.get("final") or "",
                        "status": seg.get("status") or "machine",
                        "flags": seg.get("flags") or "", "style": seg.get("style") or {},
                    })
                seen = {(c["start_ms"], c["end_ms"], c["source"]) for c in existing}
                for c in cues:
                    key = (c["start_ms"], c["end_ms"], c["source"])
                    if key not in seen:
                        existing.append(c)
                        seen.add(key)
                cues = sorted(existing, key=lambda c: c["start_ms"])
            for i, c in enumerate(cues):
                c["idx"] = i
            # 替换导入是不可逆的：先把旧字幕和版面信息落一份 JSON 备份，
            # 万一导错还能从项目目录里找回来。
            backup = ""
            if mode == "replace":
                old_segments = store.get_segments(pid)
                if old_segments:
                    try:
                        bdir = pipeline.project_dir(pid)
                        bdir.mkdir(parents=True, exist_ok=True)
                        bpath = bdir / f"segments_backup_{time.strftime('%Y%m%d-%H%M%S')}.json"
                        bpath.write_text(json.dumps({
                            "project": {"id": pid,
                                        "options": proj.get("options") or {},
                                        "layout": proj.get("layout") or {},
                                        "sub_mode": proj.get("sub_mode"),
                                        "band_top": proj.get("band_top"),
                                        "band_bottom": proj.get("band_bottom")},
                            "segments": old_segments,
                        }, ensure_ascii=False, indent=2), encoding="utf-8")
                        backup = str(bpath)
                    except Exception:
                        backup = ""
            store.replace_segments(pid, cues)
            opts = dict(proj.get("options") or {})
            layout = dict(proj.get("layout") or {})
            layout.update({"sub_mode": "none", "band_top": None, "band_bottom": None,
                           "soft_tracks": [], "text_tracks": [], "use_embedded": False,
                           "sub_imported": True, "sub_file": src.name})
            if do_translate:
                opts["mode"] = "translate"
                if body.get("dst_lang"):
                    opts["dst_lang"] = _norm_lang(body.get("dst_lang"), opts.get("dst_lang") or "zh")
                if body.get("src_lang"):
                    opts["src_lang"] = _norm_lang(body.get("src_lang"), opts.get("src_lang") or "auto")
                store.update_project(pid, options=opts, layout=layout, sub_mode="none",
                                     band_top=None, band_bottom=None, status="translating",
                                     progress=0.70, stage="等待翻译",
                                     message=f"已导入字幕 {len(cues)} 条，开始翻译")
                pipeline.enqueue_translate(pid)
            else:
                store.update_project(pid, options=opts, layout=layout, sub_mode="none",
                                     band_top=None, band_bottom=None, status="review",
                                     progress=1.0, stage="待审核",
                                     message=f"已导入字幕 {len(cues)} 条")
            return self._json({"ok": True, "count": len(cues), "backup": backup,
                               "segments": store.get_segments(pid)})

        if action == "semantic":
            f = pipeline.project_dir(pid) / "semantic_original.json"
            if not f.exists():
                return self._err("这个项目没有保存语义断句前的原稿；重新生成一次后再试")
            try:
                cues = json.loads(f.read_text(encoding="utf-8")).get("cues") or []
            except Exception:
                cues = []
            if not cues:
                return self._err("原稿为空，无法预览/恢复")
            act = str(body.get("action") or "preview")
            if act == "preview":
                proposed = pipeline._semantic_merge(pid, cues, load_settings(),
                                                    progress_cb=lambda f2, m: None)
                def _v(x):
                    return [{"start_ms": c.get("start_ms"), "end_ms": c.get("end_ms"),
                             "source": c.get("source") or ""} for c in x[:200]]
                return self._json({"ok": True, "same": proposed == cues,
                                   "original": _v(cues), "proposed": _v(proposed),
                                   "original_count": len(cues), "proposed_count": len(proposed)})
            if act not in ("apply", "restore"):
                return self._err("未知操作")
            target = cues if act == "restore" else pipeline._semantic_merge(
                pid, cues, load_settings(), progress_cb=lambda f2, m: None)
            transcribe = str((proj.get("options") or {}).get("mode") or "translate") == "transcribe"
            sub_cfg = load_settings()["subtitle"]
            out = []
            for c in target:
                src = str(c.get("source") or "")
                out.append({"start_ms": int(c.get("start_ms") or 0),
                            "end_ms": int(c.get("end_ms") or 0),
                            "source": src,
                            "final": src if transcribe else "",
                            "status": "machine" if transcribe else "pending",
                            "flags": (pipeline._flags(
                                {"start_ms": c.get("start_ms"), "end_ms": c.get("end_ms")},
                                src if transcribe else "", sub_cfg) if transcribe else "")})
            store.replace_segments(pid, out)
            store.update_project(pid, status="review", progress=1.0, stage="待审核",
                                 message=("已恢复语义断句前原稿" if act == "restore"
                                          else "已应用语义断句预览"))
            return self._json({"ok": True, "count": len(out),
                               "segments": store.get_segments(pid)})

        if action == "replace":
            find = str(body.get("find") or "")
            if not find:
                return self._err("查找内容不能为空")
            repl = str(body.get("replace") or "")
            field = "source" if str(body.get("field") or "final") == "source" else "final"
            use_re = bool(body.get("regex"))
            ids = body.get("ids")
            id_set = {int(x) for x in ids} if isinstance(ids, list) and ids else None
            skip_approved = bool(body.get("skip_approved", True))
            if use_re:
                try:
                    pattern = re.compile(find)
                except re.error as exc:
                    return self._err(f"正则表达式不合法：{exc}")
            def _repl(text: str) -> str:
                if use_re:
                    return pattern.sub(repl, text)
                return text.replace(find, repl)
            segs = store.get_segments(pid)
            updates = []
            for seg in segs:
                if id_set is not None and seg.get("id") not in id_set:
                    continue
                if skip_approved and seg.get("status") == "approved":
                    continue
                old = str(seg.get(field) or "")
                new = _repl(old)
                if new == old:
                    continue
                item = {"id": seg["id"], field: new, "status": "edited"}
                if field == "source" and str((proj.get("options") or {}).get("mode") or "") == "transcribe":
                    item["final"] = new
                updates.append(item)
            if updates:
                # 注意：bulk_update_segments 会 pop 掉 id，先记下来
                touched_ids = [u["id"] for u in updates]
                store.bulk_update_segments(pid, updates)
                sub_cfg = load_settings()["subtitle"]
                for sid in touched_ids:
                    seg = store.get_segment(sid)
                    if not seg:
                        continue
                    flags = pipeline._flags({"start_ms": seg["start_ms"], "end_ms": seg["end_ms"]},
                                            seg.get("final") or "", sub_cfg)
                    if flags != (seg.get("flags") or ""):
                        store.update_segment(sid, flags=flags)
            return self._json({"ok": True, "changed": len(updates),
                               "segments": store.get_segments(pid)})

        if action == "ai-review":
            ids = body.get("ids")
            if not isinstance(ids, list) or not ids:
                return self._err("没有选中条目")
            field = "source" if str(body.get("field") or "final") == "source" else "final"
            mode = "correct" if field == "source" else "polish"
            from .translate import build_translator
            tr = build_translator(load_settings().get("translate") or {})
            refine = getattr(tr, "refine", None)
            if not callable(refine):
                return self._err("当前翻译服务不支持 AI 校对：请换成 OpenAI 兼容 / Ollama / 豆包 / 千问 / Gemini")
            id_set = {int(x) for x in ids}
            segs = [seg for seg in store.get_segments(pid) if seg.get("id") in id_set]
            items = [{"id": seg["id"], "text": str(seg.get(field) or "")}
                     for seg in segs if str(seg.get(field) or "").strip()]
            if not items:
                return self._err("选中的条目没有可校对的文字")
            try:
                got = refine(items, mode)
            except Exception as exc:
                return self._err(f"AI 校对失败：{exc}")
            changes = []
            for seg in segs:
                old = str(seg.get(field) or "")
                new = str(got.get(seg["id"]) or "").strip()
                if new and new != old:
                    changes.append({"id": seg["id"], "field": field,
                                    "old": old, "new": new})
            return self._json({"ok": True, "changes": changes, "count": len(changes)})

        if action == "segments":
            updates = body.get("updates") or []
            transcribe = str((proj.get("options") or {}).get("mode") or "translate") == "transcribe"
            clean = []
            for u in updates:
                item = {k: v for k, v in u.items()
                        if k in ("id", "final", "source", "status", "note",
                                 "start_ms", "end_ms", "style", "speaker", "track")}
                if "id" not in item:
                    continue
                # 转录模式下原文就是字幕，改原文时同步更新终稿
                if transcribe and "source" in item and "final" not in item:
                    item["final"] = item["source"]
                clean.append(item)
            if clean:
                # 注意：bulk_update_segments 会 pop 掉 id，先取出来
                touched = [u["id"] for u in clean
                           if "final" in u or "source" in u
                           or "start_ms" in u or "end_ms" in u]
                final_touched = [u["id"] for u in clean if "final" in u]
                times_touched = any(("start_ms" in u or "end_ms" in u) for u in clean)
                store.bulk_update_segments(pid, clean)
                if times_touched:
                    store.reindex(pid)      # 改了时间轴就重排序号
                # 改了文本就重算“语速/过长”标记，否则表格上的警示是旧的
                if touched:
                    sub_cfg = pipeline._sub_cfg_for(store.get_project(pid) or {})
                    use_memory = bool(load_settings()["translate"].get("use_memory"))
                    for sid in touched:
                        seg = store.get_segment(sid)
                        if not seg:
                            continue
                        flags = pipeline._flags(
                            {"start_ms": seg["start_ms"], "end_ms": seg["end_ms"]},
                            seg.get("final") or "", sub_cfg)
                        if flags != (seg.get("flags") or ""):
                            store.update_segment(sid, flags=flags)
                        # 翻译记忆：人工改过译文（且有原文）时存下来，后续自动复用（全局，跨项目生效）
                        if sid in final_touched and use_memory and seg.get("source") and seg.get("final"):
                            store.save_memory("", seg["source"], seg["final"],
                                              str((store.get_project(pid) or {}).get("dst_lang") or ""))
            # 把最新字幕一起返回：前端改完一条就能刷新「异常」标记，不用整页重载
            return self._json({"ok": True, "stats": store.stats(pid),
                               "segments": store.get_segments(pid)})

        if action == "style-all":
            style = body.get("style")
            if not isinstance(style, dict):
                style = {}
            segs = store.get_segments(pid)
            if segs:
                store.bulk_update_segments(pid, [{"id": s["id"], "style": style} for s in segs])
            return self._json({"ok": True, "count": len(segs),
                               "cleared": not bool(style)})

        if action == "review":
            status = str(body.get("status") or "approved")
            only_ids = body.get("ids")
            wanted: Optional[set] = None
            if only_ids is not None:
                try:
                    wanted = {int(x) for x in only_ids}
                except (TypeError, ValueError):
                    return self._err("字幕 id 参数不合法", 400)
            segs = store.get_segments(pid)
            updates = []
            skipped = 0
            for s in segs:
                if wanted is not None and s["id"] not in wanted:
                    continue
                if body.get("only_flagged") and not s["flags"]:
                    continue
                if not (s["final"] or "").strip():
                    if wanted is None or s["id"] in wanted:
                        skipped += 1
                    continue
                updates.append({"id": s["id"], "status": status})
            if updates:
                store.bulk_update_segments(pid, updates)
            return self._json({"ok": True, "updated": len(updates), "skipped": skipped})

        if action == "retranslate":
            if pipeline.is_busy(pid) or str(proj.get("status") or "") in (
                    "running", "queued", "translating", "rendering", "pausing", "paused"):
                return self._err("这个项目正在处理中，等它结束（或先取消）再重新翻译", 409)
            ids = body.get("ids")
            if ids is not None:
                try:
                    ids = [int(x) for x in ids]
                except (TypeError, ValueError):
                    return self._err("字幕 id 参数不合法", 400)

            # 单条/少量：直接返回结果
            if ids is not None and len(ids) <= 2:
                result = pipeline.retranslate(pid, ids)
                # 重译成功就把旧的失败信息清掉，别让红字一直挂着
                store.update_project(pid, error=None)
                return self._json({"ok": True, **result, "segments": store.get_segments(pid)})

            # 大批量：丢到后台跑，前端轮询进度，避免长时间挂请求
            def _job():
                try:
                    store.update_project(pid, status="running", stage="翻译",
                                         progress=0.03, message="重新翻译中", error=None)
                    r = pipeline.retranslate(
                        pid, ids,
                        progress=lambda f, m: pipeline._progress(pid, 0.03 + 0.9 * f, "翻译", m))
                    store.update_project(pid, status="review", progress=1.0, stage="待审核",
                                         message=(f"重译完成：更新 {r.get('updated', 0)} 条"
                              if r.get('updated') else "重译完成：没有需要更新的条目"),
                                         error=None)
                except pipeline.CancelledError:
                    if not pipeline.is_exiting():
                        store.update_project(pid, status="cancelled", stage="已取消",
                                             progress=0.0, message="已取消", error=None)
                except Exception as exc:
                    log_error(f"重新翻译失败 pid={pid}", exc)
                    store.update_project(pid, status="review", progress=1.0, stage="翻译未完成",
                                         error=f"翻译失败：{exc}")
            threading.Thread(target=_job, daemon=True).start()
            return self._json({"ok": True, "background": True})

        if action in ("render", "dub", "mux") and pipeline.is_busy(pid):
            return self._err("这个项目正在处理中，等它结束再操作", 409)

        if action in ("render", "mux", "dub") and not store.get_segments(pid):
            return self._err("还没有字幕，无法生成视频：先把这个视频处理到「待审核」", 400)

        if action == "render":
            # 同一个项目同时只能有一个渲染任务，否则两个 ffmpeg 写同一个输出会损坏文件
            with _RENDER_LOCK:
                if pid in _RENDERING:
                    return self._json({"ok": True, "already": True})
                _RENDERING.add(pid)

            def _run():
                try:
                    store.update_project(pid, status="rendering", stage="渲染中",
                                         progress=0.02, message="准备渲染", error=None)
                    _t0 = time.time()
                    pipeline.render(
                        pid,
                        progress=lambda f, m: pipeline._progress(pid, f, "渲染中", m))
                    _cost = time.time() - _t0
                    try:
                        from . import estimator

                        proj2 = store.get_project(pid) or {}
                        tim = dict(proj2.get("timings") or {})
                        tim["render"] = round(_cost, 1)
                        store.update_project(pid, timings=tim)
                        est = estimator.estimate(proj2, load_settings(), {})
                        if _cost > 1 and float(est.get("render") or 0) > 0:
                            estimator.record("render", _cost, float(est["render"]))
                    except Exception:
                        pass
                    store.update_project(pid, status="done", stage="已完成",
                                         progress=1.0, message="渲染完成", error=None)
                except pipeline.CancelledError:
                    # 取消不算失败，退回审核页
                    if not pipeline.is_exiting():
                        store.update_project(pid, status="review", stage="已取消渲染",
                                             progress=1.0, message="渲染已取消", error=None)
                except Exception as exc:
                    msg = str(exc).strip() or "未知错误（可查看 data\\logs\\app.log）"
                    # 渲染失败也退回审核页，方便直接重试
                    store.update_project(pid, status="review", stage="渲染失败",
                                         progress=1.0, message="渲染失败",
                                         error=f"渲染失败：{msg}")
                finally:
                    with _RENDER_LOCK:
                        _RENDERING.discard(pid)
            threading.Thread(target=_run, daemon=True).start()
            return self._json({"ok": True})

        if action == "polish":
            ids = body.get("ids")
            if ids is None:
                sid_ = body.get("id")
                ids = [int(sid_)] if sid_ is not None else None
            if ids is not None:
                try:
                    ids = [int(x) for x in ids]
                except (TypeError, ValueError):
                    return self._err("字幕 id 参数不合法", 400)
            if ids is not None and len(ids) <= 2:
                r = pipeline.polish_batch(pid, ids, force=True)
                return self._json({"ok": True, **r, "segments": store.get_segments(pid)})

            def _job():
                try:
                    store.update_project(pid, status="running", stage="润色",
                                         progress=0.03, message="润色中", error=None)
                    r = pipeline.polish_batch(
                        pid, ids,
                        progress=lambda f, m: pipeline._progress(pid, 0.03 + 0.9 * f, "润色", m))
                    store.update_project(pid, status="review", progress=1.0, stage="待审核",
                                         message=f"润色完成：更新 {r.get('updated', 0)} 条", error=None)
                except Exception as exc:
                    store.update_project(pid, status="review", progress=1.0,
                                         error=f"润色失败：{exc}")
            threading.Thread(target=_job, daemon=True).start()
            return self._json({"ok": True, "background": True})

        if action == "mux":
            r = pipeline.mux_soft_subs(pid)
            return self._json({"ok": True, **r})

        if action == "dub":
            # 同一个项目只允许一个配音任务：两个线程会同时写 dub.wav / *.dub.mp4
            with _RENDER_LOCK:
                if pid in _DUBBING:
                    return self._json({"ok": True, "already": True})
                _DUBBING.add(pid)
            store.update_project(pid, status="rendering", stage="配音", progress=0.0, message="准备配音")

            _burn = bool(body.get("burn_subs", True))
            _bg = bool(body.get("keep_bg", False))

            def _run_dub():
                try:
                    pipeline.dub(pid, burn_subs=_burn, keep_bg=_bg)
                    store.update_project(pid, status="done", stage="配音完成",
                                         progress=1.0, message="配音完成", error=None)
                except pipeline.CancelledError:
                    if not pipeline.is_exiting():
                        store.update_project(pid, status="review", stage="配音已取消")
                except Exception as exc:
                    store.update_project(pid, status="failed", stage="配音失败",
                                         error=f"配音失败：{exc}")
                finally:
                    with _RENDER_LOCK:
                        _DUBBING.discard(pid)

            threading.Thread(target=_run_dub, daemon=True).start()
            return self._json({"ok": True})

        if action == "export":
            if not store.get_segments(pid):
                return self._err("还没有字幕可导出：先把视频处理完，或先做识别/翻译", 400)
            fmt = str(body.get("fmt") or "srt")
            if fmt == "xlsx":
                p = pipeline.export_xlsx(pid)
            else:
                p = pipeline.export_srt(pid, bool(body.get("bilingual")))
            return self._json({"ok": True, "path": str(p)})

        if action == "layout":
            layout = dict(proj.get("layout") or {})
            if body.get("band_top") is not None:
                try:
                    top = int(body["band_top"])
                except (TypeError, ValueError):
                    top = 0
                h = int(proj.get("height") or 0) or 720
                top = max(0, min(h - 2, top))
                bot = proj.get("band_bottom")
                bot = int(bot) if bot is not None else min(h, top + max(10, int(h * 0.06)))
                bot = max(top + 2, min(h, bot))
                layout["band_top"] = top
                layout["band_bottom"] = bot
                layout["band_orig_top"] = top
                layout["band_orig_bottom"] = bot
                layout["band_shift"] = 0
                layout["manual"] = True
                store.update_project(pid, band_top=top, band_bottom=bot, layout=layout)
            if body.get("band_shift") is not None:
                try:
                    want = int(body["band_shift"])
                except (TypeError, ValueError):
                    want = 0
                top = layout.get("band_orig_top", proj.get("band_top"))
                bot = layout.get("band_orig_bottom", proj.get("band_bottom"))
                h = int(proj.get("height") or 0) or 720
                if top is not None and bot is not None:
                    # 基于「原始检测位置 + 偏移」算，避免反复拖动时被边界钳制丢掉位置
                    ntop = max(0, min(h - 2, int(top) + want))
                    nbot = max(ntop + 2, min(h, int(bot) + want))
                    layout["band_top"] = ntop
                    layout["band_bottom"] = nbot
                    layout["band_shift"] = want
                    store.update_project(pid, band_top=ntop, band_bottom=nbot, layout=layout)
            if body.get("cn_shift") is not None:
                layout["cn_shift"] = int(body["cn_shift"])
                store.update_project(pid, layout=layout)
            if "erase_mode" in body:
                mode = str(body.get("erase_mode") or "fast").lower()
                layout["erase_mode"] = "ai" if mode == "ai" else "fast"
                store.update_project(pid, layout=layout)
            if "erase" in body:
                # 硬字幕擦除：OCR 读字模式也可能检测到原字幕区域，和 hard 一样处理
                want = bool(body.get("erase"))
                if want and (proj.get("sub_mode") not in ("hard", "ocr")
                             or proj.get("band_top") is None
                             or proj.get("band_bottom") is None):
                    return self._err("没有检测到画面里的原字幕区域，无法擦除", 400)
                layout["erase"] = want
                if want and str(body.get("erase_mode") or "").lower() == "ai":
                    layout["erase_mode"] = "ai"
                store.update_project(pid, layout=layout)
            if "tracks" in body:
                raw_tracks = body.get("tracks")
                if isinstance(raw_tracks, list):
                    tracks = []
                    for x in raw_tracks[:8]:
                        name = str(x or "").strip()[:12]
                        if name and name not in tracks:
                            tracks.append(name)
                    layout["tracks"] = tracks
                    store.update_project(pid, layout=layout)
            return self._json({"ok": True, "layout": layout})

        if action == "glossary":
            store.set_glossary(pid, body.get("items") or [])
            return self._json({"ok": True})

        if action == "open-folder":
            if not self._require_local():
                return
            p = pipeline.project_dir(pid)
            try:
                if sys.platform == "win32":
                    os.startfile(str(p))  # type: ignore[attr-defined]
            except Exception:
                pass
            return self._json({"ok": True})

        if action == "reveal":
            if not self._require_local():
                return
            target = body.get("path") or proj.get("out_path") or proj.get("video_path")
            try:
                if sys.platform == "win32":
                    subprocess.Popen(["explorer", "/select,", str(target)])
            except Exception:
                pass
            return self._json({"ok": True})

        if action == "models":
            key = str(body.get("key") or "")
            if key not in MODELS:
                return self._err("未知模型")
            from .asr import download_model
            def _dl():
                try:
                    download_model(key)
                except Exception:
                    pass
            threading.Thread(target=_dl, daemon=True).start()
            return self._json({"ok": True})

        self._err("not found", 404)

    # ------------------------------------------------------------ 数据
    def _health(self) -> Dict[str, Any]:
        ok, path = False, ""
        try:
            path = find_ffmpeg()
            ok = True
        except Exception:
            pass
        from .asr import cuda_runtime_ok
        from .common import register_runtime_dlls
        # 装了 GPU 加速包（data\runtime\cuda）后，判断前先把 DLL 目录注册进搜索路径
        register_runtime_dlls()
        return {
            "ok": True,
            "app": APP_NAME,
            "version": APP_VERSION,
            "ffmpeg": ok,
            "ffmpeg_path": path,
            "cuda": cuda_runtime_ok(),
            "data_dir": str(DATA_DIR),
            "models": [{"key": k, "ready": is_ready(k)} for k in MODELS],
        }

    def _project_payload(self, pid: str) -> Dict[str, Any]:
        proj = store.get_project(pid)
        if not proj:
            raise RuntimeError("项目不存在")
        proj = _strip_layout_heavy(proj)
        segs = store.get_segments(pid)
        live = pipeline.RUNNING.get(pid) or {}
        coll = store.get_collection(proj.get("collection_id") or "") or {}
        est = estimator.estimate(proj, load_settings(), coll.get("options"))
        return {
            "project": proj,
            "segments": segs,
            "stats": store.stats(pid),
            "live": live,
            "glossary": store.get_glossary(pid),
            "collection": {"id": coll.get("id"), "name": coll.get("name"),
                           "options": coll.get("options") or {}},
            "estimate": est,
            "estimate_text": estimator.fmt(est["total"]),
        }

    # ------------------------------------------------------------ 静态文件
    def _serve_file(self, path: Path, ctype: Optional[str] = None, download: bool = False):
        if not path.exists() or not path.is_file():
            return self._err("文件不存在", 404)
        data = path.read_bytes()
        ctype = ctype or mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        extra = {}
        if download:
            fn = urllib.parse.quote(path.name)
            extra["Content-Disposition"] = f"attachment; filename*=UTF-8''{fn}"
        self._send(200, data, ctype, extra)

    def _serve_video(self, path: Path, download: bool = False):
        if not path.exists():
            return self._err("视频不存在", 404)
        size = path.stat().st_size
        ctype = mimetypes.guess_type(str(path))[0] or "video/mp4"
        rng = self.headers.get("Range")
        start, end = 0, size - 1
        is_range = False
        if rng:
            m = re.match(r"bytes=(\d*)-(\d*)\s*$", rng.strip())
            if m and (m.group(1) or m.group(2)):
                is_range = True
                a, b = m.group(1), m.group(2)
                if not a:
                    # 后缀范围 bytes=-N：取最后 N 字节
                    n = int(b)
                    if n <= 0:
                        is_range = False
                    else:
                        start = max(0, size - n)
                        end = size - 1
                else:
                    start = int(a)
                    end = int(b) if b else (size - 1)
                    end = min(end, size - 1)
        if is_range and start >= size:
            self.send_response(416)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Range", f"bytes */{size}")
            self.send_header("Content-Length", "0")
            for k, v in _SECURITY_HEADERS.items():
                self.send_header(k, v)
            self.end_headers()
            return
        length = max(0, end - start + 1)
        self.send_response(206 if is_range else 200)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        if download:
            fn = urllib.parse.quote(path.name)
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{fn}")
        if is_range:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        for k, v in _SECURITY_HEADERS.items():
            self.send_header(k, v)
        self.end_headers()
        try:
            with open(path, "rb") as f:
                f.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = f.read(min(1 << 20, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass


class _ExclusiveHTTPServer(ThreadingHTTPServer):
    # Windows 上 HTTPServer 默认 allow_reuse_address=True，会让“端口已被
    # 别的程序占用”也静默绑定成功，随后请求全部被旧进程接收。
    allow_reuse_address = False


def serve(port: int = 0) -> ThreadingHTTPServer:
    store.init_db()
    global _AUTH_PASSWORD
    settings = load_settings()
    _AUTH_PASSWORD = str(settings["app"].get("password") or "")
    host = str(settings["app"].get("host") or "127.0.0.1").strip() or "127.0.0.1"
    httpd = _ExclusiveHTTPServer((host, port), Handler)
    httpd.daemon_threads = True
    return httpd


