# -*- coding: utf-8 -*-
"""公共基础设施：路径、配置、ffmpeg 定位、媒体探测。

这个模块不依赖任何第三方库（除了可选的 imageio_ffmpeg），
确保打包后的 exe 在任何机器上都能先跑起来。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

APP_NAME = "字幕工坊"
APP_VERSION = "1.27.11"


# ---------------------------------------------------------------- 路径
def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def _resource_dir() -> Path:
    """打包后静态资源所在目录（PyInstaller 解包目录）。"""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", _base_dir()))
    return Path(__file__).resolve().parent.parent


BASE_DIR = _base_dir()
RESOURCE_DIR = _resource_dir()
DATA_DIR = Path(os.environ.get("SUBSTUDIO_DATA", str(BASE_DIR / "data")))
PROJECTS_DIR = DATA_DIR / "projects"
MODELS_DIR = DATA_DIR / "models"
CACHE_DIR = DATA_DIR / "cache"
LOG_DIR = DATA_DIR / "logs"
SETTINGS_FILE = DATA_DIR / "settings.json"

for _d in (DATA_DIR, PROJECTS_DIR, MODELS_DIR, CACHE_DIR, LOG_DIR):
    _d.mkdir(parents=True, exist_ok=True)

# huggingface 的缓存放到程序目录，避免写入用户主目录
os.environ.setdefault("HF_HOME", str(CACHE_DIR / "hf"))
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")


# ---------------------------------------------------------------- 默认配置
DEFAULT_SETTINGS: Dict[str, Any] = {
    "asr": {
        "model": "large-v3-turbo",
        "device": "auto",
        "compute_type": "auto",
        "beam_size": 5,
        "vad": "auto",
        "engine": "auto",
        "auto_mode": "speed",
        "moss_python": "",
        "moss_runner": "",
        "moss_model": "",
        "moss_device": "auto",
        "moss_timeout": 3600,
        "correct": False,
        "recheck": True,
        "semantic": False,
        # 说话人模型约 43 MB；默认不自动下载，避免首次任务卡在模型下载。
        # 用户可在设置里开启后，从模型管理显式下载。
        "diarize": False,
        "scenes": True,
    },
    "translate": {
        "provider": "mymemory",
        "base_url": "https://api.deepseek.com/v1",
        "api_key": "",
        "model": "deepseek-chat",
        "temperature": 0.2,
        "batch": 8,
        "prompt": "",
        "use_memory": True,
        "polish": False,
        "concurrency": 2,
        "backcheck": "auto",
        "youdao_app_key": "",
        "youdao_app_secret": "",
        "external_python": "",
        "external_runner": "",
        "external_model": "",
        "external_timeout": 1200,
    },
    "live": {
        "asr": {
            "engine": "whisper",
            "model": "large-v3-turbo",
            "device": "auto",
            "compute_type": "auto",
            "segment_secs": 3,
            "prompt": "",
            "skill": "",
            "moss_python": "",
            "moss_runner": "",
            "moss_model": "",
            "moss_device": "auto",
        },
        "translate": {
            "provider": "mymemory",
            "base_url": "https://api.deepseek.com/v1",
            "api_key": "",
            "model": "deepseek-chat",
            "temperature": 0.2,
            "prompt": "",
            "skill": "",
            "external_python": "",
            "external_runner": "",
            "external_model": "",
        },
        "subtitle": {
            "bilingual": True,
            "src_font": "Microsoft YaHei",
            "src_size": 20,
            "src_color": "#B9C5DB",
            "src_outline": 0,
            "src_bold": False,
            "src_italic": False,
            "dst_font": "Microsoft YaHei",
            "dst_size": 38,
            "dst_color": "#FFFFFF",
            "dst_outline": 0,
            "dst_bold": True,
            "dst_italic": False,
            "line_gap": 6,
            "overlay_position": "bottom",
            "overlay_opacity": 0.82,
            "overlay_align": "center",
            "overlay_history": 3,
        },
    },
    "assistant": {
        # 留空表示跟随翻译服务；填了就是 AI 助手专用接口
        "provider": "",
        "base_url": "http://127.0.0.1:11434/v1",
        "api_key": "",
        "model": "qwen2.5:7b",
        "timeout": 300,
        "temperature": 0.2,
    },
    "vision": {
        # 关键帧 + 字幕 + 视觉模型；留空/关闭表示不做画面理解
        "enabled": False,
        "provider": "ollama",
        "base_url": "http://127.0.0.1:11434",
        "api_key": "",
        "model": "qwen2.5vl:3b",
        "timeout": 300,
        "max_frames": 16,
        "frame_width": 768,
        "scene_threshold": 0.3,
    },
    "subtitle": {
        "max_chars": 18,
        "max_lines": 2,
        "min_dur": 1.0,
        "max_dur": 7.0,
        "gap_ms": 80,
        "bottom_margin": 40,
        "font_size": 52,
        "auto_font": True,
        "color": "#FFFFFF",
        "outline": 2,
        "bold": False,
        "src_font": "",
        "src_color": "#E6E6E6",
        "src_outline": 2,
        "src_scale": 0.86,
        "band_gap": 16,
        "bilingual": True,
        "cn_font": "Microsoft YaHei",
        "latin_font": "Arial",
    },
    "tts": {
        "kind": "vits",
        "sid": 0,
        "speed": 1.0,
        "ref_audio": "",
        "ref_text": "",
    },
    "app": {
        "open_browser": True,
        "port": 0,
        "last_dir": "",
        "max_parallel": 2,
        "staged": True,
        "tray": True,
        "team_mode": False,
        "single_user": True,
        "host": "127.0.0.1",
        "password": "",
    },
}

_settings_lock = threading.Lock()
_settings: Optional[Dict[str, Any]] = None


def _deep_merge(base: Dict[str, Any], upd: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(base)
    for k, v in (upd or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_settings() -> Dict[str, Any]:
    global _settings
    with _settings_lock:
        if _settings is None:
            data: Dict[str, Any] = {}
            try:
                if SETTINGS_FILE.exists():
                    # 用 utf-8-sig：别人（或别的工具）写文件时可能带 BOM
                    data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8-sig"))
            except Exception:
                data = {}
            _settings = _deep_merge(DEFAULT_SETTINGS, data)
            if not SETTINGS_FILE.exists():
                # 首次运行：把默认配置落盘，方便用户在「设置 → 打开数据目录」里找到并修改
                try:
                    SETTINGS_FILE.write_text(
                        json.dumps(_settings, ensure_ascii=False, indent=2), encoding="utf-8")
                except Exception:
                    pass
        return _settings


# 必须是数字的配置项：写坏了会让渲染直接崩，保存时统一校验
_NUMERIC_KEYS = {
    ("subtitle", "font_size"), ("subtitle", "bottom_margin"), ("subtitle", "max_chars"),
    ("subtitle", "band_gap"), ("subtitle", "gap_ms"), ("subtitle", "min_dur"),
    ("subtitle", "max_dur"), ("subtitle", "max_lines"), ("subtitle", "outline"),
    ("subtitle", "src_outline"), ("subtitle", "src_scale"),
    ("asr", "beam_size"),
    ("app", "max_parallel"), ("translate", "temperature"), ("translate", "batch"),
    ("translate", "concurrency"), ("tts", "sid"), ("tts", "speed"),
    ("assistant", "timeout"), ("assistant", "temperature"),
    ("vision", "timeout"), ("vision", "max_frames"), ("vision", "frame_width"),
    ("vision", "scene_threshold"),
}

# 合理范围：越界就钳住，避免「清空输入框 → 0 → 字号 12px」这种坑
_NUM_RANGES = {
    ("subtitle", "font_size"): (8.0, 240.0),
    ("subtitle", "bottom_margin"): (0.0, 400.0),
    ("subtitle", "max_chars"): (4.0, 60.0),
    ("subtitle", "max_lines"): (1.0, 6.0),
    ("subtitle", "band_gap"): (0.0, 300.0),
    ("subtitle", "outline"): (0.0, 20.0),
    ("subtitle", "src_outline"): (0.0, 20.0),
    ("subtitle", "src_scale"): (0.5, 1.5),
    ("subtitle", "gap_ms"): (0.0, 800.0),
    ("subtitle", "min_dur"): (0.2, 5.0),
    ("subtitle", "max_dur"): (1.0, 30.0),
    ("asr", "beam_size"): (1.0, 10.0),
    ("translate", "concurrency"): (1.0, 4.0),
    ("assistant", "timeout"): (5.0, 600.0),
    ("assistant", "temperature"): (0.0, 2.0),
    ("vision", "timeout"): (5.0, 600.0),
    ("vision", "max_frames"): (2.0, 64.0),
    ("vision", "frame_width"): (256.0, 1600.0),
    ("vision", "scene_threshold"): (0.0, 1.0),
    ("app", "max_parallel"): (1.0, 4.0),
    ("translate", "temperature"): (0.0, 2.0),
    ("translate", "batch"): (1.0, 16.0),
    ("tts", "sid"): (0.0, 799.0),
    ("tts", "speed"): (0.5, 2.0),
}


def _sanitize_patch(patch: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for section, val in (patch or {}).items():
        if not isinstance(val, dict):
            out[section] = val
            continue
        clean: Dict[str, Any] = {}
        for k, v in val.items():
            if (section, k) in _NUMERIC_KEYS:
                try:
                    num = float(v)
                except (TypeError, ValueError):
                    continue          # 非法值直接丢弃，保留原值/默认值
                if num != num:        # NaN
                    continue
                rng = _NUM_RANGES.get((section, k))
                if rng:
                    num = min(rng[1], max(rng[0], num))
                clean[k] = num
            else:
                clean[k] = v
        out[section] = clean
    return out


_HOST_RE = re.compile(r"^[A-Za-z0-9._\-\[\]:]+$")


def valid_bind_host(host: str) -> bool:
    """监听地址是否能被 socket 解析。

    填错（多打一个空格、写成 hostname 拼错）会让服务起不来，
    打包成 --noconsole 后表现就是「双击没反应」，所以必须先校验。
    """
    import socket

    h = str(host or "").strip()
    if not h or len(h) > 64 or not _HOST_RE.match(h):
        return False
    try:
        socket.getaddrinfo(h, None)
    except Exception:
        return False
    return True


def save_settings(patch: Dict[str, Any]) -> Dict[str, Any]:
    global _settings
    with _settings_lock:
        cur = _settings or _deep_merge(DEFAULT_SETTINGS, {})
        _settings = _deep_merge(cur, _sanitize_patch(patch or {}))
        try:
            tmp = SETTINGS_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(_settings, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(SETTINGS_FILE)
        except Exception:
            pass
        return _settings


# ---------------------------------------------------------------- 进程调用
CREATE_NO_WINDOW = 0x08000000
_SUBPROC_FLAGS = CREATE_NO_WINDOW if os.name == "nt" else 0


def run_cmd(cmd: List[str], cwd: Optional[Path] = None, timeout: Optional[int] = None,
            check: bool = False) -> subprocess.CompletedProcess:
    """静默执行外部命令，返回 CompletedProcess（文本模式）。"""
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd) if cwd else None,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            creationflags=_SUBPROC_FLAGS,
        )
    except FileNotFoundError:
        raise RuntimeError(f"找不到程序：{cmd[0]}")
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"命令超时：{cmd[0]}")
    p = subprocess.CompletedProcess(cmd, proc.returncode)
    p.stdout = _decode(proc.stdout)
    p.stderr = _decode(proc.stderr)
    if check and proc.returncode != 0:
        raise RuntimeError(p.stderr[-2000:] or f"命令失败：{cmd[0]}")
    return p


def _decode(b: bytes) -> str:
    if not b:
        return ""
    for enc in ("utf-8", "gbk", "cp936", "latin-1"):
        try:
            return b.decode(enc)
        except UnicodeDecodeError:
            continue
    return b.decode("utf-8", "replace")


# ---------------------------------------------------------------- ffmpeg
_ffmpeg_lock = threading.Lock()
_ffmpeg_path: Optional[str] = None


def find_ffmpeg() -> str:
    """按优先级定位 ffmpeg：环境变量 → 程序目录 → imageio-ffmpeg → PATH。"""
    global _ffmpeg_path
    with _ffmpeg_lock:
        if _ffmpeg_path and Path(_ffmpeg_path).exists():
            return _ffmpeg_path

        candidates: List[Path] = []
        env = os.environ.get("SUBSTUDIO_FFMPEG")
        if env:
            candidates.append(Path(env))
        exe_name = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
        candidates += [
            BASE_DIR / "bin" / exe_name,
            BASE_DIR / exe_name,
            RESOURCE_DIR / "bin" / exe_name,
            RESOURCE_DIR / "ffmpeg" / exe_name,
        ]
        for c in candidates:
            if c.exists():
                _ffmpeg_path = str(c)
                return _ffmpeg_path

        try:  # imageio-ffmpeg 自带二进制
            import imageio_ffmpeg  # type: ignore

            _ffmpeg_path = imageio_ffmpeg.get_ffmpeg_exe()
            return _ffmpeg_path
        except Exception:
            pass

        found = shutil.which("ffmpeg")
        if found:
            _ffmpeg_path = found
            return _ffmpeg_path
        raise RuntimeError("未找到 ffmpeg，请把 ffmpeg.exe 放到程序目录的 bin 文件夹中。")


def ffmpeg_ok() -> bool:
    try:
        p = run_cmd([find_ffmpeg(), "-version"], timeout=15)
        return p.returncode == 0
    except Exception:
        return False


# ---------------------------------------------------------------- 媒体探测
_RE_DURATION = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_RE_STREAM = re.compile(r"Stream #(\d+):(\d+)")
_RE_ROT = re.compile(r"rotation of\s*(-?\d+(?:\.\d+)?)\s*degrees")


def _probe_duration_fallback(path: Path) -> float:
    """Duration 显示 N/A（TS/部分流媒体）时，用 -c copy 跑到 null 估时长。"""
    ff = find_ffmpeg()
    for stream in ("0:v:0?", "0:a:0?"):
        try:
            p = run_cmd([ff, "-hide_banner", "-loglevel", "error", "-progress", "pipe:1",
                         "-nostats", "-i", str(path), "-map", stream, "-c", "copy",
                         "-f", "null", os.devnull], timeout=120)
        except Exception:
            continue
        text = (p.stdout or "") + "\n" + (p.stderr or "")
        ms = re.findall(r"out_time_ms=(\d+)", text)
        if ms:
            return round(int(ms[-1]) / 1_000_000.0, 3)
        tm = re.findall(r"out_time=(\d+):(\d+):([\d.]+)", text)
        if tm:
            h, mi, sec = tm[-1]
            return round(int(h) * 3600 + int(mi) * 60 + float(sec), 3)
    return 0.0


def probe_media(path: str | Path) -> Dict[str, Any]:
    """用 ffmpeg 的 banner 解析媒体信息（不依赖 ffprobe）。"""
    path = Path(path)
    info: Dict[str, Any] = {
        "path": str(path),
        "name": path.name,
        "duration": 0.0,
        "width": 0,
        "height": 0,
        "fps": 0.0,
        "video_codec": "",
        "audio_codec": "",
        "subtitle_streams": [],
        "audio_streams": [],
        "has_audio": False,
        "rotation": 0,
        "size": path.stat().st_size if path.exists() else 0,
    }
    if not path.exists():
        return info

    p = run_cmd([find_ffmpeg(), "-hide_banner", "-i", str(path)], timeout=60)
    text = (p.stderr or "") + (p.stdout or "")

    m = _RE_DURATION.search(text)
    if m:
        h, mi, s = int(m.group(1)), int(m.group(2)), float(m.group(3))
        info["duration"] = round(h * 3600 + mi * 60 + s, 3)
    if info["duration"] <= 0:
        info["duration"] = _probe_duration_fallback(path)

    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("Stream #"):
            continue
        sm = _RE_STREAM.search(line)
        if not sm:
            continue
        idx, sub = int(sm.group(1)), int(sm.group(2))
        rest = line[sm.end():]
        if "Video:" in rest and not info["width"]:
            vm = re.search(r"(\d{2,5})x(\d{2,5})", rest)
            if vm:
                info["width"], info["height"] = int(vm.group(1)), int(vm.group(2))
            fm = re.search(r"([\d.]+)\s+fps", rest)
            if fm:
                info["fps"] = float(fm.group(1))
            info["video_codec"] = rest.split("Video:")[1].strip().split()[0].strip(",")
        elif "Audio:" in rest:
            info["has_audio"] = True
            if not info["audio_codec"]:
                info["audio_codec"] = rest.split("Audio:")[1].strip().split()[0].strip(",")
            # 行格式：Stream #0:1[0x2](eng): Audio: aac ...
            lm = re.search(r"\(([A-Za-z]{2,3})\)", rest)
            info["audio_streams"].append({
                "sub_index": len(info["audio_streams"]),   # -map 0:a:N 用的相对序号
                "index": idx,
                "codec": rest.split("Audio:")[1].strip().split()[0].strip(","),
                "lang": (lm.group(1).lower() if lm else ""),
            })
        elif "Subtitle:" in rest:
            info["subtitle_streams"].append({
                "index": idx,
                "sub_index": len(info["subtitle_streams"]),
                "codec": rest.split("Subtitle:")[1].strip().split()[0].strip(","),
                "line": line,
            })

    rm = _RE_ROT.search(text)
    if rm:
        info["rotation"] = int(float(rm.group(1)))

    # 竖屏视频：ffmpeg 默认自动旋转，渲染分辨率需要交换
    if abs(info["rotation"]) in (90, 270) and info["width"] and info["height"]:
        info["width"], info["height"] = info["height"], info["width"]
        info["rotated"] = True
    else:
        info["rotated"] = False

    return info


def fmt_time(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = seconds % 60
    return f"{h:02d}:{m:02d}:{s:05.2f}"


def log_error(title: str, exc: BaseException) -> None:
    """把异常（含调用栈）追加到 data/logs/app.log，便于事后排查。"""
    try:
        import traceback
        import time as _t

        logs = ensure_dir(DATA_DIR / "logs")
        path = logs / "app.log"
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"\n[{_t.strftime('%Y-%m-%d %H:%M:%S')}] {title}\n")
            f.write("".join(traceback.format_exception(type(exc), exc, exc.__traceback__)))
    except Exception:
        pass


def ensure_dir(p: Path) -> Path:
    p.mkdir(parents=True, exist_ok=True)
    return p


RUNTIME_DIR = DATA_DIR / "runtime" / "cuda"
_RUNTIME_STATE = {"done": False, "handle": None}


def register_runtime_dlls() -> bool:
    """把 data\\runtime\\cuda 下的 cuBLAS / cuDNN 加入 DLL 搜索路径。

    有了这两个运行时库，CTranslate2 才能用显卡；没有就自动退回 CPU。
    注意：os.add_dll_directory 返回的句柄必须一直持有，被回收后该目录
    就会从搜索路径里消失；这里只注册一次，也顺手避免 PATH 越加越长。
    """
    d = RUNTIME_DIR
    if not d.exists():
        _RUNTIME_STATE["done"] = False
        return False
    if _RUNTIME_STATE["done"]:
        return True
    ok = False
    try:
        if hasattr(os, "add_dll_directory"):
            _RUNTIME_STATE["handle"] = os.add_dll_directory(str(d))
            ok = True
        path = os.environ.get("PATH", "")
        if str(d).lower() not in path.lower():
            os.environ["PATH"] = str(d) + os.pathsep + path
        ok = True
    except Exception:
        ok = False
    _RUNTIME_STATE["done"] = ok
    return ok


_INVALID_FILENAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def safe_filename(name: str, ext: str = "") -> str:
    """把用户可见的名字变成合法文件名（去掉 Windows 不允许的字符）。"""
    base = _INVALID_FILENAME.sub("_", str(name or "")).strip().strip(".")
    base = re.sub(r"\s+", " ", base)
    if not base:
        base = "output"
    if len(base) > 100:
        base = base[:100].rstrip()
    if ext and not base.lower().endswith(ext.lower()):
        base += ext
    return base

























































































