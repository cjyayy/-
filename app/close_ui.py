# -*- coding: utf-8 -*-
"""拦截主界面右上角 X / Alt+F4，先询问退出还是最小化到托盘。

界面是 Edge/Chrome 的 --app 窗口，网页本身无法阻止标题栏关闭。
这里用低级鼠标/键盘钩子拦住关闭动作，再弹一个原生两按钮窗口。
"""
from __future__ import annotations

import ctypes
import json
import os
import threading
import time
import urllib.request
from ctypes import wintypes
from typing import Optional

WM_CLOSE = 0x0010
WM_COMMAND = 0x0111
WM_KEYDOWN = 0x0100
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_DESTROY = 0x0002
WM_CTLCOLORSTATIC = 0x0138
VK_F4 = 0x73
VK_MENU = 0x12
GA_ROOT = 2
SW_HIDE = 0
SW_SHOW = 5
WS_POPUP = 0x80000000
WS_CHILD = 0x40000000
WS_VISIBLE = 0x10000000
WS_CAPTION = 0x00C00000
WS_SYSMENU = 0x00080000
WS_EX_TOPMOST = 0x00000008
BS_PUSHBUTTON = 0
WH_MOUSE_LL = 14
WH_KEYBOARD_LL = 13
COLOR_WINDOW = 5

_u = ctypes.windll.user32
_k = ctypes.windll.kernel32
_u.FindWindowW.restype = wintypes.HWND
_u.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
_u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
_u.WindowFromPoint.restype = wintypes.HWND
_u.WindowFromPoint.argtypes = [wintypes.POINT]
_u.GetAncestor.restype = wintypes.HWND
_u.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
_u.GetForegroundWindow.restype = wintypes.HWND
_u.GetDpiForWindow.restype = wintypes.UINT
_u.GetDpiForWindow.argtypes = [wintypes.HWND]
_u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
_dwm = ctypes.windll.dwmapi
_dwm.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD,
                                       ctypes.c_void_p, wintypes.DWORD]
_u.IsWindowVisible.argtypes = [wintypes.HWND]
_u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_ENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
_u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
_u.CreateWindowExW.restype = wintypes.HWND
_u.CreateWindowExW.argtypes = [
    wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
]
_u.DestroyWindow.argtypes = [wintypes.HWND]
_u.DefWindowProcW.restype = ctypes.c_ssize_t
_u.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT,
                              wintypes.WPARAM, wintypes.LPARAM]
_u.SetForegroundWindow.argtypes = [wintypes.HWND]
_u.GetSysColorBrush.restype = wintypes.HBRUSH
_u.GetSysColorBrush.argtypes = [wintypes.DWORD]
_u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int,
                            ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
_u.SendMessageW.restype = ctypes.c_ssize_t
_u.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT,
                            wintypes.WPARAM, wintypes.LPARAM]
_gdi = ctypes.windll.gdi32
_gdi.CreateSolidBrush.restype = wintypes.HBRUSH
_gdi.CreateSolidBrush.argtypes = [wintypes.DWORD]
_gdi.CreateFontW.restype = wintypes.HFONT
_gdi.CreateFontW.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                             ctypes.c_int, wintypes.DWORD, wintypes.DWORD,
                             wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                             wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                             wintypes.LPCWSTR]
_gdi.SetBkMode.argtypes = [wintypes.HDC, ctypes.c_int]
_gdi.SetBkColor.argtypes = [wintypes.HDC, wintypes.DWORD]
_gdi.SetTextColor.argtypes = [wintypes.HDC, wintypes.DWORD]
_white_brush = _gdi.CreateSolidBrush(0xFFFFFF)
_k.GetModuleHandleW.restype = wintypes.HMODULE

LRESULT = ctypes.c_ssize_t
_WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT,
                              wintypes.WPARAM, wintypes.LPARAM)
_HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM,
                               wintypes.LPARAM)

_url = ""
_prompting = False
_close_armed = False
_mouse_hook = None
_keyboard_hook = None
_mouse_proc = None
_keyboard_proc = None
_class_registered = False
_state = {"result": -1, "hwnd": None}
_wndproc_ref = None


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("pt", wintypes.POINT),
                ("mouseData", wintypes.DWORD),
                ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_void_p)]


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wintypes.DWORD),
                ("scanCode", wintypes.DWORD),
                ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_void_p)]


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


