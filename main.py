# -*- coding: utf-8 -*-
"""字幕工坊 启动入口。"""
from __future__ import annotations

import json
import logging
import os
import socket
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

BASE = Path(__file__).resolve().parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

from app.common import (DATA_DIR, LOG_DIR, APP_NAME, APP_VERSION, load_settings,
                        save_settings, valid_bind_host)  # noqa: E402


def setup_logging() -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    handlers = [logging.FileHandler(LOG_DIR / "app.log", encoding="utf-8")]
    if sys.stderr:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=handlers,
    )


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def lan_ip() -> str:
    """本机在局域网里的 IP（用于提示别的设备怎么访问）。"""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


BROWSERS = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Edge\Application\msedge.exe"),
    os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
]


def open_ui(url: str) -> None:
    """优先用 Edge/Chrome 的 --app 模式打开，看起来就是一个独立窗口而不是网页。"""
    import subprocess

    for exe in BROWSERS:
        if not os.path.exists(exe):
            continue
        try:
            subprocess.Popen(
                [exe, f"--app={url}", "--window-size=1400,900",
                 f"--user-data-dir={DATA_DIR / 'browser'}", "--no-first-run",
                 "--no-default-browser-check", "--disable-features=Translate"],
                creationflags=0x08000000,
            )
            return
        except Exception:
            continue
    webbrowser.open(url)


def existing_instance() -> str | None:
    """若已有一个实例在跑，返回它的地址。"""
    info = DATA_DIR / "instance.json"
    try:
        data = json.loads(info.read_text(encoding="utf-8"))
        port = int(data.get("port") or 0)
        if not port:
            return None
        # 不能只看端口能连上：残留的 instance.json 端口可能已经被别的程序
        # 占用，直接把用户带到另一个应用。必须确认对端是本软件。
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1.2) as r:
            health = json.loads(r.read().decode("utf-8", "replace"))
        if str(health.get("app") or "") != APP_NAME:
            return None
        return f"http://127.0.0.1:{port}/"
    except Exception:
        return None
    return None


