# -*- coding: utf-8 -*-
"""Windows 系统托盘图标（纯 ctypes，不依赖第三方库）。

- 双击/菜单「打开字幕工坊」：重新打开界面
- 菜单「退出」：有任务在跑时先弹确认框
- 退出走 /api/quit（force=1），和服务器的退出逻辑保持一致
"""
from __future__ import annotations

import ctypes
import json
import os
import sys
import threading
import time
import urllib.request
from ctypes import wintypes
from typing import Optional

WM_USER = 0x0400
WM_TRAY = WM_USER + 20
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
WM_DESTROY = 0x0002
WM_NULL = 0x0000
WM_COMMAND = 0x0111
WM_ACTIVATE = 0x0006
WM_KEYDOWN = 0x0100
WM_CLOSE = 0x0010
WA_INACTIVE = 0
SW_HIDE = 0
SW_SHOW = 5
WS_POPUP = 0x80000000
WS_CHILD = 0x40000000
WS_VISIBLE = 0x10000000
WS_BORDER = 0x00800000
BS_PUSHBUTTON = 0
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
VK_ESCAPE = 0x1B

NIM_ADD = 0
NIM_DELETE = 2
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004

MF_STRING = 0x00000000
MF_SEPARATOR = 0x00000800
TPM_RIGHTBUTTON = 0x0002
TPM_RETURNCMD = 0x0100

IDI_APPLICATION = 32512
MB_YESNO = 0x00000004
MB_ICONQUESTION = 0x00000020

ID_OPEN = 1
ID_QUIT = 2

LRESULT = ctypes.c_ssize_t

BROWSERS = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
]

_user32 = ctypes.windll.user32
_shell32 = ctypes.windll.shell32
_kernel32 = ctypes.windll.kernel32

# 显式声明返回/参数类型，避免 64 位下句柄被截断
_user32.CreateWindowExW.restype = wintypes.HWND
_user32.CreateWindowExW.argtypes = [
    wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
]
_shell32.Shell_NotifyIconW.restype = wintypes.BOOL
_user32.LoadIconW.restype = wintypes.HICON
_user32.LoadIconW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
_shell32.ExtractIconW.restype = wintypes.HICON
_shell32.ExtractIconW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT]
_user32.DefWindowProcW.restype = LRESULT
_user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT,
                                   wintypes.WPARAM, wintypes.LPARAM]
_user32.CreatePopupMenu.restype = wintypes.HMENU
_user32.AppendMenuW.restype = wintypes.BOOL
_user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT,
                                wintypes.UINT, wintypes.LPCWSTR]
_user32.TrackPopupMenu.restype = wintypes.UINT
_user32.TrackPopupMenu.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, wintypes.HWND,
                                   ctypes.c_void_p]
_user32.SetForegroundWindow.argtypes = [wintypes.HWND]
_user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT,
                                 wintypes.WPARAM, wintypes.LPARAM]
_user32.DestroyMenu.argtypes = [wintypes.HMENU]
_user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
_user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
_user32.ShowWindow.restype = wintypes.BOOL
_user32.MoveWindow.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_int,
                               ctypes.c_int, ctypes.c_int, wintypes.BOOL]
_user32.MoveWindow.restype = wintypes.BOOL
_user32.DestroyWindow.argtypes = [wintypes.HWND]
_user32.MessageBoxW.restype = ctypes.c_int
_user32.MessageBoxW.argtypes = [wintypes.HWND, wintypes.LPCWSTR,
                                wintypes.LPCWSTR, wintypes.UINT]
_kernel32.GetModuleHandleW.restype = wintypes.HMODULE


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HICON),
        ("szTip", wintypes.WCHAR * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256),
        ("uVersion", wintypes.UINT),
        ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD),
        ("guidItem", ctypes.c_byte * 16),
        ("hBalloonIcon", wintypes.HICON),
    ]


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wintypes.UINT),
        ("lpfnWndProc", ctypes.c_void_p),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
    ]


_WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT,
                              wintypes.WPARAM, wintypes.LPARAM)


def _busy(url: str) -> int:
    # 直接读库，避免设了访问密码时 /api/queue 401 导致 busy=0，
    # 也避免渲染/配音这种不在队列里的任务被漏掉。
    try:
        from . import store
        return store.busy_count()
    except Exception:
        return 0


