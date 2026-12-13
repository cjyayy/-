# -*- coding: utf-8 -*-
"""系统文件选择框（Win32 GetOpenFileNameW）。

两个坑，都已经踩过：
1. lpstrFile 声明成 LPWSTR，必须把缓冲区 cast 成指针再赋值，
   直接赋 c_wchar 数组会抛 "incompatible types"，对话框根本弹不出来。
2. hwndOwner 不能填“别的进程的窗口”（比如浏览器），
   GetOpenFileNameW 会直接失败并返回 0xFFFF。这里留 NULL，
   弹出后用后台线程把窗口居中、置顶、抢前台。
"""
from __future__ import annotations

import ctypes
import threading
import time
from ctypes import wintypes
from typing import Optional, Tuple

OFN_READONLY = 0x00000001
OFN_NOCHANGEDIR = 0x00000008
OFN_PATHMUSTEXIST = 0x00000800
OFN_FILEMUSTEXIST = 0x00001000
OFN_EXPLORER = 0x00080000

TITLE = "选择视频文件"
HWND_TOPMOST = -1
HWND_NOTOPMOST = -2
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
WM_CLOSE = 0x0010


class BROWSEINFOW(ctypes.Structure):
    _fields_ = [("hwndOwner", wintypes.HWND), ("pidlRoot", ctypes.c_void_p),
                ("pszDisplayName", wintypes.LPWSTR), ("lpszTitle", wintypes.LPCWSTR),
                ("ulFlags", wintypes.UINT), ("lpfn", ctypes.c_void_p),
                ("lParam", wintypes.LPARAM), ("iImage", ctypes.c_int)]


BIF_RETURNONLYFSDIRS = 0x0001
BIF_NEWDIALOGSTYLE = 0x0040
BIF_EDITBOX = 0x0010


class OPENFILENAMEW(ctypes.Structure):
    _fields_ = [
        ("lStructSize", wintypes.DWORD),
        ("hwndOwner", wintypes.HWND),
        ("hInstance", wintypes.HINSTANCE),
        ("lpstrFilter", wintypes.LPCWSTR),
        ("lpstrCustomFilter", wintypes.LPWSTR),
        ("nMaxCustFilter", wintypes.DWORD),
        ("nFilterIndex", wintypes.DWORD),
        ("lpstrFile", wintypes.LPWSTR),
        ("nMaxFile", wintypes.DWORD),
        ("lpstrFileTitle", wintypes.LPWSTR),
        ("nMaxFileTitle", wintypes.DWORD),
        ("lpstrInitialDir", wintypes.LPCWSTR),
        ("lpstrTitle", wintypes.LPCWSTR),
        ("Flags", wintypes.DWORD),
        ("nFileOffset", wintypes.WORD),
        ("nFileExtension", wintypes.WORD),
        ("lpstrDefExt", wintypes.LPCWSTR),
        ("lCustData", wintypes.LPARAM),
        ("lpfnHook", ctypes.c_void_p),
        ("lpTemplateName", wintypes.LPCWSTR),
        ("pvReserved", ctypes.c_void_p),
        ("dwReserved", wintypes.DWORD),
        ("FlagsEx", wintypes.DWORD),
    ]


class RECT(ctypes.Structure):
    _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                ("right", wintypes.LONG), ("bottom", wintypes.LONG)]


