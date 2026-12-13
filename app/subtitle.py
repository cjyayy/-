# -*- coding: utf-8 -*-
"""字幕构建与解析：ASS（烧录用）与 SRT（交付用）。

版式是这部分的重点：
* 没有原字幕时，中文贴底，双语则原文在中文下方；
* 有烧录原字幕时，中文整体上移，落在原字幕上方；
* 有内嵌软字幕且选择保留时，把原字幕烧在底部、中文叠在其上。
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from .segment import disp_len, wrap_text


# ---------------------------------------------------------------- 时间
def ms_to_ass(ms: int) -> str:
    ms = max(0, int(ms))
    h, rem = divmod(ms, 3600000)
    m, rem = divmod(rem, 60000)
    s, cs = divmod(rem, 1000)
    return f"{h:d}:{m:02d}:{s:02d}.{cs // 10:02d}"


def ms_to_srt(ms: int) -> str:
    ms = max(0, int(ms))
    h, rem = divmod(ms, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms2 = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms2:03d}"


def ass_to_ms(t: str) -> int:
    m = re.match(r"(\d+):(\d+):(\d+)[.:](\d+)", t.strip())
    if not m:
        return 0
    h, mi, s, cs = int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4)
    frac = int(cs) / (10 ** len(cs)) if len(cs) <= 2 else int(cs) / 1000
    return int((h * 3600 + mi * 60 + s + frac) * 1000)


def srt_to_ms(t: str) -> int:
    m = re.match(r"(\d+):(\d+):(\d+)[,.](\d+)", t.strip())
    if not m:
        return 0
    frac = m.group(4)
    if len(frac) == 1:
        ms = int(frac) * 100
    elif len(frac) == 2:
        ms = int(frac) * 10
    else:
        ms = int(frac[:3])
    return int((int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))) * 1000 + ms)


# ---------------------------------------------------------------- 解析
_COMMON_CN = set(
    "的一是不了在人有我他这为之大来以个中上们到说国和地也子时道出而要于就下得可你年生"
    "自会那后能对着事其里所去行过家十用发天如然作方成者多日都三小军二无同么经法当起与"
    "好看学进种将还分此心前面又定见只主没公从很加想现实最但把被给等新两间由长问手")


def _text_score(s: str) -> int:
    bad = s.count("\ufffd")
    common = sum(1 for ch in s if ch in _COMMON_CN)
    ctrl = sum(1 for ch in s if ord(ch) < 32 and ch not in "\r\n\t")
    return common * 2 - bad * 20 - ctrl * 5


def _read_text(path: str | Path) -> str:
    """字幕文件编码很杂：UTF-8 / UTF-8 BOM / GBK(GB18030) / Big5 / UTF-16 都试着读。
    直接按 utf-8 errors=replace 会把 GBK 中文字幕读成一堆 �。
    """
    raw = Path(path).read_bytes()
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        try:
            return raw.decode("utf-16")
        except UnicodeDecodeError:
            pass
    # 无 BOM 的 UTF-16：ASCII 字符会隔一个字节出现一个 0
    if raw.count(b"\x00") > max(8, len(raw) // 4):
        for enc in ("utf-16-le", "utf-16-be"):
            try:
                cand = raw.decode(enc)
                if _text_score(cand) >= 0:
                    return cand
            except UnicodeDecodeError:
                continue
    best, best_score = None, None
    for enc in ("utf-8-sig", "gb18030", "big5"):
        try:
            cand = raw.decode(enc)
        except UnicodeDecodeError:
            continue
        score = _text_score(cand)
        if best is None or score > best_score:
            best, best_score = cand, score
    if best is not None:
        return best
    return raw.decode("utf-8", "replace")


def parse_srt(path: str | Path) -> List[Dict[str, object]]:
    raw = _read_text(path)
    raw = raw.replace("\r\n", "\n").replace("\r", "\n")
    cues: List[Dict[str, object]] = []
    blocks = re.split(r"\n\s*\n", raw.strip())
    for b in blocks:
        lines = [ln for ln in b.split("\n") if ln.strip()]
        if len(lines) < 2:
            continue
        ti = 0
        if re.match(r"^\d+$", lines[0].strip()):
            ti = 1
        if ti >= len(lines) or "-->" not in lines[ti]:
            continue
        left, _, right = lines[ti].partition("-->")
        text = "\n".join(lines[ti + 1:]).strip()
        text = re.sub(r"<[^>]+>", "", text)
        # 字幕组导出的 SRT 经常带 ASS 覆盖标签（{\an8}、{\i1}），
        # 不删掉会被当成正文显示成 ｛＼an8｝。
        text = re.sub(r"\{[^}]*\}", "", text)
        text = text.replace("\\h", " ").strip()
        cues.append({
            "start_ms": srt_to_ms(left.strip()),
            "end_ms": srt_to_ms(right.strip().split()[0] if right.strip() else "0"),
            "source": text,
        })
    return cues


def parse_any(path: str | Path) -> List[Dict[str, object]]:
    p = Path(path)
    if p.suffix.lower() in (".ass", ".ssa"):
        return parse_ass(p)
    return parse_srt(p)


def parse_ass(path: str | Path) -> List[Dict[str, object]]:
    text = _read_text(path)
    cues: List[Dict[str, object]] = []
    in_events = False
    fields: List[str] = []
    for line in text.splitlines():
        s = line.strip()
        if s.lower().startswith("[events]"):
            in_events = True
            continue
        if s.startswith("[") and in_events and not s.lower().startswith("[events]"):
            in_events = False
        if not in_events:
            continue
        if s.lower().startswith("format:"):
            fields = [f.strip().lower() for f in s.split(":", 1)[1].split(",")]
            continue
        if not s.lower().startswith("dialogue:"):
            continue
        body = s.split(":", 1)[1]
        parts = body.split(",", max(0, len(fields) - 1)) if fields else body.split(",", 9)
        if len(parts) < 4:
            continue
        d = dict(zip(fields or ["layer", "start", "end", "style", "name",
                                "marginl", "marginr", "marginv", "effect", "text"], parts))
        txt = d.get("text", "")
        txt = txt.replace("\\N", "\n").replace("\\n", "\n")
        txt = txt.replace("\\h", " ")
        txt = re.sub(r"\{[^}]*\}", "", txt).strip()
        if not txt:
            continue
        cues.append({
            "start_ms": ass_to_ms(d.get("start", "0")),
            "end_ms": ass_to_ms(d.get("end", "0")),
            "source": txt,
        })
    return cues


# ---------------------------------------------------------------- 生成
def _ass_escape(text: str) -> str:
    return (text or "").replace("\\", "＼").replace("{", "｛").replace("}", "｝")


def _num(value: object, default: float) -> float:
    """配置里混进字符串/None 时不要炸，退回默认值。"""
    try:
        n = float(value)  # type: ignore[arg-type]
        return n if n == n else float(default)      # 过滤 NaN
    except (TypeError, ValueError):
        return float(default)


def merge_cfg(global_cfg: Dict[str, object], *overrides) -> Dict[str, object]:
    """字幕配置级联：全局 → 项目默认 → 单个视频 → 单条。

    只覆盖非空值，空字符串/None 表示“跟随上一级”。
    """
    out = dict(global_cfg or {})
    for ov in overrides:
        if not isinstance(ov, dict):
            continue
        for k, v in ov.items():
            if v is None or v == "":
                continue
            out[k] = v
    return out


def resolve_font_size(cfg: Dict[str, object], width: int, height: int) -> int:
    """按分辨率推算字号。

    * 以 1080p 为基准随高度缩放；
    * 同时受画面宽度约束：一行放得下 max_chars 个字，避免竖屏或窄画面溢出；
    * 自动模式保证最小可读性（不小于画面高度 3.2% 且不小于 15px），
      上限不超过画面高度 8.5%，防止小视频字号过小、大视频字号过大。
    """
    base = _num(cfg.get("font_size"), 52)
    by_height = base * height / 1080.0
    if not cfg.get("auto_font", True):
        return max(12, int(round(by_height)))

    max_chars = _num(cfg.get("max_chars"), 18)
    by_width = (width * 0.88) / max(4.0, max_chars)
    size = min(by_height, by_width)
    size = max(size, height * 0.032, 15.0)
    size = min(size, height * 0.085)
    return max(12, int(round(size)))


def _safe_font(name: object, fallback: str) -> str:
    """字体名会直接拼进 ASS 的逗号分隔字段里：里头的逗号/引号/换行必须清掉，
    否则样式字段会被挤乱（23 个字段变 24 个），位置和边距全错。"""
    s = re.sub(r"[,，\r\n\t]", " ", str(name or ""))
    s = s.replace('"', "").replace("{", "").replace("}", "").strip()
    s = re.sub(r"\s+", " ", s)
    return s[:60] or fallback


def _style(name: str, font: str, size: int, margin_v: int, primary: str = "&H00FFFFFF",
           outline: int = 2, shadow: float = 0.8, bold: int = 0, align: int = 2) -> str:
    return (
        f"Style: {name},{font},{size},{primary},&H000000FF,&H00000000,&H64000000,"
        f"{1 if bold else 0},0,0,0,100,100,0,0,1,{outline},{shadow},{align},60,60,{margin_v},1"
    )


def build_ass(cues: Sequence[Dict[str, object]], out_path: str | Path,
              width: int, height: int, cfg: Dict[str, object],
              layout: Optional[Dict[str, object]] = None) -> Path:
    """生成烧录用 ASS。

    layout:
      band_top  : 已有（烧录）字幕的顶部 y 坐标，None 表示没有
      bilingual : 是否同时显示原文
      source_cues : 需要一起烧录的原文（内嵌软字幕），按样式 ORIG 排在底部
    """
    layout = layout or {}
    bilingual = bool(layout.get("bilingual", True))
    band_top = layout.get("band_top")
    source_cues: Sequence[Dict[str, object]] = layout.get("source_cues") or []

    # 字号随分辨率缩放（以 1080p 为基准，并受画面宽度约束）
    size = resolve_font_size(cfg, width, height)
    line_h = int(size * 1.28)
    bottom_margin = max(10, int(round(_num(cfg.get("bottom_margin"), 40) * height / 1080.0)))
    gap = max(6, int(round(_num(cfg.get("band_gap"), 16) * height / 1080.0)))
    max_width = _num(cfg.get("max_chars"), 18)
    max_lines = int(_num(cfg.get("max_lines"), 2))
    cn_font = _safe_font(cfg.get("cn_font"), "Microsoft YaHei")
    latin_font = _safe_font(cfg.get("latin_font"), "Arial")
    base_color = _ass_color(str(cfg.get("color") or "")) or "&H00FFFFFF"
    try:
        base_outline = max(0.0, min(20.0, float(cfg.get("outline", 2) or 0)))
    except (TypeError, ValueError):
        base_outline = 2.0
    base_bold = 1 if cfg.get("bold") else 0
    # 原文是独立的一套样式，不能复用译文的中文字体/字号
    src_font = _safe_font(cfg.get("src_font"), latin_font)
    src_color = _ass_color(str(cfg.get("src_color") or "")) or "&H00E6E6E6"
    try:
        src_outline = max(0.0, min(20.0, float(cfg.get("src_outline", 2) or 0)))
    except (TypeError, ValueError):
        src_outline = 2.0
    try:
        src_scale = max(0.5, min(1.5, float(cfg.get("src_scale", 0.86) or 0.86)))
    except (TypeError, ValueError):
        src_scale = 0.86
    src_bold = 1 if cfg.get("src_bold") else 0
    src_size = max(8, int(round(size * src_scale)))
    # 纯转录/输出拉丁文字时用拉丁字体，中文场景仍用中文字体
    if layout.get("latin"):
        cn_font = latin_font

    # 谁需要额外画一条「原文」：
    #   burn_orig  : 内嵌软字幕被一起烧进画面（原来的字幕轨，放底部）
    #   show_src   : 没有原字幕，用户要双语（译文在上、原文在下）
    burn_orig = bool(source_cues) and bilingual
    show_src = bool(bilingual) and not source_cues and band_top is None

    styles: List[str] = []
    if burn_orig:
        # 把原字幕烧在底部，中文压在其上方
        cn_margin = bottom_margin + int(line_h * 1.3)
        styles.append(_style("ORIG", src_font, src_size, bottom_margin,
                             primary=src_color, outline=src_outline, bold=src_bold))
        styles.append(_style("CN", cn_font, size, cn_margin,
                             primary=base_color, outline=base_outline, bold=base_bold))
    elif band_top is not None:
        # 画面里本来就有字幕：中文整体上移到它上面，不再重复显示原文
        cn_margin = max(bottom_margin, int(height - float(band_top) + gap))
        styles.append(_style("CN", cn_font, size, cn_margin,
                             primary=base_color, outline=base_outline, bold=base_bold))
    elif show_src:
        # 双语：译文在上面那一行，原文贴底
        cn_margin = bottom_margin + int(line_h * 1.15)
        styles.append(_style("ORIG", src_font, src_size, bottom_margin,
                             primary=src_color, outline=src_outline, bold=src_bold))
        styles.append(_style("CN", cn_font, size, cn_margin,
                             primary=base_color, outline=base_outline, bold=base_bold))
    else:
        cn_margin = bottom_margin
        styles.append(_style("CN", cn_font, size, cn_margin,
                             primary=base_color, outline=base_outline, bold=base_bold))

    # 手动微调（审核页的上下按钮）
    shift = int(layout.get("cn_shift") or 0)
    if shift:
        for i, s in enumerate(styles):
            if s.startswith("Style: CN,"):
                parts = s.split(",")
                parts[21] = str(max(6, int(parts[21]) + shift))
                styles[i] = ",".join(parts)

    header = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {width}",
        f"PlayResY: {height}",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "YCbCr Matrix: TV.601",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
        "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        *styles,
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]

    events: List[str] = []
    # 多轨：同一时间可以有 A/B 两个说话人，用不同垂直位置叠放
    track_list = sorted({str(c.get("track") or "").strip()
                         for c in cues if str(c.get("track") or "").strip()})
    track_lane = {t: i for i, t in enumerate(track_list)}
    multi_track = len(track_list) > 1
    for c in cues:
        plain = str(c.get("final") or c.get("text") or "").strip()
        text = _ass_escape(plain)
        if not text:
            continue
        start = int(c.get("start_ms") or 0)
        end = int(c.get("end_ms") or 0)
        if end - start < 200:
            end = start + 700
        st = c.get("style") or {}
        # 单条样式覆盖时，按字号比例收窄折行宽度，避免大字溢出画面
        wrap_w = max_width
        try:
            if st.get("size"):
                wrap_w = max_width * max(0.4, min(3.0, size / float(st["size"])))
        except Exception:
            wrap_w = max_width
        wrapped = wrap_text(text, wrap_w, max_lines)
        lane = track_lane.get(str(c.get("track") or "").strip(), 0)
        lane_tags = ""
        if multi_track and c.get("track"):
            # 单条手动位置优先；否则按轨道往上叠一行
            if (st.get("pos_x") in (None, "") and st.get("pos_y") in (None, "")
                    and st.get("margin_v") in (None, "")):
                y = max(10, height - (cn_margin + lane * int(line_h * 1.3)))
                lane_tags = f"\\an2\\pos({width // 2},{y})"
        tags = lane_tags + _cue_tags(st, width, height)
        events.append(f"Dialogue: 0,{ms_to_ass(start)},{ms_to_ass(end)},CN,,0,0,0,,"
                      + (f"{{{tags}}}" if tags else "") + wrapped)
        # 双语：原文单独一条，排在译文下面（同一时间段）
        if show_src:
            src = _ass_escape(str(c.get("source") or "").strip())
            if src and src != text:
                src = wrap_text(src, max_width * 1.25, max_lines)
                events.append(f"Dialogue: 0,{ms_to_ass(start)},{ms_to_ass(end)},"
                              f"ORIG,,0,0,0,,{src}")

    if burn_orig:
        for c in source_cues:
            text = _ass_escape(str(c.get("source") or "").strip())
            if not text:
                continue
            text = wrap_text(text, max_width * 1.25, max_lines)
            events.append(
                f"Dialogue: 0,{ms_to_ass(int(c.get('start_ms') or 0))},"
                f"{ms_to_ass(int(c.get('end_ms') or 0))},ORIG,,0,0,0,,{text}"
            )

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(header + events) + "\n", encoding="utf-8")
    return out_path


def _ass_color(value: str) -> str:
    """#RRGGBB → ASS 的 &H00BBGGRR&"""
    h = str(value or "").strip().lstrip("#")
    if len(h) == 3:
        h = "".join(ch * 2 for ch in h)
    if len(h) != 6:
        return ""
    try:
        int(h, 16)
    except ValueError:
        return ""
    r, g, b = h[0:2], h[2:4], h[4:6]
    return f"&H00{b}{g}{r}&"