def main() -> None:
    if "--diarize-worker" in sys.argv:
        # 隐藏子进程入口：只跑说话人分离，绝不初始化 WebView/HTTP 服务。
        try:
            i = sys.argv.index("--diarize-worker")
            wav, out = sys.argv[i + 1], sys.argv[i + 2]
            os.environ["SUBSTUDIO_DIARIZE_WORKER"] = "1"
            from app.diarize import diarize
            turns = diarize(wav)
            Path(out).write_text(json.dumps(turns, ensure_ascii=False), encoding="utf-8")
            return
        except Exception:
            # 注意：这里不能先 setup_logging()。主程序已经打开了 app.log，
            # Windows 上子进程再打开同一个日志文件会 PermissionError 直接退出。
            import traceback
            traceback.print_exc()
            raise SystemExit(1)

    setup_logging()
    log = logging.getLogger("main")

    if "--live-overlay" in sys.argv:
        try:
            i = sys.argv.index("--live-overlay")
            port = int(sys.argv[i + 1]) if i + 1 < len(sys.argv) else 0
        except Exception:
            port = 0
        if port:
            from app.overlay import run as run_overlay
            run_overlay(port)
            return

    url = existing_instance()
    if url and "--new" not in sys.argv:
        log.info("已有实例：%s", url)
        shown = False
        try:
            req = urllib.request.Request(url + "api/ui/show", data=b"{}",
                                         headers={"Content-Type": "application/json"},
                                         method="POST")
            with urllib.request.urlopen(req, timeout=3) as r:
                shown = bool(json.loads(r.read()).get("ok"))
        except Exception:
            shown = False
        if not shown:
            open_ui(url)
        return

    from app import server, store, pipeline

    # 上次如果是被强杀/崩溃退出的，会有项目卡在“处理中”，开机时收拾掉
    try:
        store.init_db()
        n = store.recover_stale_jobs()
        if n:
            log.info("已恢复 %d 个中断的项目", n)
        if pipeline.restore_paused():
            log.info("队列保持暂停状态")
    except Exception as exc:
        log.warning("恢复中断项目失败：%s", exc)

    settings = load_settings()
    host = str(settings["app"].get("host") or "127.0.0.1")
    if not valid_bind_host(host):
        # 监听地址写错会让服务起不来，noconsole 打包下就是「双击没反应」，
        # 这里直接回退到本机地址并把设置改回来，保证软件一定能开。
        log.warning("监听地址无效（%r），已回退到 127.0.0.1", host)
        save_settings({"app": {"host": "127.0.0.1"}})
        settings = load_settings()
    # 单机版没有账号/密码保护；监听 0.0.0.0 会把设置里的 API Key、
    # 项目文件和本地执行能力暴露给整个局域网。单机模式强制只监听本机。
    if bool(settings["app"].get("single_user", True)) and host not in (
            "127.0.0.1", "localhost", "::1"):
        log.warning("单机版不允许监听 %r，已强制回退到 127.0.0.1", host)
        save_settings({"app": {"host": "127.0.0.1"}})
        settings = load_settings()
    port = int(settings["app"].get("port") or 0) or find_free_port()
    try:
        httpd = server.serve(port)
    except OSError as exc:
        log.warning("端口 %s 启动失败（%s），换一个端口重试", port, exc)
        port = find_free_port()
        try:
            httpd = server.serve(port)
        except OSError:
            log.exception("服务仍然启动失败，回退到 127.0.0.1:随机端口")
            save_settings({"app": {"host": "127.0.0.1"}})
            settings = load_settings()
            httpd = server.serve(find_free_port())

    real_port = httpd.server_address[1]
    url = f"http://127.0.0.1:{real_port}/"
    (DATA_DIR / "instance.json").write_text(
        json.dumps({"port": real_port, "pid": os.getpid()}), encoding="utf-8")

    log.info("%s v%s 已启动：%s", APP_NAME, APP_VERSION, url)
    # 上次退出时还在排队的项目：接着跑（以前重启后整批变「失败」，批量用户必须手动重跑）
    try:
        pending = store.queued_project_ids()
        if pending:
            log.info("恢复 %d 个排队任务", len(pending))
            for _pid in pending:
                try:
                    pipeline.enqueue(_pid)
                except Exception:
                    log.exception("恢复排队任务失败：%s", _pid)
    except Exception:
        log.exception("恢复排队任务失败")
    host = str(settings["app"].get("host") or "127.0.0.1")
    pwd = str(settings["app"].get("password") or "")
    try:
        if sys.stdout:
            lines = [f"\n  {APP_NAME} 已启动：{url}"]
            if host in ("0.0.0.0", "::"):
                lines.append(f"  局域网访问：http://{lan_ip()}:{real_port}/")
                if not pwd:
                    lines.append("  ⚠ 已开放局域网访问但未设密码，任何同网段设备都能访问，请到设置里设一个访问密码。")
            lines.append("  关闭窗口会询问「退出 / 最小化到托盘」；退出前会提示正在处理的任务数。")
            print("\n".join(lines) + "\n", flush=True)
    except Exception:
        pass
    if host in ("0.0.0.0", "::") and not pwd:
        log.warning("监听 %s 且未设置访问密码，局域网内可被未授权访问", host)

    native_ok = False
    try:
        import webview  # noqa: F401
        from app import ui_host
        native_ok = True
    except Exception as exc:
        log.info("原生窗口不可用，回退 Edge/Chrome：%s", exc)

    if native_ok:
        server.UI_SHOW = ui_host.show
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
    elif settings["app"].get("open_browser", True):
        threading.Timer(0.8, lambda: open_ui(url)).start()

    # 系统托盘：原生窗口隐藏后还能从托盘恢复；退出前提示任务数
    if sys.platform == "win32" and bool(settings["app"].get("tray", True)):
        try:
            from app.tray import start_tray
            ok = start_tray(url, icon_path=sys.executable)
            log.info("托盘图标：%s", "已启用" if ok else "不可用")
        except Exception as exc:
            log.warning("托盘图标启动失败：%s", exc)

    try:
        if native_ok:
            if settings["app"].get("open_browser", True):
                try:
                    ui_host.run(url)
                except Exception as exc:
                    log.exception("原生窗口启动失败，回退 Edge/Chrome：%s", exc)
                    open_ui(url)
            # 窗口隐藏/外部销毁后，服务仍可留在托盘，别让主线程直接结束。
            threading.Event().wait()
        else:
            httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        try:
            (DATA_DIR / "instance.json").unlink(missing_ok=True)
        except Exception:
            pass


if __name__ == "__main__":
    main()
