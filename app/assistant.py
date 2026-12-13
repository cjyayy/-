# -*- coding: utf-8 -*-
"""应用内 AI 助手：读上下文、回答问题、给出字幕修改建议（不直接写库）。"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional

from .common import load_settings
from .translate import build_translator, http_json


class AssistantError(RuntimeError):
    pass


def _flag_text(flags: str) -> str:
    parts = []
    for f in str(flags or "").replace("，", ",").split(","):
        f = f.strip()
        if f == "unt":
            parts.append("未翻译/空译文")
        elif f == "cps":
            parts.append("语速过快（阅读时间不够）")
        elif f == "long":
            parts.append("单条过长")
        elif f:
            parts.append(f)
    return "；".join(parts) if parts else "无异常标记"


def _project_context(project_id: str, selected_ids: Optional[List[int]] = None) -> Dict[str, Any]:
    from . import store

    p = store.get_project(project_id)
    if not p:
        raise AssistantError("项目不存在")
    segs = store.get_segments(project_id)
    stats = store.stats(project_id)
    flagged = [s for s in segs if (s.get("flags") or "").strip()
               or not (s.get("final") or "").strip()]
    picked = []
    want = {int(x) for x in (selected_ids or [])}
    for s in segs:
        if s["id"] in want:
            picked.append({"id": s["id"], "start_ms": s["start_ms"], "end_ms": s["end_ms"],
                           "source": s.get("source") or "", "final": s.get("final") or "",
                           "status": s.get("status") or "", "flags": s.get("flags") or "",
                           "issues": _flag_text(s.get("flags") or "")})
    rows = []
    if len(segs) > 60:
        sample = flagged[:40] or segs[:40]   # 没有异常时也要给模型看样本，不能空上下文
    else:
        sample = segs[:80]
    for s in sample:
        rows.append({"id": s["id"], "start_ms": s["start_ms"], "end_ms": s["end_ms"],
                     "source": s.get("source") or "", "final": s.get("final") or "",
                     "flags": s.get("flags") or "",
                     "issues": _flag_text(s.get("flags") or "")})
    return {
        "project": {k: p.get(k) for k in ("id", "name", "status", "stage", "progress",
                                         "src_lang", "dst_lang", "duration", "error")},
        "stats": stats,
        "total_segments": len(segs),
        "flagged_count": len(flagged),
        "flagged_or_sample": rows,
        "selected": picked,
    }


def _assistant_cfg(settings: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """AI 助手独立配置。

    没单独配 AI 助手时，优先跟随「画面理解」：这样“分析当前画面”能成功时，
    文字助手测试也能用同一套接口，不会出现一个通、一个失败。
    没有画面理解配置，再回落到翻译服务。
    """
    s = settings or load_settings()
    cfg = dict(s.get("assistant") or {})
    if str(cfg.get("provider") or "").strip():
        return cfg
    # “跟随”时，如果助手自己的地址/模型已经填了，就推断协议并使用它，
    # 不要误用只能看图的视觉模型（qwen2.5vl 纯文字请求会 500）。
    if str(cfg.get("base_url") or "").strip() or str(cfg.get("model") or "").strip():
        base = str(cfg.get("base_url") or "").lower()
        cfg["provider"] = "ollama" if ("11434" in base or "ollama" in base) else "openai"
        return cfg
    vis = dict(s.get("vision") or {})
    if str(vis.get("provider") or "").strip():
        provider = str(vis.get("provider") or "").lower()
        base = str(vis.get("base_url") or "").rstrip("/")
        if provider == "ollama" and base and not base.endswith("/v1"):
            base += "/v1"
        vis["base_url"] = base
        return vis
    return dict(s.get("translate") or {})


def _chat(cfg: Dict[str, Any], messages: List[dict]) -> str:
    provider = str(cfg.get("provider") or "").lower()
    if provider not in ("openai", "ollama", "deepseek", "siliconflow", "custom",
                        "doubao", "qwen", "gemini"):
        raise AssistantError("AI 助手需要大模型接口：请在 AI 助手右上角齿轮里配置 "
                             "OpenAI 兼容 / Ollama / 豆包 / 千问 / Gemini")
    tr = build_translator(cfg)
    base = str(getattr(tr, "base_url", "") or "").rstrip("/")
    model = str(getattr(tr, "model", "") or "")
    key = str(getattr(tr, "api_key", "") or "")
    if not base or not model:
        raise AssistantError("AI 助手接口没配置完整（地址/模型/Key）")
    try:
        timeout = max(5, min(600, int(cfg.get("timeout") or 120)))
    except (TypeError, ValueError):
        timeout = 120
    if provider == "ollama":
        # 和“分析当前画面”走同一个 Ollama 原生接口，避免 /v1 对视觉模型 500。
        root = base[:-3] if base.endswith("/v1") else base
        url = root.rstrip("/") + "/api/chat"
        body = {"model": model, "messages": messages, "stream": False}
        try:
            data = http_json(url, body, {}, timeout=timeout)
        except Exception as exc:
            raise AssistantError(f"调用 Ollama 失败：{exc}")
        reply = str(((data.get("message") or {}).get("content")) or "")
        if not reply:
            raise AssistantError(f"Ollama 没有返回内容：{str(data)[:200]}")
        return reply
    url = base + "/chat/completions" if not base.endswith("/chat/completions") else base
    body = {"model": model, "temperature": 0.2, "messages": messages}
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    try:
        data = http_json(url, body, headers, timeout=timeout)
    except Exception as exc:
        raise AssistantError(f"调用大模型失败：{exc}")
    choices = data.get("choices") or []
    if not choices:
        raise AssistantError(f"模型没有返回内容：{str(data)[:200]}")
    return str((choices[0].get("message") or {}).get("content") or "")


def test(cfg: Dict[str, Any]) -> str:
    """测试 AI 助手接口；不读项目、不写设置。"""
    if not isinstance(cfg, dict):
        raise AssistantError("配置格式不对")
    if not str(cfg.get("provider") or "").strip():
        cfg = _assistant_cfg()
    return _chat(cfg, [{"role": "user", "content": "只回复两个字：可用"}]).strip()[:200]


def _transcript(project_id: str) -> tuple:
    """取项目全部字幕文本（优先译文，没有译文用原文）。"""
    from . import store

    segs = store.get_segments(project_id)
    lines = []
    for s in segs:
        text = str(s.get("final") or s.get("source") or "").strip()
        if text:
            lines.append(text)
    return lines, len(segs)


def summarize(project_id: str, style: str = "brief") -> Dict[str, Any]:
    """总结视频内容：字幕很短时一次总结，长片用逐段摘要 + 汇总。"""
    lines, total = _transcript(project_id)
    if not lines:
        raise AssistantError("这个项目还没有字幕，先识别或导入字幕后再总结")
    cfg = _assistant_cfg()
    full = "\n".join(lines)
    detailed = str(style or "").lower() == "detailed"
    want = ("用中文写一份详细总结：先用一段话概括内容，再列出 5-8 个关键事件/对话要点。"
            "如果出现人物，说明人物关系；不确定的不要编造。只基于字幕，不要补充字幕里没有的信息。"
            if detailed else
            "用中文写一个简短总结：一句话概括，再列 3-5 个要点。"
            "只基于字幕，不要编造字幕里没有的信息。")

    def _one(text: str, piece: str = "") -> str:
        sys = ("你是视频字幕内容总结助手。只根据给定字幕总结，不要编造画面、人物或剧情；"
               "字幕可能不完整，遇到不确定的地方直接说明。")
        user = (f"{piece}\n\n{text}\n\n{want}").strip()
        return _chat(cfg, [{"role": "system", "content": sys},
                           {"role": "user", "content": user}]).strip()

    # 短字幕：一次完成
    if len(full) <= 3200:
        reply = _one(full)
        return {"reply": reply, "segments": total, "chunks": 1,
                "mode": "detailed" if detailed else "brief"}

    # 长字幕：按字符数切块，分别提炼，再汇总
    chunks: List[str] = []
    cur: List[str] = []
    size = 0
    for line in lines:
        if cur and size + len(line) + 1 > 2400:
            chunks.append("\n".join(cur))
            cur, size = [], 0
        cur.append(line)
        size += len(line) + 1
    if cur:
        chunks.append("\n".join(cur))

    summaries: List[str] = []
    for i, ch in enumerate(chunks):
        part = f"这是全片字幕的第 {i + 1}/{len(chunks)} 部分，只总结这一部分："
        try:
            summaries.append(_one(ch, part) or f"（第 {i + 1} 部分无有效内容）")
        except Exception as exc:
            raise AssistantError(f"总结第 {i + 1} 部分失败：{exc}")

    joined = "\n".join(f"第 {i + 1} 部分：{s}" for i, s in enumerate(summaries))
    # 部分摘要太长时先做一次中间汇总，避免超过本地小模型上下文
    if len(joined) > 3600 and len(summaries) > 6:
        groups = [summaries[i:i + 6] for i in range(0, len(summaries), 6)]
        mids = []
        for gi, group in enumerate(groups):
            gtext = "\n".join(group)
            mids.append(_one(gtext, f"这是全片第 {gi + 1}/{len(groups)} 组部分摘要，请合并提炼："))
        joined = "\n".join(f"第 {i + 1} 组：{s}" for i, s in enumerate(mids))

    reply = _one(joined, "下面是全片各部分字幕摘要，请综合成整部视频的总结：")
    return {"reply": reply, "segments": total, "chunks": len(chunks),
            "mode": "detailed" if detailed else "brief"}


def _parse_reply(text: str) -> Dict[str, Any]:
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```[a-zA-Z]*\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)

    # 模型有时会在 JSON 后面继续写解释，直接 json.loads 会失败。
    # 从每个 { 开始尝试 raw_decode，取第一个带 reply/answer/proposals 的对象。
    dec = json.JSONDecoder()
    for i, ch in enumerate(raw):
        if ch != "{":
            continue
        try:
            obj, _end = dec.raw_decode(raw[i:])
        except Exception:
            continue
        if isinstance(obj, dict) and (
                "reply" in obj or "answer" in obj or "proposals" in obj):
            return obj

    # 有些模型会输出不带外层花括号的 `"reply":"..."`，或 JSON 里带换行导致
    # raw_decode 失败；用正则把 reply 抢出来，至少不要把 JSON 原样显示给用户。
    m = re.search(r'"reply"\s*:\s*"((?:\\.|[^"\\])*)"', raw, re.S)
    if m:
        try:
            reply = json.loads('"' + m.group(1) + '"')
        except Exception:
            reply = m.group(1)
        return {"reply": reply, "proposals": []}
    return {"reply": raw, "proposals": []}


def chat(project_id: str, messages: List[dict],
         selected_ids: Optional[List[int]] = None) -> Dict[str, Any]:
    settings = load_settings()
    cfg = _assistant_cfg(settings)
    ctx = _project_context(project_id, selected_ids)
    # 用户问“为什么被标记异常”时，如果选中的条目确实没有 flags、译文也不为空，
    # 直接给确定答案，别让模型为了迎合问题编一个异常原因。
    last_user = ""
    for m in reversed(messages or []):
        if str(m.get("role")) == "user":
            last_user = str(m.get("content") or "")
            break
    asks_why_flagged = (("标记异常" in last_user or "被标记" in last_user)
                        and ("为什么" in last_user or "为何" in last_user))
    sel_ctx = ctx.get("selected") or []
    if asks_why_flagged and sel_ctx and all(
            not str(x.get("flags") or "").strip()
            and str(x.get("final") or "").strip() for x in sel_ctx):
        one = len(sel_ctx) == 1
        return {
            "reply": ("这条没有被系统标记异常：flags 为空，译文也不是空译文。"
                      "系统异常标记只有三类：空译文、语速过快、单条过长；这条都不满足。"
                      "如果你觉得译文本身有问题，直接说具体哪里不对，我再帮你检查。"
                      if one else
                      "这些条目都没有被系统标记异常：flags 为空，译文也不是空译文。"
                      "系统异常标记只有三类：空译文、语速过快、单条过长。"),
            "proposals": [],
            "context": {"project": ctx["project"], "stats": ctx["stats"],
                        "flagged_count": ctx["flagged_count"]},
        }
    sys = (
        "你是「字幕工坊」的 AI 助手。你了解当前项目的字幕、异常标记和选中行。"
        "回答要简短、具体、可执行。你不能直接修改软件，只能给出建议；"
        "如果建议修改字幕，必须输出严格的 JSON 对象："
        '{"reply":"给用户看的回答","proposals":[{"field":"final","changes":[{"id":数字,"new":"新文本"}]}]}'
        "。field 只能是 final（译文）或 source（原文）；id 只能用上下文里出现过的 id，"
        "不要编造；不要一次改超过 30 条；没有修改建议时 proposals 为空数组。"
        "上下文里 flags 是系统异常标记，issues 是它的中文解释；flags 为空/无异常标记，"
        "就表示系统没有标记这条异常。用户说某条“被标记异常”时，先核对它的 flags；"
        "如果它没有标记，必须明确回答“这条没有被标记异常”，再基于原文/译文指出潜在问题，"
        "绝对不能为了迎合用户而编造不存在的异常标记或原因。"
        "selected 是用户当前选中的条目，优先围绕它回答。"
        "只输出一个 JSON 对象：第一个字符必须是 {，最后一个字符必须是 }。"
        "不要在 JSON 前后写任何解释、不要重复 JSON、不要使用 Markdown 代码块；"
        "reply 里面也不要再嵌套 JSON。"
    )
    user_ctx = "当前项目上下文（JSON）：\n" + json.dumps(ctx, ensure_ascii=False)
    hist = [{"role": "system", "content": sys},
            {"role": "user", "content": user_ctx}]
    for m in (messages or [])[-12:]:
        role = "assistant" if str(m.get("role")) == "assistant" else "user"
        content = str(m.get("content") or "").strip()
        if content:
            hist.append({"role": role, "content": content})
    text = _chat(cfg, hist)
    obj = _parse_reply(text)
    reply = str(obj.get("reply") or obj.get("answer") or "").strip() or text.strip()
    # 校验 proposals
    from . import store

    segs = {s["id"]: s for s in store.get_segments(project_id)}
    allowed_ids = {row["id"] for row in ctx.get("flagged_or_sample") or []}
    allowed_ids.update(row["id"] for row in ctx.get("selected") or [])
    proposals = []
    raw_props = obj.get("proposals")
    if not isinstance(raw_props, list):
        raw_props = []
    total_changes = 0
    for prop in raw_props:
        if not isinstance(prop, dict):
            continue
        field = "source" if str(prop.get("field")) == "source" else "final"
        raw_changes = prop.get("changes")
        if not isinstance(raw_changes, list):
            continue
        changes = []
        for c in raw_changes:
            if total_changes >= 30:
                break
            if not isinstance(c, dict):
                continue
            try:
                sid = int(c.get("id"))
            except Exception:
                continue
            new = str(c.get("new") or "").strip()
            if (sid not in segs or sid not in allowed_ids or not new
                    or len(new) > 500 or new == str(segs[sid].get(field) or "")):
                continue
            changes.append({"id": sid, "old": str(segs[sid].get(field) or ""), "new": new})
            total_changes += 1
        if changes:
            proposals.append({"field": field, "changes": changes})
    return {"reply": reply, "proposals": proposals, "context": {
        "project": ctx["project"], "stats": ctx["stats"],
        "flagged_count": ctx["flagged_count"]}}