def _cue_tags(st: Dict[str, object], width: int, height: int) -> str:
    """把单条字幕的样式覆盖转成 ASS 内联标签。"""
    if not st:
        return ""
    out = ""
    # 字体名里的 {} 、逗号、反斜杠会破坏 ASS 覆盖块，必须清掉
    font = _safe_font(st.get("font"), "")
    for ch in (",", "\\", "{", "}", "\n", "\r"):
        font = font.replace(ch, "")
    if font:
        out += f"\\fn{font}"
    try:
        if st.get("size"):
            out += f"\\fs{max(1, min(999, int(float(st['size']))))}"
    except Exception:
        pass
    col = _ass_color(st.get("color") or "")
    if col:
        out += f"\\c{col}"
    if "bold" in st:
        out += "\\b1" if st.get("bold") else "\\b0"
    try:
        if st.get("outline") not in (None, ""):
            out += f"\\bord{max(0.0, min(20.0, float(st['outline']))):.1f}"
    except Exception:
        pass
    try:
        if st.get("pos_x") not in (None, "") and st.get("pos_y") not in (None, ""):
            px = max(0, min(width, int(float(st["pos_x"]))))
            py = max(0, min(height, int(float(st["pos_y"]))))
            out += f"\\an5\\pos({px},{py})"
        elif st.get("margin_v") not in (None, ""):
            mv = int(float(st["margin_v"]))
            out += f"\\an2\\pos({width // 2},{max(0, height - mv)})"
    except Exception:
        pass
    return out


def build_srt(cues: Sequence[Dict[str, object]], out_path: str | Path,
              bilingual: bool = False) -> Path:
    lines: List[str] = []
    n = 0
    for c in cues:
        cn = str(c.get("final") or c.get("text") or "").strip()
        if not cn:
            continue
        n += 1
        lines.append(str(n))
        lines.append(f"{ms_to_srt(int(c.get('start_ms') or 0))} --> {ms_to_srt(int(c.get('end_ms') or 0))}")
        body = cn
        if bilingual:
            src = str(c.get("source") or "").strip()
            if src and src != cn:
                body = cn + "\n" + src
        lines.append(body)
        lines.append("")
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines), encoding="utf-8-sig")
    return out_path


def cps_of(text: str, start_ms: int, end_ms: int) -> float:
    dur = max(0.2, (end_ms - start_ms) / 1000.0)
    return round(disp_len(text) / dur, 2)