def _quit_server(url: str, force: bool) -> None:
    try:
        req = urllib.request.Request(
            url + "api/quit",
            data=json.dumps({"force": force}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        urllib.request.urlopen(req, timeout=3).read()
    except Exception:
        pass
    time.sleep(0.6)
    os._exit(0)


def _message_box(text: str, title: str, flags: int) -> int:
    try:
        return int(_user32.MessageBoxW(None, text, title, flags))
    except Exception:
        return 1


def _ui_window_open() -> bool:
    """主界面是一个 Edge/Chrome --app 窗口，标题固定为「字幕工坊」。

    不要只按标题找：托盘自己也有一个同名隐藏窗口。必须限定浏览器窗口类。
    """
    try:
        _user32.FindWindowW.restype = wintypes.HWND
        _user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        return bool(_user32.FindWindowW("Chrome_WidgetWin_1", "字幕工坊"))
    except Exception:
        return False


def _watch_ui_window(url: str) -> None:
    """用户点窗口右上角 X 后，浏览器窗口会直接消失。

    这里检测到主窗口从“存在”变为“不存在”，马上弹原生选择：
    退出程序 / 最小化到托盘。
    """
    seen = False
    closed_at = 0.0
    while True:
        try:
            if _ui_window_open():
                seen = True
                closed_at = 0.0
            elif seen:
                if not closed_at:
                    closed_at = time.time()
                elif time.time() - closed_at >= 1.2:
                    seen = False
                    closed_at = 0.0
                    _ui_closed_prompt(url)
        except Exception:
            pass
        time.sleep(0.7)


def _ui_closed_prompt(url: str) -> None:
    try:
        from .close_ui import after_close
        after_close(url)
    except Exception:
        pass


def _exit_with_busy(url: str) -> None:
    busy = _busy(url)
    if busy:
        r = _message_box(
            f"还有 {busy} 个任务在处理中。\n\n"
            "现在退出会中断这些任务，确定退出吗？",
            "字幕工坊", MB_YESNO | MB_ICONQUESTION)
        if r != 6:
            return
        _quit_server(url, force=True)
    else:
        _quit_server(url, force=False)


def _open(url: str) -> None:
    # 优先恢复原生 WebView2 窗口；失败才回退 Edge/Chrome。
    try:
        from .ui_host import show
        if show():
            return
    except Exception:
        pass
    import subprocess

    for exe in BROWSERS:
        if not os.path.exists(exe):
            continue
        try:
            subprocess.Popen(
                [exe, f"--app={url}", "--window-size=1400,900",
                 f"--user-data-dir={os.path.join(os.environ.get('TEMP', ''), 'SubStudioTray')}",
                 "--no-first-run", "--no-default-browser-check",
                 "--disable-features=Translate"],
                creationflags=0x08000000,
            )
            return
        except Exception:
            continue
    try:
        import webbrowser
        webbrowser.open(url)
    except Exception:
        pass


def start_tray(url: str, icon_path: Optional[str] = None) -> bool:
    """在后台线程里启动托盘图标。返回是否启动成功。"""
    if sys.platform != "win32":
        return False
    try:
        ready = threading.Event()
        state = {"ok": False}
        th = threading.Thread(target=_tray_thread, args=(url, icon_path, ready, state),
                              daemon=True)
        th.start()
        ready.wait(timeout=5)
        return bool(state["ok"])
    except Exception:
        return False


def _tray_thread(url: str, icon_path: Optional[str], ready: threading.Event,
                 state: dict) -> None:
    try:
        hinst = _kernel32.GetModuleHandleW(None)
        icon = None
        try:
            if icon_path and os.path.exists(icon_path):
                icon = _shell32.ExtractIconW(hinst, icon_path, 0) or None
        except Exception:
            icon = None
        if not icon:
            icon = _user32.LoadIconW(None, ctypes.c_void_p(IDI_APPLICATION))

        # 自绘托盘菜单：不用 TrackPopupMenu。
        # TrackPopupMenu 在 wndproc 回调里会把菜单消息重入同一个 Python 回调，
        # 和 ctypes/GIL 互相等待，表现为菜单弹出后整个程序卡死。
        menu_state = {"hwnd": None, "shown_at": 0.0}

        def menu_wndproc(hwnd, msg, wparam, lparam):
            try:
                if msg == WM_COMMAND:
                    cmd = int(wparam) & 0xFFFF
                    _user32.ShowWindow(hwnd, SW_HIDE)
                    if cmd == ID_OPEN:
                        threading.Thread(target=_open, args=(url,), daemon=True).start()
                    elif cmd == ID_QUIT:
                        threading.Thread(target=_confirm_quit, args=(url,), daemon=True).start()
                    return 0
                if msg == WM_ACTIVATE:
                    if (int(wparam) & 0xFFFF) == WA_INACTIVE:
                        if time.time() - float(menu_state.get("shown_at") or 0) > 0.3:
                            _user32.ShowWindow(hwnd, SW_HIDE)
                    return 0
                if msg == WM_KEYDOWN and int(wparam) == VK_ESCAPE:
                    _user32.ShowWindow(hwnd, SW_HIDE)
                    return 0
                if msg == WM_CLOSE:
                    _user32.ShowWindow(hwnd, SW_HIDE)
                    return 0
                return _user32.DefWindowProcW(hwnd, msg, wparam, lparam)
            except Exception:
                return 0

        menu_proc = _WNDPROC(menu_wndproc)
        wcm = WNDCLASSW()
        wcm.lpfnWndProc = ctypes.cast(menu_proc, ctypes.c_void_p)
        wcm.hInstance = hinst
        wcm.hIcon = icon
        wcm.lpszClassName = "SubStudioTrayMenuWnd"
        try:
            _user32.RegisterClassW(ctypes.byref(wcm))
        except Exception:
            pass

        def show_menu(owner):
            mh = menu_state["hwnd"]
            if not mh:
                mh = _user32.CreateWindowExW(
                    WS_EX_TOPMOST | WS_EX_TOOLWINDOW, "SubStudioTrayMenuWnd", "",
                    WS_POPUP | WS_BORDER, 0, 0, 190, 92, owner, None, hinst, None)
                if not mh:
                    return
                _user32.CreateWindowExW(
                    0, "BUTTON", "打开字幕工坊",
                    WS_CHILD | WS_VISIBLE | BS_PUSHBUTTON,
                    10, 8, 170, 30, mh, ctypes.c_void_p(ID_OPEN), hinst, None)
                _user32.CreateWindowExW(
                    0, "BUTTON", "退出",
                    WS_CHILD | WS_VISIBLE | BS_PUSHBUTTON,
                    10, 46, 170, 30, mh, ctypes.c_void_p(ID_QUIT), hinst, None)
                menu_state["hwnd"] = mh
            pt = wintypes.POINT()
            _user32.GetCursorPos(ctypes.byref(pt))
            _user32.MoveWindow(mh, pt.x, pt.y, 190, 92, True)
            menu_state["shown_at"] = time.time()
            _user32.ShowWindow(mh, SW_SHOW)
            _user32.SetForegroundWindow(mh)

        def wndproc(hwnd, msg, wparam, lparam):
            try:
                if msg == WM_TRAY:
                    low = int(lparam) & 0xFFFF
                    if low == WM_LBUTTONUP:
                        threading.Thread(target=_open, args=(url,), daemon=True).start()
                    elif low == WM_RBUTTONUP:
                        show_menu(hwnd)
                    return 0
                if msg == WM_DESTROY:
                    _user32.PostQuitMessage(0)
                    return 0
                return _user32.DefWindowProcW(hwnd, msg, wparam, lparam)
            except Exception:
                return 0

        proc = _WNDPROC(wndproc)
        wc = WNDCLASSW()
        wc.lpfnWndProc = ctypes.cast(proc, ctypes.c_void_p)
        wc.hInstance = hinst
        wc.hIcon = icon
        wc.lpszClassName = "SubStudioTrayWnd"
        try:
            _user32.RegisterClassW(ctypes.byref(wc))
        except Exception:
            pass

        hwnd = _user32.CreateWindowExW(0, "SubStudioTrayWnd", "字幕工坊", 0,
                                       0, 0, 0, 0, None, None, hinst, None)
        if not hwnd:
            state["err"] = f"CreateWindow err={_kernel32.GetLastError()}"
            ready.set()
            return

        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAY
        nid.hIcon = icon
        nid.szTip = "字幕工坊（运行中）"
        try:
            added = bool(_shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)))
        except Exception:
            added = False
        if not added:
            state["err"] = f"NotifyIcon err={_kernel32.GetLastError()}"
            _user32.DestroyWindow(hwnd)
            ready.set()
            return

        state["ok"] = True
        ready.set()
        # 不安装系统级钩子，也不在关闭后弹窗；X 只关闭界面，退出走托盘/设置。

        msg = wintypes.MSG()
        while _user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            _user32.TranslateMessage(ctypes.byref(msg))
            _user32.DispatchMessageW(ctypes.byref(msg))
        try:
            _shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
        except Exception:
            pass
    except Exception:
        import traceback as _tb
        state["err"] = _tb.format_exc()[-400:]
        ready.set()


