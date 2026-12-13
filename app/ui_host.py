# -*- coding: utf-8 -*-
"""原生窗口外壳：用 WebView2 承载现有网页界面。

主界面不再是 Edge --app 窗口，所以右上角 X 可以由我们自己的 closing 事件处理，
不需要任何系统级鼠标/键盘钩子。
"""
from __future__ import annotations

import threading
from typing import Optional

_window = None
_started = threading.Event()


def _busy() -> int:
    try:
        from . import store
        return int(store.busy_count())
    except Exception:
        return 0


def _ask_close() -> None:
    """在原生窗口关闭事件里调用；直接使用已有的三按钮/两按钮原生对话框。"""
    try:
        from .close_ui import _choice, confirm_exit
        r = _choice(
            "字幕工坊",
            "关闭窗口前请选择：\n\n"
            "退出会结束程序；最小化到托盘会继续在后台运行。",
            "退出字幕工坊", "最小化到托盘")
        if r == 1:
            confirm_exit("")
            return
        if r == 2:
            try:
                _window.hide()
            except Exception:
                pass
        # r == -1 或 2：留在托盘
    except Exception:
        pass


def _on_closing() -> bool:
    # 回到 pywebview 主线程外会阻塞；这里在 closing 回调线程执行。
    _ask_close()
    return False


def run(url: str) -> None:
    global _window
    import webview

    _window = webview.create_window(
        "字幕工坊", url,
        width=1400, height=900, min_size=(1000, 650),
        text_select=True,
    )
    _window.events.closing += _on_closing
    _started.set()
    webview.start(debug=False)


def show() -> bool:
    if _window is None:
        return False
    try:
        _window.show()
        _window.restore()
        return True
    except Exception:
        return False


def hide() -> bool:
    if _window is None:
        return False
    try:
        _window.hide()
        return True
    except Exception:
        return False
