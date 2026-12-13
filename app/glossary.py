# -*- coding: utf-8 -*-
"""术语表文件导入 / 导出。

没做过术语表的人不会去手打「两列表格」，所以这里尽量宽容：
CSV（可带引号）、TSV、`原文=译文`、`原文->译文`、`原文→译文`、`原文：译文`、
以及「原文    译文」（两个以上空格）都能读；`#` 开头的行当注释跳过。
"""
from __future__ import annotations

import csv
import io
from typing import Dict, List, Optional, Tuple

MAX_ITEMS = 2000

# 第一行如果长这样，当成表头丢掉
_HEADER_SRC = {"src", "source", "term", "原文", "术语", "原文/专有名词", "原文词", "专有名词"}

_SEPS = ("\t", "=>", "->", "→", "=", "：", ":")


def _split_line(line: str) -> Optional[Tuple[str, str]]:
    # 带引号的 CSV 要优先按 CSV 解析，否则源词里的 : / = 会把它切断
    if line.startswith('"') and "," in line:
        try:
            row = next(csv.reader([line]))
            if len(row) >= 2:
                return row[0].strip(), row[1].strip()
        except Exception:
            pass
    for sep in _SEPS:
        if sep in line:
            a, b = line.split(sep, 1)
            return a.strip().strip('"').strip("'").strip(), \
                b.strip().strip('"').strip("'").strip()
    if "," in line or "，" in line:
        try:
            row = next(csv.reader([line]))
        except Exception:
            row = line.split(",")
        cells = [c.strip() for c in row]
        if len(cells) >= 2:
            # 只取前两列；第三列通常是备注/词性，不能拼进译文
            return cells[0], cells[1]
    idx = line.find("  ")
    if idx > 0:
        a, b = line[:idx].strip(), line[idx:].strip()
        if a and b:
            return a, b
    return None


def parse_text(text: str) -> Tuple[List[Dict[str, str]], List[str]]:
    """返回 (条目列表, 解析不了的行)。同样的原文只保留最后一条。"""
    items: Dict[str, Dict[str, str]] = {}
    errors: List[str] = []
    first = True
    for raw in (text or "").splitlines():
        line = raw.lstrip("\ufeff").strip()
        if not line or line.startswith("#") or line.startswith("//"):
            continue
        pair = _split_line(line)
        if not pair:
            errors.append(line[:60])
            continue
        src, dst = pair
        src, dst = src.strip(), dst.strip()
        if not src or not dst:
            errors.append(line[:60])
            continue
        if first:
            first = False
            if src.lower() in _HEADER_SRC:
                continue
        items[src] = {"src": src, "dst": dst}
        if len(items) >= MAX_ITEMS:
            break
    return list(items.values()), errors


def to_csv(items: List[Dict[str, str]]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["原文", "译文"])
    for it in items:
        writer.writerow([str(it.get("src") or ""), str(it.get("dst") or "")])
    # 带 BOM：Excel 直接双击打开中文不乱码
    return "\ufeff" + buf.getvalue()
