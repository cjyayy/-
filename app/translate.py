# -*- coding: utf-8 -*-
"""翻译层：统一接口 + 多后端。

- openai : 任何兼容 OpenAI Chat Completions 的服务（DeepSeek / 硅基流动 /
           OpenAI / LM Studio / vLLM …），质量最好，需要填 Key。
- ollama : 本地大模型，完全免费离线。
- mymemory : 免费公共接口，无需 Key，适合试玩与兜底。
- mock  : 测试用，原文前加标记。
"""
from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import hmac
import html as _html
import ipaddress
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Dict, List, Optional, Sequence

LANG_NAMES = {
    "zh": "简体中文", "zh-CN": "简体中文", "zh-TW": "繁体中文",
    "en": "英语", "ja": "日语", "ko": "韩语", "fr": "法语", "de": "德语",
    "es": "西班牙语", "ru": "俄语", "pt": "葡萄牙语", "it": "意大利语",
    "ar": "阿拉伯语", "th": "泰语", "vi": "越南语",
    "tr": "土耳其语", "id": "印尼语", "hi": "印地语", "ms": "马来语",
    "nl": "荷兰语", "pl": "波兰语", "uk": "乌克兰语", "sv": "瑞典语",
    "he": "希伯来语", "fa": "波斯语", "tl": "菲律宾语", "cs": "捷克语",
    "ro": "罗马尼亚语", "hu": "匈牙利语", "el": "希腊语", "da": "丹麦语",
    "fi": "芬兰语", "no": "挪威语", "bn": "孟加拉语", "ta": "泰米尔语",
    "ur": "乌尔都语", "sr": "塞尔维亚语", "hr": "克罗地亚语", "sk": "斯洛伐克语",
    "bg": "保加利亚语", "ca": "加泰罗尼亚语", "auto": "自动",
}

# 各语言“每秒可读字符数”，用于估算长度上限
CPS = {"zh": 9.5, "zh-CN": 9.5, "zh-TW": 9.5, "ja": 10.0, "ko": 9.0}


def lang_name(code: str) -> str:
    return LANG_NAMES.get(code, code)


_OPENCC = None


def to_traditional(text: str) -> str:
    """简体 → 繁体（台湾用词）。没装 OpenCC 时原样返回。"""
    global _OPENCC
    s = str(text or "")
    if not s:
        return s
    try:
        if _OPENCC is None:
            import opencc
            _OPENCC = opencc.OpenCC("s2twp")
        return _OPENCC.convert(s)
    except Exception:
        return s


def _is_loopback_url(url: str) -> bool:
    try:
        host = urllib.parse.urlsplit(url).hostname or ""
    except Exception:
        return False
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _urlopen(req, timeout: int):
    """访问本机 Ollama 等服务时绕过系统 HTTP 代理。

    Windows 上配置了代理（例如 127.0.0.1:10810）且没有 bypass 时，
    urllib 会把 http://127.0.0.1:11434 也发给代理；代理再转 localhost
    常常会卡住，表现为“纠错中 0/2636”永远不动。本机地址必须直连。
    """
    if _is_loopback_url(req.full_url):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        return opener.open(req, timeout=timeout)
    return urllib.request.urlopen(req, timeout=timeout)


def http_json(url: str, payload: Optional[dict] = None, headers: Optional[dict] = None,
              timeout: int = 60, method: Optional[str] = None) -> dict:
    data = None
    hdrs = {"User-Agent": "SubStudio/1.0"}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    hdrs.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method or ("POST" if data else "GET"))
    with _urlopen(req, timeout) as resp:
        raw = resp.read().decode("utf-8", "replace")
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {"_raw": raw}


def http_text(url: str, headers: Optional[dict] = None, timeout: int = 60) -> str:
    hdrs = {"User-Agent": "SubStudio/1.0"}
    hdrs.update(headers or {})
    req = urllib.request.Request(url, headers=hdrs)
    with _urlopen(req, timeout) as resp:
        return resp.read().decode("utf-8", "replace")


def _norm_for_cmp(text: str) -> str:
    t = (text or "").lower()
    return re.sub(r"[\s\W_]+", "", t)


def _similar(a: str, b: str) -> float:
    """粗略相似度：中文按字、拉丁按词，用序列匹配。"""
    import difflib

    ta = [c for c in _norm_for_cmp(a)]
    tb = [c for c in _norm_for_cmp(b)]
    if not ta or not tb:
        return 0.0
    if not any("\u4e00" <= c <= "\u9fff" for c in ta):
        # 拉丁文按词比更稳
        wa = (re.sub(r"[\W_]+", " ", a.lower())).split()
        wb = (re.sub(r"[\W_]+", " ", b.lower())).split()
        if wa and wb:
            ta, tb = wa, wb
    return difflib.SequenceMatcher(None, ta, tb).ratio()


def _too_deep(text: str, limit: int = 200) -> bool:
    """粗略估计括号嵌套深度：模型偶尔会吐几千层 [[[[，json.loads 会栈溢出。"""
    depth = 0
    for ch in text:
        if ch in "[{":
            depth += 1
            if depth > limit:
                return True
        elif ch in "]}":
            depth -= 1
    return False


def _extract_json_array(text: str) -> List[dict]:
    """从模型输出里尽量稳妥地抠出 JSON 数组。

    模型输出不可控：可能几千层嵌套（json.loads 会 RecursionError），也可能长得离谱。
    这里统一兜住，绝不让解析异常把整段翻译打断。
    """
    try:
        return _extract_json_array_inner(text)
    except Exception:
        try:
            return [{"text": t} for t in _salvage_texts(text)[:200]]
        except Exception:
            return []


def _extract_json_array_inner(text: str) -> List[dict]:
    text = (text or "").strip()
    if len(text) > 2_000_000:            # 离谱长：只留开头，够抠出内容了
        text = text[:2_000_000]
    # 推理模型可能带思考块，先去掉
    text = re.sub(r"<think(?:ing)?>[\s\S]*?</think(?:ing)?>", "", text, flags=re.IGNORECASE)
    text = re.sub(r"^```(?:json)?", "", text).strip()
    text = re.sub(r"```$", "", text).strip()
    m = re.search(r"\[[\s\S]*\]", text)
    if not m:
        return []
    raw = m.group(0)
    if _too_deep(raw):
        # 嵌套太深，json.loads 会 RecursionError：直接走兜底
        return [{"text": t} for t in _salvage_texts(raw)[:200]]
    try:
        data = json.loads(raw)
    except Exception:
        raw2 = re.sub(r",\s*([}\]])", r"\1", raw)
        try:
            data = json.loads(raw2)
        except Exception:
            return [{"text": t} for t in _salvage_texts(raw)[:200]]
    if isinstance(data, dict):
        data = data.get("items") or data.get("result") or []
    return [d for d in data if isinstance(d, dict)]


def _salvage_texts(content: str) -> List[str]:
    """JSON 被模型写坏时的兜底：按顺序抓出所有 text 字段。

    本地小模型偶尔会输出 [{"id":1,"text":"...")} ] 这种缺引号/多括号的东西，
    json.loads 直接失败，但内容其实是好的。
    """
    out: List[str] = []
    content = (content or "")[:2_000_000]
    for m in re.finditer(r'"text"\s*:\s*"((?:[^"\\]|\\.)*)"', content):
        try:
            out.append(json.loads('"' + m.group(1) + '"'))
        except Exception:
            out.append(m.group(1))
    return out


class BaseTranslator:
    name = "base"

    def translate(self, items: Sequence[dict], src: str, dst: str,
                  glossary: Optional[Dict[str, str]] = None,
                  progress=None) -> Dict[int, str]:
        raise NotImplementedError

    def available(self) -> bool:
        return True


class MockTranslator(BaseTranslator):
    name = "mock"

    def translate(self, items, src, dst, glossary=None, progress=None):
        out = {}
        for it in items:
            out[int(it["id"])] = "[" + str(dst) + "] " + str(it["text"])
        return out


class MyMemoryTranslator(BaseTranslator):
    """免费公共接口，无需 Key；适合没有大模型账号时先用起来。"""

    name = "mymemory"

    def __init__(self, email: str = ""):
        self.email = email

    def _pair(self, src: str, dst: str) -> str:
        s = "zh-CN" if src.startswith("zh") else src
        d = "zh-CN" if dst.startswith("zh") else dst
        return f"{s}|{d}"

    def translate(self, items, src, dst, glossary=None, progress=None):
        out: Dict[int, str] = {}
        pair = self._pair(src, dst)
        total = max(1, len(items))
        for n, it in enumerate(items):
            text = str(it.get("text") or "")
            if not text.strip():
                continue
            chunks = _split_for_limit(text, 480)
            trs: List[str] = []
            for chunk in chunks:
                params = {"q": chunk, "langpair": pair}
                if self.email:
                    params["de"] = self.email
                url = "https://api.mymemory.translated.net/get?" + urllib.parse.urlencode(params)
                try:
                    data = http_json(url, timeout=30)
                    rs = data.get("responseData") or {}
                    tr = (rs.get("translatedText") or "").strip()
                    if not tr or "MYMEMORY WARNING" in tr.upper():
                        trs = []
                        break
                    trs.append(tr)
                except Exception:
                    trs = []
                    break
                time.sleep(0.25)
            if trs and len(trs) == len(chunks):
                out[int(it["id"])] = _join_parts(trs, dst)
            if progress:
                progress((n + 1) / total, f"翻译中 {n + 1}/{total}")
            time.sleep(0.05)
        return out


