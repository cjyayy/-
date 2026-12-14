# -*- coding: utf-8 -*-
"""字幕断句：把连续的识别词流切成“一眼能读完”的字幕段。

核心是一个带约束的动态规划：不是按标点硬切，而是全局寻找
“时长合理、长度合适、尽量不切断语义”的切分方案。
"""
from __future__ import annotations

import math
import re
import unicodedata
from typing import Dict, List, Optional, Sequence, Tuple

STRONG_END = "。！？!?…"
WEAK_END = "，,、；;：:"
ALL_PUNCT = STRONG_END + WEAK_END + ".“”\"'（）()《》—–-"

_ABBREV = {
    "mr", "mrs", "ms", "dr", "prof", "sr", "jr", "st", "vs", "etc",
    "inc", "ltd", "co", "no", "vol", "fig", "jan", "feb", "mar", "apr",
    "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec",
}


def _sentence_break(text: str) -> bool:
    """判断文本是否已经到句末；英文缩写/小数/首字母不当作断点。"""
    t = (text or "").strip().rstrip("\"'”’)]}")
    if not t:
        return False
    if t[-1] in STRONG_END:
        return True
    if t[-1] != ".":
        return False
    words = t.split()
    last = words[-1].lower() if words else ""
    if last.rstrip(".") in _ABBREV:
        return False
    # initials / dotted abbreviations: U.S.A. / D.C. / p.m. / e.g.
    if re.fullmatch(r"(?:[a-z]\.)+[a-z]?\.?", last):
        return False
    if re.fullmatch(r"[a-z]\.", last):
        return False
    # decimal like 3.14
    if re.search(r"\d\.\d+$", t):
        return False
    return True

_CJK_RANGES = ((0x2E80, 0x9FFF), (0xF900, 0xFAFF), (0xFF00, 0xFFEF), (0x3000, 0x303F))


def is_cjk(ch: str) -> bool:
    o = ord(ch)
    return any(a <= o <= b for a, b in _CJK_RANGES)


def disp_len(text: str) -> float:
    """显示宽度：中日韩字符按 1，拉丁字符按 0.55 计。"""
    n = 0.0
    for ch in text or "":
        if ch in "\n\r\t":
            continue
        n += 1.0 if is_cjk(ch) else 0.55
    return n


def strip_punct(text: str) -> str:
    return (text or "").strip().strip(ALL_PUNCT).strip()


def _ends_with(text: str, chars: str) -> bool:
    t = (text or "").rstrip()
    return bool(t) and t[-1] in chars


def _width_until(text: str, limit: float) -> int:
    """返回从 0 开始、显示宽度不超过 limit 的最长前缀长度。"""
    acc = 0.0
    for i, ch in enumerate(text):
        acc += 1.0 if is_cjk(ch) else 0.55
        if acc > limit:
            return i
    return len(text)


