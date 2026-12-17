# -*- coding: utf-8 -*-
"""SQLite 存储：一个视频 = 一个项目 = 一张翻译表。"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from .common import DATA_DIR

DB_PATH = DATA_DIR / "substudio.db"
_lock = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS skills (
    id TEXT PRIMARY KEY,
    name TEXT,
    content TEXT,
    kind TEXT DEFAULT 'translate',
    created_at REAL,
    updated_at REAL
);

CREATE TABLE IF NOT EXISTS collections (
    id TEXT PRIMARY KEY,
    name TEXT,
    created_at REAL,
    updated_at REAL,
    options TEXT DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    username TEXT UNIQUE,
    email TEXT UNIQUE,
    name TEXT,
    password_hash TEXT,
    role TEXT DEFAULT 'translator',
    status TEXT DEFAULT 'active',
    avatar TEXT DEFAULT '',
    created_at REAL,
    last_login REAL
);
CREATE TABLE IF NOT EXISTS project_members (
    project_id TEXT,
    user_id TEXT,
    role TEXT DEFAULT 'translator',
    created_at REAL,
    PRIMARY KEY (project_id, user_id)
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id TEXT,
    created_at REAL,
    expires_at REAL
);
CREATE TABLE IF NOT EXISTS invites (
    token_hash TEXT PRIMARY KEY,
    role TEXT,
    created_by TEXT,
    created_at REAL,
    expires_at REAL,
    used_at REAL
);

CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    name TEXT,
    video_path TEXT,
    created_at REAL,
    updated_at REAL,
    status TEXT DEFAULT 'created',
    stage TEXT DEFAULT '',
    progress REAL DEFAULT 0,
    message TEXT DEFAULT '',
    src_lang TEXT DEFAULT 'auto',
    dst_lang TEXT DEFAULT 'zh',
    duration REAL DEFAULT 0,
    width INTEGER DEFAULT 0,
    height INTEGER DEFAULT 0,
    fps REAL DEFAULT 0,
    options TEXT DEFAULT '{}',
    layout TEXT DEFAULT '{}',
    band_top INTEGER,
    band_bottom INTEGER,
    has_soft_subs INTEGER DEFAULT 0,
    sub_mode TEXT DEFAULT 'none',
    out_path TEXT,
    ass_path TEXT,
    error TEXT
);
CREATE TABLE IF NOT EXISTS segments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT NOT NULL,
    idx INTEGER NOT NULL,
    start_ms INTEGER NOT NULL,
    end_ms INTEGER NOT NULL,
    source TEXT DEFAULT '',
    mt TEXT DEFAULT '',
    final TEXT DEFAULT '',
    status TEXT DEFAULT 'machine',
    flags TEXT DEFAULT '',
    note TEXT DEFAULT '',
    speaker TEXT DEFAULT '',
    track TEXT DEFAULT '',
    style TEXT DEFAULT '{}',
    src_hash TEXT DEFAULT '',
    updated_at REAL
);
CREATE INDEX IF NOT EXISTS idx_seg_project ON segments(project_id, idx);
CREATE TABLE IF NOT EXISTS glossary (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT DEFAULT '',
    src TEXT,
    dst TEXT
);
CREATE TABLE IF NOT EXISTS memory (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT DEFAULT '',
    src TEXT,
    dst TEXT,
    dst_lang TEXT DEFAULT '',
    updated_at REAL
);
"""


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(str(DB_PATH), timeout=30, check_same_thread=False)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    return c