def _split_for_limit(text: str, limit: int) -> List[str]:
    """把超长文本切成不超过 limit 的块，优先按句末标点切，避免静默截断。"""
    text = str(text or "")
    if len(text) <= limit:
        return [text]
    parts: List[str] = []
    cur = ""
    for piece in re.split(r"(?<=[。！？!?；;\.])\s*", text):
        piece = piece.strip()
        if not piece:
            continue
        if len(cur) + len(piece) + 1 <= limit:
            cur = (cur + " " + piece).strip()
            continue
        if cur:
            parts.append(cur)
            cur = ""
        while len(piece) > limit:
            parts.append(piece[:limit])
            piece = piece[limit:]
        cur = piece
    if cur:
        parts.append(cur)
    return parts or [text[:limit]]


def _join_parts(parts: List[str], dst: str) -> str:
    sep = "" if str(dst or "").lower().startswith(("zh", "ja", "ko")) else " "
    return sep.join(p.strip() for p in parts if p.strip())


def _norm_lang(code: str, backend: str) -> str:
    """把软件里的语言码转成各免费接口要的写法。"""
    c = str(code or "").lower()
    if backend == "bing":
        return {"zh": "zh-Hans", "zh-cn": "zh-Hans", "zh-tw": "zh-Hant"}.get(c, c)
    if c == "zh":
        return "zh-CN"
    return c


class FreeTranslator(BaseTranslator):
    """免费翻译：MyMemory → Google → Bing 依次回退，无需任何配置。"""

    name = "free"

    def translate(self, items, src, dst, glossary=None, progress=None):
        return self._run_backends(items, src, dst, (self._mymemory, self._google, self._bing),
                                  progress)

    def _run_backends(self, items, src, dst, backends, progress=None):
        out: Dict[int, str] = {}
        remaining = list(items)
        total = max(1, len(items))
        for backend in backends:
            if not remaining:
                break
            got = backend(remaining, src, dst)
            for it in remaining:
                if it["id"] in got:
                    out[it["id"]] = got[it["id"]]
            remaining = [it for it in remaining if it["id"] not in got]
            if progress:
                progress((total - len(remaining)) / total,
                         f"翻译中 {total - len(remaining)}/{total}")
        return out

    def _mymemory(self, items, src, dst):
        return MyMemoryTranslator().translate(items, src, dst)

    def _google(self, items, src, dst):
        out: Dict[int, str] = {}
        sl, tl = _norm_lang(src, "google"), _norm_lang(dst, "google")
        for it in items:
            text = str(it.get("text") or "").strip()
            if not text:
                continue
            chunks = _split_for_limit(text, 2000)
            trs: List[str] = []
            for chunk in chunks:
                try:
                    # 与 pyVideoTrans 相同的移动端免费入口；translate_a/single
                    # 目前经常被 Google 直接 302 到验证码页。
                    url = ("https://translate.google.com/m?"
                           + urllib.parse.urlencode({"sl": sl, "tl": tl, "hl": tl, "q": chunk}))
                    page = http_text(url, headers={
                        "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_5 like Mac OS X) "
                                      "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.5 "
                                      "Mobile/15E148 Safari/604.1",
                        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
                        "Cache-Control": "no-cache",
                    }, timeout=15)
                    m = re.search(r'<div\s+class=["\']result-container["\']>([^<]+?)<', page)
                    tr = _html.unescape(m.group(1)).strip() if m else ""
                    if not tr:
                        trs = []
                        break
                    trs.append(tr)
                except Exception:
                    trs = []
                    break
                time.sleep(0.12)
            if trs and len(trs) == len(chunks):
                out[int(it["id"])] = _join_parts(trs, dst)
            time.sleep(0.02)
        return out

    def _bing(self, items, src, dst):
        out: Dict[int, str] = {}
        frm, to = _norm_lang(src, "bing"), _norm_lang(dst, "bing")
        if frm in ("auto", "detect", ""):
            frm = ""
        for it in items:
            text = str(it.get("text") or "").strip()
            if not text:
                continue
            chunks = _split_for_limit(text, 2000)
            trs: List[str] = []
            for chunk in chunks:
                try:
                    # 2026-09 起旧 edge.microsoft.com/translate/auth 已失效；
                    # 官方页面当前使用这个免认证接口。
                    url = ("https://edge.microsoft.com/translate/translatetext?"
                           + urllib.parse.urlencode({
                               "from": frm, "to": to, "isEnterpriseClient": "false"}))
                    data = http_json(
                        url, [chunk],
                        headers={
                            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                                          "AppleWebKit/537.36 (KHTML, like Gecko) "
                                          "Chrome/91.0.4472.124 Safari/537.36",
                            "Content-Type": "application/json",
                        }, timeout=15)
                    tr = ""
                    if isinstance(data, list) and data:
                        tr = (data[0].get("translations") or [{}])[0].get("text", "").strip()
                    if not tr:
                        trs = []
                        break
                    trs.append(tr)
                except Exception:
                    trs = []
                    break
                time.sleep(0.12)
            if trs and len(trs) == len(chunks):
                out[int(it["id"])] = _join_parts(trs, dst)
            time.sleep(0.02)
        return out


class GoogleFreeTranslator(FreeTranslator):
    """Google 免费网页接口；失败时回退微软，避免整批漏译。"""

    name = "google_free"

    def translate(self, items, src, dst, glossary=None, progress=None):
        return self._run_backends(items, src, dst, (self._google, self._bing), progress)


class MicrosoftFreeTranslator(FreeTranslator):
    """Microsoft Edge 免费翻译，无需 Key 或登录。"""

    name = "microsoft_free"

    def translate(self, items, src, dst, glossary=None, progress=None):
        return self._run_backends(items, src, dst, (self._bing, self._google), progress)