def _watch_dialog(stop: threading.Event) -> None:
    """对话框是同步 API，没有回调能拿到句柄，只能在旁边盯着窗口出现。"""
    try:
        u32 = ctypes.windll.user32
        u32.FindWindowW.restype = ctypes.c_void_p
        u32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        for _ in range(120):
            if stop.is_set():
                return
            hwnd = u32.FindWindowW(None, TITLE)
            if hwnd:
                try:
                    rc = RECT()
                    u32.GetWindowRect(ctypes.c_void_p(hwnd), ctypes.byref(rc))
                    w, h = rc.right - rc.left, rc.bottom - rc.top
                    if w > 100 and h > 100:
                        sw, sh = u32.GetSystemMetrics(0), u32.GetSystemMetrics(1)
                        u32.MoveWindow(ctypes.c_void_p(hwnd),
                                       max(0, (sw - w) // 2), max(0, (sh - h) // 3),
                                       w, h, True)
                    u32.SetWindowPos(ctypes.c_void_p(hwnd), HWND_TOPMOST, 0, 0, 0, 0,
                                     SWP_NOSIZE | SWP_NOMOVE)
                    u32.SetWindowPos(ctypes.c_void_p(hwnd), HWND_NOTOPMOST, 0, 0, 0, 0,
                                     SWP_NOSIZE | SWP_NOMOVE)
                    u32.SetForegroundWindow(ctypes.c_void_p(hwnd))
                    u32.SetFocus(ctypes.c_void_p(hwnd))
                except Exception:
                    pass
                return
            time.sleep(0.05)
    except Exception:
        pass


def _win32_pick(start_dir: str = "") -> Tuple[Optional[str], str]:
    if not hasattr(ctypes, "windll"):
        return None, "unsupported"

    buf = ctypes.create_unicode_buffer(4096)
    ofn = OPENFILENAMEW()
    ofn.lStructSize = ctypes.sizeof(OPENFILENAMEW)
    ofn.hwndOwner = None          # 不能用别的进程窗口，否则直接失败
    ofn.lpstrFilter = (
        "常见视频\0"
        "*.mp4;*.m4v;*.mkv;*.mov;*.avi;*.wmv;*.flv;*.webm;*.ts;*.m2ts;*.mpg;*.mpeg;"
        "*.3gp;*.ogv;*.asf;*.rm;*.rmvb;*.f4v;*.vob;*.divx;*.mts\0"
        "所有文件\0*.*\0\0"
    )
    ofn.lpstrFile = ctypes.cast(buf, wintypes.LPWSTR)
    ofn.nMaxFile = len(buf)
    ofn.lpstrTitle = TITLE
    ofn.lpstrInitialDir = start_dir or None
    ofn.Flags = (OFN_EXPLORER | OFN_FILEMUSTEXIST | OFN_PATHMUSTEXIST | OFN_NOCHANGEDIR)

    stop = threading.Event()
    threading.Thread(target=_watch_dialog, args=(stop,), daemon=True).start()

    fn = ctypes.windll.comdlg32.GetOpenFileNameW
    fn.argtypes = [ctypes.POINTER(OPENFILENAMEW)]
    fn.restype = wintypes.BOOL
    try:
        ok = fn(ctypes.byref(ofn))
    finally:
        stop.set()

    if ok:
        return buf.value or None, ""
    err = ctypes.windll.comdlg32.CommDlgExtendedError()
    if err:
        return None, f"文件对话框出错 (0x{err:X})"
    return None, ""


def _tk_pick(start_dir: str = "") -> Tuple[Optional[str], str]:
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        path = filedialog.askopenfilename(
            title=TITLE,
            initialdir=start_dir or None,
            filetypes=[("视频文件", "*.mp4 *.mkv *.mov *.avi *.webm *.flv *.wmv"),
                       ("所有文件", "*.*")],
        )
        root.destroy()
        return (path or None), ""
    except Exception as exc:
        return None, f"无法打开文件对话框：{exc}"


def pick_video(start_dir: str = "") -> Tuple[Optional[str], str]:
    """返回 (路径, 错误信息)。用户取消时两者都为空。"""
    try:
        if hasattr(ctypes, "windll"):
            return _win32_pick(start_dir)
    except Exception as exc:
        return None, f"系统文件框不可用：{exc}"
    return _tk_pick(start_dir)

def _win32_pick_folder(start_dir: str = "") -> Tuple[Optional[str], str]:
    if not hasattr(ctypes, "windll"):
        return None, "unsupported"
    buf = ctypes.create_unicode_buffer(4096)
    bi = BROWSEINFOW()
    bi.hwndOwner = None
    bi.pszDisplayName = ctypes.cast(buf, wintypes.LPWSTR)
    bi.lpszTitle = "选择包含视频的文件夹"
    bi.ulFlags = BIF_RETURNONLYFSDIRS | BIF_NEWDIALOGSTYLE | BIF_EDITBOX
    bi.lpfn = None
    bi.lParam = 0
    try:
        pidl = ctypes.windll.shell32.SHBrowseForFolderW(ctypes.byref(bi))
        if not pidl:
            return None, ""
        path_buf = ctypes.create_unicode_buffer(4096)
        ctypes.windll.shell32.SHGetPathFromIDListW(pidl, path_buf)
        return (path_buf.value or None, "")
    except Exception as exc:
        return None, f"没法打开文件夹对话框：{exc}"


def _tk_pick_folder(start_dir: str = "") -> Tuple[Optional[str], str]:
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        path = filedialog.askdirectory(title="选择包含视频的文件夹",
                                       initialdir=start_dir or None)
        root.destroy()
        return (path or None), ""
    except Exception as exc:
        return None, f"无法打开文件夹对话框：{exc}"


def pick_folder(start_dir: str = "") -> Tuple[Optional[str], str]:
    """选择文件夹（用于「读取文件夹里所有视频」）。"""
    try:
        if hasattr(ctypes, "windll"):
            if "BROWSEINFOW" in globals():
                return _win32_pick_folder(start_dir)
    except Exception as exc:
        return None, f"系统文件夹框不可用：{exc}"
    return _tk_pick_folder(start_dir)