def init_db() -> None:
    with _lock, _conn() as c:
        c.executescript(SCHEMA)
        # skills 的 kind 列（translate / asr），老库补上
        scols = [r[1] for r in c.execute("PRAGMA table_info(skills)").fetchall()]
        if "kind" not in scols:
            c.execute("ALTER TABLE skills ADD COLUMN kind TEXT DEFAULT 'translate'")

        # 内置几个翻译 Skill（只在新库里塞一次）
        n_sk = c.execute("SELECT COUNT(*) n FROM skills").fetchone()["n"]
        if not n_sk:
            now = time.time()
            for name, content in (
                ("短剧口语化", "译文口语化、用短句，符合日常对话；不要书面语，保留语气词。"),
                ("影视剧自然", "译文自然流畅、符合影视字幕阅读习惯；一条最多两行，避免生硬直译。"),
                ("纪录片严谨", "译文准确严谨，专业术语按行业通用译法；不要为了顺口而增删信息。"),
            ):
                c.execute("INSERT INTO skills (id,name,content,created_at,updated_at) "
                          "VALUES (?,?,?,?,?)",
                          ("s" + uuid.uuid4().hex[:10], name, content, now, now))

        # 老版本数据库没有 style 列，这里补上（单条字幕的样式覆盖）
        segcols = [r[1] for r in c.execute("PRAGMA table_info(segments)").fetchall()]
        for _col in ("style", "speaker", "track"):
            if _col not in segcols:
                default = "'{}'" if _col == "style" else "''"
                c.execute(f"ALTER TABLE segments ADD COLUMN {_col} TEXT DEFAULT {default}")
        ucols = [r[1] for r in c.execute("PRAGMA table_info(users)").fetchall()]
        if "username" not in ucols:
            c.execute("ALTER TABLE users ADD COLUMN username TEXT")
        if "avatar" not in ucols:
            c.execute("ALTER TABLE users ADD COLUMN avatar TEXT DEFAULT ''")
        # 翻译记忆加 dst_lang：同一原文在“翻成中文”和“翻成英文”时不能共用译文。
        mcols = [r[1] for r in c.execute("PRAGMA table_info(memory)").fetchall()]
        if "dst_lang" not in mcols:
            c.execute("ALTER TABLE memory ADD COLUMN dst_lang TEXT DEFAULT ''")
            c.execute(
                "UPDATE memory SET dst_lang=COALESCE("
                "(SELECT dst_lang FROM projects p WHERE p.id=memory.project_id),'') "
                "WHERE dst_lang=''")
        c.execute("DROP INDEX IF EXISTS idx_memory")
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_memory_lang "
                  "ON memory(project_id, src, dst_lang)")
        cols = [r[1] for r in c.execute("PRAGMA table_info(segments)").fetchall()]
        if "style" not in cols:
            c.execute("ALTER TABLE segments ADD COLUMN style TEXT DEFAULT '{}'")
        if "src_hash" not in cols:
            c.execute("ALTER TABLE segments ADD COLUMN src_hash TEXT DEFAULT ''")
        # 项目被删了但字幕表还留着（以前在「处理中」删项目会留下孤儿行），启动时清掉
        c.execute("DELETE FROM segments WHERE project_id NOT IN (SELECT id FROM projects)")

        # 一个项目（collection）可以包含多个视频：给老的 projects 补列
        pcols = [r[1] for r in c.execute("PRAGMA table_info(projects)").fetchall()]
        for col, ddl in (
            ("collection_id", "ALTER TABLE projects ADD COLUMN collection_id TEXT DEFAULT ''"),
            ("position", "ALTER TABLE projects ADD COLUMN position INTEGER DEFAULT 0"),
            ("timings", "ALTER TABLE projects ADD COLUMN timings TEXT DEFAULT '{}'"),
            ("created_by", "ALTER TABLE projects ADD COLUMN created_by TEXT DEFAULT ''"),
        ):
            if col not in pcols:
                c.execute(ddl)
        # 老数据：每个项目自成一个 collection，名字沿用原项目名
        rows = c.execute("SELECT id, name, created_at FROM projects "
                         "WHERE collection_id IS NULL OR collection_id=''").fetchall()
        for r in rows:
            cid = "c" + uuid.uuid4().hex[:10]
            c.execute("INSERT INTO collections (id, name, created_at, updated_at, options) "
                      "VALUES (?,?,?,?,?)",
                      (cid, r["name"] or "未命名", r["created_at"] or time.time(),
                       time.time(), "{}"))
            c.execute("UPDATE projects SET collection_id=? WHERE id=?", (cid, r["id"]))

        # 旧版声纹聚类在噪声/音乐上会过分裂，曾把几十个“说话人”写成几十条轨道。
        # 轨道上限 8 条（A-H），超过就视为坏数据清空；speaker 保留，不影响字幕内容。
        bad = c.execute(
            "SELECT project_id FROM segments WHERE track IS NOT NULL AND track<>'' "
            "GROUP BY project_id HAVING COUNT(DISTINCT track)>8").fetchall()
        for r in bad:
            c.execute("UPDATE segments SET track='' WHERE project_id=?", (r["project_id"],))
            prow = c.execute("SELECT layout FROM projects WHERE id=?", (r["project_id"],)).fetchone()
            if prow and prow["layout"]:
                try:
                    lay = json.loads(prow["layout"]) if isinstance(prow["layout"], str) else {}
                    if isinstance(lay, dict) and len(lay.get("tracks") or []) > 8:
                        lay["tracks"] = []
                        c.execute("UPDATE projects SET layout=? WHERE id=?",
                                  (json.dumps(lay, ensure_ascii=False), r["project_id"]))
                except Exception:
                    pass


def _seg_row(r: sqlite3.Row) -> Dict[str, Any]:
    d = dict(r)
    raw = d.get("style")
    if isinstance(raw, str):
        try:
            d["style"] = json.loads(raw) if raw.strip() else {}
        except Exception:
            d["style"] = {}
    elif raw is None:
        d["style"] = {}
    return d