def _popup(hwnd, url: str) -> None:
    try:
        menu = _user32.CreatePopupMenu()
        _user32.AppendMenuW(menu, MF_STRING, ID_OPEN, "打开字幕工坊")
        _user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        _user32.AppendMenuW(menu, MF_STRING, ID_QUIT, "退出")
        pt = wintypes.POINT()
        _user32.GetCursorPos(ctypes.byref(pt))
        # 托盘窗口通常不可见，SetForegroundWindow 可能失败；先置前再发 WM_NULL，
        # 否则 TrackPopupMenu 会立刻被取消，表现为右键没菜单。
        _user32.SetForegroundWindow(hwnd)
        _user32.PostMessageW(hwnd, WM_NULL, 0, 0)
        cmd = _user32.TrackPopupMenu(
            menu, TPM_RIGHTBUTTON | TPM_RETURNCMD, pt.x, pt.y, 0, hwnd, None)
        _user32.PostMessageW(hwnd, WM_NULL, 0, 0)
        _user32.DestroyMenu(menu)
        if cmd == ID_OPEN:
            _open(url)
        elif cmd == ID_QUIT:
            _confirm_quit(url)
    except Exception:
        pass


def _confirm_quit(url: str) -> None:
    busy = _busy(url)
    if busy:
        r = _message_box(
            f"还有 {busy} 个任务正在处理中。\n\n"
            "退出会中断这些任务，并把它们标记为失败。\n\n确定退出吗？",
            "字幕工坊", MB_YESNO | MB_ICONQUESTION)
        if r != 6:
            return
        _quit_server(url, force=True)
    else:
        _quit_server(url, force=False)
