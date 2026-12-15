# -*- coding: utf-8 -*-
"""桌面实时字幕悬浮窗（Windows / Tkinter）。

由主程序在实时字幕开始时启动：字幕窗口置顶，直接盖在直播/播放器上。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import ctypes
import tkinter as tk
import urllib.request
from .translate import _urlopen
from pathlib import Path
from typing import Any, Dict, List, Optional

from .common import DATA_DIR, load_settings


def _api(port: int, path: str) -> Optional[Dict[str, Any]]:
    try:
        with _urlopen(urllib.request.Request(f"http://127.0.0.1:{port}{path}"), 3) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:
        return None


def _port() -> int:
    try:
        return int(json.loads((DATA_DIR / "instance.json").read_text(encoding="utf-8"))["port"])
    except Exception:
        return 0


def launch() -> bool:
    """启动独立悬浮窗进程；已有进程则直接返回。"""
    port = _port()
    if not port:
        return False
    pid_file = DATA_DIR / "live_overlay.pid"
    try:
        if pid_file.exists():
            old = int(pid_file.read_text(encoding="utf-8").strip() or 0)
            if old:
                subprocess.run(["taskkill", "/PID", str(old), "/F"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass
    if getattr(sys, "frozen", False):
        cmd = [sys.executable, "--live-overlay", str(port)]
    else:
        cmd = [sys.executable, str(Path(sys.argv[0]).resolve()), "--live-overlay", str(port)]
    flags = 0x08000000 if os.name == "nt" else 0
    try:
        p = subprocess.Popen(cmd, creationflags=flags,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             close_fds=True)
        pid_file.write_text(str(p.pid), encoding="utf-8")
        return True
    except Exception:
        return False


def _font_tuple(family: str, size: int, bold: bool, italic: bool):
    style = []
    if bold:
        style.append("bold")
    if italic:
        style.append("italic")
    return (family or "Microsoft YaHei", max(8, int(size)), " ".join(style)) if style \
        else (family or "Microsoft YaHei", max(8, int(size)))


class Overlay:
    def __init__(self, port: int):
        self.port = port
        self.root = tk.Tk()
        self.root.title("实时字幕")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        # 关键颜色透明：背景色不显示，文字仍然可见；背景不透明度用 stipple 模拟。
        self.key = "#010203"
        self.root.configure(bg=self.key)
        try:
            self.root.attributes("-transparentcolor", self.key)
        except Exception:
            pass
        self.w = self.root.winfo_screenwidth()
        self.h = 190
        self.cfg: Dict[str, Any] = {}
        self.last_id = 0
        self.captions: List[Dict[str, Any]] = []
        self.last_running = False
        self.stopped_at = 0.0
        self._drag = (0, 0)
        self._placed = False
        self._pos_mode = ""
        self._saved_pos = None
        self._pos_file = DATA_DIR / "live_overlay_pos.json"
        try:
            raw = json.loads(self._pos_file.read_text(encoding="utf-8"))
            x, y = int(raw.get("x")), int(raw.get("y"))
            self._saved_pos = (x, y)
        except Exception:
            self._saved_pos = None

        self.canvas = tk.Canvas(self.root, bg=self.key, highlightthickness=0,
                                width=self.w, height=self.h)
        self.canvas.pack(fill="both", expand=True)
        self.root.bind("<Escape>", lambda e: self.close())
        self.root.bind("<ButtonPress-1>", self._press)
        self.root.bind("<B1-Motion>", self._drag_move)
        self.root.bind("<ButtonRelease-1>", self._release)
        self.root.bind("<Button-3>", self._menu)
        self._place()
        self.refresh()

    def _place(self) -> None:
        if self._saved_pos:
            x, y = self._saved_pos
            self.root.geometry(f"{self.w}x{self.h}+{int(x)}+{int(y)}")
            self._placed = True
            return
        pos = str((self.cfg.get("subtitle") or {}).get("overlay_position") or "bottom")
        sh = self.root.winfo_screenheight()
        y = 40 if pos == "top" else max(0, sh - self.h - 100)
        self.root.geometry(f"{self.w}x{self.h}+0+{y}")
        self._pos_mode = pos
        self._placed = True

    def _press(self, e) -> None:
        self._drag = (e.x_root, e.y_root)

    def _drag_move(self, e) -> None:
        dx = e.x_root - self._drag[0]
        dy = e.y_root - self._drag[1]
        self._drag = (e.x_root, e.y_root)
        g = self.root.geometry().split("+")
        x = int(g[1]) + dx
        y = int(g[2]) + dy
        self.root.geometry(f"+{x}+{y}")
        self._saved_pos = (x, y)

    def _release(self, e) -> None:
        if self._saved_pos:
            try:
                self._pos_file.write_text(
                    json.dumps({"x": self._saved_pos[0], "y": self._saved_pos[1]}),
                    encoding="utf-8")
            except Exception:
                pass

    def _menu(self, e) -> None:
        m = tk.Menu(self.root, tearoff=0)
        m.add_command(label="关闭字幕窗口", command=self.close)
        try:
            m.tk_popup(e.x_root, e.y_root)
        finally:
            m.grab_release()

    def close(self) -> None:
        try:
            self.root.destroy()
        except Exception:
            pass

    def refresh(self) -> None:
        s = _api(self.port, "/api/settings")
        if s:
            self.cfg = s.get("live") or {}
            self._place()
            try:
                alpha = float((self.cfg.get("subtitle") or {}).get("overlay_opacity") or 0)
                # 不用窗口整体 alpha，否则文字也会被透明掉；背景在 draw() 里模拟。
                self.root.attributes("-alpha", 1.0)
            except Exception:
                pass
        st = _api(self.port, f"/api/live/state?after={self.last_id}")
        if st:
            caps = st.get("captions") or []
            self.captions.extend(caps)
            for c in caps:
                self.last_id = max(self.last_id, int(c.get("id") or 0))
            self.captions = self.captions[-30:]
            self.last_running = bool(st.get("running"))
            if self.last_running:
                self.stopped_at = 0.0
            elif self.stopped_at == 0.0:
                self.stopped_at = time.time()
            self.draw()
        else:
            self.canvas.delete("all")
            self.canvas.create_text(self.w // 2, self.h // 2,
                                    text="实时字幕服务未连接…", fill="#789",
                                    font=("Microsoft YaHei", 18))
        if self.stopped_at and time.time() - self.stopped_at > 2.0:
            self.close()
            return
        self.root.after(500, self.refresh)

    def _draw_line(self, x: int, y: int, text: str, font, fill: str,
                   outline: int, anchor: str) -> None:
        if not text:
            return
        if outline > 0:
            r = 1 if outline <= 2 else 2
            for dx, dy in ((-r, 0), (r, 0), (0, -r), (0, r), (-r, -r), (r, -r), (-r, r), (r, r)):
                self.canvas.create_text(x + dx, y + dy, text=text, font=font,
                                        fill="#000000", anchor=anchor,
                                        width=self.w - 90, justify="center")
        self.canvas.create_text(x, y, text=text, font=font, fill=fill,
                                anchor=anchor, width=self.w - 90, justify="center")

    def draw(self) -> None:
        self.canvas.delete("all")
        sub = self.cfg.get("subtitle") or {}
        try:
            opacity = max(0.0, min(1.0, float(sub.get("overlay_opacity") or 0)))
        except Exception:
            opacity = 0.0
        if opacity > 0:
            stipple = None
            if opacity < 0.18:
                stipple = "gray12"
            elif opacity < 0.38:
                stipple = "gray25"
            elif opacity < 0.62:
                stipple = "gray50"
            elif opacity < 0.9:
                stipple = "gray75"
            if stipple:
                self.canvas.create_rectangle(0, 0, self.w, self.h, fill="#000000",
                                             outline="", stipple=stipple)
            else:
                self.canvas.create_rectangle(0, 0, self.w, self.h, fill="#000000",
                                             outline="")
        align = str(sub.get("overlay_align") or "center")
        anchor = {"left": "w", "right": "e"}.get(align, "center")
        x = 45 if align == "left" else (self.w - 45 if align == "right" else self.w // 2)
        srccol = str(sub.get("src_color") or "#B9C5DB")
        dstcol = str(sub.get("dst_color") or "#FFFFFF")
        sfont = _font_tuple(str(sub.get("src_font") or "Microsoft YaHei"),
                            int(sub.get("src_size") or 20),
                            bool(sub.get("src_bold")), bool(sub.get("src_italic")))
        dfont = _font_tuple(str(sub.get("dst_font") or "Microsoft YaHei"),
                            int(sub.get("dst_size") or 38),
                            bool(sub.get("dst_bold")), bool(sub.get("dst_italic")))
        bilingual = bool(sub.get("bilingual", True))
        gap = max(0, min(40, int(sub.get("line_gap") or 6)))
        last = self.captions[-1] if self.captions else None
        if not last:
            self.canvas.create_text(self.w // 2, self.h // 2,
                                    text="等待声音…", fill="#7486a0",
                                    font=("Microsoft YaHei", 22))
            return
        # 屏幕字幕只显示当前一句，不显示历史；历史留在主界面并支持导出。
        # 当前译文/原文
        trans = str(last.get("translated") or "")
        orig = str(last.get("original") or "")
        if trans and bilingual and orig:
            base = self.h - 58
            self._draw_line(x, base, trans, dfont, dstcol,
                            int(sub.get("dst_outline") or 0), anchor)
            self._draw_line(x, base - max(24, int(sub.get("dst_size") or 38) + 4),
                            orig, sfont, srccol,
                            int(sub.get("src_outline") or 0), anchor)
        else:
            text = trans or orig
            self._draw_line(x, self.h - 48, text, dfont, dstcol,
                            int(sub.get("dst_outline") or 0), anchor)


def run(port: int) -> None:
    try:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass
        ov = Overlay(port)
        ov.root.mainloop()
    except Exception:
        try:
            import traceback
            from .common import LOG_DIR
            with open(LOG_DIR / "overlay.log", "a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S\n"))
                f.write(traceback.format_exc() + "\n")
        except Exception:
            pass