def _row(r: sqlite3.Row) -> Dict[str, Any]:
    d = dict(r)
    for k in ("options", "layout", "timings"):
        if k in d and isinstance(d[k], str):
            try:
                d[k] = json.loads(d[k])
            except Exception:
                d[k] = {}
    return d


def create_project(video_path: str, name: str = "", **kw: Any) -> Dict[str, Any]:
    pid = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
    now = time.time()
    fields = {
        "id": pid, "name": name or Path(video_path).stem, "video_path": video_path,
        "created_at": now, "updated_at": now, "status": "created",
        "collection_id": "", "position": 0, "timings": "{}",
    }
    fields.update(kw)
    for k in ("options", "layout"):
        if isinstance(fields.get(k), dict):
            fields[k] = json.dumps(fields[k], ensure_ascii=False)
    cols = ",".join(fields)
    ph = ",".join("?" * len(fields))
    with _lock, _conn() as c:
        c.execute(f"INSERT INTO projects ({cols}) VALUES ({ph})", list(fields.values()))
    return get_project(pid)  # type: ignore


def get_project(pid: str) -> Optional[Dict[str, Any]]:
    with _lock, _conn() as c:
        r = c.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
    return _row(r) if r else None


def list_projects(limit: int = 200) -> List[Dict[str, Any]]:
    with _lock, _conn() as c:
        rows = c.execute(
            "SELECT p.*, (SELECT COUNT(*) FROM segments s WHERE s.project_id=p.id) AS seg_count "
            "FROM projects p ORDER BY p.created_at DESC LIMIT ?", (limit,)).fetchall()
    return [_row(r) for r in rows]


def list_videos(collection_id: str, limit: int = 1000) -> List[Dict[str, Any]]:
    with _lock, _conn() as c:
        rows = c.execute(
            "SELECT p.*, (SELECT COUNT(*) FROM segments s WHERE s.project_id=p.id) AS seg_count "
            "FROM projects p WHERE p.collection_id=? "
            "ORDER BY p.position ASC, p.created_at ASC LIMIT ?",
            (collection_id, limit)).fetchall()
    return [_row(r) for r in rows]


def list_skills(kind: str = "") -> List[Dict[str, Any]]:
    with _lock, _conn() as c:
        if kind:
            rows = c.execute("SELECT * FROM skills WHERE kind=? ORDER BY created_at ASC",
                             (kind,)).fetchall()
        else:
            rows = c.execute("SELECT * FROM skills ORDER BY created_at ASC").fetchall()
    return [dict(r) for r in rows]


def get_skill(sid: str) -> Optional[Dict[str, Any]]:
    with _lock, _conn() as c:
        r = c.execute("SELECT * FROM skills WHERE id=?", (sid,)).fetchone()
    return dict(r) if r else None


def create_skill(name: str, content: str, kind: str = "translate") -> Dict[str, Any]:
    sid = "s" + uuid.uuid4().hex[:10]
    now = time.time()
    k = "asr" if str(kind).lower() == "asr" else "translate"
    with _lock, _conn() as c:
        c.execute("INSERT INTO skills (id,name,content,kind,created_at,updated_at) "
                  "VALUES (?,?,?,?,?,?)",
                  (sid, (name or "未命名").strip()[:60], content or "", k, now, now))
    return get_skill(sid)  # type: ignore


def update_skill(sid: str, **fields: Any) -> None:
    if not fields:
        return
    fields = dict(fields)
    fields["updated_at"] = time.time()
    sets = ",".join(f"{k}=?" for k in fields)
    with _lock, _conn() as c:
        c.execute(f"UPDATE skills SET {sets} WHERE id=?", list(fields.values()) + [sid])


def delete_skill(sid: str) -> None:
    with _lock, _conn() as c:
        c.execute("DELETE FROM skills WHERE id=?", (sid,))


