# -*- coding: utf-8 -*-
"""SubStudio MCP Server（stdio）。

外部 AI 客户端（Cursor / Claude Code / Codex 等）通过 MCP 调用本软件：
配置 command 指向 SubStudio-mcp.exe 即可，无需再开浏览器。

设计：
- 不重写业务逻辑，全部通过本机 HTTP API 调用；
- 只读工具 + 明确写操作（改字幕/导入/替换/重跑/导出/渲染/下载）；
- 默认只连 127.0.0.1，复用实例的登录态。
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from .translate import _urlopen
from pathlib import Path
from typing import Any, Dict, List, Optional

from .common import APP_VERSION, DATA_DIR, load_settings

SERVER_NAME = "substudio"
PROTOCOL = "2024-11-05"


def log(*args: Any) -> None:
    print(*args, file=sys.stderr, flush=True)


class ApiError(RuntimeError):
    pass


class Client:
    def __init__(self) -> None:
        self.base = ""
        self.token = ""
        self._connect()

    def _connect(self) -> None:
        inst = DATA_DIR / "instance.json"
        if not inst.exists():
            raise ApiError("字幕工坊没有运行：先打开软件，再让 MCP 连接")
        try:
            data = json.loads(inst.read_text(encoding="utf-8"))
        except Exception as exc:
            raise ApiError(f"读取 instance.json 失败：{exc}")
        port = int(data.get("port") or 0)
        if not port:
            raise ApiError("instance.json 里没有端口，软件可能没启动完成")
        self.base = f"http://127.0.0.1:{port}"
        try:
            pwd = str((load_settings().get("app") or {}).get("password") or "")
        except Exception:
            pwd = ""
        if pwd:
            try:
                r = self.request("POST", "/api/login", {"password": pwd})
                self.token = str(r.get("token") or "")
            except Exception as exc:
                raise ApiError(f"登录本机服务失败：{exc}")

    def request(self, method: str, path: str, body: Optional[dict] = None,
                timeout: int = 120) -> Any:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json"})
        if self.token:
            req.add_header("X-Auth-Token", self.token)
        try:
            with _urlopen(req, timeout) as r:
                raw = r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", "replace")
            try:
                msg = json.loads(raw).get("error") or raw
            except Exception:
                msg = raw
            raise ApiError(str(msg)[:500])
        except Exception as exc:
            raise ApiError(f"连接失败：{exc}")
        try:
            return json.loads(raw)
        except Exception:
            return raw


def _tool(name: str, desc: str, props: Dict[str, Any], required: List[str]) -> Dict[str, Any]:
    return {"name": name, "description": desc,
            "inputSchema": {"type": "object", "properties": props, "required": required}}


TOOLS = [
    _tool("list_projects", "列出所有视频项目（含 id/状态/所属集合），AI 用这个拿 project_id。", {}, []),
    _tool("get_project", "读取一个项目的详情、状态、统计和字幕。",
          {"project_id": {"type": "string"}}, ["project_id"]),
    _tool("create_project", "用本地视频文件创建一个新项目。",
          {"video_paths": {"type": "array", "items": {"type": "string"}},
           "name": {"type": "string"}}, ["video_paths"]),
    _tool("import_subtitle", "给项目导入 SRT/ASS 字幕（替换或合并）。",
          {"project_id": {"type": "string"}, "path": {"type": "string"},
           "mode": {"type": "string", "enum": ["replace", "merge"]},
           "translate": {"type": "boolean"}, "dst_lang": {"type": "string"}},
          ["project_id", "path"]),
    _tool("run_project", "开始处理项目（识别/翻译；已完成的会按队列规则跳过）。",
          {"project_id": {"type": "string"}}, ["project_id"]),
    _tool("queue_status", "查看当前任务队列和运行中的任务。", {}, []),
    _tool("get_segments", "只读取项目字幕（可按异常/未审核过滤，分页）。",
          {"project_id": {"type": "string"},
           "only_flagged": {"type": "boolean"},
           "offset": {"type": "integer"}, "limit": {"type": "integer"}},
          ["project_id"]),
    _tool("update_segments", "修改字幕原文/译文/状态。",
          {"project_id": {"type": "string"},
           "updates": {"type": "array", "items": {"type": "object"}}},
          ["project_id", "updates"]),
    _tool("replace_text", "批量查找替换字幕（支持正则）。",
          {"project_id": {"type": "string"}, "find": {"type": "string"},
           "replace": {"type": "string"},
           "field": {"type": "string", "enum": ["final", "source"]},
           "regex": {"type": "boolean"}, "ids": {"type": "array", "items": {"type": "integer"}}},
          ["project_id", "find"]),
    _tool("ai_review", "让大模型校对字幕，返回逐条修改建议（不会自动写入）。",
          {"project_id": {"type": "string"},
           "ids": {"type": "array", "items": {"type": "integer"}},
           "field": {"type": "string", "enum": ["final", "source"]}},
          ["project_id"]),
    _tool("retranslate", "只重新翻译指定字幕条目。",
          {"project_id": {"type": "string"},
           "ids": {"type": "array", "items": {"type": "integer"}}},
          ["project_id", "ids"]),
    _tool("export_subtitle", "导出 SRT 或 Excel 翻译表。",
          {"project_id": {"type": "string"},
           "fmt": {"type": "string", "enum": ["srt", "xlsx"]},
           "bilingual": {"type": "boolean"}}, ["project_id"]),
    _tool("render_video", "生成成片：硬字幕 / 软字幕 mkv / 配音版。",
          {"project_id": {"type": "string"},
           "kind": {"type": "string", "enum": ["render", "mux", "dub"]}},
          ["project_id"]),
    _tool("download_video", "下载在线视频（B 站/YouTube/小红书等）。",
          {"urls": {"type": "array", "items": {"type": "string"}},
           "quality": {"type": "string"},
           "dst_lang": {"type": "string"},
           "auto_project": {"type": "boolean"}}, ["urls"]),
    _tool("get_settings", "读取软件设置（密钥字段已脱敏）。", {}, []),
]


def _segments_view(segs: List[dict], offset: int, limit: int) -> dict:
    total = len(segs)
    rows = []
    for s in segs[offset:offset + limit]:
        rows.append({"id": s.get("id"), "start_ms": s.get("start_ms"),
                     "end_ms": s.get("end_ms"), "source": s.get("source"),
                     "final": s.get("final"), "status": s.get("status"),
                     "flags": s.get("flags")})
    return {"total": total, "offset": offset, "limit": limit, "segments": rows}


def call_tool(c: Client, name: str, args: Dict[str, Any]) -> Any:
    if name == "list_projects":
        r = c.request("GET", "/api/projects")
        return {"projects": [{"id": x.get("id"), "name": x.get("name"),
                              "status": x.get("status"),
                              "collection_id": x.get("collection_id"),
                              "duration": x.get("duration")}
                             for x in (r.get("projects") or [])]}
    if name == "get_project":
        pid = str(args.get("project_id") or "")
        r = c.request("GET", f"/api/projects/{pid}")
        p = r.get("project") or {}
        segs = r.get("segments") or []
        return {"project": {k: p.get(k) for k in
                            ("id", "name", "status", "stage", "progress", "error",
                             "duration", "src_lang", "dst_lang", "out_path")},
                "stats": r.get("stats"), "segments": _segments_view(segs, 0, 200)}
    if name == "create_project":
        paths = [str(x) for x in (args.get("video_paths") or [])]
        if not paths:
            raise ApiError("video_paths 不能为空")
        coll = c.request("POST", "/api/collections",
                         {"name": str(args.get("name") or "MCP 项目")})
        cid = (coll.get("collection") or {}).get("id")
        if not cid:
            raise ApiError("创建项目失败")
        added = c.request("POST", f"/api/collections/{cid}/videos", {"paths": paths})
        return {"collection_id": cid, "added": added.get("added") or [],
                "failed": added.get("failed") or []}
    if name == "import_subtitle":
        pid = str(args.get("project_id") or "")
        body = {"path": str(args.get("path") or ""),
                "mode": str(args.get("mode") or "replace"),
                "translate": bool(args.get("translate")),
                "dst_lang": str(args.get("dst_lang") or "")}
        r = c.request("POST", f"/api/projects/{pid}/import-subtitle", body)
        return {"count": r.get("count")}
    if name == "run_project":
        pid = str(args.get("project_id") or "")
        r = c.request("GET", f"/api/projects/{pid}")
        cid = (r.get("project") or {}).get("collection_id") or ""
        if not cid:
            raise ApiError("项目没有所属集合，无法启动")
        return c.request("POST", f"/api/collections/{cid}/run", {"ids": [pid]})
    if name == "queue_status":
        return c.request("GET", "/api/queue")
    if name == "get_segments":
        pid = str(args.get("project_id") or "")
        r = c.request("GET", f"/api/projects/{pid}")
        segs = r.get("segments") or []
        if args.get("only_flagged"):
            segs = [s for s in segs if (s.get("flags") or "").strip()
                    or not (s.get("final") or "").strip()]
        return _segments_view(segs, int(args.get("offset") or 0),
                              min(500, int(args.get("limit") or 100)))
    if name == "update_segments":
        pid = str(args.get("project_id") or "")
        return c.request("POST", f"/api/projects/{pid}/segments",
                         {"updates": args.get("updates") or []})
    if name == "replace_text":
        pid = str(args.get("project_id") or "")
        return c.request("POST", f"/api/projects/{pid}/replace",
                         {k: args.get(k) for k in
                          ("find", "replace", "field", "regex", "ids") if k in args})
    if name == "ai_review":
        pid = str(args.get("project_id") or "")
        body = {"field": str(args.get("field") or "final")}
        ids = args.get("ids")
        if ids:
            body["ids"] = ids
        else:
            r = c.request("GET", f"/api/projects/{pid}")
            body["ids"] = [s["id"] for s in (r.get("segments") or [])][:300]
        return c.request("POST", f"/api/projects/{pid}/ai-review", body)
    if name == "retranslate":
        pid = str(args.get("project_id") or "")
        return c.request("POST", f"/api/projects/{pid}/retranslate",
                         {"ids": args.get("ids") or []})
    if name == "export_subtitle":
        pid = str(args.get("project_id") or "")
        return c.request("POST", f"/api/projects/{pid}/export",
                         {"fmt": str(args.get("fmt") or "srt"),
                          "bilingual": bool(args.get("bilingual"))})
    if name == "render_video":
        pid = str(args.get("project_id") or "")
        kind = str(args.get("kind") or "render").lower()
        # MCP 参数不可信：只允许这三个动作，绝不能让 kind="delete" 走到通用路由
        if kind not in ("render", "mux", "dub"):
            raise ValueError("kind 只能是 render / mux / dub")
        return c.request("POST", f"/api/projects/{pid}/{kind}", {})
    if name == "download_video":
        return c.request("POST", "/api/download",
                         {"urls": args.get("urls") or [],
                          "quality": str(args.get("quality") or "best"),
                          "dst_lang": str(args.get("dst_lang") or ""),
                          "auto_project": bool(args.get("auto_project", True))})
    if name == "get_settings":
        s = c.request("GET", "/api/settings")
        secrets = ("api_key", "secret", "password", "token", "app_secret",
                   "baidu_secret", "tencent_secret_key", "aliyun_access_key_secret",
                   "xfyun_api_secret", "azure_api_key", "secret_key",
                   "access_key_secret")
        tr = s.get("translate") or {}
        for key in list(tr.keys()):
            if key in secrets or key.endswith("_secret") or key.endswith("_key"):
                tr[key] = "***"
        if (s.get("app") or {}).get("password"):
            s["app"]["password"] = "***"
        return s
    raise ApiError(f"未知工具：{name}")


def handle(msg: Dict[str, Any], client: Client) -> Optional[Dict[str, Any]]:
    mid = msg.get("id")
    method = str(msg.get("method") or "")
    params = msg.get("params") or {}
    if method == "initialize":
        return {"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": PROTOCOL,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": SERVER_NAME, "version": APP_VERSION},
        }}
    if method in ("notifications/initialized", "notifications/cancelled"):
        return None
    if method == "ping":
        return {"jsonrpc": "2.0", "id": mid, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}}
    if method == "tools/call":
        name = str(params.get("name") or "")
        args = params.get("arguments") or {}
        try:
            out = call_tool(client, name, args)
            return {"jsonrpc": "2.0", "id": mid, "result": {
                "content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}],
                "isError": False}}
        except Exception as exc:
            return {"jsonrpc": "2.0", "id": mid, "result": {
                "content": [{"type": "text", "text": f"调用失败：{exc}"}],
                "isError": True}}
    if method == "resources/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"resources": []}}
    if method == "prompts/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"prompts": []}}
    return {"jsonrpc": "2.0", "id": mid,
            "error": {"code": -32601, "message": f"method not found: {method}"}}


class _BadRequest(Exception):
    pass


def _read_message():
    """兼容两种 stdio 写法：按行 JSON，或 Content-Length 头 + JSON。

    空行/非 JSON 行不能让 server 退出：跳过空行，坏 JSON 由 main 回 -32700。
    """
    while True:
        first = sys.stdin.buffer.readline()
        if not first:
            return None
        line = first.decode("utf-8", "replace").strip()
        if not line:
            continue
        if line.lower().startswith("content-length:"):
            try:
                n = int(line.split(":", 1)[1].strip())
            except Exception as exc:
                raise _BadRequest("Content-Length 无效") from exc
            if n < 0 or n > 4 * 1024 * 1024:
                raise _BadRequest("Content-Length 超出范围")
            while True:
                h = sys.stdin.buffer.readline()
                if h in (b"\r\n", b"\n", b""):
                    break
            raw = sys.stdin.buffer.read(n)
            if len(raw) < n:
                raise _BadRequest("消息体不完整")
            try:
                obj = json.loads(raw.decode("utf-8", "replace"))
            except Exception as exc:
                raise _BadRequest("JSON 解析失败") from exc
            if not isinstance(obj, dict):
                raise _BadRequest("只支持单条 JSON-RPC 对象")
            return obj
        try:
            obj = json.loads(line)
        except Exception as exc:
            raise _BadRequest("JSON 解析失败") from exc
        if not isinstance(obj, dict):
            raise _BadRequest("只支持单条 JSON-RPC 对象")
        return obj


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass
    try:
        client = Client()
    except Exception as exc:
        log(f"[substudio-mcp] {exc}")
        client = None  # type: ignore
    while True:
        try:
            try:
                msg = _read_message()
            except _BadRequest as exc:
                out = {"jsonrpc": "2.0", "id": None,
                       "error": {"code": -32700, "message": str(exc)}}
                sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
                sys.stdout.flush()
                continue
            if msg is None:
                break
            if client is None:
                # 尝试重连（用户可能刚启动软件）
                try:
                    client = Client()
                except Exception as exc:
                    if msg.get("id") is not None:
                        out = {"jsonrpc": "2.0", "id": msg.get("id"), "error": {
                            "code": -32000, "message": str(exc)}}
                        sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
                        sys.stdout.flush()
                    continue
            out = handle(msg, client)
            if out is not None:
                sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
                sys.stdout.flush()
        except BrokenPipeError:
            return 0
        except KeyboardInterrupt:
            return 0
        except Exception as exc:
            log(f"[substudio-mcp] error: {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