class OpenAICompatTranslator(BaseTranslator):
    """OpenAI 兼容接口：DeepSeek、硅基流动、OpenAI、LM Studio 等。"""

    name = "openai"

    def __init__(self, base_url: str, api_key: str, model: str, temperature: float = 0.2,
                 timeout: int = 120, prompt: str = "", batch: int = 8,
                 concurrency: int = 2, backcheck: bool = False):
        self.base_url = (base_url or "").rstrip("/")
        self.api_key = api_key or ""
        self.model = model or "gpt-4o-mini"
        self.temperature = temperature
        self.timeout = timeout
        self.prompt = (prompt or "").strip()
        try:
            self.batch = max(1, min(16, int(batch)))
        except (TypeError, ValueError):
            self.batch = 8
        try:
            self.concurrency = max(1, min(4, int(concurrency)))
        except (TypeError, ValueError):
            self.concurrency = 2
        self.backcheck = bool(backcheck)
        self.last_error = ""
        self._budget = 10 ** 9

    def available(self) -> bool:
        return bool(self.base_url and self.model)

    def _system(self, src: str, dst: str, glossary: Optional[Dict[str, str]],
                hint: str = "") -> str:
        tgt = lang_name(dst)
        rules = [
            f"你是专业的影视字幕翻译，把{lang_name(src)}字幕翻译成{tgt}。",
            "只输出 JSON 数组，格式 [{\"id\":1,\"text\":\"译文\"}]，不要任何解释、不要 Markdown 代码块。",
            "这是逐条的字幕片段，可能是不完整的半句话、口语或语气词。"
            "不要擅自补全成完整句子，不要合并或拆分条目，也不要添加原文没有的信息。",
            f"译文要口语化、简短、符合字幕阅读习惯：一条就是一两个画面行。",
            "没有实际含义的语气词（uh / um / oh / ah 等）可以省略不译。",
            # 这里必须是目标语言，写死“中文”会让中译英时整段输出中文
            f"保持人物语气：命令、调侃、粗口都要译成对应的{tgt}口语，不要弱化、不要书面化。",
            "严格保留每条的 id，顺序与输入一致。",
            "每条译文不超过给定的 max 字符数；宁可精简，也不要超长。",
            f"最后强调：每条的 text 必须全部用{tgt}书写，不能保留原文语言。",
        ]
        if glossary:
            pairs = "；".join(f"{k} → {v}" for k, v in list(glossary.items())[:80])
            rules.append(f"术语表（必须遵守）：{pairs}")
        if self.prompt:
            rules.append("额外的翻译要求（优先级最高）：" + self.prompt)
        if hint:
            rules.append(hint)
        return "\n".join(rules)

    def translate(self, items, src, dst, glossary=None, progress=None):
        out: Dict[int, str] = {}
        if not items:
            return out
        batch_size = self.batch
        total = max(1, len(items))
        chunks = [list(items[i:i + batch_size]) for i in range(0, len(items), batch_size)]
        # 重试预算：解析失败/超时时最多发 3 倍请求，避免一个 8 条批次发十几次请求
        self.last_error = ""
        self._budget = max(16, len(chunks) * 3 + 16)

        def next_ctx(i: int) -> str:
            start = i * batch_size
            return "｜".join(str(x.get("text") or "")[:60]
                            for x in items[start + len(chunks[i]):start + len(chunks[i]) + 2])

        # 顺序模式：能带上「上一条的译文」，衔接最好
        if self.concurrency <= 1 or len(chunks) <= 1:
            prev_ctx = ""
            for i, chunk in enumerate(chunks):
                try:
                    result = self._one_request(chunk, src, dst, glossary, prev_ctx, next_ctx(i))
                except Exception:
                    result = {}      # 单块失败不影响其他块
                out.update(result)
                last = chunk[-1]
                last_src = str(last.get("text") or "").strip()[-120:]
                last_dst = str(result.get(int(last["id"])) or "").strip()[-120:]
                prev_ctx = f"原文：{last_src}｜译文：{last_dst}"
                if progress:
                    progress(min(0.99, len(out) / total), f"翻译中 {len(out)}/{total}")
        else:
            # 并发模式：上一条只带原文（译文还没出来），换来 2~3 倍速度
            from concurrent.futures import ThreadPoolExecutor, as_completed

            def job(i: int):
                prev = f"原文：{str(items[i * batch_size - 1].get('text') or '')[-120:]}" if i > 0 else ""
                return i, self._one_request(chunks[i], src, dst, glossary, prev, next_ctx(i))

            done = {"n": 0}
            lock = threading.Lock()
            with ThreadPoolExecutor(max_workers=self.concurrency) as pool:
                futures = [pool.submit(job, i) for i in range(len(chunks))]
                for fut in as_completed(futures):
                    try:
                        _, result = fut.result()
                    except Exception:
                        continue
                    with lock:
                        out.update(result)
                        done["n"] = len(out)
                        if progress:
                            progress(min(0.99, done["n"] / total),
                                     f"翻译中 {done['n']}/{total}")

        # 回译自检要在术语/长度修复之前做：否则重译结果会绕过修复，
        # 把刚修好的术语和长度又覆盖回去。
        try:
            self._backcheck(items, out, src, dst, glossary, progress)
        except Exception:
            pass
        # 收尾：术语没照做、或明显超长的条目，单独修一轮（多数模型不会一次就守规矩）
        try:
            self._repair(items, out, src, dst, glossary, progress)
        except Exception:
            pass
        if not out and self.last_error:
            raise RuntimeError(self.last_error)
        return out

    def _backcheck(self, items, out, src, dst, glossary, progress=None) -> int:
        """回译自检：译文 -> 原文语言，与原句比对；偏差大的条目带提示重译一次。

        只对「够长的句子」做，短句/语气词回译本来就不稳，容易误判。
        重译数量上限 40 条，避免个别片子上限被拖慢。
        """
        if not self.backcheck:
            return 0
        pairs = []
        for it in items:
            i = int(it["id"])
            source = str(it.get("text") or "").strip()
            trans = (out.get(i) or "").strip()
            if not source or not trans:
                continue
            if len(_norm_for_cmp(source)) < 4:
                continue
            pairs.append((i, source, trans))
        if not pairs:
            return 0
        if progress:
            progress(0.996, "回译自检")
        payload = [{"id": i, "text": t, "max": 400} for i, _s, t in pairs]
        back = self._chunked_request(payload, dst, src, None,
                                     hint="这是回译检查：把译文忠实地译回原文语言，只求意思一致，不要润色。")
        flagged = []
        for i, source, trans in pairs:
            bt = (back.get(i) or "").strip()
            if not bt:
                continue
            sim = _similar(source, bt)
            if sim < 0.45:
                flagged.append((i, source, trans, round(sim, 2)))
        if not flagged:
            return 0
        flagged = flagged[:40]
        if progress:
            progress(0.998, f"回译发现 {len(flagged)} 条偏差较大，重译")
        fix = [{"id": i, "text": source, "max": 400} for i, source, _t, _s in flagged]
        retried = self._chunked_request(
            fix, src, dst, glossary,
            hint="上一版译文回译回原文后与原意偏差较大，请重新翻译这几条，务必忠实原意、不要漏信息。")
        n = 0
        for k, v in retried.items():
            if v:
                out[k] = v
                n += 1
        return n

    def _chunked_request(self, payload: List[dict], src: str, dst: str,
                         glossary, hint: str = "") -> Dict[int, str]:
        res: Dict[int, str] = {}
        for i in range(0, len(payload), 8):
            chunk = payload[i:i + 8]
            got = self._one_request(chunk, src, dst, glossary, hint=hint)
            res.update(got)
        return res

    def _repair(self, items, out, src, dst, glossary, progress=None) -> None:
        bad: List[dict] = []
        for it in items:
            i = int(it["id"])
            text = (out.get(i) or "").strip()
            if not text:
                continue
            source = str(it.get("text") or "")
            limit = int(it.get("max", 40) or 40)
            issues = []
            if glossary:
                for k, v in glossary.items():
                    if k and k in source and str(v).strip() and str(v) not in text:
                        issues.append(f"必须用「{v}」译「{k}」")
            # 中文字幕按字数；拉丁文字按字符数（倍数放宽，避免误伤）
            if len(text) > max(8, int(limit * 1.25)):
                issues.append(f"太长，请压到 {limit} 字以内")
            if issues:
                bad.append({"id": i, "text": source, "max": limit,
                            "cur": text, "issues": "；".join(issues)})
        if not bad:
            return
        if progress:
            progress(0.995, f"修正 {len(bad)} 条术语/长度问题")
        # 分轮修，别只修前 24 条就把后面的静默留下；最多 3 轮，避免请求失控
        for start in range(0, min(len(bad), 72), 24):
            fixed = self._repair_request(bad[start:start + 24], src, dst)
            for k, v in fixed.items():
                if v:
                    out[k] = v

    def _repair_request(self, bad: List[dict], src: str, dst: str) -> Dict[int, str]:
        tgt = lang_name(dst)
        sys = (f"你是字幕翻译的校对员。下面每条译文都有问题，请只修改这些条目，输出{tgt}。"
               "不要解释、不要新增信息、不要合并条目，保持原意。"
               "只输出 JSON 数组 [{\"id\":1,\"text\":\"修改后的译文\"}]，不要 Markdown。")
        payload = [{"id": b["id"], "原文": b["text"], "当前译文": b.get("cur") or "",
                    "问题": b["issues"], "max": b["max"]} for b in bad]
        body = {
            "model": self.model,
            "temperature": 0.1,
            "messages": [
                {"role": "system", "content": sys},
                {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
            ],
        }
        url = f"{self.base_url}/chat/completions" if not self.base_url.endswith("/chat/completions") else self.base_url
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        try:
            data = http_json(url, body, headers, timeout=self.timeout)
            content = (data.get("choices") or [{}])[0].get("message", {}).get("content", "")
            parsed = _extract_json_array(content)
            want = {int(b["id"]) for b in bad}
            fixed: Dict[int, str] = {}
            for d in parsed:
                if "id" not in d:
                    continue
                try:
                    sid = int(d["id"])
                except (TypeError, ValueError):
                    continue
                text = str(d.get("text", "")).strip()
                if sid in want and text:
                    fixed[sid] = text
            return fixed
        except Exception:
            return {}

    def _one_request(self, chunk: List[dict], src: str, dst: str,
                     glossary: Optional[Dict[str, str]],
                     context: str = "", next_ctx: str = "",
                     hint: str = "", _depth: int = 0) -> Dict[int, str]:
        payload_items = []
        for it in chunk:
            row = {"id": int(it["id"]), "text": str(it["text"]), "max": int(it.get("max", 40))}
            if it.get("speaker"):
                row["speaker"] = str(it["speaker"])
            if it.get("scene") is not None:
                row["scene"] = int(it["scene"])
            payload_items.append(row)
        if self._budget <= 0:
            self.last_error = "翻译请求次数超过上限（接口连续失败/超时），请稍后重试"
            return {}
        self._budget -= 1
        extra_rules = []
        if any("speaker" in x for x in payload_items):
            extra_rules.append(
                "条目里的 speaker 是说话人编号（A/B/C…）：同一个人物的称呼、语气、"
                "性别用词（他/她、先生/女士）要前后保持一致。")
        if any("scene" in x for x in payload_items):
            extra_rules.append(
                "scene 是场景编号：同一场景里的对话要连贯，不同场景不要串剧情、不要续写。")
        if extra_rules:
            hint = (hint + "\n" if hint else "") + "\n".join(extra_rules)
        user_msg = json.dumps(payload_items, ensure_ascii=False)
        if context:
            user_msg = (f"【上一条字幕（原文+译文），仅供衔接参考，不要重复翻译】：{context}\n"
                        f"【需要翻译的字幕】：\n{user_msg}")
        if next_ctx:
            user_msg += f"\n【接下来的原文（仅供衔接，不要翻译）】：{next_ctx}"
        body = {
            "model": self.model,
            "temperature": self.temperature,
            "messages": [
                {"role": "system", "content": self._system(src, dst, glossary, hint)},
                {"role": "user", "content": user_msg},
            ],
        }
        url = f"{self.base_url}/chat/completions" if not self.base_url.endswith("/chat/completions") else self.base_url
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        got: Dict[int, str] = {}
        try:
            data = http_json(url, body, headers, timeout=self.timeout)
            content = (data.get("choices") or [{}])[0].get("message", {}).get("content", "")
            parsed = _extract_json_array(content)
            want = {int(it["id"]) for it in chunk}
            by_id: Dict[int, str] = {}
            for d in parsed:
                if "id" not in d:
                    continue
                try:
                    sid = int(d["id"])
                except (TypeError, ValueError):
                    continue
                text = str(d.get("text", "")).strip()
                if text:
                    by_id[sid] = text
            if by_id and (set(by_id) & want):
                got = {k: v for k, v in by_id.items() if k in want}
            else:
                # 只有「第一次请求 + 返回条数与输入完全一致」才允许按出现顺序兜底。
                # 拆分后的子请求绝不能用位置兜底：模型很可能仍在回答原批次，
                # 会把这批的译文贴到下一批，造成整段错位。
                texts = [str(d.get("text", "")).strip() for d in parsed]
                texts = [t for t in texts if t]
                if _depth == 0 and texts and len(texts) == len(chunk):
                    got = {int(it["id"]): texts[k]
                           for k, it in enumerate(chunk)}
                elif _depth == 0:
                    salvaged = _salvage_texts(content)
                    if salvaged and len(salvaged) == len(chunk):
                        got = {int(it["id"]): salvaged[k]
                               for k, it in enumerate(chunk)}
        except Exception as exc:
            # Key 错 / 地址错 / 模型不存在：重试多少次都是一样的结果，
            # 直接把这一批放弃，别让 8 条字幕拆成十几次请求、等上好几分钟
            code = getattr(exc, "code", None)
            if code:
                self.last_error = (f"翻译接口返回 HTTP {code}，"
                                   "请检查 Key、余额、接口地址和模型名")
            else:
                self.last_error = f"翻译请求失败：{exc.__class__.__name__}: {exc}"
            if code in (400, 401, 403, 404, 405, 422):
                return {}
        # 模型只返回了一部分：把缺的条目单独补请求（这是空译文的主要来源）
        if got and len(got) < len(chunk) and _depth < 2:
            missing = [it for it in chunk if int(it["id"]) not in got]
            if missing:
                try:
                    got.update(self._one_request(missing, src, dst, glossary,
                                                 "", "", hint, _depth + 1))
                except Exception:
                    pass
        if got:
            return got
        # 请求失败、或返回内容解析不出任何条目：单条重试一次，多条拆半再试（深度封顶）
        if len(chunk) == 1:
            if _depth < 1:
                try:
                    return self._one_request(chunk, src, dst, glossary, "", "", hint,
                                             _depth + 1)
                except Exception:
                    return {}
            return {}
        if _depth >= 2:
            return {}
        mid = max(1, len(chunk) // 2)
        try:
            left = self._one_request(chunk[:mid], src, dst, glossary, _depth=_depth + 1)
        except Exception:
            left = {}
        try:
            right = self._one_request(chunk[mid:], src, dst, glossary, _depth=_depth + 1)
        except Exception:
            right = {}
        left.update(right)
        return left

    def translate_single(self, text: str, src: str, dst: str, max_chars: int = 40,
                         glossary: Optional[Dict[str, str]] = None) -> str:
        r = self.translate([{"id": 1, "text": text, "max": max_chars}], src, dst, glossary)
        return r.get(1, "")

    def segment(self, items: List[dict], max_chars: int = 18,
                progress=None) -> List[dict]:
        """让 LLM 按语义合并/拆分字幕行，返回 [{"ids":[...],"text":"..."}]。

        只改断句和标点，不改文字。失败返回空列表，调用方保留原断句。
        """
        if not items:
            return []
        # 按累计字数分组，避免一次给 LLM 太多行
        groups: List[List[dict]] = []
        cur: List[dict] = []
        size = 0
        for it in items:
            t = str(it.get("text") or "")
            if cur and size + len(t) > 500:
                groups.append(cur)
                cur, size = [], 0
            cur.append(it)
            size += len(t)
        if cur:
            groups.append(cur)
        out: List[dict] = []
        for gi, chunk in enumerate(groups):
            payload = [{"id": int(it["id"]), "text": str(it.get("text") or "")}
                       for it in chunk]
            sys = (
                "你是影视字幕断句助手。把下面的字幕行按语义重新断句："
                "可以合并相邻的碎片、拆开过长的句子、补全标点，但**绝对不能改字、增字、删字**。"
                f"每行尽量不超过 {max_chars} 个字，一句话一条。"
                "只输出 JSON 数组 [{\"ids\":[1,2],\"text\":\"断句后的文本\"}]，"
                "ids 是输入里的编号，按顺序覆盖所有输入行，不要解释、不要 Markdown。"
            )
            body = {"model": self.model, "temperature": 0.1,
                    "messages": [{"role": "system", "content": sys},
                                 {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}]}
            url = (f"{self.base_url}/chat/completions"
                   if not self.base_url.endswith("/chat/completions") else self.base_url)
            headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
            try:
                data = http_json(url, body, headers, timeout=self.timeout)
                content = (data.get("choices") or [{}])[0].get("message", {}).get("content", "")
                parsed = _extract_json_array(content)
                for d in parsed:
                    ids = [int(x) for x in (d.get("ids") or [])]
                    text = str(d.get("text") or "").strip()
                    if ids and text:
                        out.append({"ids": ids, "text": text})
            except Exception:
                continue
            if progress:
                progress(min(0.99, (gi + 1) / max(1, len(groups))),
                         f"语义断句 {gi + 1}/{len(groups)}")
        return out

    def refine(self, items: List[dict], mode: str, progress=None,
               glossary: Optional[Dict[str, str]] = None, cancel=None) -> Dict[int, str]:
        """用 LLM 对文本做纠错(mode='correct')或润色(mode='polish')。"""
        out: Dict[int, str] = {}
        total = max(1, len(items))
        label = "纠错" if mode == "correct" else "润色"
        chunks = [list(items[i:i + 8]) for i in range(0, len(items), 8)]
        done = 0
        if self.concurrency <= 1 or len(chunks) <= 1:
            for start, chunk in enumerate(chunks):
                if cancel and cancel():
                    break
                got = self._refine_request(chunk, mode, glossary)
                out.update(got)
                done += len(chunk)
                if progress:
                    progress(min(0.99, done / total), f"{label}中 {done}/{total}")
            return out
        from concurrent.futures import ThreadPoolExecutor, as_completed

        with ThreadPoolExecutor(max_workers=self.concurrency) as pool:
            futures = [pool.submit(self._refine_request, c, mode, glossary) for c in chunks]
            sizes = {fut: len(c) for fut, c in zip(futures, chunks)}
            for fut in as_completed(futures):
                if cancel and cancel():
                    for f in futures:
                        f.cancel()
                    break
                done += sizes.get(fut, 0)
                try:
                    out.update(fut.result())
                except Exception:
                    pass
                if progress:
                    progress(min(0.99, done / total), f"{label}中 {done}/{total}")
        return out

    def _refine_request(self, chunk: List[dict], mode: str,
                        glossary: Optional[Dict[str, str]] = None) -> Dict[int, str]:
        if mode == "correct":
            sys = ("你是字幕校对助手。下面是语音识别出的字幕原文，可能含同音字、错别字、识别错误。"
                   "请纠正明显错误，但不要改变原意、不要增删句子、不要翻译、保持原文语言。")
            if glossary:
                pairs = "；".join(f"{k} → {v}" for k, v in list(glossary.items())[:60])
                sys += f"\n专有名词/术语请按这个对照统一：{pairs}。"
            sys += ("只输出 JSON 数组 [{\"id\":1,\"text\":\"纠正后的文本\"}]，不要任何解释、不要 Markdown。")
        else:
            sys = ("你是字幕润色助手。下面是机器翻译的字幕译文。"
                   "请把译文润色得更自然、口语化、符合字幕阅读习惯，但不要改变原意、不要增删。"
                   "只输出 JSON 数组 [{\"id\":1,\"text\":\"润色后的文本\"}]，不要任何解释、不要 Markdown。")
        payload_items = [{"id": int(it["id"]), "text": str(it["text"])} for it in chunk]
        body = {
            "model": self.model,
            "temperature": 0.1,
            "messages": [
                {"role": "system", "content": sys},
                {"role": "user", "content": json.dumps(payload_items, ensure_ascii=False)},
            ],
        }
        url = f"{self.base_url}/chat/completions" if not self.base_url.endswith("/chat/completions") else self.base_url
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        try:
            data = http_json(url, body, headers, timeout=self.timeout)
            content = (data.get("choices") or [{}])[0].get("message", {}).get("content", "")
            parsed = _extract_json_array(content)
            result: Dict[int, str] = {}
            for d in parsed:
                if "id" not in d:
                    continue
                try:
                    sid = int(d["id"])
                except (TypeError, ValueError):
                    continue
                text = str(d.get("text", "")).strip()
                if text:
                    result[sid] = text
            if result:
                return result
        except Exception:
            pass
        if len(chunk) == 1:
            return {}
        mid = max(1, len(chunk) // 2)
        left = self._refine_request(chunk[:mid], mode, glossary)
        right = self._refine_request(chunk[mid:], mode, glossary)
        left.update(right)
        return left


class OllamaTranslator(OpenAICompatTranslator):
    """Ollama 本地模型，走 /v1 兼容接口。

    Ollama 服务没开时会尝试自动拉起来，用户不用自己记得启动。
    """

    name = "ollama"

    def __init__(self, base_url: str = "http://127.0.0.1:11434/v1", model: str = "qwen2.5:7b",
                 prompt: str = "", timeout: int = 300, concurrency: int = 2,
                 backcheck: bool = False):
        super().__init__(base_url=base_url, api_key="ollama", model=model, timeout=timeout,
                         prompt=prompt, concurrency=concurrency, backcheck=backcheck)

    def _root(self) -> str:
        url = self.base_url.rstrip("/")
        if url.endswith("/v1"):
            url = url[:-3]
        return url.rstrip("/")

    def _ping(self, timeout: float = 2.0) -> bool:
        try:
            http_json(self._root() + "/api/tags", timeout=int(max(1, timeout)))
            return True
        except Exception:
            return False

    def ensure_running(self, timeout: int = 30) -> bool:
        if self._ping():
            return True
        exe = None
        for cand in (
            os.path.expandvars(r"%LOCALAPPDATA%\Programs\Ollama\ollama.exe"),
            r"C:\Program Files\Ollama\ollama.exe",
            shutil.which("ollama") or "",
        ):
            if cand and Path(cand).exists():
                exe = cand
                break
        if not exe:
            return False
        try:
            subprocess.Popen(
                [exe, "serve"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                creationflags=0x00000008 if os.name == "nt" else 0,   # DETACHED_PROCESS
                close_fds=True,
            )
        except Exception:
            return False
        for _ in range(timeout * 2):
            time.sleep(0.5)
            if self._ping():
                return True
        return False

    def available(self) -> bool:
        return self.ensure_running(timeout=5)

    def translate(self, items, src, dst, glossary=None, progress=None):
        if not self.ensure_running(timeout=30):
            raise RuntimeError("本地 Ollama 没跑起来：请确认已安装 Ollama，或手动打开它。")
        return super().translate(items, src, dst, glossary, progress)

    def refine(self, items, mode, progress=None, glossary=None, cancel=None):
        # 纠错/润色同样依赖 Ollama；不能像普通 HTTP 服务一样假设它已经启动。
        if not self.ensure_running(timeout=20):
            raise RuntimeError("本地 Ollama 没跑起来：请确认已安装 Ollama，或手动打开它。")
        return super().refine(items, mode, progress, glossary, cancel)



# ---------------------------------------------------------------- 云厂商翻译
def _err_text(data) -> str:
    if isinstance(data, dict):
        for k in ("error_msg", "Message", "message", "Error", "error"):
            v = data.get(k)
            if isinstance(v, dict):
                return f"{v.get('Code') or v.get('code') or ''} {v.get('Message') or v.get('message') or ''}".strip()
            if v:
                return str(v)[:200]
    return ""


def _http_json(method: str, url: str, *, params=None, json_body=None,
               headers=None, timeout: int = 30) -> dict:
    """云厂商通用 JSON 请求；错误信息尽量把服务端原文带出来。"""
    if params:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    data = None
    hdrs = {"User-Agent": "SubStudio/1.0"}
    hdrs.update(headers or {})
    if json_body is not None:
        data = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json; charset=utf-8")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with _urlopen(req, timeout) as r:
            raw = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")[:300]
        raise RuntimeError(f"HTTP {exc.code}: {body or exc.reason}") from None
    try:
        return json.loads(raw)
    except Exception:
        raise RuntimeError(f"返回的不是 JSON：{raw[:200]}")


def _http_form(url: str, data: dict, headers=None, timeout: int = 30) -> dict:
    hdrs = {"Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": "SubStudio/1.0"}
    hdrs.update(headers or {})
    body = urllib.parse.urlencode(data, doseq=True).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=hdrs, method="POST")
    try:
        with _urlopen(req, timeout) as r:
            raw = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        text = exc.read().decode("utf-8", "replace")[:300]
        raise RuntimeError(f"HTTP {exc.code}: {text or exc.reason}") from None
    try:
        return json.loads(raw)
    except Exception:
        raise RuntimeError(f"返回的不是 JSON：{raw[:200]}")


def _lang_for(provider: str, code: str, target: bool = False) -> str:
    """把软件里的语言码转成各家云厂商的码。"""
    c = (code or "").strip()
    low = c.lower()
    if provider == "baidu":
        m = {"zh": "zh", "zh-cn": "zh", "zh-tw": "cht", "en": "en", "ja": "jp",
             "ko": "kor", "fr": "fra", "de": "de", "es": "spa", "ru": "ru",
             "pt": "pt", "it": "it", "ar": "ara", "th": "th", "vi": "vie",
             "id": "id", "hi": "hi", "tr": "tr", "nl": "nl", "pl": "pl"}
        return m.get(low, "auto" if low == "auto" else low)
    if provider == "youdao":
        m = {"zh": "zh-CHS", "zh-cn": "zh-CHS", "zh-tw": "zh-CHT",
             "en": "en", "ja": "ja", "ko": "ko", "fr": "fr", "de": "de",
             "es": "es", "ru": "ru", "pt": "pt", "it": "it", "ar": "ar",
             "th": "th", "vi": "vi", "id": "id", "hi": "hi", "tr": "tr",
             "nl": "nl", "pl": "pl"}
        return m.get(low, "auto" if low == "auto" else low)
    if provider == "tencent":
        m = {"zh": "zh", "zh-cn": "zh", "zh-tw": "zh-TW", "en": "en", "ja": "ja",
             "ko": "ko", "fr": "fr", "de": "de", "es": "es", "ru": "ru",
             "pt": "pt", "it": "it", "ar": "ar", "th": "th", "vi": "vi",
             "id": "id", "hi": "hi", "tr": "tr"}
        return m.get(low, "auto" if low == "auto" else c)
    if provider == "aliyun":
        m = {"zh": "zh", "zh-cn": "zh", "zh-tw": "zh-tw", "en": "en", "ja": "ja",
             "ko": "ko", "fr": "fr", "de": "de", "es": "es", "ru": "ru",
             "pt": "pt", "it": "it", "ar": "ar", "th": "th", "vi": "vi",
             "id": "id", "hi": "hi", "tr": "tr"}
        return m.get(low, "auto" if low == "auto" else c)
    if provider == "xfyun":
        m = {"zh": "cn", "zh-cn": "cn", "zh-tw": "cn", "en": "en", "ja": "ja",
             "ko": "ko", "fr": "fr", "de": "de", "es": "es", "ru": "ru",
             "pt": "pt", "it": "it", "ar": "ar", "th": "th", "vi": "vi"}
        return m.get(low, "auto" if low == "auto" else low)
    if provider == "azure":
        m = {"zh": "zh-Hans", "zh-cn": "zh-Hans", "zh-tw": "zh-Hant", "en": "en",
             "ja": "ja", "ko": "ko", "fr": "fr", "de": "de", "es": "es",
             "ru": "ru", "pt": "pt", "it": "it", "ar": "ar", "th": "th",
             "vi": "vi", "id": "id", "hi": "hi", "tr": "tr"}
        return m.get(low, c)
    if provider == "google":
        m = {"zh": "zh-CN", "zh-cn": "zh-CN", "zh-tw": "zh-TW", "en": "en",
             "ja": "ja", "ko": "ko", "fr": "fr", "de": "de", "es": "es",
             "ru": "ru", "pt": "pt", "it": "it", "ar": "ar", "th": "th",
             "vi": "vi", "id": "id", "hi": "hi", "tr": "tr"}
        return m.get(low, c)
    if provider == "deepl":
        if target:
            m = {"zh": "ZH", "zh-cn": "ZH", "zh-tw": "ZH-HANT", "en": "EN-US",
                 "ja": "JA", "ko": "KO", "fr": "FR", "de": "DE", "es": "ES",
                 "ru": "RU", "pt": "PT-BR", "it": "IT", "ar": "AR", "tr": "TR",
                 "id": "ID", "nl": "NL", "pl": "PL"}
        else:
            m = {"zh": "ZH", "zh-cn": "ZH", "zh-tw": "ZH", "en": "EN",
                 "ja": "JA", "ko": "KO", "fr": "FR", "de": "DE", "es": "ES",
                 "ru": "RU", "pt": "PT", "it": "IT", "ar": "AR", "tr": "TR"}
        return m.get(low, c.upper() if c else "")
    return c


class CloudTranslator(BaseTranslator):
    """云厂商机翻的公共批处理骨架（各家实现 _batch）。"""

    name = "cloud"
    label = "云翻译"

    def __init__(self, cfg: Dict[str, object]):
        self.cfg = dict(cfg or {})
        self.batch = max(1, min(50, int(self.cfg.get("batch") or 20)))
        self.concurrency = max(1, min(8, int(self.cfg.get("concurrency") or 3)))
        self.timeout = max(5, min(120, int(self.cfg.get("timeout") or 30)))

    def _cred(self, *keys) -> str:
        for k in keys:
            v = str(self.cfg.get(k) or "").strip()
            if v:
                return v
        return ""

    def _batch(self, texts: List[str], src: str, dst: str) -> List[str]:
        raise NotImplementedError

    def translate(self, items: Sequence[dict], src: str, dst: str,
                  glossary=None, progress=None) -> Dict[int, str]:
        items = list(items)
        if not items:
            return {}
        chunks = [items[i:i + self.batch] for i in range(0, len(items), self.batch)]
        out: Dict[int, str] = {}
        errors: List[Exception] = []
        done = {"n": 0}
        lock = threading.Lock()

        def run(chunk):
            texts = [str(it.get("text") or "") for it in chunk]
            try:
                got = self._batch(texts, src, dst)
            except Exception as exc:
                errors.append(exc)
                got = []
            if not got or len(got) != len(chunk):
                got = list(got) + [""] * (len(chunk) - len(got)) if got else [""] * len(chunk)
                # 批量失败/条数不对：逐条再试一次
                for idx, it in enumerate(chunk):
                    if got[idx]:
                        continue
                    try:
                        one = self._batch([texts[idx]], src, dst)
                        got[idx] = (one[0] if one else "") or ""
                    except Exception as exc2:
                        errors.append(exc2)
            with lock:
                for it, txt in zip(chunk, got):
                    if txt:
                        out[int(it["id"])] = str(txt)
                done["n"] += len(chunk)
                if progress:
                    progress(min(0.99, done["n"] / max(1, len(items))),
                             f"翻译中 {done['n']}/{len(items)}")

        with ThreadPoolExecutor(max_workers=self.concurrency) as pool:
            list(pool.map(run, chunks))
        if not out and errors:
            first = errors[-1]
            raise RuntimeError(f"{self.label}：{first}") from None
        return out


_BAIDU_RATE_LOCK = threading.Lock()
_BAIDU_LAST = 0.0


class BaiduTranslator(CloudTranslator):
    name = "baidu"
    label = "百度翻译"

    def __init__(self, cfg: Dict[str, object]):
        super().__init__(cfg)
        # 百度翻译开放平台标准版默认 1 QPS；并发 2 会在批量重试时漏条。
        self.concurrency = 1

    def _batch(self, texts, src, dst):
        global _BAIDU_LAST
        appid = self._cred("baidu_app_id", "app_id")
        secret = self._cred("baidu_secret", "app_secret")
        if not appid or not secret:
            raise RuntimeError("请先填写百度翻译的 AppID 和密钥（百度翻译开放平台 → 管理控制台）")
        q = "\n".join(texts)
        salt = str(int(time.time() * 1000))
        sign = hashlib.md5((appid + q + salt + secret).encode("utf-8")).hexdigest()
        # 免费标准版 1 QPS：串行化并保证两次请求间隔 ≥1 秒。
        with _BAIDU_RATE_LOCK:
            wait = 1.0 - (time.time() - _BAIDU_LAST)
            if wait > 0:
                time.sleep(wait)
            _BAIDU_LAST = time.time()
            data = _http_form("https://fanyi-api.baidu.com/api/trans/vip/translate", {
                "q": q, "from": _lang_for("baidu", src, False),
                "to": _lang_for("baidu", dst, True), "appid": appid,
                "salt": salt, "sign": sign,
            }, timeout=self.timeout)
        if data.get("error_code"):
            raise RuntimeError(f"百度返回错误 {data.get('error_code')}：{data.get('error_msg') or ''}")
        res = data.get("trans_result") or []
        return [str(r.get("dst") or "") for r in res]


class YoudaoTranslator(CloudTranslator):
    """有道智云文本翻译 API v3。

    AppKey / AppSecret 在有道智云控制台创建「文本翻译」应用后获得。
    有道对多段文本支持有限，为了保证 id 不串，这里逐条请求。
    """

    name = "youdao"
    label = "有道翻译"

    @staticmethod
    def _truncate(q: str) -> str:
        if len(q) <= 20:
            return q
        return q[:10] + str(len(q)) + q[-10:]

    def _one(self, text: str, src: str, dst: str) -> str:
        app_key = self._cred("youdao_app_key", "app_key")
        app_secret = self._cred("youdao_app_secret", "app_secret")
        if not app_key or not app_secret:
            raise RuntimeError(
                "请先填写有道翻译的 AppKey 和 AppSecret"
                "（有道智云 → 文本翻译应用）")
        salt = str(uuid.uuid4())
        curtime = str(int(time.time()))
        sign = hashlib.sha256(
            (app_key + self._truncate(text) + salt + curtime + app_secret)
            .encode("utf-8")).hexdigest()
        data = _http_form("https://openapi.youdao.com/api", {
            "q": text,
            "from": _lang_for("youdao", src),
            "to": _lang_for("youdao", dst, True),
            "appKey": app_key,
            "salt": salt,
            "sign": sign,
            "signType": "v3",
            "curtime": curtime,
        }, timeout=self.timeout)
        code = str(data.get("errorCode") or "0")
        if code != "0":
            raise RuntimeError(f"有道返回错误 {code}：{data.get('error') or data}")
        translations = data.get("translation") or []
        if not translations:
            raise RuntimeError("有道没有返回译文")
        return str(translations[0] or "")

    def _batch(self, texts, src, dst):
        return [self._one(str(t or ""), src, dst) for t in texts]


class TencentTranslator(CloudTranslator):
    name = "tencent"
    label = "腾讯云翻译"

    def _batch(self, texts, src, dst):
        sid = self._cred("tencent_secret_id", "secret_id")
        skey = self._cred("tencent_secret_key", "secret_key")
        if not sid or not skey:
            raise RuntimeError("请先填写腾讯云的 SecretId / SecretKey（访问管理 → API 密钥）")
        region = self._cred("tencent_region", "region") or "ap-guangzhou"
        host = "tmt.tencentcloudapi.com"
        action = "TextTranslateBatch"
        ts = int(time.time())
        payload = json.dumps({
            "SourceTextList": texts, "Source": _lang_for("tencent", src),
            "Target": _lang_for("tencent", dst, True), "ProjectId": 0,
        }, ensure_ascii=False)
        ct = "application/json; charset=utf-8"
        date = time.strftime("%Y-%m-%d", time.gmtime(ts))
        hashed = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        canonical = "\n".join(["POST", "/", "", f"content-type:{ct}", f"host:{host}", "",
                               "content-type;host", hashed])
        scope = f"{date}/tmt/tc3_request"
        to_sign = "\n".join(["TC3-HMAC-SHA256", str(ts), scope,
                             hashlib.sha256(canonical.encode("utf-8")).hexdigest()])
        kd = hmac.new(("TC3" + skey).encode(), date.encode(), hashlib.sha256).digest()
        kr = hmac.new(kd, b"tmt", hashlib.sha256).digest()
        ks = hmac.new(kr, b"tc3_request", hashlib.sha256).digest()
        sig = hmac.new(ks, to_sign.encode(), hashlib.sha256).hexdigest()
        auth = (f"TC3-HMAC-SHA256 Credential={sid}/{scope}, "
                f"SignedHeaders=content-type;host, Signature={sig}")
        data = _http_json("POST", f"https://{host}/", json_body=json.loads(payload),
                          headers={"Content-Type": ct, "Host": host,
                                   "X-TC-Action": action, "X-TC-Version": "2018-03-21",
                                   "X-TC-Timestamp": str(ts), "X-TC-Region": region,
                                   "Authorization": auth}, timeout=self.timeout)
        resp = data.get("Response") or {}
        if resp.get("Error"):
            raise RuntimeError(f"腾讯返回错误 {resp['Error'].get('Code')}：{resp['Error'].get('Message')}")
        return [str(x or "") for x in (resp.get("TargetTextList") or [])]


class AliyunTranslator(CloudTranslator):
    name = "aliyun"
    label = "阿里云翻译"

    def _batch(self, texts, src, dst):
        ak = self._cred("aliyun_access_key_id", "secret_id")
        sk = self._cred("aliyun_access_key_secret", "secret_key")
        if not ak or not sk:
            raise RuntimeError("请先填写阿里云的 AccessKeyId / AccessKeySecret")
        out = []
        for text in texts:
            out.append(self._one(text, src, dst, ak, sk))
        return out

    def _one(self, text, src, dst, ak, sk):
        import uuid

        def enc(s):
            return (urllib.parse.quote(str(s), safe="~")
                    .replace("+", "%20").replace("*", "%2A").replace("%7E", "~"))

        params = {
            "Action": "TranslateGeneral", "Format": "JSON", "Version": "2018-10-12",
            "AccessKeyId": ak, "SignatureMethod": "HMAC-SHA1",
            "Timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "SignatureVersion": "1.0", "SignatureNonce": uuid.uuid4().hex,
            "SourceLanguage": _lang_for("aliyun", src),
            "TargetLanguage": _lang_for("aliyun", dst, True),
            "SourceText": text, "Scene": "general", "FormatType": "text",
        }
        query = "&".join(f"{enc(k)}={enc(v)}" for k, v in sorted(params.items()))
        string_to_sign = "GET&%2F&" + enc(query)
        sig = base64.b64encode(
            hmac.new((sk + "&").encode(), string_to_sign.encode(), hashlib.sha1).digest()
        ).decode()
        data = _http_json("GET", "https://mt.aliyuncs.com/",
                          params={"Signature": sig, **params}, timeout=self.timeout)
        if data.get("Code"):
            raise RuntimeError(f"阿里云返回错误 {data.get('Code')}：{data.get('Message')}")
        return str((data.get("Data") or {}).get("Translated") or "")


class XfyunTranslator(CloudTranslator):
    name = "xfyun"
    label = "讯飞翻译"

    def _batch(self, texts, src, dst):
        appid = self._cred("xfyun_app_id", "app_id")
        key = self._cred("xfyun_api_key", "api_key")
        secret = self._cred("xfyun_api_secret", "api_secret")
        if not appid or not key or not secret:
            raise RuntimeError("请先填写讯飞的 APPID / APIKey / APISecret")
        out = []
        for text in texts:
            out.append(self._one(text, src, dst, appid, key, secret))
        return out

    def _one(self, text, src, dst, appid, key, secret):
        host = "itrans.xfyun.cn"
        date = time.strftime("%a, %d %b %Y %H:%M:%S GMT", time.gmtime())
        origin = f"host: {host}\ndate: {date}\nPOST /v2/its HTTP/1.1"
        sig = base64.b64encode(hmac.new(secret.encode(), origin.encode(),
                                        hashlib.sha256).digest()).decode()
        auth_origin = (f'api_key="{key}", algorithm="hmac-sha256", '
                       f'headers="host date request-line", signature="{sig}"')
        auth = base64.b64encode(auth_origin.encode()).decode()
        body = {
            "common": {"app_id": appid},
            "business": {"from": _lang_for("xfyun", src), "to": _lang_for("xfyun", dst, True)},
            "data": {"text": base64.b64encode(text.encode("utf-8")).decode()},
        }
        data = _http_json("POST", f"https://{host}/v2/its", json_body=body,
                          headers={"Host": host, "Date": date, "Authorization": auth,
                                   "Content-Type": "application/json"}, timeout=self.timeout)
        if int(data.get("code") or 0) != 0:
            raise RuntimeError(f"讯飞返回错误 {data.get('code')}：{data.get('message') or ''}")
        dst_b64 = str((((data.get("data") or {}).get("result") or {})
                       .get("trans_result") or {}).get("dst") or "")
        try:
            return base64.b64decode(dst_b64).decode("utf-8")
        except Exception:
            return dst_b64


class DeepLXTranslator(CloudTranslator):
    name = "deeplx"
    label = "DeepLX"

    def _batch(self, texts, src, dst):
        url = str(self.cfg.get("base_url") or "").strip() or "http://127.0.0.1:1188/translate"
        out = []
        for t in texts:
            body = {"text": t,
                    "source_lang": ("auto" if str(src or "").lower() in ("", "auto")
                                    else _lang_for("deepl", src)),
                    "target_lang": _lang_for("deepl", dst, True)}
            data = _http_json("POST", url, json_body=body, timeout=self.timeout)
            if isinstance(data, dict) and data.get("code") not in (None, 200):
                raise RuntimeError(f"DeepLX 返回错误：{data.get('message') or data.get('code')}")
            out.append(str(data.get("data") or data.get("translated_text") or ""))
        return out


class AzureTranslator(CloudTranslator):
    name = "azure"
    label = "Azure 翻译"

    def _batch(self, texts, src, dst):
        key = self._cred("api_key", "azure_api_key")
        if not key:
            raise RuntimeError("请先填写 Azure 翻译的 Key（Azure 门户 → 翻译资源 → 密钥）")
        region = self._cred("azure_region", "region")
        params = {"api-version": "3.0", "to": _lang_for("azure", dst, True)}
        if src and src != "auto":
            params["from"] = _lang_for("azure", src)
        headers = {"Ocp-Apim-Subscription-Key": key}
        if region:
            headers["Ocp-Apim-Subscription-Region"] = region
        data = _http_json("POST", "https://api.cognitive.microsofttranslator.com/translate",
                          params=params, json_body=[{"Text": t} for t in texts],
                          headers=headers, timeout=self.timeout)
        if isinstance(data, dict) and data.get("error"):
            raise RuntimeError(f"Azure 返回错误：{_err_text(data)}")
        out = []
        for row in (data if isinstance(data, list) else []):
            tr = (row or {}).get("translations") or []
            out.append(str((tr[0] or {}).get("text") or "") if tr else "")
        return out


class GoogleCloudTranslator(CloudTranslator):
    name = "google"
    label = "Google 翻译"

    def _batch(self, texts, src, dst):
        key = self._cred("api_key")
        if not key:
            raise RuntimeError("请先填写 Google Cloud 翻译的 API Key")
        body = {"q": texts, "target": _lang_for("google", dst, True), "format": "text"}
        if src and src != "auto":
            body["source"] = _lang_for("google", src)
        data = _http_json("POST", "https://translation.googleapis.com/language/translate/v2",
                          params={"key": key}, json_body=body, timeout=self.timeout)
        if data.get("error"):
            raise RuntimeError(f"Google 返回错误：{_err_text(data)}")
        rows = (((data.get("data") or {}).get("translations")) or [])
        return [_html.unescape(str(r.get("translatedText") or "")) for r in rows]


class DeepLTranslator(CloudTranslator):
    name = "deepl"
    label = "DeepL"

    def _batch(self, texts, src, dst):
        key = self._cred("api_key")
        if not key:
            raise RuntimeError("请先填写 DeepL 的 API Key（免费版 Key 以 :fx 结尾）")
        url = ("https://api-free.deepl.com/v2/translate"
               if key.strip().endswith(":fx") else "https://api.deepl.com/v2/translate")
        data = {"text": texts, "target_lang": _lang_for("deepl", dst, True)}
        if src and src != "auto":
            data["source_lang"] = _lang_for("deepl", src)
        res = _http_form(url, data, headers={"Authorization": f"DeepL-Auth-Key {key}"},
                         timeout=self.timeout)
        if res.get("message"):
            raise RuntimeError(f"DeepL 返回错误：{res.get('message')}")
        return [str(t.get("text") or "") for t in (res.get("translations") or [])]


class ExternalRunnerTranslator(BaseTranslator):
    """外部翻译模型：调用用户自己的 runner，不安装、不下载任何模型。"""
    name = "external"

    def __init__(self, cfg: Dict[str, object]):
        self.cfg = cfg or {}
        self.python = str(self.cfg.get("external_python") or "").strip() or sys.executable
        self.runner = str(self.cfg.get("external_runner") or "").strip()
        self.model = str(self.cfg.get("external_model") or "").strip()
        self.timeout = max(10, int(self.cfg.get("external_timeout") or 1200))
        self.prompt = str(self.cfg.get("prompt") or "")

    def translate(self, items, src, dst, glossary=None, progress=None):
        if not self.runner:
            raise RuntimeError(
                "外部翻译模型未配置：请在 设置 → 视频项目配置 → 翻译服务 "
                "填写外部翻译 runner 脚本。")
        if not Path(self.runner).exists():
            raise RuntimeError(f"外部翻译 runner 不存在：{self.runner}")
        import tempfile
        from .common import BASE_DIR, run_cmd
        payload = {
            "src": src, "dst": dst,
            "prompt": self.prompt,
            "glossary": glossary or {},
            "items": [{"id": int(it["id"]), "text": str(it.get("text") or "")}
                      for it in items],
        }
        fd, inp_name = tempfile.mkstemp(prefix="tr-in-", suffix=".json")
        os.close(fd)
        fd, out_name = tempfile.mkstemp(prefix="tr-out-", suffix=".json")
        os.close(fd)
        inp, out = Path(inp_name), Path(out_name)
        try:
            inp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            cmd = [self.python, self.runner, "--input", str(inp),
                   "--output", str(out), "--src", src, "--dst", dst]
            if self.model:
                cmd += ["--model", self.model]
            if progress:
                progress(0.1, "外部翻译模型")
            p = run_cmd(cmd, cwd=str(BASE_DIR), timeout=self.timeout)
            raw = out.read_text(encoding="utf-8", errors="replace").strip() if out.exists() else ""
            if not raw:
                raw = (p.stdout or "").strip()
            if not raw:
                raise RuntimeError((p.stderr or "外部翻译 runner 没有输出结果")[-1200:])
            data = json.loads(raw)
            rows = data.get("translations") if isinstance(data, dict) else data
            if isinstance(rows, dict):
                rows = [{"id": k, "text": v} for k, v in rows.items()]
            result = {}
            for row in (rows or []):
                if not isinstance(row, dict):
                    continue
                try:
                    i = int(row.get("id"))
                except Exception:
                    continue
                txt = str(row.get("text") or row.get("translation") or "").strip()
                if txt:
                    result[i] = txt
            if progress:
                progress(0.95, "外部翻译完成")
            return result
        finally:
            for pth in (inp, out):
                try:
                    pth.unlink()
                except Exception:
                    pass


def build_translator(cfg: Dict[str, object]) -> BaseTranslator:
    provider = str(cfg.get("provider") or "mymemory").lower()
    prompt = str(cfg.get("prompt") or "")

    def _num(v, dflt, lo, hi, cast):
        try:
            return max(lo, min(hi, cast(v)))
        except (TypeError, ValueError):
            return dflt

    timeout = _num(cfg.get("timeout"), 120, 5, 600, int)
    batch = _num(cfg.get("batch"), 8, 1, 16, int)
    conc = _num(cfg.get("concurrency"), 2, 1, 4, int)
    temperature = _num(cfg.get("temperature"), 0.2, 0.0, 2.0, float)
    bc = cfg.get("backcheck", "auto")
    if isinstance(bc, str):
        low = bc.strip().lower()
        bc = (low == "on") or (low == "auto" and provider == "ollama")
    if provider == "auto":
        # 自动翻译：有 API Key 用大模型，否则本机 Ollama 可用就用本地，最后免费接口。
        api_key = str(cfg.get("api_key") or "").strip()
        if api_key:
            return OpenAICompatTranslator(
                base_url=str(cfg.get("base_url") or "https://api.deepseek.com/v1"),
                api_key=api_key,
                model=str(cfg.get("model") or "deepseek-chat"),
                temperature=temperature, timeout=timeout, prompt=prompt,
                batch=batch, concurrency=conc, backcheck=False,
            )
        try:
            local = OllamaTranslator(
                base_url=str(cfg.get("base_url") or "http://127.0.0.1:11434/v1"),
                model=str(cfg.get("model") or "qwen2.5:7b"),
                prompt=prompt, timeout=timeout, concurrency=conc, backcheck=False,
            )
            if local.available():
                return local
        except Exception:
            pass
        return FreeTranslator()
    if provider in ("openai", "deepseek", "custom", "siliconflow"):
        base_url = str(cfg.get("base_url") or "").strip()
        if not base_url:
            raise ValueError("请先填写大模型接口地址（例如 https://api.deepseek.com/v1）")
        return OpenAICompatTranslator(
            base_url=base_url,
            api_key=str(cfg.get("api_key") or ""),
            model=str(cfg.get("model") or ""),
            temperature=temperature,
            timeout=timeout,
            prompt=prompt,
            batch=batch,
            concurrency=conc,
            backcheck=bool(bc),
        )
    if provider == "ollama":
        return OllamaTranslator(
            base_url=str(cfg.get("base_url") or "http://127.0.0.1:11434/v1"),
            model=str(cfg.get("model") or "qwen2.5:7b"),
            prompt=prompt,
            timeout=timeout,
            concurrency=conc,
            backcheck=bool(bc),
        )
    if provider == "mock":
        return MockTranslator()
    if provider in ("google_free", "freegoogle", "googlefree"):
        return GoogleFreeTranslator()
    if provider in ("microsoft_free", "freebing", "bing_free", "microsoft"):
        return MicrosoftFreeTranslator()
    if provider == "baidu":
        return BaiduTranslator(cfg)
    if provider == "youdao":
        return YoudaoTranslator(cfg)
    if provider == "tencent":
        return TencentTranslator(cfg)
    if provider == "aliyun":
        return AliyunTranslator(cfg)
    if provider == "xfyun":
        return XfyunTranslator(cfg)
    if provider == "doubao":
        return OpenAICompatTranslator(
            base_url=str(cfg.get("base_url") or "https://ark.cn-beijing.volces.com/api/v3"),
            api_key=str(cfg.get("api_key") or ""),
            model=str(cfg.get("model") or ""),
            temperature=temperature,
            timeout=timeout,
            prompt=prompt, batch=batch,
            concurrency=conc, backcheck=bool(bc),
        )
    if provider == "qwen":
        return OpenAICompatTranslator(
            base_url=str(cfg.get("base_url") or "https://dashscope.aliyuncs.com/compatible-mode/v1"),
            api_key=str(cfg.get("api_key") or ""),
            model=str(cfg.get("model") or "qwen-plus"),
            temperature=temperature,
            timeout=timeout,
            prompt=prompt, batch=batch,
            concurrency=conc, backcheck=bool(bc),
        )
    if provider == "gemini":
        return OpenAICompatTranslator(
            base_url=str(cfg.get("base_url") or "https://generativelanguage.googleapis.com/v1beta/openai/"),
            api_key=str(cfg.get("api_key") or ""),
            model=str(cfg.get("model") or "gemini-2.0-flash"),
            temperature=temperature,
            timeout=timeout,
            prompt=prompt, batch=batch,
            concurrency=conc, backcheck=bool(bc),
        )
    if provider == "deeplx":
        return DeepLXTranslator(cfg)
    if provider == "azure":
        return AzureTranslator(cfg)
    if provider == "google":
        return GoogleCloudTranslator(cfg)
    if provider == "deepl":
        return DeepLTranslator(cfg)
    if provider == "external":
        return ExternalRunnerTranslator(cfg)
    # 免费接口：MyMemory → Google → Bing 依次回退
    return FreeTranslator()


def max_chars_for(duration_ms: int, dst_lang: str, max_width: float = 18.0,
                  max_lines: int = 2) -> int:
    """根据时长和阅读速度给出译文的长度上限（字符数）。

    ``max_width`` 是中文显示宽度；拉丁字母按 0.55 个中文字宽计算，
    所以英文允许的字符数要更大，否则 18 会被误当成 18 个英文字母。
    """
    dur = max(0.6, duration_ms / 1000.0)
    cps = CPS.get(dst_lang, 17.0)
    by_time = int(dur * cps * 1.05)
    limit = max_width * max_lines
    lang = (dst_lang or "").lower().split("-")[0]
    if lang not in {"zh", "ja", "ko", "yue", "cmn"}:
        limit = limit / 0.55
    return int(max(6, min(limit, by_time)))