def create_collection(name: str = "未命名项目", options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    cid = "c" + uuid.uuid4().hex[:10]
    now = time.time()
    with _lock, _conn() as c:
        c.execute("INSERT INTO collections (id, name, created_at, updated_at, options) "
                  "VALUES (?,?,?,?,?)",
                  (cid, name or "未命名项目", now, now,
                   json.dumps(options or {}, ensure_ascii=False)))
    return get_collection(cid)  # type: ignore


def get_collection(cid: str) -> Optional[Dict[str, Any]]:
    with _lock, _conn() as c:
        r = c.execute("SELECT * FROM collections WHERE id=?", (cid,)).fetchone()
    if not r:
        return None
    d = dict(r)
    raw = d.get("options")
    if isinstance(raw, str):
        try:
            d["options"] = json.loads(raw) if raw.strip() else {}
        except Exception:
            d["options"] = {}
    return d


def update_collection(cid: str, **fields: Any) -> None:
    if not fields:
        return
    fields = dict(fields)
    if isinstance(fields.get("options"), dict):
        fields["options"] = json.dumps(fields["options"], ensure_ascii=False)
    fields["updated_at"] = time.time()
    sets = ",".join(f"{k}=?" for k in fields)
    with _lock, _conn() as c:
        c.execute(f"UPDATE collections SET {sets} WHERE id=?", list(fields.values()) + [cid])


def list_collections(limit: int = 200) -> List[Dict[str, Any]]:
    """项目列表：带上视频数、总时长、聚合状态。"""
    out: List[Dict[str, Any]] = []
    with _lock, _conn() as c:
        rows = c.execute("SELECT * FROM collections ORDER BY created_at DESC LIMIT ?",
                         (limit,)).fetchall()
        for r in rows:
            d = dict(r)
            try:
                d["options"] = json.loads(d.get("options") or "{}")
            except Exception:
                d["options"] = {}
            st = c.execute(
                "SELECT COUNT(*) n, COALESCE(SUM(duration),0) dur, "
                "SUM(CASE WHEN status='running' THEN 1 ELSE 0 END) running, "
                "SUM(CASE WHEN status='queued' THEN 1 ELSE 0 END) queued, "
                "SUM(CASE WHEN status='failed' THEN 1 ELSE 0 END) failed, "
                "SUM(CASE WHEN status IN ('done','review') THEN 1 ELSE 0 END) finished "
                "FROM projects WHERE collection_id=?", (d["id"],)).fetchone()
            d.update({"count": st["n"] or 0, "duration": float(st["dur"] or 0),
                      "running": st["running"] or 0, "queued": st["queued"] or 0,
                      "failed": st["failed"] or 0, "finished": st["finished"] or 0})
            out.append(d)
    return out


def delete_collection(cid: str) -> List[str]:
    """删项目及其所有视频，返回被删视频的 id 列表（供清理文件用）。"""
    with _lock, _conn() as c:
        ids = [r[0] for r in c.execute(
            "SELECT id FROM projects WHERE collection_id=?", (cid,)).fetchall()]
        for pid in ids:
            c.execute("DELETE FROM segments WHERE project_id=?", (pid,))
            c.execute("DELETE FROM glossary WHERE project_id=?", (pid,))
            c.execute("DELETE FROM memory WHERE project_id=?", (pid,))
            c.execute("DELETE FROM projects WHERE id=?", (pid,))
        c.execute("DELETE FROM collections WHERE id=?", (cid,))
    return ids


def all_project_paths() -> List[Dict[str, Any]]:
    """返回所有项目的 id 和 video_path，供清理逻辑使用。

    列表页出于性能只取最近 200 条，但「清理垃圾文件」必须看到全部项目，
    否则第 201 个以后的老项目会被误判成“已废弃/残留”而删掉。
    """
    with _lock, _conn() as c:
        rows = c.execute("SELECT id, video_path FROM projects").fetchall()
    return [dict(r) for r in rows]


def update_project(pid: str, **fields: Any) -> None:
    if not fields:
        return
    fields = dict(fields)
    # layout 默认「合并」：处理流程和预览转码会并发写 layout，
    # 直接覆盖会把对方刚写进去的 preview_ready / band 等信息抹掉
    replace_layout = bool(fields.pop("_layout_replace", False))
    if isinstance(fields.get("layout"), dict) and not replace_layout:
        try:
            with _lock, _conn() as c:
                row = c.execute("SELECT layout FROM projects WHERE id=?", (pid,)).fetchone()
            if row and row["layout"]:
                cur = json.loads(row["layout"])
                if isinstance(cur, dict):
                    merged = dict(cur)
                    merged.update(fields["layout"])
                    fields["layout"] = merged
        except Exception:
            pass
    for k in ("options", "layout"):
        if isinstance(fields.get(k), dict):
            fields[k] = json.dumps(fields[k], ensure_ascii=False)
    fields["updated_at"] = time.time()
    sets = ",".join(f"{k}=?" for k in fields)
    with _lock, _conn() as c:
        c.execute(f"UPDATE projects SET {sets} WHERE id=?", list(fields.values()) + [pid])


def recover_stale_jobs() -> int:
    """开机时把上次被强杀/崩溃留下的“处理中”项目收拾干净。

    注意：created / queued 不在这里处理——它们还没真正开始跑，
    排队项由 main 启动后重新入队（批量任务重启不再整批变失败）。
    """
    n = 0
    with _lock, _conn() as c:
        rows = c.execute(
            "SELECT id, status FROM projects WHERE status IN "
            "('created','queued','running','rendering','translating','paused','pausing')"
        ).fetchall()
        for r in rows:
            pid = r["id"]
            if r["status"] in ("created", "queued"):
                continue
            cnt = c.execute("SELECT COUNT(*) FROM segments WHERE project_id=?",
                            (pid,)).fetchone()[0]
            if cnt:
                c.execute(
                    "UPDATE projects SET status='review', stage='待审核', progress=1.0, "
                    "message='上次处理被中断，已保留已完成的部分', error=?, updated_at=? "
                    "WHERE id=?",
                    ("上次处理被意外中断（软件被关闭或崩溃）。可以点「重新生成」重做一遍。",
                     time.time(), pid))
            else:
                c.execute(
                    "UPDATE projects SET status='failed', stage='已中断', progress=0, "
                    "message='', error=?, updated_at=? WHERE id=?",
                    ("上次处理被意外中断（软件被关闭或崩溃），没有生成任何字幕。请点「重新生成」。",
                     time.time(), pid))
            n += 1
        # 预览转码的“进行中”标记只在内存线程里；崩溃/强杀后它会永远
        # 留在 layout 里，导致以后 /proxy 一直返回 already，无法重新生成。
        for r in c.execute("SELECT id, layout FROM projects").fetchall():
            try:
                lay = json.loads(r["layout"] or "{}")
            except Exception:
                continue
            if lay.pop("previewing", None) is not None:
                c.execute("UPDATE projects SET layout=?, updated_at=? WHERE id=?",
                          (json.dumps(lay, ensure_ascii=False), time.time(), r["id"]))
    return n


def queued_project_ids() -> List[str]:
    """启动时用来恢复排队任务：按创建顺序返回所有 status=queued 的项目。"""
    with _lock, _conn() as c:
        rows = c.execute(
            "SELECT id FROM projects WHERE status='queued' "
            "ORDER BY created_at ASC, id ASC").fetchall()
    return [r["id"] for r in rows]


def delete_project(pid: str) -> None:
    with _lock, _conn() as c:
        c.execute("DELETE FROM segments WHERE project_id=?", (pid,))
        c.execute("DELETE FROM glossary WHERE project_id=?", (pid,))
        c.execute("DELETE FROM projects WHERE id=?", (pid,))


def replace_segments(pid: str, cues: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    now = time.time()
    with _lock, _conn() as c:
        # 项目在处理过程中被删掉了：别再往里写，否则会留下一堆孤儿字幕
        if not c.execute("SELECT 1 FROM projects WHERE id=?", (pid,)).fetchone():
            return []
        c.execute("DELETE FROM segments WHERE project_id=?", (pid,))
        rows = []
        for i, cue in enumerate(cues):
            st = cue.get("style") or {}
            rows.append((
                pid, i, int(cue.get("start_ms") or 0), int(cue.get("end_ms") or 0),
                str(cue.get("source") or ""), str(cue.get("mt") or ""),
                str(cue.get("final") or ""), str(cue.get("status") or "machine"),
                str(cue.get("flags") or ""), str(cue.get("note") or ""),
                str(cue.get("speaker") or ""), str(cue.get("track") or ""),
                json.dumps(st, ensure_ascii=False) if st else "{}",
                hashlib.sha1(str(cue.get("source") or "").strip().encode("utf-8")).hexdigest(),
                now,
            ))
        c.executemany(
            "INSERT INTO segments (project_id, idx, start_ms, end_ms, source, mt, final, "
            "status, flags, note, speaker, track, style, src_hash, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    return get_segments(pid)


def get_segments(pid: str) -> List[Dict[str, Any]]:
    with _lock, _conn() as c:
        rows = c.execute(
            "SELECT * FROM segments WHERE project_id=? ORDER BY idx", (pid,)).fetchall()
    return [_seg_row(r) for r in rows]


def get_segment(sid: int) -> Optional[Dict[str, Any]]:
    with _lock, _conn() as c:
        r = c.execute("SELECT * FROM segments WHERE id=?", (sid,)).fetchone()
    return _seg_row(r) if r else None


def update_segment(sid: int, **fields: Any) -> None:
    if not fields:
        return
    if isinstance(fields.get("style"), dict):
        fields["style"] = json.dumps(fields["style"], ensure_ascii=False)
    fields["updated_at"] = time.time()
    sets = ",".join(f"{k}=?" for k in fields)
    with _lock, _conn() as c:
        c.execute(f"UPDATE segments SET {sets} WHERE id=?", list(fields.values()) + [sid])


def bulk_update_segments(pid: str, updates: List[Dict[str, Any]]) -> None:
    now = time.time()
    with _lock, _conn() as c:
        for u in updates:
            sid = u.pop("id")
            if isinstance(u.get("style"), dict):
                u["style"] = json.dumps(u["style"], ensure_ascii=False)
            u["updated_at"] = now
            sets = ",".join(f"{k}=?" for k in u)
            c.execute(f"UPDATE segments SET {sets} WHERE id=? AND project_id=?",
                      list(u.values()) + [sid, pid])


def reindex(pid: str) -> None:
    """按开始时间重新编号，保证 idx 连续。"""
    with _lock, _conn() as c:
        rows = c.execute(
            "SELECT id FROM segments WHERE project_id=? ORDER BY start_ms, id", (pid,)).fetchall()
        for i, r in enumerate(rows):
            c.execute("UPDATE segments SET idx=? WHERE id=?", (i, r["id"]))


def insert_segment(pid: str, start_ms: int, end_ms: int, source: str = "",
                   final: str = "", status: str = "edited",
                   style: Optional[Dict[str, Any]] = None,
                   speaker: str = "", track: str = "") -> Dict[str, Any]:
    """插入一条人工字幕（语音识别漏掉时用）。"""
    now = time.time()
    st = json.dumps(style, ensure_ascii=False) if style else "{}"
    with _lock, _conn() as c:
        cur = c.execute(
            "INSERT INTO segments (project_id, idx, start_ms, end_ms, source, mt, final, "
            "status, flags, note, speaker, track, style, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (pid, 0, int(start_ms), int(end_ms), source, "", final, status, "", "",
             str(speaker or ""), str(track or ""), st, now))
        sid = cur.lastrowid
        rows = c.execute(
            "SELECT id FROM segments WHERE project_id=? ORDER BY start_ms, id", (pid,)).fetchall()
        for i, r in enumerate(rows):
            c.execute("UPDATE segments SET idx=? WHERE id=?", (i, r["id"]))
    return get_segment(sid)  # type: ignore


def delete_segment(pid: str, sid: int) -> None:
    with _lock, _conn() as c:
        c.execute("DELETE FROM segments WHERE id=? AND project_id=?", (sid, pid))
        rows = c.execute(
            "SELECT id FROM segments WHERE project_id=? ORDER BY start_ms, id", (pid,)).fetchall()
        for i, r in enumerate(rows):
            c.execute("UPDATE segments SET idx=? WHERE id=?", (i, r["id"]))


# ---------------------------------------------------------------- 术语表
def get_glossary(pid: str = "") -> List[Dict[str, str]]:
    with _lock, _conn() as c:
        rows = c.execute(
            "SELECT src, dst FROM glossary WHERE project_id=? OR project_id=''", (pid,)).fetchall()
    return [dict(r) for r in rows]


def set_glossary(pid: str, items: List[Dict[str, str]]) -> None:
    with _lock, _conn() as c:
        c.execute("DELETE FROM glossary WHERE project_id=?", (pid,))
        c.executemany("INSERT INTO glossary (project_id, src, dst) VALUES (?,?,?)",
                      [(pid, str(i.get("src", "")), str(i.get("dst", ""))) for i in items
                       if str(i.get("src", "")).strip()])


def merge_glossary(pid: str, items: List[Dict[str, str]]) -> Dict[str, int]:
    """按原文合并：已存在的更新译文，不存在的新增。返回增改条数。"""
    added = updated = 0
    with _lock, _conn() as c:
        if not c.execute("SELECT 1 FROM projects WHERE id=?", (pid,)).fetchone():
            return {"added": 0, "updated": 0}
        for it in items:
            src = str(it.get("src") or "").strip()
            dst = str(it.get("dst") or "").strip()
            if not src or not dst:
                continue
            row = c.execute("SELECT id, dst FROM glossary WHERE project_id=? AND src=?",
                            (pid, src)).fetchone()
            if row:
                if (row["dst"] or "") != dst:
                    c.execute("UPDATE glossary SET dst=? WHERE id=?", (dst, row["id"]))
                    updated += 1
            else:
                c.execute("INSERT INTO glossary (project_id, src, dst) VALUES (?,?,?)",
                          (pid, src, dst))
                added += 1
    return {"added": added, "updated": updated}


# ---------------------------------------------------------------- 翻译记忆
def get_memory(pid: str = "", dst_lang: str = "") -> Dict[str, str]:
    """返回「原文 → 已确认译文」的精确匹配记忆（全局 + 本项目）。

    目标语言必须参与匹配：同一句 Hello 翻成中文和翻成英文不能共用译文。
    """
    with _lock, _conn() as c:
        if dst_lang:
            rows = c.execute(
                "SELECT src, dst FROM memory WHERE (project_id=? OR project_id='') "
                "AND dst_lang=? ORDER BY CASE WHEN project_id=? THEN 0 ELSE 1 END, "
                "updated_at DESC", (pid, dst_lang, pid)).fetchall()
        else:
            rows = c.execute(
                "SELECT src, dst FROM memory WHERE project_id=? OR project_id='' "
                "ORDER BY CASE WHEN project_id=? THEN 0 ELSE 1 END, updated_at DESC",
                (pid, pid)).fetchall()
    out: Dict[str, str] = {}
    for r in rows:
        if r["src"] and r["src"] not in out:
            out[r["src"]] = r["dst"] or ""
    return out


def save_memory(pid: str, src: str, dst: str, dst_lang: str = "") -> None:
    src = str(src or "").strip()
    dst = str(dst or "").strip()
    if not src or not dst:
        return
    with _lock, _conn() as c:
        c.execute(
            "INSERT OR REPLACE INTO memory (project_id, src, dst, dst_lang, updated_at) "
            "VALUES (?,?,?,?,?)",
            (pid, src, dst, str(dst_lang or ""), time.time()))


def clear_memory() -> int:
    with _lock, _conn() as c:
        cur = c.execute("DELETE FROM memory")
        return cur.rowcount


def stats(pid: str) -> Dict[str, int]:
    with _lock, _conn() as c:
        rows = c.execute(
            "SELECT status, COUNT(*) n FROM segments WHERE project_id=? GROUP BY status",
            (pid,)).fetchall()
    out = {r["status"]: r["n"] for r in rows}
    out["total"] = sum(out.values())
    return out


def busy_count() -> int:
    """托盘退出前判断：识别/翻译/渲染/配音都算忙，不能只看队列。"""
    with _lock, _conn() as c:
        row = c.execute(
            "SELECT COUNT(*) n FROM projects WHERE status IN "
            "('running','queued','translating','rendering')").fetchone()
    return int(row["n"] if row else 0)


# ---------------------------------------------------------------- 团队/账号
def count_users() -> int:
    with _lock, _conn() as c:
        return int(c.execute("SELECT COUNT(*) n FROM users").fetchone()["n"])


def create_user(username: str, email: str, name: str, password_hash: str,
                role: str = "translator") -> Dict[str, Any]:
    uid = "u" + uuid.uuid4().hex[:12]
    now = time.time()
    username = str(username).strip().lower()
    with _lock, _conn() as c:
        c.execute("INSERT INTO users (id,username,email,name,password_hash,role,status,"
                  "created_at) VALUES (?,?,?,?,?,?,'active',?)",
                  (uid, username, str(email).strip().lower(), str(name).strip() or username,
                   password_hash, role, now))
    return get_user(uid)  # type: ignore


def get_user(uid: str) -> Optional[Dict[str, Any]]:
    with _lock, _conn() as c:
        r = c.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    return dict(r) if r else None


def get_user_by_email(email: str) -> Optional[Dict[str, Any]]:
    with _lock, _conn() as c:
        r = c.execute("SELECT * FROM users WHERE email=?",
                      (str(email).strip().lower(),)).fetchone()
    return dict(r) if r else None


def get_user_by_login(login: str) -> Optional[Dict[str, Any]]:
    key = str(login).strip().lower()
    with _lock, _conn() as c:
        r = c.execute("SELECT * FROM users WHERE username=? OR email=?",
                      (key, key)).fetchone()
    return dict(r) if r else None


def list_users() -> List[Dict[str, Any]]:
    with _lock, _conn() as c:
        rows = c.execute("SELECT id,username,email,name,role,status,avatar,created_at,last_login "
                         "FROM users ORDER BY role, username, created_at").fetchall()
    return [dict(r) for r in rows]


def update_user(uid: str, **kw: Any) -> None:
    if not kw:
        return
    with _lock, _conn() as c:
        sets = ",".join(f"{k}=?" for k in kw)
        c.execute(f"UPDATE users SET {sets} WHERE id=?", list(kw.values()) + [uid])


def delete_user(uid: str) -> None:
    with _lock, _conn() as c:
        c.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
        c.execute("DELETE FROM users WHERE id=?", (uid,))


def create_session(token_hash: str, uid: str, days: int = 30) -> None:
    now = time.time()
    with _lock, _conn() as c:
        c.execute("INSERT OR REPLACE INTO sessions (token_hash,user_id,created_at,"
                  "expires_at) VALUES (?,?,?,?)",
                  (token_hash, uid, now, now + days * 86400))


def user_by_session(token_hash: str) -> Optional[Dict[str, Any]]:
    now = time.time()
    with _lock, _conn() as c:
        r = c.execute(
            "SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id "
            "WHERE s.token_hash=? AND s.expires_at>? AND u.status='active'",
            (token_hash, now)).fetchone()
        if r:
            c.execute("UPDATE users SET last_login=? WHERE id=?", (now, r["id"]))
    return dict(r) if r else None


def delete_session(token_hash: str) -> None:
    with _lock, _conn() as c:
        c.execute("DELETE FROM sessions WHERE token_hash=?", (token_hash,))


def delete_user_sessions(uid: str, keep_token_hash: str = "") -> None:
    with _lock, _conn() as c:
        if keep_token_hash:
            c.execute("DELETE FROM sessions WHERE user_id=? AND token_hash<>?",
                      (uid, keep_token_hash))
        else:
            c.execute("DELETE FROM sessions WHERE user_id=?", (uid,))


def create_invite(token_hash: str, role: str, creator: str,
                  days: int = 7) -> None:
    now = time.time()
    with _lock, _conn() as c:
        c.execute("INSERT INTO invites (token_hash,role,created_by,created_at,"
                  "expires_at) VALUES (?,?,?,?,?)",
                  (token_hash, role, creator, now, now + days * 86400))


def invite_info(token_hash: str) -> Optional[Dict[str, Any]]:
    now = time.time()
    with _lock, _conn() as c:
        r = c.execute("SELECT * FROM invites WHERE token_hash=? AND expires_at>? "
                      "AND used_at IS NULL", (token_hash, now)).fetchone()
    return dict(r) if r else None


def consume_invite(token_hash: str) -> None:
    with _lock, _conn() as c:
        c.execute("UPDATE invites SET used_at=? WHERE token_hash=?",
                  (time.time(), token_hash))


def clear_team_accounts() -> None:
    """关闭团队模式：删账号/会话/邀请，项目字幕不受影响。"""
    with _lock, _conn() as c:
        c.execute("DELETE FROM sessions")
        c.execute("DELETE FROM invites")
        c.execute("DELETE FROM users")


# ---------------------------------------------------------------- 项目成员
def add_project_member(pid: str, uid: str, role: str = "translator") -> None:
    with _lock, _conn() as c:
        c.execute("INSERT OR REPLACE INTO project_members "
                  "(project_id,user_id,role,created_at) VALUES (?,?,?,?)",
                  (pid, uid, role, time.time()))


def project_members(pid: str) -> List[Dict[str, Any]]:
    with _lock, _conn() as c:
        rows = c.execute(
            "SELECT pm.user_id, pm.role, u.username, u.email, u.name, u.avatar "
            "FROM project_members pm JOIN users u ON u.id=pm.user_id "
            "WHERE pm.project_id=? ORDER BY pm.created_at", (pid,)).fetchall()
    return [dict(r) for r in rows]


def remove_project_member(pid: str, uid: str) -> None:
    with _lock, _conn() as c:
        c.execute("DELETE FROM project_members WHERE project_id=? AND user_id=?",
                  (pid, uid))


def project_role(pid: str, uid: str) -> str:
    with _lock, _conn() as c:
        r = c.execute("SELECT role FROM project_members WHERE project_id=? AND user_id=?",
                      (pid, uid)).fetchone()
    return str(r["role"]) if r else ""


def can_access_project(pid: str, uid: str, all_access: bool = False) -> bool:
    if all_access:
        return True
    with _lock, _conn() as c:
        r = c.execute("SELECT 1 FROM projects WHERE id=? AND created_by=?",
                      (pid, uid)).fetchone()
        if r:
            return True
        r = c.execute("SELECT 1 FROM project_members WHERE project_id=? AND user_id=?",
                      (pid, uid)).fetchone()
    return bool(r)


def list_projects_for(uid: str, all_access: bool = False, limit: int = 200) -> List[Dict[str, Any]]:
    with _lock, _conn() as c:
        if all_access:
            rows = c.execute(
                "SELECT p.*, (SELECT COUNT(*) FROM segments s WHERE s.project_id=p.id) AS seg_count "
                "FROM projects p ORDER BY p.created_at DESC LIMIT ?", (limit,)).fetchall()
        else:
            rows = c.execute(
                "SELECT p.*, (SELECT COUNT(*) FROM segments s WHERE s.project_id=p.id) AS seg_count "
                "FROM projects p WHERE p.created_by=? OR EXISTS "
                "(SELECT 1 FROM project_members pm WHERE pm.project_id=p.id AND pm.user_id=?) "
                "ORDER BY p.created_at DESC LIMIT ?", (uid, uid, limit)).fetchall()
    return [_row(r) for r in rows]