def _log(msg: str) -> None:
    try:
        p = os.path.join(os.environ.get("TEMP", r"D:\temp"), "substudio_closeui.log")
        with open(p, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%H:%M:%S')} {msg}\n")
    except Exception:
        pass


def _ui_hwnd():
    """找当前可见的主界面窗口；最小化到托盘后隐藏的旧窗口不算。"""
    found = {"hwnd": None}

    def cb(hwnd, _lparam):
        try:
            if not _u.IsWindowVisible(hwnd):
                return True
            n = _u.GetWindowTextLengthW(hwnd)
            title = ctypes.create_unicode_buffer(n + 1)
            _u.GetWindowTextW(hwnd, title, n + 1)
            if title.value != "字幕工坊":
                return True
            cls = ctypes.create_unicode_buffer(128)
            _u.GetClassNameW(hwnd, cls, 128)
            if cls.value == "Chrome_WidgetWin_1":
                found["hwnd"] = hwnd
                return False
        except Exception:
            pass
        return True

    try:
        _u.EnumWindows(_ENUMPROC(cb), 0)
    except Exception:
        pass
    return found["hwnd"]


def _prompt_wndproc(hwnd, msg, wparam, lparam):
    try:
        if msg == WM_COMMAND:
            _state["result"] = int(wparam) & 0xFFFF
            _u.DestroyWindow(hwnd)
            return 0
        if msg == WM_CTLCOLORSTATIC:
            try:
                hdc = wintypes.HDC(wparam)
                _gdi.SetBkMode(hdc, 1)  # TRANSPARENT
                _gdi.SetBkColor(hdc, 0xFFFFFF)
                _gdi.SetTextColor(hdc, 0x1F2937)
                return _white_brush
            except Exception:
                return 0
        if msg == WM_CLOSE:
            # 关闭这个选择窗口本身 = 取消，不关闭主界面
            _state["result"] = -1
            _u.DestroyWindow(hwnd)
            return 0
        if msg == WM_DESTROY:
            _state["hwnd"] = None
            return 0
        return _u.DefWindowProcW(hwnd, msg, wparam, lparam)
    except Exception:
        return 0


def _register_prompt_class() -> None:
    global _class_registered, _wndproc_ref
    if _class_registered:
        return
    _wndproc_ref = _WNDPROC(_prompt_wndproc)
    hinst = _k.GetModuleHandleW(None)
    wc = WNDCLASSW()
    wc.lpfnWndProc = ctypes.cast(_wndproc_ref, ctypes.c_void_p)
    wc.hInstance = hinst
    wc.hbrBackground = _white_brush
    wc.lpszClassName = "SubStudioClosePrompt"
    try:
        _u.RegisterClassW(ctypes.byref(wc))
    except Exception:
        pass
    _class_registered = True


def _choice(title: str, text: str, first: str, second: str,
            third: str = "", width: int = 0, height: int = 280) -> int:
    """返回 1/2/3=按钮，-1=取消/关闭。"""
    global _prompting
    if _prompting:
        return -1
    if not width:
        width = 680 if third else 520
    _prompting = True
    try:
        _register_prompt_class()
        ui = _ui_hwnd()
        x = y = 200
        if ui:
            r = wintypes.RECT()
            _u.GetWindowRect(ui, ctypes.byref(r))
            x = max(0, (r.left + r.right - width) // 2)
            y = max(0, (r.top + r.bottom - height) // 2)
        _state["result"] = -1
        hwnd = _u.CreateWindowExW(
            WS_EX_TOPMOST, "SubStudioClosePrompt", title,
            WS_POPUP | WS_CAPTION | WS_SYSMENU | WS_VISIBLE, x, y, width, height,
            ui if ui else None, None, _k.GetModuleHandleW(None), None)
        if not hwnd:
            return -1
        _state["hwnd"] = hwnd
        # 有些桌面/DWM 情况下只写 WS_EX_TOPMOST 仍会被主界面盖住，再显式置顶。
        _u.SetWindowPos(hwnd, wintypes.HWND(-1), 0, 0, 0, 0, 0x0002 | 0x0001 | 0x0040)
        hinst = _k.GetModuleHandleW(None)
        font_title = _gdi.CreateFontW(-20, 0, 0, 0, 600, 0, 0, 0, 1, 0, 0, 0, 0,
                                      "Microsoft YaHei UI")
        font_body = _gdi.CreateFontW(-17, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 0, 0,
                                     "Microsoft YaHei UI")
        parts = str(text or "").split("\n\n", 1)
        head = parts[0]
        body = parts[1] if len(parts) > 1 else ""
        st1 = _u.CreateWindowExW(0, "STATIC", head,
                                 WS_CHILD | WS_VISIBLE | 0x00000000,
                                 24, 18, width - 48, 34, hwnd, None, hinst, None)
        st2 = _u.CreateWindowExW(0, "STATIC", body,
                                 WS_CHILD | WS_VISIBLE | 0x00000000,
                                 24, 56, width - 48, 80, hwnd, None, hinst, None)
        by = height - 135
        b1 = _u.CreateWindowExW(0, "BUTTON", first,
                                WS_CHILD | WS_VISIBLE | BS_PUSHBUTTON,
                                30, by, 200, 44, hwnd,
                                ctypes.c_void_p(1), hinst, None)
        b2 = _u.CreateWindowExW(0, "BUTTON", second,
                                WS_CHILD | WS_VISIBLE | BS_PUSHBUTTON,
                                (width // 2 - 100) if third else (width - 230), by, 200, 44, hwnd,
                                ctypes.c_void_p(2), hinst, None)
        b3 = None
        if third:
            b3 = _u.CreateWindowExW(0, "BUTTON", third,
                                    WS_CHILD | WS_VISIBLE | BS_PUSHBUTTON,
                                    width - 230, by, 200, 44, hwnd,
                                    ctypes.c_void_p(3), hinst, None)
        if font_title and st1:
            _u.SendMessageW(st1, 0x0030, font_title, 1)
        for ctl in (st2, b1, b2, b3):
            if font_body and ctl:
                _u.SendMessageW(ctl, 0x0030, font_body, 1)
        _u.ShowWindow(hwnd, SW_SHOW)
        _u.SetForegroundWindow(hwnd)
        _log(f"shown {hwnd} visible={_u.IsWindowVisible(hwnd)}")
        msg = wintypes.MSG()
        while _state["hwnd"] is not None:
            got = _u.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if got <= 0:
                break
            _u.TranslateMessage(ctypes.byref(msg))
            _u.DispatchMessageW(ctypes.byref(msg))
            if _state["hwnd"] is None:
                break
        return int(_state["result"])
    except Exception as exc:
        _log(f"choice error {exc!r}")
        return -1
    finally:
        _prompting = False


def _busy() -> int:
    try:
        from . import store
        return int(store.busy_count())
    except Exception:
        return 0


def _quit(force: bool) -> None:
    try:
        req = urllib.request.Request(
            _url + "api/quit",
            data=json.dumps({"force": force}).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        urllib.request.urlopen(req, timeout=3).read()
    except Exception:
        pass
    time.sleep(0.5)
    os._exit(0)


def after_close(url: str = "") -> None:
    """安全模式：不装系统钩子；窗口关闭后询问退出还是留在托盘。"""
    global _url
    if url:
        _url = url
    r = _choice(
        "字幕工坊",
        "窗口已关闭。\n\n"
        "退出会结束程序；最小化到托盘会继续在后台运行。",
        "退出字幕工坊", "最小化到托盘")
    if r == 1:
        confirm_exit(_url)


def confirm_exit(url: str = "") -> None:
    global _url
    if url:
        _url = url
    busy = _busy()
    if busy:
        r = _choice(
            "字幕工坊",
            f"还有 {busy} 个任务正在处理中。\n\n"
            "退出会中断这些任务，并把它们标记为失败。",
            "仍然退出", "最小化到托盘", "取消")
        if r == 1:
            _quit(True)
        elif r == 2:
            # 原生 WebView2 窗口不能用 _ui_hwnd（它只找 Edge/Chrome 窗口）。
            try:
                from .ui_host import hide as _hide_ui
                if _hide_ui():
                    return
            except Exception:
                pass
            hwnd = _ui_hwnd()
            if hwnd:
                _u.ShowWindow(hwnd, SW_HIDE)
        return
    _quit(False)


def _on_close_request() -> None:
    global _close_armed
    if _prompting:
        return
    hwnd = _ui_hwnd()
    try:
        r = _choice(
            "字幕工坊",
            "关闭窗口前请选择：\n\n"
            "退出会结束程序；最小化到托盘会继续在后台运行。",
            "退出字幕工坊", "最小化到托盘")
        if r == 1:
            confirm_exit(_url)
        elif r == 2:
            if hwnd:
                _u.ShowWindow(hwnd, SW_HIDE)
    finally:
        _close_armed = False


def _physical_rect(hwnd):
    """鼠标钩子坐标是物理像素；普通 GetWindowRect 在非 DPI 感知进程里是逻辑像素。"""
    r = wintypes.RECT()
    try:
        if _dwm.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(r),
                                      ctypes.sizeof(r)) == 0 and r.right > r.left:
            return r
    except Exception:
        pass
    if not _u.GetWindowRect(hwnd, ctypes.byref(r)):
        return None
    try:
        dpi = int(_u.GetDpiForWindow(hwnd) or 96)
        if dpi != 96:
            scale = dpi / 96.0
            r.left = int(r.left * scale)
            r.top = int(r.top * scale)
            r.right = int(r.right * scale)
            r.bottom = int(r.bottom * scale)
    except Exception:
        pass
    return r


def _is_close_point(pt) -> bool:
    hwnd = _ui_hwnd()
    if not hwnd:
        return False
    try:
        # 用户点标题栏时，主界面一定在前台。不要用 WindowFromPoint：
        # 本进程不是 DPI 感知进程，物理坐标与它看到的逻辑坐标会错位。
        fg = _u.GetForegroundWindow()
        if _u.GetAncestor(fg, GA_ROOT) != hwnd:
            return False
    except Exception:
        return False
    r = _physical_rect(hwnd)
    if not r:
        return False
    # 物理像素下，标准 Windows 关闭按钮在右上角约 70x60 的区域
    return pt.x >= r.right - 70 and pt.y <= r.top + 60


def _mouse_proc_impl(ncode, wparam, lparam):
    global _close_armed
    try:
        if ncode >= 0:
            data = ctypes.cast(lparam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
            if int(wparam) == WM_LBUTTONDOWN:
                close = _is_close_point(data.pt)
                _log(f"mouse down {data.pt.x},{data.pt.y} close={close}")
                if close:
                    _close_armed = True
                    if not _prompting:
                        # 关键：绝不能在低级鼠标钩子回调里开模态窗口，
                        # 那会把系统鼠标消息卡住，表现为全系统鼠标失灵。
                        threading.Thread(target=_on_close_request, daemon=True).start()
                    return 1
                _close_armed = False
            elif int(wparam) == WM_LBUTTONUP and _close_armed:
                # 只吞掉仍落在关闭按钮上的抬起，绝不能拦全系统鼠标抬起。
                _close_armed = False
                if _is_close_point(data.pt):
                    _log("mouse up swallowed at close button")
                    return 1
    except Exception:
        pass
    return _u.CallNextHookEx(None, ncode, wparam, lparam)


def _keyboard_proc_impl(ncode, wparam, lparam):
    try:
        if ncode >= 0 and int(wparam) == WM_KEYDOWN and not _prompting:
            data = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
            if int(data.vkCode) == VK_F4 and (_u.GetAsyncKeyState(VK_MENU) & 0x8000):
                hwnd = _ui_hwnd()
                if hwnd:
                    fg = _u.GetForegroundWindow()
                    try:
                        fg = _u.GetAncestor(fg, GA_ROOT)
                    except Exception:
                        pass
                    if fg == hwnd:
                        if not _prompting:
                            threading.Thread(target=_on_close_request, daemon=True).start()
                        return 1
    except Exception:
        pass
    return _u.CallNextHookEx(None, ncode, wparam, lparam)


def install(url: str) -> bool:
    """在托盘消息循环所在线程调用。"""
    global _url, _mouse_hook, _keyboard_hook, _mouse_proc, _keyboard_proc
    if os.name != "nt":
        return False
    _url = url
    try:
        _u.SetWindowsHookExW.restype = ctypes.c_void_p
        _u.SetWindowsHookExW.argtypes = [ctypes.c_int, _HOOKPROC,
                                         wintypes.HINSTANCE, wintypes.DWORD]
        hinst = _k.GetModuleHandleW(None)
        _mouse_proc = _HOOKPROC(_mouse_proc_impl)
        _keyboard_proc = _HOOKPROC(_keyboard_proc_impl)
        _mouse_hook = _u.SetWindowsHookExW(WH_MOUSE_LL, _mouse_proc, hinst, 0)
        _keyboard_hook = _u.SetWindowsHookExW(WH_KEYBOARD_LL, _keyboard_proc, hinst, 0)
        _log(f"install mouse={_mouse_hook} key={_keyboard_hook} err={_k.GetLastError()}")
        return bool(_mouse_hook or _keyboard_hook)
    except Exception as exc:
        _log(f"install error {exc!r}")
        return False


def uninstall() -> None:
    global _mouse_hook, _keyboard_hook
    try:
        if _mouse_hook:
            _u.UnhookWindowsHookEx(ctypes.c_void_p(_mouse_hook))
        if _keyboard_hook:
            _u.UnhookWindowsHookEx(ctypes.c_void_p(_keyboard_hook))
    except Exception:
        pass
    _mouse_hook = _keyboard_hook = None