def _split_even(text: str, max_lines: int) -> List[str]:
    """总宽度超过 max_width*max_lines 时按行数均分（追求视觉均衡）。"""
    target = disp_len(text) / max(1, max_lines)
    lines: List[str] = []
    rest = text
    while rest and len(lines) < max_lines - 1:
        pos = 1
        acc = 0.0
        for i, ch in enumerate(rest):
            acc += 1.0 if is_cjk(ch) else 0.55
            pos = i + 1
            if acc >= target:
                break
        # 拉丁文别把单词劈成两半：在切点前一小段里退回最近的空格
        if 1 < pos < len(rest) and rest[pos - 1] != " " and rest[pos] != " ":
            window = max(1, pos - max(3, len(rest) // 8))
            space = rest.rfind(" ", window, pos)
            if space > 0:
                pos = space
        cut = rest[:pos].strip()
        rest = rest[pos:].strip()
        if not cut:
            break
        lines.append(cut)
    if rest:
        lines.append(rest)
    return lines


def wrap_text(text: str, max_width: float = 18.0, max_lines: int = 2) -> str:
    """按显示宽度折行，返回带 \\N 的文本（ASS 换行符）。

    规则：每行尽量不超过 max_width，最多 max_lines 行。
    * 能装下时：贪心折行，断点优先落在标点/空格处，避免顶到画面边缘；
    * 装不下时（超长句）：按行数均分，保证至少不会出现「一行顶满、
      另一行只有几个字」的难看版式。ASS 里是 WrapStyle: 2（不自动折行），
      所以这里是唯一的机会。
    """
    text = re.sub(r"\s+", " ", (text or "").strip())
    if not text:
        return ""
    if disp_len(text) <= max_width or max_lines <= 1:
        return text

    total = disp_len(text)
    capacity = max_width * max_lines

    if total > capacity:
        return "\\N".join(_split_even(text, max_lines))

    lines: List[str] = []
    rest = text
    while rest:
        left = max_lines - len(lines)
        rest_w = disp_len(rest)
        if rest_w <= max_width or left <= 1:
            lines.append(rest.strip())
            break
        # 在「本行不超宽、剩下的行也装得下」的合法断点里挑最好的：
        # 尽量填满本行，并优先落在标点 / 空格上。
        # 留 8% 宽容度：宁可某行多半个字，也不要把英文单词从中间劈开。
        soft = max_width * 1.08
        best, best_score = -1, -1e9
        acc = 0.0
        for i, ch in enumerate(rest):
            acc += 1.0 if is_cjk(ch) else 0.55
            if acc > soft:
                break
            if i + 1 >= len(rest):
                break
            tail = rest[i + 1:].strip()
            if not tail or disp_len(tail) > soft * (left - 1):
                continue
            score = -abs(acc / max_width - 0.92)
            if ch in STRONG_END or ch in WEAK_END or ch == ".":
                score += 2.0
            elif ch == " ":
                score += 1.0
            if score > best_score:
                best_score, best = score, i + 1
        if best <= 0:
            # 没有合法断点（超长单词）：硬切到本行上限
            best = max(1, _width_until(rest, max_width))
            if best >= len(rest):
                lines.append(rest.strip())
                break
        cut = rest[:best].strip()
        rest = rest[best:].strip()
        if not cut:
            break
        lines.append(cut)
    return "\\N".join(lines)


def _joinable(ch: str) -> bool:
    return bool(ch) and (ch.isalnum() or ch in "'’") and not is_cjk(ch)


def join_words(parts: Sequence[str]) -> str:
    """拼接词元：拉丁词之间补空格，中文之间不加。

    Whisper 的词元一般带前导空格，但分段边界附近经常丢，
    直接 "" 拼接就会出现 "They'vebeenkeepingyourfeet" 这种粘连。
    """
    out = ""
    for raw in parts:
        t = str(raw or "")
        if not t:
            continue
        if out and not out[-1].isspace() and not t[:1].isspace():
            a, b = out[-1], t[0]
            if _joinable(a) and _joinable(b) and b not in "'’":
                out += " "
            elif not is_cjk(a) and a in ",.!?;:)]}" and _joinable(b):
                out += " "          # 英文标点后面也要留空格：this, I hate you
        out += t
    return out


def _pseudo_chunks(text: str, size: int = 8) -> List[str]:
    """把没有词级时间戳的整句切成伪词：中文按字、英文按词。"""
    t = (text or "").strip()
    if not t:
        return []
    if " " in t and not any("\u4e00" <= c <= "\u9fff" for c in t):
        out, cur = [], ""
        for w in t.split():
            if cur and len(cur) + 1 + len(w) > size * 3:
                out.append(cur)
                cur = w
            else:
                cur = f"{cur} {w}".strip()
        if cur:
            out.append(cur)
        return out or [t]
    return [t[i:i + size] for i in range(0, len(t), size)] or [t]


def _norm_words(asr_segments: Sequence[Dict[str, object]]) -> List[Dict[str, object]]:
    """把 ASR 结果拍平成词流；没有词级时间戳时退化为句级。

    每个词带上所属的 ASR 段号：Whisper 的段边界大体对应句子/说话人换人，
    后面断句时不要跨段合并。
    """
    words: List[Dict[str, object]] = []
    for seg_idx, seg in enumerate(asr_segments):
        ws = seg.get("words") or []
        added = False
        for w in ws:
            # whisper 的词元叫 word，SenseVoice 那边叫 text，两种都认
            txt = str(w.get("word") or w.get("text") or "")
            if not txt.strip():
                continue
            words.append({"start": float(w["start"]), "end": float(w["end"]),
                          "text": txt, "seg": seg_idx})
            added = True
        if added:
            continue
        # 没有词级时间戳（或词元全是空的）：按字数把整段均分成伪词。
        # 不能整段当一个词——长段（比如 10 分钟）会变成一条 10 分钟的字幕。
        txt = str(seg.get("text") or "").strip()
        if txt:
            st, en = float(seg["start"]), float(seg["end"])
            dur = max(0.12, en - st)
            chunks = _pseudo_chunks(txt)
            total = sum(max(1, disp_len(c)) for c in chunks) or 1
            pos = st
            for c in chunks:
                ln = dur * max(1, disp_len(c)) / total
                words.append({"start": round(pos, 3), "end": round(pos + ln, 3),
                              "text": c, "seg": seg_idx})
                pos += ln
    words.sort(key=lambda w: (w["start"], w["end"]))
    # 修正零长度 / 逆序
    for i, w in enumerate(words):
        if w["end"] <= w["start"]:
            w["end"] = w["start"] + 0.12
        if i and w["start"] < words[i - 1]["start"]:
            w["start"] = words[i - 1]["start"]
    return words


def collapse_repeats(text: str) -> str:
    """合并模型抽风产生的重复句：'Stop it. Stop it. Stop it.' -> 'Stop it.'"""
    t = (text or "").strip()
    if not t:
        return t
    for _ in range(3):
        # 只合并 5 次以上的机械循环；台词里正常的“No, no, no!”不能删
        new = re.sub(r"(\b[\w'’]+(?:[ ,]+[\w'’]+){0,5}[.!?…]?)(?:[ ,]+\1){4,}", r"\1", t,
                     flags=re.IGNORECASE)
        if new == t:
            break
        t = new
    return t.strip()


class Segmenter:
    def __init__(self, max_width: float = 18.0, max_lines: int = 2,
                 min_dur: float = 1.0, max_dur: float = 7.0,
                 target_dur: float = 2.8, gap_ms: int = 80):
        self.max_width = max_width
        self.max_lines = max_lines
        self.min_dur = min_dur
        self.max_dur = max_dur
        self.target_dur = target_dur
        self.gap = gap_ms / 1000.0
        self.max_chars = max_width * max_lines
        self.latin = False

    # ---------------------------------------------------------- 代价
    def _cost(self, dur: float, width: float, text: str, words: List[Dict[str, object]],
              i: int, j: int) -> float:
        c = 0.0
        c += 1.0 * abs(dur - self.target_dur) / max(self.target_dur, 0.5)
        c += 0.9 * abs(min(width, self.max_chars * 1.4) - self.max_chars * 0.55) / max(self.max_chars, 1)

        if dur < self.min_dur:
            # 低于「最小字幕时长」按缺口比例罚分（配置改了要真的生效）
            c += 6.0 * (1.0 - dur / max(self.min_dur, 0.1)) + 1.0
        elif dur < self.min_dur * 1.2:
            c += 1.2
        if dur > self.max_dur:
            c += 4.0 + (dur - self.max_dur) * 2
        if width > self.max_chars:
            c += 3.0 + (width - self.max_chars) * 0.4

        last = str(words[j - 1]["text"])
        first = str(words[i]["text"])
        if _sentence_break(last):
            c -= 1.1
        elif _ends_with(last, WEAK_END):
            c -= 0.35

        gap = float(words[j]["start"]) - float(words[j - 1]["end"]) if j < len(words) else 1.0
        if j < len(words):
            if gap >= 0.60:
                c -= 1.4                      # 明显停顿，天然断点
            elif gap >= 0.30:
                c -= 0.6
            elif gap < 0.08 and not _ends_with(last, ALL_PUNCT):
                c += 1.0                       # 词间无缝，切开容易读起来怪
            if _sentence_break(last) and gap < 0.05:
                c -= 0.2
            # ASR 段边界通常就是换句/换人，优先在这里切
            if words[j].get("seg") != words[j - 1].get("seg"):
                c -= 0.9
        # 以连接词、语气词开头的一段通常不该单独成句
        head = first.strip()
        if head and head[0] in "，,、；;：:）)":
            c += 0.8
        return c

    # ---------------------------------------------------------- 主流程
    def split(self, asr_segments: Sequence[Dict[str, object]]) -> List[Dict[str, object]]:
        words = _norm_words(asr_segments)
        if not words:
            return []
        sample = " ".join(str(w.get("text") or "") for w in words)
        cjk = sum(1 for ch in sample if is_cjk(ch))
        latin = sum(1 for ch in sample if ch.isalpha() and not is_cjk(ch))
        # 英文/拉丁语种需要更长的上下文；不能把 max_chars=18 当成
        # 18 个英文字母来切。中文仍保持原来的显示宽度规则。
        self.latin = latin > max(8, cjk * 2)
        n = len(words)

        # dp[j] = 切到第 j 个词为止的最小代价
        dp = [math.inf] * (n + 1)
        back = [-1] * (n + 1)
        dp[0] = 0.0
        max_span_sec = self.max_dur + 1.5
        max_span_words = 40

        for j in range(1, n + 1):
            i = j - 1
            width = 0.0
            while i >= 0:
                # 不同 ASR 段之间不合并：Whisper 的段边界大体就是换句/换人，
                # 允许跨段拼接就会把两个人的话揉进一条字幕里。
                if i < j - 1 and words[i].get("seg") != words[i + 1].get("seg"):
                    break
                w = words[i]
                width += disp_len(str(w["text"])) + 0.0
                dur = float(words[j - 1]["end"]) - float(w["start"])
                if (j - i) > max_span_words:
                    break
                # 单个词本身就可能超过 max_span_sec（ASR 时间戳抖动时常见），
                # 这种情况必须放行一条，否则 dp 会一路 inf，后面全退化成单词条
                if dur > max_span_sec and i < j - 1:
                    break
                if dur >= 0.05 and math.isfinite(dp[i]):
                    text = join_words([str(x["text"]) for x in words[i:j]])
                    cost = dp[i] + self._cost(dur, width, text, words, i, j)
                    if cost < dp[j]:
                        dp[j] = cost
                        back[j] = i
                i -= 1
            if not math.isfinite(dp[j]):
                # 兜底：至少保留「最后一个词单独成条」的退路，不让整段崩掉
                k = j - 1
                base = dp[k] if math.isfinite(dp[k]) else 0.0
                d = float(words[j - 1]["end"]) - float(words[k]["start"])
                dp[j] = base + self._cost(d, disp_len(str(words[k]["text"])),
                                          str(words[k]["text"]), words, k, j)
                back[j] = k

        # 回溯
        cuts: List[Tuple[int, int]] = []
        j = n
        while j > 0:
            i = back[j]
            if i < 0:
                i = j - 1
            cuts.append((i, j))
            j = i
        cuts.reverse()

        cues: List[Dict[str, object]] = []
        for i, j in cuts:
            text = join_words([str(x["text"]) for x in words[i:j]]).strip()
            if not text:
                continue
            text = collapse_repeats(text)
            if not text:
                continue
            cues.append({
                "start_ms": int(round(float(words[i]["start"]) * 1000)),
                "end_ms": int(round(float(words[j - 1]["end"]) * 1000)),
                "source": text,
                "seg": words[i].get("seg"),
            })

        cues = self._merge_and_clean(cues)
        for c in cues:
            c.pop("seg", None)
        return cues

    def _merge_and_clean(self, cues: List[Dict[str, object]]) -> List[Dict[str, object]]:
        out: List[Dict[str, object]] = []
        for c in cues:
            if out:
                prev = out[-1]
                gap = c["start_ms"] - prev["end_ms"]
                too_short = (prev["end_ms"] - prev["start_ms"]) < 700 or (c["end_ms"] - c["start_ms"]) < 700
                merged_width = disp_len(prev["source"]) + disp_len(c["source"])
                # 跨 ASR 段（多半是换人说话）不合并
                same_seg = prev.get("seg") == c.get("seg")
                # Whisper 的英文 ASR 段经常是一小句一个段；如果前一条很短，
                # 允许跨段合并到同一字幕，避免 "Good morning" 这种上下文被切碎。
                cross_latin = (
                    self.latin
                    and not same_seg
                    and gap < 500
                    and not _sentence_break(str(prev["source"]))
                    and (too_short or disp_len(str(prev["source"])) < self.max_chars * 0.65)
                )
                # 同一条 ASR 段里，英文也尽量保留完整句子；只要两行装得下
                # 且停顿很短，就合并，不要按 DP 的视觉目标切成两小条。
                latin_join = (
                    self.latin
                    and same_seg
                    and gap < 350
                    and merged_width <= self.max_chars
                    and not _sentence_break(str(prev["source"]))
                )
                should_merge = (same_seg and too_short and gap < 400) or cross_latin or latin_join
                if should_merge and merged_width <= self.max_chars and \
                        (c["end_ms"] - prev["start_ms"]) <= self.max_dur * 1000 * 1.2:
                    prev["source"] = join_words([str(prev["source"]), str(c["source"])])
                    prev["end_ms"] = c["end_ms"]
                    continue
            out.append(dict(c))

        # 单个「词」被 ASR 标成整段静音时会出现几十秒的条目：
        # 超过最长时长一律截断，避免字幕长时间挂着、跨镜头；
        # 文本太长导致阅读速度过快时，复审页的 cps 异常标记会提示。
        cap_ms = int(float(self.max_dur) * 1000)
        for cue in out:
            if cue["end_ms"] - cue["start_ms"] > cap_ms * 1.5:
                cue["end_ms"] = cue["start_ms"] + cap_ms

        # 保证不重叠、留最小间隔
        for k in range(1, len(out)):
            if out[k]["start_ms"] < out[k - 1]["end_ms"] + int(self.gap * 1000):
                out[k]["start_ms"] = out[k - 1]["end_ms"] + int(self.gap * 1000)
            if out[k]["end_ms"] <= out[k]["start_ms"]:
                out[k]["end_ms"] = out[k]["start_ms"] + 900

        # 太短的字幕补足到 min_dur（不侵占下一条），避免 40ms 一闪而过
        min_ms = max(200, int(float(self.min_dur) * 1000))
        gap_ms = int(self.gap * 1000)
        for k, cue in enumerate(out):
            short = min_ms - (cue["end_ms"] - cue["start_ms"])
            if short <= 0:
                continue
            if k + 1 < len(out):
                short = min(short, out[k + 1]["start_ms"] - gap_ms - cue["end_ms"])
            if short > 0:
                cue["end_ms"] += short
        return out
