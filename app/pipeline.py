# -*- coding: utf-8 -*-
"""流水线编排：探测 → 版面分析 → 转写/取字幕 → 断句 → 翻译 → 待审 → 烧录。"""
from __future__ import annotations

import hashlib
import ctypes
import json
import os
import re
import shutil
import subprocess
import threading
import time
import traceback
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import diarize, inpaint, media, store
from .asr import ASREngine, download_model, is_ready
from .common import (CREATE_NO_WINDOW, DATA_DIR, PROJECTS_DIR, ensure_dir,
                     find_ffmpeg, load_settings, log_error, probe_media, run_cmd,
                     safe_filename)
from .segment import Segmenter, disp_len, wrap_text
from .subtitle import build_ass, build_srt, cps_of, parse_srt, merge_cfg
from .translate import OpenAICompatTranslator, build_translator, max_chars_for, to_traditional

RUNNING: Dict[str, Dict[str, Any]] = {}
_CANCEL: set = set()
# 阶段流水线：prepare（识别）和 translate（翻译）各自一个队列，可以同时跑不同视频
_STAGE: Dict[str, str] = {}
_TR_QUEUE: List[str] = []
_TR_ACTIVE: Dict[str, bool] = {}
_HANDOFF: set = set()           # 已把棒子交给翻译队列的 pid（prepare worker 不要再 _finish）
_REQUEUE: set = set()           # 正在收尾、但用户已经点了"重跑"的 pid（收尾完自动重排）
_QUEUE_CV_TR = threading.Condition()
_EXITING = False                # 程序正在退出：worker 不要再把 failed 覆盖回 review
_PAUSE: Dict[str, threading.Event] = {}
_PAUSE_INFO: Dict[str, Dict[str, Any]] = {}
_PAUSE_LOCK = threading.Lock()
CACHE_DIR = DATA_DIR / "cache"


def begin_exit() -> None:
    global _EXITING
    _EXITING = True


def is_exiting() -> bool:
    return _EXITING


def _cache_path(key: str) -> Path:
    return CACHE_DIR / (hashlib.sha1(key.encode("utf-8")).hexdigest()[:20] + ".json")


def _cache_load(key: str) -> Optional[Dict[str, Any]]:
    if not key:
        return None
    try:
        p = _cache_path(key)
        if p.exists() and p.stat().st_size > 10:
            return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        pass
    return None


def _cache_save(key: str, payload: Dict[str, Any]) -> None:
    if not key:
        return
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        p = _cache_path(key)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp.replace(p)
    except Exception:
        pass
_lock = threading.RLock()

# ---------------------------------------------------------------- 任务队列
# 显式队列 + 固定数量的 worker：比「每个任务一个线程抢信号量」好排顺序，
# 也才能支持「暂停队列 / 置顶 / 取消等待中的任务」。
_QUEUE: List[str] = []
_ACTIVE: Dict[str, bool] = {}
_DONE_EVENTS: Dict[str, threading.Event] = {}
_QUEUE_CV = threading.Condition(threading.RLock())
_PAUSED = False
_WORKER_COUNT = 0

MAX_CPS = 17.0


def _parallelism() -> int:
    try:
        n = int(load_settings()["app"].get("max_parallel") or 2)
    except Exception:
        n = 2
    return max(1, min(4, n))


def _project_tr_opts(opts: Dict[str, Any]) -> Dict[str, Any]:
    """项目/视频级翻译配置：空字符串表示「跟随全局」，不要覆盖全局设置。"""
    d = dict((opts or {}).get("translate") or {})
    if not str(d.get("provider") or "").strip():
        d.pop("provider", None)
    if not str(d.get("prompt") or "").strip():
        d.pop("prompt", None)
    return d


def _sub_cfg_for(proj: Dict[str, Any], settings: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """字幕样式级联：全局 → 项目默认 → 单个视频。"""
    settings = settings or load_settings()
    coll_opts = (store.get_collection(proj.get("collection_id") or "") or {}).get("options") or {}
    proj_opts = proj.get("options") or {}
    return merge_cfg(settings["subtitle"], coll_opts.get("subtitle"), proj_opts.get("subtitle"))


def _merged_opts(proj: Dict[str, Any]) -> Dict[str, Any]:
    """项目默认 + 单个视频选项（translate 逐项合并）。"""
    coll_opts = (store.get_collection(proj.get("collection_id") or "") or {}).get("options") or {}
    proj_opts = proj.get("options") or {}
    merged = dict(coll_opts)
    base_tr = dict(coll_opts.get("translate") or {})
    base_tr.update(proj_opts.get("translate") or {})
    merged.update(proj_opts)
    if base_tr:
        merged["translate"] = base_tr
    sub = dict(coll_opts.get("subtitle") or {})
    sub.update(proj_opts.get("subtitle") or {})
    if sub:
        merged["subtitle"] = sub
    return merged


def _ensure_workers() -> None:
    global _WORKER_COUNT
    want = _parallelism()
    with _QUEUE_CV:
        while _WORKER_COUNT < want:
            _WORKER_COUNT += 1
            t = threading.Thread(target=_worker_loop, name=f"pipe-worker-{_WORKER_COUNT}",
                                 daemon=True)
            t.start()


def _finish(pid: str) -> None:
    _clear_pause(pid)
    with _QUEUE_CV:
        _ACTIVE.pop(pid, None)
        ev = _DONE_EVENTS.pop(pid, None)
        if ev is not None:
            ev.set()
        _QUEUE_CV.notify_all()


def _worker_loop() -> None:
    while True:
        with _QUEUE_CV:
            while _PAUSED or not _QUEUE:
                _QUEUE_CV.wait(timeout=1.0)
            pid = _QUEUE.pop(0)
            _ACTIVE[pid] = True
        if is_cancelled(pid) or not store.get_project(pid):
            # 排队时就被取消了：把状态落下来，别让它一直显示"排队中"
            if store.get_project(pid):
                store.update_project(pid, status="cancelled", stage="已取消",
                                     message="已取消", progress=0.0)
            _CANCEL.discard(pid)
            _finish(pid)
            if pid in _REQUEUE:
                _REQUEUE.discard(pid)
                enqueue(pid)
            continue
        try:
            store.update_project(pid, status="running", stage="准备", message="")
            _run(pid)
        except CancelledError:
            if not is_exiting():
                store.update_project(pid, status="cancelled", stage="已取消")
        except Exception as exc:
            traceback.print_exc()
            store.update_project(pid, status="failed", stage="失败", error=f"{exc}")
        finally:
            RUNNING.pop(pid, None)
            _CANCEL.discard(pid)
            # 识别阶段交棒给翻译队列时，别在这里标记"任务结束"：
            # 等翻译阶段跑完再 _finish，run_pipeline 才会等到最终结果
            if pid not in _HANDOFF:
                _finish(pid)
                _STAGE.pop(pid, None)
            # 交棒的任务由翻译 worker 负责清 _STAGE，别在这里抢着 pop（会把 translate 阶段标记抹掉）
            if pid in _REQUEUE:
                _REQUEUE.discard(pid)
                _STAGE.pop(pid, None)
                enqueue(pid)


def _ensure_tr_worker() -> None:
    global _TR_WORKER_STARTED
    with _TR_QUEUE_LOCK:
        if _TR_WORKER_STARTED:
            return
        _TR_WORKER_STARTED = True
    threading.Thread(target=_tr_worker_loop, daemon=True).start()


_TR_QUEUE_LOCK = threading.Lock()
_TR_WORKER_STARTED = False


def _tr_worker_loop() -> None:
    while True:
        with _QUEUE_CV_TR:
            # 暂停队列时，翻译阶段也不能继续启动新项目（否则“暂停”只停了识别）
            while _PAUSED or not _TR_QUEUE:
                _QUEUE_CV_TR.wait(timeout=1.0)
            pid = _TR_QUEUE.pop(0)
            _TR_ACTIVE[pid] = True
        if pid in _CANCEL or not store.get_project(pid):
            if store.get_project(pid):
                store.update_project(pid, status="cancelled", stage="已取消",
                                     message="已取消", progress=0.0)
            _CANCEL.discard(pid)
            _HANDOFF.discard(pid)
            with _QUEUE_CV_TR:
                _TR_ACTIVE.pop(pid, None)
            _finish(pid)
            if pid in _REQUEUE:
                _REQUEUE.discard(pid)
                enqueue(pid)
            continue
        _STAGE[pid] = "translate"
        try:
            _run(pid)
        except CancelledError:
            if not is_exiting():
                store.update_project(pid, status="cancelled", stage="已取消")
        except Exception as exc:
            traceback.print_exc()
            store.update_project(pid, status="failed", stage="失败", error=f"{exc}")
        finally:
            _STAGE.pop(pid, None)
            RUNNING.pop(pid, None)
            _CANCEL.discard(pid)
            _HANDOFF.discard(pid)
            with _QUEUE_CV_TR:
                _TR_ACTIVE.pop(pid, None)
            _finish(pid)
            if pid in _REQUEUE:
                _REQUEUE.discard(pid)
                enqueue(pid)


def enqueue_translate(pid: str) -> None:
    _CANCEL.discard(pid)
    with _QUEUE_CV_TR:
        if pid in _TR_QUEUE or pid in _TR_ACTIVE:
            return
        _TR_QUEUE.append(pid)
    _ensure_tr_worker()
    with _QUEUE_CV_TR:
        _QUEUE_CV_TR.notify_all()


def enqueue(pid: str, auto_resume: bool = True) -> bool:
    """把项目排进队列（已经在队列/正在跑就返回 False）。"""
    global _PAUSED
    # 用户重新发起任务时，旧的暂停事件不能残留，否则 worker 一启动就又被停住。
    _clear_pause(pid)
    _CANCEL.discard(pid)          # 上次取消过，重跑时要清掉标记
    try:
        _staged = bool(load_settings()["app"].get("staged", True))
    except Exception:
        _staged = True
    with _QUEUE_CV:
        if pid in _QUEUE or pid in _ACTIVE:
            # 老任务还在收尾（比如取消后翻译请求还没返回）：记下来，等它退出后自动重排，
            # 否则用户点"重跑"看起来完全没反应
            _REQUEUE.add(pid)
            return False
        _QUEUE.append(pid)
        # 用户点了“开始/重跑/批量处理”本身就是一个“继续”的明确动作：
        # 如果之前队列被暂停（或重启后保留了暂停标记），自动继续，避免
        # 任务永远停在“排队中”。
        resumed = False
        if _PAUSED and auto_resume:
            _PAUSED = False
            resumed = True
            try:
                (CACHE_DIR / "queue_paused").unlink(missing_ok=True)
            except Exception:
                pass
    _STAGE[pid] = "prepare" if _staged else ""
    store.update_project(pid, status="queued", stage="排队中", progress=0.0,
                         message="排队等待中，轮到时自动开始", error=None)
    _ensure_workers()
    with _QUEUE_CV:
        _QUEUE_CV.notify_all()
    if resumed:
        with _QUEUE_CV_TR:
            _QUEUE_CV_TR.notify_all()
    return True


def run_pipeline(pid: str) -> None:
    """同步跑完一个项目（脚本/测试用：入队后等它结束）。"""
    ev = threading.Event()
    with _QUEUE_CV:
        _DONE_EVENTS[pid] = ev
    enqueue(pid)
    ev.wait(timeout=3600)


def is_busy(pid: str) -> bool:
    """这个项目是否正在排队或正在跑（用来拦住重复/冲突的操作）。"""
    with _QUEUE_CV_TR:
        if pid in _TR_QUEUE or pid in _TR_ACTIVE:
            return True
    with _QUEUE_CV:
        return pid in _QUEUE or pid in _ACTIVE


def queue_snapshot() -> Dict[str, Any]:
    with _QUEUE_CV:
        waiting = list(_QUEUE)
        active = list(_ACTIVE.keys())
        paused = _PAUSED
    with _QUEUE_CV_TR:
        tr_waiting = list(_TR_QUEUE)
        tr_active = list(_TR_ACTIVE)

    # 分阶段流水线里同一个 pid 可能同时挂在 _ACTIVE 和 _TR_ACTIVE：
    # 先去重，否则队列卡片会出现两行同一个任务、排队数也会算少。
    waiting_ids = list(dict.fromkeys(waiting + tr_waiting))
    active_ids = list(dict.fromkeys(tr_active + active))
    waiting_set = set(waiting_ids)
    items: List[Dict[str, Any]] = []
    for i, pid in enumerate(waiting_ids):
        p = store.get_project(pid) or {}
        items.append({"id": pid, "name": p.get("name") or pid, "status": "queued",
                      "position": i + 1, "progress": float(p.get("progress") or 0),
                      "stage": p.get("stage") or "排队中",
                      "message": p.get("message") or ""})
    running_ids = [pid for pid in active_ids if pid not in waiting_set]
    for pid in running_ids:
        p = store.get_project(pid) or {}
        if p.get("status") == "cancelled":
            continue
        item_status = "paused" if p.get("status") in ("paused", "pausing") else "running"
        items.append({"id": pid, "name": p.get("name") or pid, "status": item_status,
                      "position": 0, "progress": float(p.get("progress") or 0.0),
                      "stage": p.get("stage") or "", "message": p.get("message") or ""})
    return {"paused": paused, "parallel": _parallelism(),
            "waiting": len(waiting_ids), "active": len(running_ids), "items": items}


def set_paused(paused: bool) -> bool:
    global _PAUSED
    with _QUEUE_CV:
        _PAUSED = bool(paused)
        # 暂停状态也落盘：重启后不会把用户主动暂停的队列偷偷跑起来
        try:
            flag = CACHE_DIR / "queue_paused"
            if _PAUSED:
                flag.write_text("1", encoding="utf-8")
            else:
                flag.unlink(missing_ok=True)
        except Exception:
            pass
        _QUEUE_CV.notify_all()
    # 翻译 worker 也要立刻醒过来（否则它最多要等 1 秒超时）
    with _QUEUE_CV_TR:
        _QUEUE_CV_TR.notify_all()
    return _PAUSED


def restore_paused() -> bool:
    global _PAUSED
    try:
        flag = CACHE_DIR / "queue_paused"
        _PAUSED = flag.exists() and flag.read_text(encoding="utf-8").strip() == "1"
    except Exception:
        _PAUSED = False
    return _PAUSED


def queue_paused() -> bool:
    return _PAUSED


def move_in_queue(pid: str, delta: int) -> bool:
    """调整等待中的顺序，delta=-1 上移一位，delta=-999 直接置顶。

    识别队列和翻译队列都要支持，否则分阶段流水线里「置顶」点了没反应。
    """
    with _QUEUE_CV:
        if pid in _QUEUE:
            i = _QUEUE.index(pid)
            j = 0 if delta <= -999 else max(0, min(len(_QUEUE) - 1, i + int(delta)))
            if i != j:
                _QUEUE.insert(j, _QUEUE.pop(i))
            return True
    with _QUEUE_CV_TR:
        if pid in _TR_QUEUE:
            i = _TR_QUEUE.index(pid)
            j = 0 if delta <= -999 else max(0, min(len(_TR_QUEUE) - 1, i + int(delta)))
            if i != j:
                _TR_QUEUE.insert(j, _TR_QUEUE.pop(i))
            return True
    return False


def remove_from_queue(pid: str) -> bool:
    with _QUEUE_CV:
        if pid in _QUEUE:
            _QUEUE.remove(pid)
            return True
    return False


def project_dir(pid: str) -> Path:
    return ensure_dir(PROJECTS_DIR / pid)


def _abort_if_deleted(pid: str, pdir: Path) -> bool:
    """任务跑的过程中项目被删了：把刚写出来的东西清掉，别留垃圾目录。

    Windows 上文件被 ffmpeg 打开时 rmtree 删不掉；而且 ffmpeg 的 cwd 就是
    项目目录，进程刚退出时目录句柄可能还没释放，所以多试几次。
    """
    if store.get_project(pid):
        return False
    for _ in range(6):
        shutil.rmtree(pdir, ignore_errors=True)
        if not pdir.exists():
            break
        time.sleep(0.25)
    return True


def is_cancelled(pid: str) -> bool:
    return pid in _CANCEL


def _clear_pause(pid: str) -> None:
    with _PAUSE_LOCK:
        ev = _PAUSE.pop(pid, None)
        _PAUSE_INFO.pop(pid, None)
    if ev is not None:
        ev.clear()


def pause_requested(pid: str) -> bool:
    with _PAUSE_LOCK:
        ev = _PAUSE.get(pid)
        return bool(ev and ev.is_set())


def pause_project(pid: str) -> tuple[bool, str]:
    """暂停一个视频：排队中的直接暂停，正在跑的请求在安全检查点停住。"""
    proj = store.get_project(pid) or {}
    if not proj:
        return False, "项目不存在"
    st = str(proj.get("status") or "")
    if st in ("review", "done", "failed", "cancelled"):
        return False, "任务已经结束，不能暂停"
    with _PAUSE_LOCK:
        old = _PAUSE.get(pid)
        if old is not None and old.is_set():
            return True, "任务已暂停"
        # 排队中的直接移出队列；正在运行/翻译中的置暂停事件。
        with _QUEUE_CV:
            queued = pid in _QUEUE
            if queued:
                _QUEUE.remove(pid)
        with _QUEUE_CV_TR:
            tr_queued = pid in _TR_QUEUE
            if pid in _TR_QUEUE:
                _TR_QUEUE.remove(pid)
                queued = True
        prev = st if st in ("rendering", "translating") else "running"
        ev = threading.Event()
        _PAUSE[pid] = ev
        _PAUSE_INFO[pid] = {"queued": queued, "prev": prev,
                            "tr_queued": tr_queued}
        if not queued:
            # 先写 pausing 再置事件，避免 worker 抢先写成 paused 后又被这里覆盖；
            # 全程持锁，避免 resume 在“已登记但未置位”的瞬间清空事件。
            store.update_project(pid, status="pausing",
                                 message="暂停请求已收到，当前阶段结束后暂停")
            ev.set()
        else:
            ev.set()
            store.update_project(pid, status="paused", stage="已暂停",
                                 message="处理已暂停，点击继续")
            return True, "已暂停排队"
    return True, "正在暂停，当前阶段结束后停住"


def resume_project(pid: str) -> tuple[bool, str]:
    proj = store.get_project(pid) or {}
    if not proj:
        return False, "项目不存在"
    if str(proj.get("status") or "") in ("review", "done", "failed", "cancelled"):
        _clear_pause(pid)
        return False, "任务已经结束，不能继续"
    with _PAUSE_LOCK:
        ev = _PAUSE.get(pid)
        info = dict(_PAUSE_INFO.get(pid) or {})
        if ev is None:
            return False, "任务没有暂停"
        ev.clear()
        queued = bool(info.get("queued"))
        tr_queued = bool(info.get("tr_queued"))
        prev = str(info.get("prev") or "running")
        if queued:
            _PAUSE.pop(pid, None)
            _PAUSE_INFO.pop(pid, None)
    if queued:
        store.update_project(pid, status="queued", stage="排队中",
                             message="已继续，等待处理", error=None)
        if tr_queued:
            enqueue_translate(pid)
        else:
            enqueue(pid, auto_resume=False)
        return True, "已继续"
    store.update_project(pid, status=prev, message="继续处理",
                         error=None)
    return True, "已继续"


def wait_if_paused(pid: str) -> None:
    """在安全检查点等待暂停事件；取消时抛出 CancelledError。"""
    with _PAUSE_LOCK:
        ev = _PAUSE.get(pid)
        info = dict(_PAUSE_INFO.get(pid) or {})
    if ev is None or not ev.is_set() or info.get("queued"):
        return
    store.update_project(pid, status="paused", message="处理已暂停，点击继续")
    while ev.is_set():
        if pid in _CANCEL:
            raise CancelledError()
        ev.wait(timeout=0.25)
    if pid in _CANCEL:
        raise CancelledError()
    store.update_project(pid, status=str(info.get("prev") or "running"),
                         message="继续处理")


def _suspend_process(proc, suspend: bool) -> bool:
    try:
        if os.name != "nt":
            return False
        fn = getattr(ctypes.windll.ntdll,
                     "NtSuspendProcess" if suspend else "NtResumeProcess")
        return int(fn(ctypes.c_void_p(int(proc._handle)))) == 0
    except Exception:
        return False


def cancel(pid: str) -> None:
    # 已经跑完（待审核/已完成/失败）的项目就别再改成「已取消」了：
    # 用户点取消时任务可能刚好结束，状态翻车会让人以为字幕丢了
    proj = store.get_project(pid) or {}
    if proj.get("status") in ("review", "done", "failed", "cancelled"):
        return
    _CANCEL.add(pid)
    _clear_pause(pid)
    _REQUEUE.discard(pid)
    remove_from_queue(pid)
    orphan_handoff = False
    with _QUEUE_CV_TR:
        if pid in _TR_QUEUE:
            _TR_QUEUE.remove(pid)
        # prepare worker 已经把任务交给翻译队列、但翻译 worker 还没来得及
        # 认领时取消：此时 _ACTIVE 已 pop，没人会再调用 _finish/_HANDOFF.clear，
        # 必须在这里收尾，否则项目的 is_busy 永远为 True。
        if pid in _HANDOFF and pid not in _TR_ACTIVE:
            orphan_handoff = True
    if orphan_handoff:
        _HANDOFF.discard(pid)
        _STAGE.pop(pid, None)
        RUNNING.pop(pid, None)
        _finish(pid)
    store.update_project(pid, status="cancelled", stage="已取消")


def _progress(pid: str, frac: float, stage: str, message: str = "") -> None:
    wait_if_paused(pid)
    with _lock:
        RUNNING.setdefault(pid, {})
        RUNNING[pid].update({"progress": frac, "stage": stage, "message": message})
    store.update_project(pid, progress=round(frac, 4), stage=stage, message=message)


def _check_cancel(pid: str) -> None:
    if pid in _CANCEL:
        raise CancelledError()


class CancelledError(Exception):
    def __init__(self, msg: str = "任务已取消"):
        super().__init__(msg)


# ---------------------------------------------------------------- 版面
TEXT_SUB_CODECS = {"subrip", "srt", "ass", "ssa", "mov_text", "webvtt", "text", "microdvd"}
IMAGE_SUB_CODECS = {"hdmv_pgs_subtitle", "dvd_subtitle", "dvb_subtitle", "xsub"}


def analyze_layout(pid: str, info: Dict[str, Any], opts: Dict[str, Any]) -> Dict[str, Any]:
    """决定字幕该放在哪里：有软字幕 / 有烧录字幕 / 干净画面。"""
    video = info["path"]
    pdir = project_dir(pid)
    subs = info.get("subtitle_streams") or []
    text_subs = [s for s in subs if str(s.get("codec", "")).lower() in TEXT_SUB_CODECS]
    use_embedded = opts.get("use_embedded", "auto")
    # 新建时就可以要求「擦掉画面里的原字幕」
    want_erase = bool(opts.get("erase"))

    layout: Dict[str, Any] = {
        "sub_mode": "none",
        "band_top": None,
        "band_bottom": None,
        "soft_tracks": subs,
        "text_tracks": text_subs,
        "use_embedded": False,
        "erase_requested": want_erase,
    }
    if text_subs and use_embedded in ("auto", "yes"):
        layout["use_embedded"] = True
        layout["sub_mode"] = "soft"
        if want_erase:
            layout["erase_skipped"] = True      # 内嵌字幕没有画面上的字可擦
        return layout
    if use_embedded == "no":
        # 用户明确说了“没有字幕”，就不要再去做画面检测
        layout["sub_mode"] = "none"
        layout["skipped_detect"] = True
        if want_erase:
            layout["erase_skipped"] = True
        return layout

    band = media.detect_subtitle_band(
        video, float(info.get("duration") or 0), int(info.get("width") or 0),
        int(info.get("height") or 0), pdir / "analysis")
    if band.get("detected"):
        # 「画面硬字幕（OCR 读字）」：同样是硬字幕，只是文字从画面里读
        layout["sub_mode"] = "ocr" if use_embedded == "ocr" else "hard"
        layout["band_top"] = band["top"]
        layout["band_bottom"] = band["bottom"]
        layout["band_confidence"] = band["confidence"]
        layout["band_left"] = band.get("left")
        layout["band_right"] = band.get("right")
        layout["band_candidates"] = band.get("candidates") or []
        layout["ocr_ratio"] = band.get("ocr_ratio")
        layout["ocr_distinct"] = band.get("ocr_distinct")
        layout["band_source"] = "ocr" if band.get("ocr_checked") else "heuristic"
        # 记住原始检测位置：用户把区域拖到边上再「复位」时能精确回去
        layout["band_orig_top"] = layout["band_top"]
        layout["band_orig_bottom"] = layout["band_bottom"]
        if want_erase:
            layout["erase"] = True              # 渲染时先擦再烧字幕
            layout["erase_mode"] = "ai" if str(opts.get("erase_mode") or "fast").lower() == "ai" else "fast"
    elif use_embedded == "ocr":
        # 用户明确要 OCR：没检测到条带也按画面底部 28% 读，别偷偷退回语音识别
        h = int(info.get("height") or 0) or 720
        top = int(h * 0.72)
        layout["sub_mode"] = "ocr"
        layout["band_top"] = top
        layout["band_bottom"] = max(top + 20, h - 4)
        layout["band_confidence"] = 0.0
        layout["ocr_fallback_band"] = True
        layout["band_orig_top"] = layout["band_top"]
        layout["band_orig_bottom"] = layout["band_bottom"]
    elif want_erase:
        layout["erase_skipped"] = True          # 想擦但没检测到字幕区
    if not band.get("detected"):
        # 画面里有字，但频率/变化不像字幕（台标、招牌、片头字）——告诉用户为什么没当字幕
        layout["band_candidates"] = band.get("candidates") or []
        if band.get("rejected"):
            layout["band_reject"] = band.get("rejected")
    return layout


# ---------------------------------------------------------------- 自动选识别模型
def auto_pick_asr(wav: str, settings: Dict[str, Any], fallback_model: str):
    """根据「语言 + 硬件 + 已下载模型」自动选择识别引擎。

    返回 (engine, model_key, detected_lang)
    规则：
      - 有显卡：Whisper large-v3-turbo（质量模式且已下 large-v3 则用 large-v3）
      - 无显卡：中文/日/韩/粤 → SenseVoice（快且中文好）
                质量模式下的中/英 → FireRedASR2（最准但慢）
                其他语种（非英语）→ Dolphin
                兜底 → 已下载的最小 Whisper
    """
    from . import asr as _asr
    from .asr_ext import ready as _ext_ready
    from .asr_sense import sense_ready as _sv_ready

    try:
        from .common import register_runtime_dlls
        register_runtime_dlls()          # 不先注册 cuBLAS/cuDNN 会把有显卡的机器误判成 CPU
    except Exception:
        pass
    lang = ""
    try:
        lang = _asr.detect_language_quick(wav)
    except Exception:
        lang = ""
    mode = str(settings["asr"].get("auto_mode") or "speed")
    gpu = _asr.cuda_runtime_ok()
    quality = mode == "quality"
    # 系统里已有的模型各有所长：
    #   FireRedASR2：中/英 + 20 多种中文方言（含粤语）最准；
    #   Whisper large-v3：日/韩/泰/越/阿/印地等通用语种最稳；
    #   Dolphin：东方语种/方言覆盖广，模型小，适合 Whisper 未下载时兜底；
    #   SenseVoice：中文/粤语快且准，适合速度优先。
    zhish = lang in ("zh", "yue", "zh-tw", "zh-hk")
    eastern = lang in ("ja", "ko", "th", "vi", "id", "ar", "hi", "tr")
    if quality:
        if zhish or lang == "en":
            if _ext_ready("fireredasr2"):
                return "fireredasr2", "", lang
            if _asr.is_ready("large-v3"):
                return "whisper", "large-v3", lang
            if _asr.is_ready("large-v3-turbo"):
                return "whisper", "large-v3-turbo", lang
            if _sv_ready():
                return "sensevoice", "", lang
        if lang == "":
            # 语种没判出来时不能押 FireRed（它只覆盖中/英）
            if _asr.is_ready("large-v3"):
                return "whisper", "large-v3", lang
            if _asr.is_ready("large-v3-turbo"):
                return "whisper", "large-v3-turbo", lang
            if _ext_ready("fireredasr2"):
                return "fireredasr2", "", lang
        if lang in ("ja", "ko") and _asr.is_ready("large-v3"):
            return "whisper", "large-v3", lang
        if eastern and _ext_ready("dolphin") and not _asr.is_ready("large-v3"):
            return "dolphin", "", lang
        if _asr.is_ready("large-v3"):
            return "whisper", "large-v3", lang
        if _asr.is_ready("large-v3-turbo"):
            return "whisper", "large-v3-turbo", lang
        if _ext_ready("dolphin"):
            return "dolphin", "", lang
    if gpu:
        key = "large-v3" if (mode == "quality" and _asr.is_ready("large-v3")) else "large-v3-turbo"
        return "whisper", key, lang
    zh = lang in ("zh", "yue", "ja", "ko")
    if quality and lang in ("zh", "en", "") and _ext_ready("fireredasr2"):
        return "fireredasr2", "", lang
    if (zh or not lang) and _sv_ready():
        # 语言没判出来时也用 SenseVoice：它自己会报中/英/日/韩，CPU 上还快
        return "sensevoice", "", lang
    if lang and not zh and lang != "en" and _ext_ready("dolphin"):
        return "dolphin", "", lang
    for k in ("small", "medium", "base", "tiny"):
        if _asr.is_ready(k):
            return "whisper", k, lang
    return "whisper", fallback_model or "small", lang


# ---------------------------------------------------------------- 主流程

_PUNCT = "。！？!?…；;，,、：:.\"'“”‘’()（）[]【】《》<>/\\|"
_PUNCT_RE = re.compile("[" + re.escape(_PUNCT) + r"\s]+")
_CONNECTIVES = {
    "and", "but", "or", "so", "because", "if", "when", "while", "that",
    "因为", "所以", "但是", "而且", "然后", "如果", "虽然", "不过", "并且",
    "以及", "或者", "还是", "就是", "这样", "那么",
}


def _norm_text(s: str) -> str:
    return _PUNCT_RE.sub("", str(s or "")).lower()


def _attach_words(cues: list, asr_segments: list) -> None:
    """把 ASR 的词级时间戳按时间重叠挂到断句后的每条字幕上。"""
    flat = []
    for seg in asr_segments or []:
        for w in (seg.get("words") or []):
            txt = str(w.get("word") or w.get("text") or "")
            if not txt.strip():
                continue
            try:
                flat.append({"text": txt, "start": float(w["start"]),
                             "end": float(w["end"])})
            except Exception:
                continue
    if not flat:
        return
    for c in cues:
        c["words"] = []
    # 每个词只归给“中点落在它区间里”的那一条，避免相邻字幕重复拿到同一个词
    for w in flat:
        mid = (float(w["start"]) + float(w["end"])) / 2.0
        target = None
        for c in cues:
            st = int(c.get("start_ms") or 0) / 1000.0
            en = int(c.get("end_ms") or 0) / 1000.0
            if st - 0.06 <= mid <= en + 0.06:
                target = c
                break
        if target is not None:
            target["words"].append(w)


def _char_timeline(words: list) -> list:
    """把词级时间戳展开成字符时间轴：[(char, start_ms, end_ms)]。"""
    out = []
    for w in words or []:
        chars = [ch for ch in str(w.get("text") or w.get("word") or "") if ch.strip()]
        if not chars:
            continue
        try:
            st = float(w["start"]) * 1000.0
            en = float(w["end"]) * 1000.0
        except Exception:
            continue
        if en <= st:
            continue
        step = (en - st) / len(chars)
        for k, ch in enumerate(chars):
            out.append((ch, int(st + k * step), int(st + (k + 1) * step)))
    return out


def _snap_time(timeline: list, n_chars: int, fallback: int) -> int:
    if not timeline:
        return fallback
    if n_chars <= 0:
        return int(timeline[0][1])
    if n_chars >= len(timeline):
        return int(timeline[-1][2])
    return int(timeline[n_chars - 1][2])


def _ends_connective(text: str) -> bool:
    t = str(text or "").rstrip("，,、；;:： ")
    if not t:
        return False
    last = re.split(r"\s+", t)[-1].lower()
    if last in _CONNECTIVES:
        return True
    return any(t.endswith(c) for c in _CONNECTIVES)


def _semantic_merge(pid: str, cues: list, settings: dict, progress_cb=None) -> list:
    """LLM 语义断句 + 词级时间轴；只合并/拆分/补标点，校验不改字。"""
    from .translate import build_translator

    cfg = dict(settings.get("translate") or {})
    try:
        tr = build_translator(cfg)
    except Exception:
        return cues
    seg = getattr(tr, "segment", None)
    if not callable(seg):
        return cues
    items = [{"id": i, "text": str(c.get("source") or "")}
             for i, c in enumerate(cues) if str(c.get("source") or "").strip()]
    if len(items) < 2:
        return cues
    max_chars = int((settings.get("subtitle") or {}).get("max_chars") or 18)
    sample = " ".join(str(c.get("source") or "") for c in cues)
    cjk_n = sum(1 for ch in sample if "\u4e00" <= ch <= "\u9fff")
    latin_n = sum(1 for ch in sample if ch.isalpha() and not ("\u4e00" <= ch <= "\u9fff"))
    if latin_n > max(8, cjk_n * 2):
        # 18 是中文显示宽度，不是 18 个英文字母。
        max_chars = max(24, int(max_chars / 0.55))
    def _cb(f, m):
        if progress_cb:
            progress_cb(f, m)
        else:
            _progress(pid, 0.66 + f * 0.03, "语义断句", m)

    try:
        groups = seg(items, max_chars=max_chars, progress=_cb)
    except Exception as exc:
        log_error(f"语义断句失败 pid={pid}", exc)
        return cues
    if not groups:
        return cues
    used = set()
    new = []
    for g in groups:
        ids = []
        for x in (g.get("ids") or []):
            try:
                xi = int(x)
            except Exception:
                continue
            if 0 <= xi < len(cues) and xi not in used:
                ids.append(xi)
        if not ids:
            continue
        used.update(ids)
        original = "".join(str(cues[i].get("source") or "") for i in ids).strip()
        text = str(g.get("text") or "").strip()
        # 文本一致性校验：LLM 只许补标点，不许改字；不一致就退回原文
        if not text or _norm_text(text) != _norm_text(original):
            text = original
        if not text:
            continue
        words = []
        for i in ids:
            words.extend(cues[i].get("words") or [])
        words.sort(key=lambda w: float(w.get("start") or 0))
        timeline = _char_timeline(words)
        start = min(int(cues[i]["start_ms"]) for i in ids)
        end = max(int(cues[i]["end_ms"]) for i in ids)

        # 按句末标点切句；连接词不留在行尾（并到下一句）
        parts = [x.strip() for x in re.split(r"(?<=[。！？!?…；;])\s*", text) if x.strip()]
        merged_parts = []
        for part in parts:
            if merged_parts and _ends_connective(merged_parts[-1]):
                merged_parts[-1] = merged_parts[-1] + part
                continue
            merged_parts.append(part)
        parts = merged_parts or [text]

        if len(parts) <= 1 or end <= start:
            ns, ne = start, end
            if timeline:
                ns = int(timeline[0][1])
                ne = int(timeline[-1][2])
            new.append({"start_ms": ns, "end_ms": max(ns + 200, ne), "source": text})
            continue

        # 用词级时间轴按“归一化字数”分配每句时间
        cum = 0
        prev_t = timeline[0][1] if timeline else start
        for k, part in enumerate(parts):
            norm_len = len(_norm_text(part))
            cum += norm_len
            if k == len(parts) - 1:
                nxt = timeline[-1][2] if timeline else end
            else:
                nxt = _snap_time(timeline, cum, start + int((end - start) * cum /
                                 max(1, len(_norm_text(text)))))
            if nxt <= prev_t + 80:
                nxt = prev_t + 200
            new.append({"start_ms": int(prev_t), "end_ms": int(max(prev_t + 200, nxt)),
                        "source": part})
            prev_t = nxt
    if not new:
        return cues
    for i, c in enumerate(cues):
        if i not in used:
            new.append({"start_ms": c["start_ms"], "end_ms": c["end_ms"],
                        "source": c.get("source") or ""})
    new.sort(key=lambda x: (x["start_ms"], x["end_ms"]))
    # 去重叠：后一条开始不得早于前一条结束
    for i in range(1, len(new)):
        if new[i]["start_ms"] < new[i - 1]["end_ms"]:
            new[i]["start_ms"] = new[i - 1]["end_ms"]
        if new[i]["end_ms"] <= new[i]["start_ms"]:
            new[i]["end_ms"] = new[i]["start_ms"] + 200
    for i, c in enumerate(new):
        c["idx"] = i
    return new


def _run(pid: str) -> None:
    proj = store.get_project(pid)
    if not proj:
        raise RuntimeError("项目不存在")
    opts = proj.get("options") or {}
    coll = store.get_collection(proj.get("collection_id") or "") or {}
    coll_opts = coll.get("options") or {}
    if coll_opts:
        # 项目默认 + 单视频；translate/subtitle 都逐项合并
        opts = _merged_opts(proj)
    _T: Dict[str, float] = {"t0": time.time()}
    settings = load_settings()
    sub_cfg = merge_cfg(settings["subtitle"], (opts or {}).get("subtitle"))
    video = proj["video_path"]

    if is_cancelled(pid):
        raise CancelledError()
    wait_if_paused(pid)
    store.update_project(pid, status="running", error=None)
    _progress(pid, 0.02, "读取视频信息")
    info = probe_media(video)
    if not info.get("duration"):
        raise RuntimeError("无法读取文件，请确认没有损坏。")
    audio_only = not info.get("width") or not info.get("height")
    if audio_only and not info.get("has_audio"):
        raise RuntimeError("这个文件既没有画面也没有音轨，无法处理。")
    width = int(info["width"]) or 1280
    height = int(info["height"]) or 720
    fps = float(info["fps"]) or 30.0
    store.update_project(pid, duration=info["duration"], width=width,
                         height=height, fps=fps, options=opts)
    _check_cancel(pid)

    _stage = _STAGE.get(pid, "")
    _progress(pid, 0.06, "分析画面布局" if _stage != "translate" else "加载识别结果")
    if _stage == "translate" and (proj.get("layout") or {}).get("sub_mode"):
        layout = dict(proj.get("layout") or {})
    elif audio_only:
        # 纯音频：没有画面可分析，直接按「无原字幕」处理，渲染时用黑屏
        layout = {"sub_mode": "none", "band_top": None, "band_bottom": None,
                  "soft_tracks": [], "text_tracks": [], "use_embedded": False,
                  "audio_only": True, "skipped_detect": True}
        store.update_project(pid, layout=layout, sub_mode="none",
                             band_top=None, band_bottom=None)
    else:
        layout = analyze_layout(pid, info, opts)
        store.update_project(pid, layout=layout, sub_mode=layout["sub_mode"],
                             band_top=layout.get("band_top"), band_bottom=layout.get("band_bottom"))
    # 预览必须等 audio_only 写入 layout 后再排；否则纯音频项目会先按
    # 视频模式转码，导致预览失败/竞态。
    try:
        if needs_preview(info, video):
            lay0 = dict(store.get_project(pid).get("layout") or {})
            lay0["needs_preview"] = True
            store.update_project(pid, layout=lay0)
            enqueue_preview(pid)
    except Exception:
        pass
    _check_cancel(pid)

    # 语言优先取本次选项；老项目/接口调用可能只写了项目表里的列，兜一下，
    # 否则内嵌字幕项目会因为「原语言=auto」直接翻译失败
    src_lang = str(opts.get("src_lang") or proj.get("src_lang") or "auto")
    dst_lang = str(opts.get("dst_lang") or proj.get("dst_lang") or "zh")
    pdir = project_dir(pid)
    cues: List[Dict[str, Any]] = []
    embedded_cues: List[Dict[str, Any]] = []

    if layout.get("use_embedded") and layout.get("text_tracks"):
        _progress(pid, 0.10, "读取内嵌字幕")
        try:
            track = layout["text_tracks"][0]
            srt = pdir / "embedded.srt"
            media.extract_subtitle_stream(video, int(track["sub_index"]), srt)
            embedded_cues = parse_srt(srt)
        except Exception:
            embedded_cues = []
        if not embedded_cues:
            layout["use_embedded"] = False
            layout["sub_mode"] = "soft-fallback"
            store.update_project(pid, layout=layout, sub_mode="soft-fallback")
        else:
            cues = [{"start_ms": c["start_ms"], "end_ms": c["end_ms"],
                     "source": c["source"]} for c in embedded_cues]
            _progress(pid, 0.55, "内嵌字幕已就绪", f"{len(cues)} 条")
    _check_cancel(pid)

    if _stage == "translate":
        cues = [{"start_ms": s["start_ms"], "end_ms": s["end_ms"],
                 "source": s.get("source") or "",
                 "mt": "", "final": "", "status": "pending",
                 "flags": s.get("flags") or "", "words": []}
                for s in store.get_segments(pid)]
        if not cues:
            raise RuntimeError("没有可翻译的字幕，请重新生成")
        _progress(pid, 0.66, "加载识别结果", f"共 {len(cues)} 条")
    elif not cues:
        if not info.get("has_audio") and str(layout.get("sub_mode") or "") != "ocr":
            raise RuntimeError(
                "这个文件没有音轨，无法做语音识别。"
                "如果它带有文字字幕轨，请重建项目并选择「有（内嵌字幕）」；"
                "图形字幕（PGS/VobSub）无法转成文字。")
        _scene_fut = None
        _scene_box = {}
        if bool(settings.get("asr", {}).get("scenes", True)):
            # 用 daemon 线程：万一镜头检测还没跑完用户就退出，进程也不会被卡住
            def _run_scenes() -> None:
                try:
                    _scene_box["v"] = media.detect_scenes(str(video))
                except Exception:
                    _scene_box["v"] = []

            try:
                _scene_fut = threading.Thread(target=_run_scenes, daemon=True)
                _scene_fut.start()
            except Exception:
                _scene_fut = None
        if str(layout.get("sub_mode") or "") == "ocr":
            # 硬字幕 OCR：不需要音轨，直接从画面读字
            _progress(pid, 0.12, "读取画面字幕")
            from . import ocr as ocr_mod

            segs = ocr_mod.read_hardsubs(
                video, int(layout.get("band_top") or 0), int(layout.get("band_bottom") or height),
                width, height, fps=2.0,
                progress=lambda f, m: (_check_cancel(pid),
                                       _progress(pid, 0.12 + f * 0.45, "读取画面字幕", m))[-1])
            if not segs:
                raise RuntimeError(
                    "画面里没读到字幕。可能画面本身没有烧字幕，或者字幕区域检测偏了；"
                    "可以改选「没有字幕」用语音识别。")
            _check_cancel(pid)
            res = {"segments": [{"start": s["start"], "end": s["end"], "text": s["text"],
                                 "words": [], "avg_logprob": 0.0, "no_speech_prob": 0.0}
                                for s in segs],
                   "language": src_lang if src_lang != "auto" else "auto",
                   "language_probability": 1.0, "duration": float(info["duration"]),
                   "device": "ocr", "compute_type": "ocr", "rechecked": 0, "dropped": 0}
            layout["ocr_cues"] = len(segs)
            store.update_project(pid, layout=layout)
            _progress(pid, 0.6, f"读到 {len(segs)} 条画面字幕")
            wav = None
        else:
            _progress(pid, 0.10, "提取音轨")
            # 多音轨片源（原声 + 配音、或带解说轨）：语言对得上就用那一条
            audio_idx = media.pick_audio_stream(info, src_lang)
            wav = media.extract_audio(video, pdir / "audio.wav", audio_index=audio_idx)
            if audio_idx is not None:
                layout["audio_track"] = audio_idx
                _progress(pid, 0.11, f"使用第 {audio_idx + 1} 条音轨")
            _check_cancel(pid)

        def _asr_progress(f, m, _pid=pid):
            """ASR 是阻塞调用，取消只能在进度回调里打断。"""
            _check_cancel(_pid)
            _progress(_pid, 0.28 + f * 0.34, "语音识别", m)

        model_key = str(opts.get("asr_model") or settings["asr"]["model"])
        if wav is not None:
            vad_mode = str(settings["asr"].get("vad", "auto"))
            asr_engine = str(settings["asr"].get("engine") or "auto")
            _auto_lang = ""
            if asr_engine == "auto":
                try:
                    asr_engine, model_key, _auto_lang = auto_pick_asr(wav, settings, model_key)
                except Exception:
                    asr_engine, _auto_lang = "whisper", ""
                from . import asr as _asr_mod
                layout["asr_auto"] = (
                    f"{_auto_lang or '?'}/{'gpu' if _asr_mod.cuda_runtime_ok() else 'cpu'}")
                _progress(pid, 0.13, f"自动选择识别模型：{asr_engine}", _auto_lang)
            # 识别提示词 = 手填提示词 + 项目识别 Skill + 视频识别 Skill
            _asr_parts: List[str] = []
            _hand_prompt = str(opts.get("asr_prompt") or "").strip()
            if _hand_prompt:
                _asr_parts.append(_hand_prompt)
            _seen_sk = set()
            for _sid in (str((coll.get("options") or {}).get("asr_skill") or "").strip(),
                         str(opts.get("asr_skill") or "").strip()):
                if not _sid or _sid in _seen_sk:
                    continue
                _seen_sk.add(_sid)
                _sk = store.get_skill(_sid) or {}
                _txt = str(_sk.get("content") or "").strip()
                if _txt:
                    _asr_parts.append(_txt)
            asr_prompt = "\n".join(_asr_parts)
            # 术语表原文词会作为热词影响识别结果，必须纳入缓存 key，改了术语表才不命中旧缓存
            hot = [str(g.get("src") or "").strip() for g in store.get_glossary(pid)
                   if str(g.get("src") or "").strip()][:30]

            # 识别结果缓存：同一个视频 + 同一模型 + 同一语言，重新生成时不必重跑
            try:
                fst = Path(video).stat()
                ckey = "|".join([str(Path(video).resolve()), str(fst.st_size),
                                 str(int(fst.st_mtime)), asr_engine, model_key, src_lang,
                                 vad_mode, ",".join(hot), asr_prompt])
            except OSError:
                ckey = ""
            cached = _cache_load(ckey)
            if cached:
                _progress(pid, 0.62, "复用上次识别结果", f"共 {len(cached.get('segments') or [])} 段")
                res = cached
                layout["vad_used"] = cached.get("vad_used", True)
                layout["speech_ratio"] = cached.get("speech_ratio", 1.0)
                store.update_project(pid, layout=layout)
            else:
                _progress(pid, 0.14, "准备语音模型")
                if asr_engine in ("sensevoice", "fireredasr2", "dolphin"):
                    if asr_engine == "sensevoice":
                        from .asr_sense import (download_sense_model as _sv_dl,
                                                get_engine as _sv_get,
                                                sense_ready as _sv_ready)
                        _ensure, _download = _sv_ready, _sv_dl
                        _label = "SenseVoice"
                        _make = lambda: _sv_get("cpu")                   # noqa: E731
                    else:
                        from .asr_ext import (download as _ext_dl, get_engine as _ext_get,
                                              ready as _ext_ready)
                        _ensure = lambda: _ext_ready(asr_engine)         # noqa: E731
                        _download = lambda cb: _ext_dl(asr_engine, cb)   # noqa: E731
                        _label = "FireRedASR2" if asr_engine == "fireredasr2" else "Dolphin"
                        _make = lambda: _ext_get(asr_engine, "cpu")      # noqa: E731
                    if not _ensure():
                        _download(lambda f, m: (_check_cancel(pid),
                                                _progress(pid, 0.14 + f * 0.10, "下载语音模型", m))[-1])
                    # FireRed / Dolphin 本身不带标点，用标点模型补；没下过就顺手下载
                    if asr_engine in ("fireredasr2", "dolphin"):
                        try:
                            from .asr_ext import punct_ready, download_punct
                            if not punct_ready():
                                _progress(pid, 0.25, "下载标点模型", "约 281MB，仅首次需要")
                                download_punct(
                                    lambda f, m: (_check_cancel(pid), _progress(
                                        pid, 0.25 + f * 0.03, "下载标点模型", m))[-1])
                        except Exception as exc:
                            log_error(f"标点模型下载失败 pid={pid}", exc)
                    _check_cancel(pid)
                    engine = _make()
                    engine.load() if hasattr(engine, "load") else None
                    _progress(pid, 0.28, f"语音识别（{_label}）")
                    res = engine.transcribe(wav, None if src_lang == "auto" else src_lang,
                                            progress=_asr_progress,
                                            duration=float(info["duration"]))
                elif asr_engine in ("moss", "external"):
                    from .asr_moss import MossRunnerEngine
                    engine = MossRunnerEngine(dict(settings["asr"]))
                    engine.load()
                    layout["moss_external"] = True
                    _progress(pid, 0.28, f"语音识别（{'MOSS 外部引擎' if asr_engine == 'moss' else '外部 ASR 引擎'}）")
                    res = engine.transcribe(wav, None if src_lang == "auto" else src_lang,
                                            progress=_asr_progress,
                                            duration=float(info["duration"]),
                                            hotwords=hot,
                                            initial_prompt=asr_prompt or None)
                else:
                    if not is_ready(model_key):
                        download_model(model_key, lambda f, m: (_check_cancel(pid),
                                          _progress(pid, 0.14 + f * 0.10, "下载语音模型", m))[-1])
                    _check_cancel(pid)

                    from .asr import get_engine as _get_asr_engine
                    engine = _get_asr_engine(
                        model_key, settings["asr"]["device"],
                        settings["asr"]["compute_type"], int(settings["asr"]["beam_size"]),
                        vad_mode=vad_mode,
                        recheck=bool(settings["asr"].get("recheck", True)))
                    engine.load(progress=lambda f, m: _progress(pid, 0.24 + f * 0.04, "加载模型", m),
                                model_path=None if is_ready(model_key) else None)
                    _progress(pid, 0.28, "语音识别", f"{engine.device}")
                    # 术语表里的原文词作为热词喂给识别模型，人名/专有名词能准一些
                    res = engine.transcribe(wav, None if src_lang == "auto" else src_lang,
                                            progress=_asr_progress,
                                            duration=float(info["duration"]), hotwords=hot,
                                            initial_prompt=asr_prompt or None)
                _check_cancel(pid)
                layout["vad_used"] = bool(getattr(engine, "vad_used", True))
                layout["speech_ratio"] = float(getattr(engine, "speech_ratio", 1.0) or 1.0)
                _cache_save(ckey, {
                    "segments": res.get("segments") or [],
                    "language": res.get("language"),
                    "language_probability": res.get("language_probability"),
                    "vad_used": layout["vad_used"],
                    "speech_ratio": layout["speech_ratio"],
                    "model": model_key,
                })
        # 记下语言识别的置信度：太低说明多半是片头音乐/多语种混着，前端会提示手动指定
        layout["src_was_auto"] = (src_lang == "auto")
        layout["lang_detected"] = res.get("language") or ""
        layout["lang_prob"] = round(float(res.get("language_probability") or 0), 3)
        layout["rechecked"] = int(res.get("rechecked") or 0)
        layout["asr_device"] = str(res.get("device") or "")
        layout["asr_compute"] = str(res.get("compute_type") or "")
        _eng = str(locals().get("asr_engine") or ("whisper" if wav is not None else ""))
        layout["asr_model"] = (model_key if _eng == "whisper" else _eng) if _eng else ""
        store.update_project(pid, layout=layout)
        if layout["rechecked"]:
            _progress(pid, 0.62, f"已复核 {layout['rechecked']} 处低置信片段")
        # 说话人分离：给翻译提供「谁在说话」，帮助判断称呼、语气和性别代词
        try:
            # 注意：这里别再 `from . import diarize`——那会让 diarize 变成函数局部变量，
            # 翻译阶段跳过这段时会 UnboundLocalError（模块顶部已经 import 过了）
            if bool(settings.get("asr", {}).get("diarize", True)) and wav is not None \
                    and not layout.get("moss_external"):
                if not diarize.ready():
                    # 不在任务流程里隐式下载模型：网络慢时会把整条流水线
                    # 卡在 62%。让用户在设置/模型管理里显式下载。
                    _progress(pid, 0.63, "跳过说话人分离",
                              "说话人模型未下载；可在模型管理中下载后重试")
                else:
                    _check_cancel(pid)
                    _progress(pid, 0.645, "说话人分离")
                    turns = diarize.diarize(
                        wav, cancel=lambda: is_cancelled(pid),
                        pause=lambda: pause_requested(pid),
                        wait=lambda: wait_if_paused(pid))
                    if turns:
                        layout["speaker_turns"] = turns
                        layout["speaker_names"] = diarize.name_map(turns)
                        store.update_project(pid, layout=layout)
                        _progress(pid, 0.655, f"识别出 {len(set(t['speaker'] for t in turns))} 个说话人")
        except diarize.DiarizeCancelled:
            raise CancelledError()
        except CancelledError:
            raise
        except Exception as exc:
            log_error(f"说话人分离失败，已跳过 pid={pid}", exc)
        if _scene_fut is not None:
            try:
                _scene_fut.join(timeout=120)
                sc = _scene_box.get("v") or []
                if sc:
                    layout["scenes"] = sc
                    store.update_project(pid, layout=layout)
            except Exception:
                pass

        detected = res.get("language") or src_lang
        if src_lang == "auto":
            src_lang = str(detected)
            store.update_project(pid, src_lang=src_lang)

        _progress(pid, 0.66, "智能断句")
        seg = Segmenter(max_width=float(sub_cfg["max_chars"]),
                        max_lines=int(sub_cfg["max_lines"]),
                        min_dur=float(sub_cfg["min_dur"]),
                        max_dur=float(sub_cfg["max_dur"]),
                        gap_ms=int(sub_cfg["gap_ms"]))
        cues = seg.split(res["segments"])
        if not cues:
            raise RuntimeError("没有识别到有效语音，可能是纯音乐或静音视频。")
        _attach_words(cues, res.get("segments") or [])
        if asr_engine in ("moss", "external"):
            _attach_moss_speakers(cues, res.get("segments") or [], layout)
        _mark_low_confidence(cues, res.get("segments") or [])
        _check_cancel(pid)

    _T["asr"] = time.time()

    # 识别后 LLM 校对：纠正同音字/错别字（不改时间轴、不改意思）
    if bool(settings["asr"].get("correct")) and _stage != "translate":
        _progress(pid, 0.67, "识别结果校对")
        try:
            corrector = build_translator(dict(settings["translate"]))
            if isinstance(corrector, OpenAICompatTranslator):
                src_items = [{"id": i, "text": str(c["source"]).strip()}
                             for i, c in enumerate(cues) if str(c["source"]).strip()]
                # 把术语表带进校对提示词，人名/专有名词能统一成固定写法
                _gloss = {g["src"]: g["dst"] for g in store.get_glossary(pid) if g.get("src")}
                fixed = corrector.refine(
                    src_items, "correct", glossary=_gloss,
                    progress=lambda f, m: _progress(pid, 0.67 + f * 0.01, "识别结果校对", m),
                    cancel=lambda: is_cancelled(pid))
                for it in src_items:
                    t = (fixed.get(it["id"]) or "").strip()
                    if t and t != it["text"]:
                        cues[it["id"]]["source"] = t
        except Exception as exc:
            log_error(f"识别结果校对失败，已跳过 pid={pid}", exc)
        _check_cancel(pid)

    if (_stage in ("", "prepare") and cues
            and bool(settings.get("asr", {}).get("semantic", False))):
        try:
            backup = [{"start_ms": c.get("start_ms"), "end_ms": c.get("end_ms"),
                       "source": c.get("source") or "", "words": c.get("words") or []}
                      for c in cues]
            (project_dir(pid) / "semantic_original.json").write_text(
                json.dumps({"cues": backup}, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass
        try:
            cues = _semantic_merge(pid, cues, settings)
        except Exception as exc:
            log_error(f"语义断句异常 pid={pid}", exc)

    # 说话人分离结果写入每条字幕：speaker 是声纹标签，track 是时间轴轨道（A/B/C）
    _turns0 = (layout or {}).get("speaker_turns") or []
    if _turns0:
        _names0 = (layout or {}).get("speaker_names") or diarize.name_map(_turns0)
        _speakers0 = {int(t.get("speaker", -1)) for t in _turns0}
        # 声纹聚类在音乐/噪声/短句上可能过分裂，几十个“说话人”不能变成几十条轨道。
        # 超过 6 个说话人时只保留 speaker 标签，不自动建轨道，避免时间轴爆炸。
        _auto_track = 0 < len(_speakers0) <= 6
        for c in cues:
            sp = diarize.label_for(int(c.get("start_ms") or 0) / 1000.0,
                                   int(c.get("end_ms") or 0) / 1000.0, _turns0, _names0)
            if sp:
                c["speaker"] = sp
                if _auto_track:
                    c["track"] = sp

    # ------------------------------------------------------------ 阶段流水线：识别完成，交给翻译
    if _stage == "prepare" and str(opts.get("mode") or "translate") != "transcribe":
        for c in cues:
            c["mt"] = ""
            c["final"] = ""
            c["status"] = "pending"
            c["flags"] = _flags(c, c["source"], sub_cfg)
        store.replace_segments(pid, cues)
        store.update_project(pid, status="translating", stage="等待翻译",
                             progress=0.70, message="识别完成，等待翻译", error=None,
                             duration=info["duration"], width=width, height=height, fps=fps)
        _save_timings(pid, proj, opts, settings, _T)
        _HANDOFF.add(pid)
        # 交棒后 prepare 阶段就不再是 active；否则队列里同一个任务会同时
        # 以“排队中（等待翻译）”和“进行中”出现两次。
        with _QUEUE_CV:
            _ACTIVE.pop(pid, None)
        enqueue_translate(pid)
        return

    # ------------------------------------------------------------ 纯转录（不翻译）
    if str(opts.get("mode") or "translate") == "transcribe":
        _progress(pid, 0.70, "整理字幕")
        if src_lang != "auto":
            store.update_project(pid, dst_lang=src_lang)
        for c in cues:
            c["mt"] = ""
            c["final"] = c["source"]
            c["status"] = "machine"
            c["flags"] = _flags(c, c["source"], sub_cfg)
        store.replace_segments(pid, cues)
        _progress(pid, 1.0, "待审核", f"共 {len(cues)} 条")
        store.update_project(pid, status="review", progress=1.0, stage="待审核",
                             message=f"转录完成，共 {len(cues)} 条（未翻译）")
        _save_timings(pid, proj, opts, settings, _T)
        return

    # ------------------------------------------------------------ 翻译
    if src_lang == "auto":
        # 内嵌字幕 / OCR 没有语音识别结果，用字幕文本本身判断语言
        _guess = infer_lang_from_texts([c.get("source") or "" for c in cues])
        if _guess:
            src_lang = _guess
            store.update_project(pid, src_lang=_guess)
        else:
            raise RuntimeError(
                "没有确定原语言：从字幕文本判断不出语言，"
                "请点「重新生成」，把「原语言」选成具体语言后再翻译。")
    _T["tr0"] = time.time()
    _progress(pid, 0.68, "翻译")

    def _tr_progress(f, m, _pid=pid):
        _check_cancel(_pid)          # 翻译阶段也要能取消
        _progress(_pid, 0.68 + f * 0.28, "翻译", m)
    tr_cfg = dict(settings["translate"])
    _tr_in = _project_tr_opts(opts)
    # 翻译要求：全局基础提示词 + 项目整体提示词（可被子视频关掉）+ 视频自己的提示词 + 选中的 Skill
    _parts: List[str] = []
    _base_prompt = str(tr_cfg.get("prompt") or "").strip()
    if _base_prompt:
        _parts.append(_base_prompt)
    _coll_tr = dict((coll.get("options") or {}).get("translate") or {})
    if _tr_in.get("inherit_prompt", True):
        cp = str(_coll_tr.get("prompt") or "").strip()
        if cp and cp not in _parts:
            _parts.append(cp)
    vp = str(_tr_in.get("prompt") or "").strip()
    if vp and vp not in _parts:
        _parts.append(vp)
    _skill_id = str(_tr_in.get("skill") or "").strip() or str(_coll_tr.get("skill") or "").strip()
    if _skill_id:
        _sk = store.get_skill(_skill_id) or {}
        _sk_text = str(_sk.get("content") or "").strip()
        if _sk_text and _sk_text not in _parts:
            _parts.append(_sk_text)
    tr_cfg.update(_tr_in)
    if _parts:
        tr_cfg["prompt"] = "\n".join(_parts)
    translator = build_translator(tr_cfg)

    if str(src_lang) == "auto":
        _guess = infer_lang_from_texts([c.get("source") or "" for c in cues])
        if _guess:
            src_lang = _guess
            store.update_project(pid, src_lang=_guess)
    glossary = {g["src"]: g["dst"] for g in store.get_glossary(pid) if g.get("src")}
    # 翻译记忆：精确命中的条目直接用已确认译文，其余才走 LLM
    # 翻译记忆：人工确认过的译文（含其他项目）直接复用；设置里可关
    memory = store.get_memory(pid, dst_lang) if settings["translate"].get("use_memory", True) else {}
    items = []
    _turns = (layout or {}).get("speaker_turns") or []
    _names = (layout or {}).get("speaker_names") or {}
    _scenes = (layout or {}).get("scenes") or []

    def _scene_no(t: float) -> int:
        return sum(1 for x in _scenes if float(x) <= t)

    for i, c in enumerate(cues):
        dur = int(c["end_ms"]) - int(c["start_ms"])
        it = {"id": i, "text": c["source"],
              "max": max_chars_for(dur, dst_lang, float(sub_cfg["max_chars"]),
                                   int(sub_cfg["max_lines"]))}
        if _turns:
            sp = diarize.label_for(int(c["start_ms"]) / 1000.0, int(c["end_ms"]) / 1000.0,
                                   _turns, _names)
            if sp:
                it["speaker"] = sp
        if _scenes:
            it["scene"] = _scene_no(int(c["start_ms"]) / 1000.0)
        items.append(it)
    result = {it["id"]: memory[it["text"]] for it in items if it["text"] in memory}
    pending = [it for it in items if it["id"] not in result]
    translate_error = ""
    if pending:
        try:
            _got = translator.translate(
                pending, src_lang, dst_lang, glossary,
                progress=_tr_progress)
            result.update(_got)
            if not _got:
                # 模型一个字都没给（输出格式坏了/全是无效 JSON）：给个能看懂的提示
                translate_error = ("模型没有返回可用译文，可能是输出格式被写坏了；"
                                   "可点「重新翻译」重试，或在设置里换个模型")
            elif len(_got) < len(pending):
                # 部分失败也不要伪装成全部成功：把缺的条数标出来，方便重试
                missing_n = len(pending) - len(_got)
                translate_error = (f"有 {missing_n} 条没有拿到译文（接口失败/模型漏条），"
                                   "可点「重新翻译」只补这些条目")
                store.update_project(pid, error=f"翻译未完成：{translate_error}")
        except Exception as exc:
            translate_error = str(exc) or exc.__class__.__name__
            log_error(f"翻译失败 pid={pid}", exc)
            store.update_project(pid, error=f"翻译失败：{translate_error}")
    _check_cancel(pid)
    if str(dst_lang).lower().startswith("zh-tw"):
        # 免费接口常把 zh-TW 当成 zh-CN；统一在落库前转成繁体，保证项目/导出一致
        result = {k: to_traditional(v) for k, v in result.items()}

    for i, c in enumerate(cues):
        mt = (result.get(i) or "").strip()
        c["mt"] = mt
        c["final"] = mt
        c["status"] = "machine"
        c["flags"] = _flags(c, mt, sub_cfg)

    # 翻译后润色：让译文更自然口语化
    if bool(settings["translate"].get("polish")):
        _progress(pid, 0.97, "译文润色")
        try:
            if isinstance(translator, OpenAICompatTranslator):
                pol_items = [{"id": i, "text": str(c["final"]).strip()}
                             for i, c in enumerate(cues) if str(c["final"]).strip()]
                polished = translator.refine(
                    pol_items, "polish",
                    progress=lambda f, m: _progress(pid, 0.97 + f * 0.02, "译文润色", m))
                for it in pol_items:
                    t = (polished.get(it["id"]) or "").strip()
                    if t:
                        cues[it["id"]]["final"] = t
                        cues[it["id"]]["mt"] = t
                        cues[it["id"]]["flags"] = _flags(cues[it["id"]], t, sub_cfg)
        except Exception:
            pass
    store.replace_segments(pid, cues)

    if translate_error:
        # 翻译整段失败时不要伪装成「待审核成功」：复审页要能一眼看出来
        store.update_project(pid, status="review", progress=1.0, stage="翻译未完成",
                             message=f"共 {len(cues)} 条字幕，但翻译失败，可点「重新翻译」重试",
                             error=f"翻译失败：{translate_error}")
        _save_timings(pid, proj, opts, settings, _T, time.time())
        return
    _progress(pid, 1.0, "待审核", f"共 {len(cues)} 条")
    store.update_project(pid, status="review", progress=1.0, stage="待审核",
                         message=f"共 {len(cues)} 条字幕")
    _save_timings(pid, proj, opts, settings, _T, time.time())


def _save_timings(pid: str, proj: Dict[str, Any], opts: Dict[str, Any],
                  settings: Dict[str, Any], T: Dict[str, float],
                  tr_end: float | None = None) -> None:
    """记录本次真实耗时，并用来校正预估系数。"""
    try:
        from . import estimator

        asr = round(max(0.0, (T.get("asr") or time.time()) - T.get("t0", time.time())), 1)
        tr = 0.0
        if tr_end and T.get("tr0"):
            tr = round(max(0.0, tr_end - T["tr0"]), 1)
        timings = {"asr": asr, "translate": tr,
                   "total": round(asr + tr, 1), "at": int(time.time())}
        store.update_project(pid, timings=timings)
        coll_opts = (store.get_collection(proj.get("collection_id") or "") or {}).get("options") or {}
        est = estimator.estimate({**proj, "options": opts}, settings, coll_opts)
        asr_cfg = settings.get("asr") or {}
        engine = estimator.asr_engine(settings)
        dev = estimator.effective_device(settings)
        if asr > 1:
            estimator.record(f"asr|{engine}|{dev}", asr, float(est.get("asr") or 0))
        if tr > 1:
            estimator.record("translate", tr, float(est.get("translate") or 0))
    except Exception:
        pass


def infer_lang_from_texts(texts: List[str]) -> str:
    """没有 ASR 检测结果时（内嵌字幕/OCR/老项目），用文本本身猜原语言。"""
    sample = " ".join(str(t or "") for t in texts[:300])[:20000]
    if not sample.strip():
        return ""
    cjk = sum(1 for ch in sample if "\u4e00" <= ch <= "\u9fff")
    kana = sum(1 for ch in sample if "\u3040" <= ch <= "\u30ff")
    hangul = sum(1 for ch in sample if "\uac00" <= ch <= "\ud7af")
    latin = sum(1 for ch in sample if ch.isascii() and ch.isalpha())
    if kana > 3:
        return "ja"
    if hangul > 3:
        return "ko"
    if cjk > max(3, latin * 0.3):
        return "zh"
    if latin > 3:
        return "en"
    return ""


def _mark_low_confidence(cues: list, asr_segments: list) -> None:
    """把 ASR 低置信/高静音概率的片段挂到断句后的字幕上，供「需复核」筛选。"""
    if not cues or not asr_segments:
        return
    for c in cues:
        c["asr_low"] = bool(c.get("asr_low"))
    for seg in asr_segments:
        try:
            lp = float(seg.get("avg_logprob") or 0)
            nsp = float(seg.get("no_speech_prob") or 0)
            st = float(seg.get("start") or 0) * 1000.0
            en = float(seg.get("end") or 0) * 1000.0
        except Exception:
            continue
        if lp >= -1.0 and nsp < 0.6:
            continue
        for c in cues:
            cs = float(c.get("start_ms") or 0)
            ce = float(c.get("end_ms") or 0)
            if min(ce, en) - max(cs, st) >= -80:
                c["asr_low"] = True


def _attach_moss_speakers(cues: list, asr_segments: list, layout: dict) -> None:
    """把外部 MOSS 段里的 speaker 按时间重叠挂到字幕上，并生成轨道信息。

    MOSS 在音乐、噪声、重叠说话时也可能把一个人拆成十几个声纹标签。
    这里最多保留 6 个主要说话人；多出来的稀有标签按时间就近合并，
    避免时间轴出现几十条轨道。
    """
    rows = [s for s in (asr_segments or []) if s.get("speaker") not in (None, "")]
    if not cues or not rows:
        return
    labels: List[str] = []
    for s in rows:
        lab = str(s.get("speaker")).strip()
        if lab and lab not in labels:
            labels.append(lab)
    if not labels:
        return

    max_speakers = 6
    if len(labels) > max_speakers:
        duration = {lab: 0.0 for lab in labels}
        for s in rows:
            lab = str(s.get("speaker")).strip()
            if lab in duration:
                duration[lab] += max(0.0, float(s.get("end") or 0) - float(s.get("start") or 0))
        keep = sorted(labels, key=lambda x: duration.get(x, 0.0), reverse=True)[:max_speakers]
        keep.sort(key=labels.index)

        def _nearest_keep(start: float) -> str:
            best, best_gap = keep[0], float("inf")
            for s in rows:
                lab = str(s.get("speaker")).strip()
                if lab not in keep:
                    continue
                a = float(s.get("start") or 0)
                b = float(s.get("end") or 0)
                gap = 0.0 if a <= start <= b else min(abs(start - a), abs(start - b))
                if gap < best_gap:
                    best, best_gap = lab, gap
            return best

        mapping: Dict[str, str] = {}
        for lab in labels:
            mapping[lab] = lab if lab in keep else _nearest_keep(
                min(float(s.get("start") or 0) for s in rows
                    if str(s.get("speaker")).strip() == lab))
    else:
        keep = labels
        mapping = {lab: lab for lab in labels}

    tracks = {lab: chr(ord("A") + i) for i, lab in enumerate(keep)}
    names = {i: tracks[lab] for i, lab in enumerate(keep)}
    turns = []
    for s in rows:
        raw = str(s.get("speaker")).strip()
        lab = mapping.get(raw, raw)
        if lab not in tracks:
            continue
        turns.append({"start": float(s.get("start") or 0),
                      "end": float(s.get("end") or 0),
                      "speaker": keep.index(lab)})
    for c in cues:
        st = float(c.get("start_ms") or 0) / 1000.0
        en = float(c.get("end_ms") or 0) / 1000.0
        best, best_overlap = "", 0.0
        for s in rows:
            ov = min(en, float(s.get("end") or 0)) - max(st, float(s.get("start") or 0))
            if ov > best_overlap:
                best, best_overlap = str(s.get("speaker")).strip(), ov
        if best and best_overlap >= 0.05:
            lab = mapping.get(best, best)
            if lab in tracks:
                c["speaker"] = tracks[lab]
                c["track"] = tracks[lab]
    if turns:
        layout["speaker_turns"] = turns
        layout["speaker_names"] = names


def _flags(cue: Dict[str, Any], text: str, cfg: Dict[str, Any]) -> str:
    flags: List[str] = []
    if cue.get("asr_low") or "low" in str(cue.get("flags") or "").split(","):
        flags.append("low")
    if not text:
        flags.append("unt")
        return ",".join(flags)
    cps = cps_of(text, int(cue["start_ms"]), int(cue["end_ms"]))
    if cps > MAX_CPS:
        flags.append("cps")
    limit = float(cfg["max_chars"]) * int(cfg["max_lines"])
    if disp_len(text) > limit:
        flags.append("long")
    return ",".join(flags)


# ---------------------------------------------------------------- 重新翻译
def retranslate(pid: str, seg_ids: Optional[List[int]] = None,
                progress=None, force: bool = False) -> Dict[str, Any]:
    # 之前取消过的话，别让旧标记把这次重译直接打断
    _CANCEL.discard(pid)
    proj = store.get_project(pid)
    if not proj:
        raise RuntimeError("项目不存在")
    if str((proj.get("options") or {}).get("mode") or "translate") == "transcribe" and not force:
        return {"updated": 0, "skipped": 0, "message": "这是纯转录项目，没有翻译步骤"}
    def _hash(t: str) -> str:
        return hashlib.sha1((t or "").strip().encode("utf-8")).hexdigest()

    segs = store.get_segments(pid)
    if seg_ids is not None:
        wanted = set(int(x) for x in seg_ids)
        segs = [s for s in segs if s["id"] in wanted]
    if not segs:
        return {"updated": 0}
    skipped_unchanged = 0
    if not force:
        keep = []
        for s in segs:
            if (s.get("final") or "").strip() and s.get("src_hash") == _hash(s["source"]):
                skipped_unchanged += 1
                continue
            keep.append(s)
        segs = keep
        if not segs:
            return {"updated": 0, "skipped": skipped_unchanged, "unchanged": skipped_unchanged,
                    "message": "没有需要更新的条目（原文没变，或都已有译文）"}

    settings = load_settings()
    opts = proj.get("options") or {}
    tr_cfg = dict(settings["translate"])
    _tr_in = _project_tr_opts(opts)
    tr_cfg.update(_tr_in)
    # 项目提示词/ Skill 可以覆盖基础提示词，但空值不能把全局提示词抹掉
    _parts: List[str] = []
    _base_prompt = str(settings["translate"].get("prompt") or "").strip()
    if _base_prompt:
        _parts.append(_base_prompt)
    vp = str(_tr_in.get("prompt") or "").strip()
    if vp and vp not in _parts:
        _parts.append(vp)
    _skill_id = str(_tr_in.get("skill") or "").strip()
    if _skill_id:
        _sk = store.get_skill(_skill_id) or {}
        _sk_text = str(_sk.get("content") or "").strip()
        if _sk_text and _sk_text not in _parts:
            _parts.append(_sk_text)
    if _parts:
        tr_cfg["prompt"] = "\n".join(_parts)
    translator = build_translator(tr_cfg)

    src = proj.get("src_lang") or "auto"
    dst = proj.get("dst_lang") or "zh"
    if src == "auto":
        _guess = infer_lang_from_texts([s.get("source") or "" for s in segs])
        if _guess:
            src = _guess
            store.update_project(pid, src_lang=_guess)
        else:
            raise RuntimeError(
                "没有确定原语言：请点「重新生成」，把「原语言」选成具体语言后再重译。")
    glossary = {g["src"]: g["dst"] for g in store.get_glossary(pid) if g.get("src")}
    sub_cfg = _sub_cfg_for(proj, settings)
    memory = store.get_memory(pid, dst) if settings["translate"].get("use_memory", True) else {}
    items = [{"id": s["id"], "text": s["source"],
              "max": max_chars_for(s["end_ms"] - s["start_ms"], dst,
                                   float(sub_cfg["max_chars"]), int(sub_cfg["max_lines"]))}
             for s in segs]
    result = {it["id"]: memory[it["text"]] for it in items if it["text"] in memory}
    pending = [it for it in items if it["id"] not in result]
    if pending:
        _prog = progress
        if _prog:
            # 注意：必须用默认参数把原来的回调绑住。
            # 写成闭包读 _prog 的话，_prog 随后被赋成 _prog2 自己 → 无限递归，
            # 报错就是「maximum recursion depth exceeded」。
            def _prog2(f, m, _cb=_prog):
                _check_cancel(pid)
                _cb(f, m)
            _prog = _prog2
        result.update(translator.translate(pending, src, dst, glossary, progress=_prog))

    updates = []
    skipped = 0
    for s in segs:
        if s["status"] in ("approved", "locked") and not force:
            skipped += 1
            continue
        mt = (result.get(s["id"]) or "").strip()
        if not mt:
            skipped += 1
            continue
        updates.append({"id": s["id"], "mt": mt, "final": mt, "status": "machine",
                        "src_hash": _hash(s["source"]),
                        "flags": _flags({"start_ms": s["start_ms"], "end_ms": s["end_ms"]},
                                        mt, sub_cfg)})
    if updates:
        store.bulk_update_segments(pid, updates)
    if not updates:
        return {"updated": 0, "skipped": skipped,
                "message": "没有需要更新的条目（原文没变，或都已有译文）"}
    return {"updated": len(updates), "skipped": skipped}


# ---------------------------------------------------------------- 渲染
def _encoder_ok(name: str) -> bool:
    try:
        p = run_cmd([find_ffmpeg(), "-hide_banner", "-encoders"], timeout=20)
        return name in (p.stdout or "")
    except Exception:
        return False


_FILTER_CACHE: Dict[str, bool] = {}


def _filter_ok(name: str) -> bool:
    """ffmpeg 里有没有这个滤镜（不同版本/精简构建不一定带）。"""
    if name in _FILTER_CACHE:
        return _FILTER_CACHE[name]
    ok = False
    try:
        p = run_cmd([find_ffmpeg(), "-hide_banner", "-filters"], timeout=20)
        ok = re.search(rf"[ .]\s{re.escape(name)}\s", " " + (p.stdout or "")) is not None
    except Exception:
        ok = False
    _FILTER_CACHE[name] = ok
    return ok


def _delogo_filter(width: int, height: int, top: int, bottom: int,
                   left: Optional[int] = None, right: Optional[int] = None) -> str:
    """把原字幕所在的横条抹掉（delogo 用四周像素插值填充）。

    纯 ffmpeg 离线做法，效果是"糊掉"而不是完美修复，但对压在纯色/渐变背景
    上的字幕基本看不出来，复杂背景会有横向拖影。
    检测出来的带子往往只框住字身，上下各扩 50%（至少 8px）才能连笔画一起抹掉。
    给了 left/right 就只擦字幕真正占的那一段，别把两边的画面一起毁掉。
    """
    w = int(width)
    hgt = int(height)
    band_h = max(1, int(bottom) - int(top))
    pad = max(8, int(band_h * 0.5))
    x = max(1, int(left) - pad // 2) if left is not None else 1
    right_v = int(right) + pad // 2 + 1 if right is not None else w - 1
    ww = max(2, min(right_v, w - 1) - x)
    y = max(1, int(top) - pad)
    hh = int(bottom) - y + pad
    if y + hh > hgt - 1:
        hh = max(2, hgt - 1 - y)
    return f"delogo=x={x}:y={y}:w={ww}:h={hh}"


def render(pid: str, progress=None, burn_original: Optional[bool] = None) -> Dict[str, Any]:
    proj = store.get_project(pid)
    if not proj:
        raise RuntimeError("项目不存在")
    # 上一次的取消标记不能影响这次渲染
    _CANCEL.discard(pid)
    opts = _merged_opts(proj)
    settings = load_settings()
    sub_cfg = _sub_cfg_for(proj, settings)
    pdir = project_dir(pid)
    segs = store.get_segments(pid)
    if not segs:
        raise RuntimeError("还没有字幕，无法渲染")

    band_top = proj.get("band_top")
    sub_mode = proj.get("sub_mode") or "none"
    # 纯转录模式没有“原文/译文”之分，双语没有意义
    bilingual = bool(opts.get("bilingual", True)) and \
        str(opts.get("mode") or "translate") != "transcribe"

    source_cues: List[Dict[str, Any]] = []
    if sub_mode == "soft" and burn_original is not False and opts.get("burn_original", True):
        emb = pdir / "embedded.srt"
        if emb.exists():
            source_cues = parse_srt(emb)

    # 需要额外烧原文时，build_ass 会自己按 ORIG/CN 两套样式排版
    # （原字幕贴底、中文压上去），这里不能再按 band_top 叠一次，
    # 否则中文会被抬高一倍、下面留一条空白。
    if source_cues:
        band_top = None

    # 擦除原字幕：只对「烧录在画面里的字幕」有意义，擦完中文就能贴底
    band_bottom = proj.get("band_bottom")
    _lay = proj.get("layout") or {}
    erase = bool(_lay.get("erase"))
    erase_mode = str(_lay.get("erase_mode") or "fast")      # fast=delogo, ai=LaMa
    if erase and (sub_mode != "hard" or band_top is None or band_bottom is None):
        erase = False
    if erase and erase_mode == "fast" and not _filter_ok("delogo"):
        erase = False
    if erase and erase_mode == "ai" and not inpaint.is_ready():
        raise RuntimeError("无痕擦除模型还没下载（约 208MB）：到「设置 → 下载无痕擦除模型」，"
                           "或把擦除方式改成「快速擦除」。")
    band_top_orig = band_top
    if erase:
        band_top = None

    dst_lang = str(proj.get("dst_lang") or "zh")
    # 转录模式下没有译文，画面里只有原文一种语言，字体要按原文语言来选
    out_lang = str(proj.get("src_lang") or "zh") \
        if str(opts.get("mode") or "translate") == "transcribe" else dst_lang
    ass = build_ass(segs, pdir / "cn.ass", int(proj.get("width") or 1920),
                    int(proj.get("height") or 1080), sub_cfg,
                    {"band_top": band_top, "bilingual": bilingual, "source_cues": source_cues,
                     "cn_shift": (proj.get("layout") or {}).get("cn_shift", 0),
                     "latin": out_lang not in ("zh", "zh-TW", "ja", "ko")})

    video = proj["video_path"]
    if not Path(video).exists():
        raise RuntimeError("源文件不在了（可能被移动或删除），请重新选择后再渲染。")
    audio_only = bool((proj.get("layout") or {}).get("audio_only"))
    vw = int(proj.get("width") or 1280)
    vh = int(proj.get("height") or 720)
    out = pdir / f"{safe_filename(Path(video).stem)}.{proj.get('dst_lang') or 'zh'}.mp4"
    dur = float(proj.get("duration") or 0)
    fps_val = float(proj.get("fps") or 25)

    # 无痕擦除：先跑一遍 AI 修复，得到"干净画面"，再在它上面烧字幕。
    # 结果按（字幕区域 + 分辨率）缓存，改字幕颜色/字号重烧时不用再修一遍。
    clean_video: Optional[Path] = None
    if erase and erase_mode == "ai":
        clean_video = pdir / "clean.mp4"
        sig = (f"{int(band_top_orig or 0)}-{int(band_bottom or 0)}-"
               f"{_lay.get('band_left')}-{_lay.get('band_right')}-{vw}x{vh}")
        sig_file = pdir / "clean.sig"
        reuse = False
        try:
            reuse = (clean_video.exists() and sig_file.exists()
                     and sig_file.read_text(encoding="utf-8").strip() == sig)
        except OSError:
            reuse = False
        if not reuse:
            left = int(_lay.get("band_left") or 0)
            right = int(_lay.get("band_right") or vw)
            top_i = int(band_top_orig or 0)
            rect = (left, top_i, max(2, right - left), max(2, int(band_bottom or top_i + 2) - top_i))
            total = int(round(dur * fps_val))
            if progress:
                progress(0.02, "无痕擦除：加载模型")
            try:
                inpaint.erase_video(
                    video, str(clean_video), rect, (vw, vh), fps_val, total=total,
                    progress=(lambda f, m: progress(0.02 + 0.53 * float(f), m)) if progress else None,
                    cancel=lambda: is_cancelled(pid),
                    work_width=int((load_settings().get("subtitle") or {}).get("erase_work_width") or 640))
            except RuntimeError as exc:
                clean_video.unlink(missing_ok=True)
                if is_cancelled(pid):
                    raise CancelledError()
                raise RuntimeError(f"无痕擦除失败：{exc}")
            if _abort_if_deleted(pid, pdir):
                raise CancelledError()
            try:
                sig_file.write_text(sig, encoding="utf-8")
            except OSError:
                pass

    def build(codec: List[str]) -> List[str]:
        # -progress pipe:1：让 ffmpeg 把真实进度按行吐到 stdout（out_time=...），
        # 前端进度条不再是「按时长猜」的假进度
        tail = ["-progress", "pipe:1", "-nostats"]
        # 擦除原字幕 → 烧字幕，一条滤镜链搞定（delogo 必须先于 subtitles）
        chain = "subtitles=cn.ass"
        if erase and erase_mode == "fast":
            chain = _delogo_filter(vw, vh, int(proj.get("band_top") or 0),
                                   int(proj.get("band_bottom") or 0),
                                   _lay.get("band_left"), _lay.get("band_right")) + "," + chain
        if audio_only:
            # 纯音频：生成黑屏视频，音频作为音轨，再烧字幕
            return ([find_ffmpeg(), "-y", "-hide_banner", "-loglevel", "error",
                     "-f", "lavfi", "-i", f"color=c=black:s={vw}x{vh}:r=30",
                     "-i", video,
                     "-map", "0:v", "-map", "1:a",
                     "-vf", chain,
                     "-c:a", "aac", "-b:a", "192k"]
                    + codec + tail + ["-shortest", "-movflags", "+faststart", str(out)])
        if clean_video is not None:
            # 画面用 AI 修好的那份，音轨仍从原片取
            return ([find_ffmpeg(), "-y", "-hide_banner", "-loglevel", "error",
                     "-i", str(clean_video), "-i", video,
                     "-map", "0:v:0", "-map", "1:a:0?",
                     "-vf", chain, "-c:a", "aac", "-b:a", "192k"]
                    + codec + tail + ["-movflags", "+faststart", str(out)])
        return ([find_ffmpeg(), "-y", "-hide_banner", "-loglevel", "error", "-i", video,
                 "-vf", chain, "-c:a", "aac", "-b:a", "192k"]
                + codec + tail + ["-movflags", "+faststart", str(out)])

    nvenc = ["-c:v", "h264_nvenc", "-preset", "p5", "-cq", "23", "-b:v", "0"]
    x264 = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20"]

    last_err = ""
    for codec in ([nvenc, x264] if _encoder_ok("h264_nvenc") else [x264]):
        if out.exists():
            out.unlink(missing_ok=True)
        proc = subprocess.Popen(build(codec), cwd=str(pdir), stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, creationflags=CREATE_NO_WINDOW)
        # 边跑边把 stderr 读走，避免管道缓冲写满导致 ffmpeg 卡死
        stderr_parts = []
        done_sec = {"v": 0.0}

        def _drain_err():
            try:
                while True:
                    chunk = proc.stderr.read(65536)
                    if not chunk:
                        break
                    stderr_parts.append(chunk)
            except Exception:
                pass

        def _drain_progress():
            try:
                for line in iter(proc.stdout.readline, b""):
                    s = line.decode("utf-8", "replace").strip()
                    if not s.startswith("out_time="):
                        continue
                    try:
                        hms = s.split("=", 1)[1]
                        hh, mm, ss = hms.split(":")
                        done_sec["v"] = int(hh) * 3600 + int(mm) * 60 + float(ss)
                    except Exception:
                        pass
            except Exception:
                pass

        drainer = threading.Thread(target=_drain_err, daemon=True)
        drainer.start()
        prog_drainer = threading.Thread(target=_drain_progress, daemon=True)
        prog_drainer.start()
        started = time.time()
        child_suspended = False
        while proc.poll() is None:
            if is_cancelled(pid):
                proc.kill()
                try:
                    proc.wait(timeout=5)
                except Exception:
                    pass
                out.unlink(missing_ok=True)      # 别留半成品占磁盘
                _abort_if_deleted(pid, pdir)     # 项目被删了就把目录一起收掉
                raise CancelledError()
            if pause_requested(pid):
                if not child_suspended:
                    child_suspended = _suspend_process(proc, True)
                try:
                    wait_if_paused(pid)
                finally:
                    if child_suspended:
                        _suspend_process(proc, False)
                        child_suspended = False
                continue
            if progress and dur > 0:
                if done_sec["v"] > 0:
                    frac = min(0.98, 0.02 + 0.96 * done_sec["v"] / dur)
                else:
                    # ffmpeg 还没吐进度：先按经验值慢慢爬，别让进度条一动不动
                    frac = min(0.4, 0.02 + 0.38 * (time.time() - started)
                               / max(1.0, dur / 6.0))
                progress(frac, "渲染中")
            time.sleep(0.5)
        drainer.join(timeout=3)
        prog_drainer.join(timeout=3)
        last_err = b"".join(stderr_parts).decode("utf-8", "replace")
        if proc.returncode == 0 and out.exists() and out.stat().st_size > 1024:
            break
    else:
        msg = " ".join((last_err or "").split())
        raise RuntimeError(msg[-500:] or "ffmpeg 处理失败")

    if _abort_if_deleted(pid, pdir):
        raise CancelledError("项目已删除")
    store.update_project(pid, out_path=str(out), ass_path=str(ass))
    if progress:
        progress(1.0, "渲染完成")
    return {"out_path": str(out), "size": out.stat().st_size}


_BROWSER_VCODECS = {"h264", "vp8", "vp9", "av1"}
_BROWSER_ACODECS = {"aac", "mp3", "opus", "vorbis"}
_BROWSER_CONTAINERS = {".mp4", ".m4v", ".mov", ".webm"}

_PREV_CV = threading.Condition()
_PREV_QUEUE: List[str] = []
_PREV_STARTED = False


def needs_preview(info: Dict[str, Any], path: str) -> bool:
    """这个文件浏览器能不能直接播？不能就值得在后台转一份预览。"""
    ext = Path(str(path)).suffix.lower()
    vc = str(info.get("video_codec") or "").lower()
    ac = str(info.get("audio_codec") or "").lower()
    if vc and vc not in _BROWSER_VCODECS:
        return True
    if ac and ac not in _BROWSER_ACODECS:
        return True
    if ext not in _BROWSER_CONTAINERS:
        return True
    if int(info.get("height") or 0) > 1080:
        return True
    dur = float(info.get("duration") or 0)
    size = int(info.get("size") or 0)
    if dur > 0 and size and size * 8 / dur > 12_000_000:      # >12 Mbps：拖动会很卡
        return True
    return False


def _prev_worker_loop() -> None:
    while True:
        with _PREV_CV:
            while not _PREV_QUEUE:
                _PREV_CV.wait(timeout=1.0)
            pid = _PREV_QUEUE.pop(0)
        try:
            proj = store.get_project(pid)
            if not proj:
                continue
            lay = dict(proj.get("layout") or {})
            if lay.get("preview_ready") or lay.get("previewing"):
                continue
            make_preview(pid)
        except Exception as exc:
            log_error(f"预览生成失败 pid={pid}", exc)
            lay = dict((store.get_project(pid) or {}).get("layout") or {})
            lay.pop("previewing", None)
            lay["preview_error"] = str(exc)[:200]
            store.update_project(pid, layout=lay, _layout_replace=True)


def enqueue_preview(pid: str) -> None:
    """把「生成预览」排进后台队列（处理流程里自动跑，用户点开就能改）。"""
    global _PREV_STARTED
    with _PREV_CV:
        if pid in _PREV_QUEUE:
            return
        _PREV_QUEUE.append(pid)
        if not _PREV_STARTED:
            _PREV_STARTED = True
            threading.Thread(target=_prev_worker_loop, daemon=True).start()
        _PREV_CV.notify_all()


def make_preview(pid: str, height: int = 480) -> Dict[str, Any]:
    """生成浏览器能播的预览版。

    浏览器只认 H.264 / VP9 / AV1。mpeg4(mp4v)、wmv、很多 mkv 里的编码都解不了，
    表现就是“有字幕没画面”。这里统一转成 480p 的 H.264。
    """
    proj = store.get_project(pid)
    if not proj:
        raise RuntimeError("项目不存在")
    pdir = project_dir(pid)
    out = pdir / "preview.mp4"
    layout = dict(proj.get("layout") or {})
    # 已经转好了就直接复用，别重复编码
    if layout.get("preview_ready") and out.exists() and out.stat().st_size > 1024:
        return {"path": str(out), "size": out.stat().st_size}
    layout["previewing"] = True
    store.update_project(pid, layout=layout)
    if layout.get("audio_only"):
        vw = int(proj.get("width") or 1280)
        vh = int(proj.get("height") or 720)
        scale = height / max(1, vh)
        pw, ph = max(2, int(vw * scale)), height
        cmd = [
            find_ffmpeg(), "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", f"color=c=black:s={pw}x{ph}:r=30",
            "-i", proj["video_path"],
            "-map", "0:v", "-map", "1:a",
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "30",
            "-c:a", "aac", "-b:a", "64k",
            "-shortest", "-movflags", "+faststart", str(out),
        ]
    else:
        cmd = [
            find_ffmpeg(), "-y", "-hide_banner", "-loglevel", "error",
            "-i", proj["video_path"],
            "-vf", f"scale=-2:'min({height},ih)'",
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "30",
            "-c:a", "aac", "-b:a", "64k",
            "-movflags", "+faststart", str(out),
        ]
    p = run_cmd(cmd, timeout=7200)
    if p.returncode != 0 or not out.exists():
        layout.pop("previewing", None)
        store.update_project(pid, layout=layout, _layout_replace=True)
        raise RuntimeError(f"预览转码失败：{(p.stderr or '')[-300:]}")
    if _abort_if_deleted(pid, pdir):
        raise RuntimeError("项目已删除")
    layout["preview_path"] = str(out)
    layout["preview_ready"] = True
    layout.pop("previewing", None)
    store.update_project(pid, layout=layout, _layout_replace=True)
    return {"path": str(out), "size": out.stat().st_size}


def mux_soft_subs(pid: str) -> Dict[str, Any]:
    """软字幕封装：不重编码，把字幕轨直接封进视频（mkv，秒级、无损）。

    播放器里可自由开关字幕，字幕组 / 需要保留原画质的人最常用这种方式。
    """
    proj = store.get_project(pid)
    if not proj:
        raise RuntimeError("项目不存在")
    if (proj.get("layout") or {}).get("audio_only"):
        raise RuntimeError("纯音频项目没有画面，请用「生成视频」")
    video = proj["video_path"]
    if not Path(video).exists():
        raise RuntimeError("源文件不在了（可能被移动或删除），请重新选择后再封装。")
    segs = store.get_segments(pid)
    if not segs:
        raise RuntimeError("还没有字幕，无法封装")
    pdir = project_dir(pid)
    srt = build_srt(segs, pdir / "soft.srt", bilingual=True)
    out = pdir / f"{safe_filename(Path(video).stem)}.{proj.get('dst_lang') or 'zh'}.soft.mkv"
    cmd = [
        find_ffmpeg(), "-y", "-hide_banner", "-loglevel", "error",
        "-i", video, "-i", str(srt),
        "-map", "0:v", "-map", "0:a?", "-map", "1",
        "-c", "copy", "-c:s", "srt",
        "-metadata:s:s:0", "title=字幕",
        str(out),
    ]
    run_cmd(cmd, timeout=7200, check=True)
    if _abort_if_deleted(pid, pdir):
        raise RuntimeError("项目已删除")
    # 单独存一个字段：别把「下载成片」指到软字幕 mkv 上（两个文件都可能要）
    lay = dict(proj.get("layout") or {})
    lay["mux_path"] = str(out)
    store.update_project(pid, layout=lay)
    return {"out_path": str(out), "size": out.stat().st_size}


def dub(pid: str, burn_subs: bool = True, keep_bg: bool = False) -> Dict[str, Any]:
    """AI 配音成片：译文合成语音替换原音轨；可选同时烧字幕、保留原声底噪。"""
    import wave

    import numpy as np

    from .tts import (download_tts_model, download_zipvoice, get_engine,
                      tts_ready, zipvoice_ready)

    proj = store.get_project(pid)
    if not proj:
        raise RuntimeError("项目不存在")
    video = proj["video_path"]
    _settings0 = load_settings()
    _tts0 = _settings0.get("tts") or {}
    kind = "zipvoice" if str(_tts0.get("kind") or "vits").lower() == "zipvoice" else "vits"
    _dst = str(proj.get("dst_lang") or "zh")
    if kind == "vits" and _dst not in ("zh", "zh-TW"):
        raise RuntimeError("VITS 本地配音只会中文：请把「翻译成」设成中文，"
                           "或在设置 → 配音里换「ZipVoice 声音克隆」（支持中/英）。")
    if kind == "zipvoice" and _dst not in ("zh", "zh-TW", "en"):
        raise RuntimeError("ZipVoice 声音克隆目前只支持中文/英文配音。")
    if not Path(video).exists():
        raise RuntimeError("源文件不在了（可能被移动或删除），请重新选择后再配音。")
    segs = store.get_segments(pid)
    lines = [(int(s["start_ms"]), int(s["end_ms"]), str(s.get("final") or "").strip())
             for s in segs if str(s.get("final") or "").strip()]
    if not lines:
        raise RuntimeError("还没有译文可配音，请先翻译。")
    pdir = project_dir(pid)

    settings = load_settings()
    tcfg = settings.get("tts") or {}
    ref_audio = str(tcfg.get("ref_audio") or "")
    ref_text = str(tcfg.get("ref_text") or "")
    if kind == "zipvoice":
        if not zipvoice_ready():
            download_zipvoice(lambda f, m: _progress(pid, 0.05 + f * 0.15, "下载声音克隆模型", m))
        if not ref_audio or not Path(ref_audio).exists():
            raise RuntimeError("声音克隆需要先在设置 → 配音里选一个参考音频（wav）")
    else:
        if not tts_ready():
            download_tts_model(lambda f, m: _progress(pid, 0.05 + f * 0.15, "下载配音模型", m))
    _check_cancel(pid)
    _progress(pid, 0.2, "加载配音模型")
    sid = max(0, min(799, int(tcfg.get("sid", 0) or 0)))
    base_speed = max(0.5, min(2.0, float(tcfg.get("speed", 1.0) or 1.0)))
    engine = get_engine(kind)
    sr = int(engine.sample_rate)
    _check_cancel(pid)

    # 音轨要覆盖整个视频/音频，不能只到最后一个字幕，否则 -shortest 会把结尾截掉
    total_ms = max(int(float(proj.get("duration") or 0) * 1000),
                   max(e for _, e, _ in lines) + 500)
    full = np.zeros(int(total_ms / 1000 * sr), dtype=np.float32)
    n = len(lines)
    for i, (st, en, txt) in enumerate(lines):
        _check_cancel(pid)
        _progress(pid, 0.2 + 0.7 * i / max(1, n), "配音", f"{i + 1}/{n}")
        try:
            audio = engine.synth(txt, sid=sid, speed=base_speed,
                                 ref_audio=ref_audio, ref_text=ref_text)
        except Exception:
            continue
        slot = int((en - st) / 1000 * sr)
        if slot > 0 and len(audio) > slot:
            # 语音比字幕时长长：自动提速重合成，尽量对齐而不是截断
            fit_speed = base_speed * len(audio) / slot
            try:
                audio = engine.synth(txt, sid=sid, speed=fit_speed,
                                     ref_audio=ref_audio, ref_text=ref_text)
            except Exception:
                pass
            if len(audio) > slot:
                audio = audio[:slot]
        start_i = int(st / 1000 * sr)
        if start_i < len(full):
            end_i = min(len(full), start_i + len(audio))
            full[start_i:end_i] = audio[:end_i - start_i]

    _progress(pid, 0.9, "合成音轨")
    wav_path = pdir / "dub.wav"
    pcm = np.clip(full, -1.0, 1.0)
    with wave.open(str(wav_path), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(sr)
        f.writeframes((pcm * 32767).astype(np.int16).tobytes())

    suffix = ".dub" + (".sub" if burn_subs else "") + (".bg" if keep_bg else "") + ".mp4"
    out = pdir / f"{safe_filename(Path(video).stem)}{suffix}"
    vw = int(proj.get("width") or 1280)
    vh = int(proj.get("height") or 720)
    sub_cfg = _sub_cfg_for(proj)
    ass_name = ""
    if burn_subs:
        segs = store.get_segments(pid)
        if segs:
            _dub_opts = _merged_opts(proj)
            build_ass(segs, pdir / "dub.ass", vw, vh, sub_cfg,
                      {"band_top": None,
                       "bilingual": bool(_dub_opts.get("bilingual", True)),
                       "cn_shift": (proj.get("layout") or {}).get("cn_shift", 0),
                       "latin": str(proj.get("dst_lang") or "zh") not in ("zh", "zh-TW", "ja", "ko")})
            ass_name = "dub.ass"
    audio_only = bool((proj.get("layout") or {}).get("audio_only"))
    cmd = [find_ffmpeg(), "-y", "-hide_banner", "-loglevel", "error"]
    if audio_only:
        cmd += ["-f", "lavfi", "-i", f"color=c=black:s={vw}x{vh}:r=30", "-i", str(wav_path)]
        vf = f"subtitles={ass_name}" if ass_name else None
        if vf:
            cmd += ["-vf", vf]
        cmd += ["-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-preset", "veryfast",
                "-crf", "20", "-c:a", "aac", "-b:a", "192k", "-shortest",
                "-af", "loudnorm=I=-16:TP=-1.5:LRA=11"]
    elif ass_name and keep_bg:
        filt = ("[0:v]subtitles=" + ass_name + "[v];"
                "[0:a]volume=0.18[bg];[1:a][bg]amix=inputs=2:duration=first[a]")
        cmd += ["-i", video, "-i", str(wav_path), "-filter_complex", filt,
                "-map", "[v]", "-map", "[a]"]
    elif ass_name:
        cmd += ["-i", video, "-i", str(wav_path),
                "-vf", f"subtitles={ass_name}", "-map", "0:v", "-map", "1:a",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                "-c:a", "aac", "-b:a", "192k", "-shortest",
                "-af", "loudnorm=I=-16:TP=-1.5:LRA=11"]
    elif keep_bg:
        filt = "[0:a]volume=0.18[bg];[1:a][bg]amix=inputs=2:duration=first[a]"
        cmd += ["-i", video, "-i", str(wav_path), "-filter_complex", filt,
                "-map", "0:v", "-map", "[a]",
                "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest"]
    else:
        cmd += ["-i", video, "-i", str(wav_path), "-map", "0:v", "-map", "1:a",
                "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest",
                "-af", "loudnorm=I=-16:TP=-1.5:LRA=11"]
    cmd += ["-movflags", "+faststart", "-f", "mp4", str(out)]
    run_cmd(cmd, cwd=str(pdir), timeout=7200, check=True)
    if _abort_if_deleted(pid, pdir):
        raise RuntimeError("项目已删除")
    lay = dict(proj.get("layout") or {})
    lay["dub_path"] = str(out)
    store.update_project(pid, layout=lay)
    return {"out_path": str(out), "size": out.stat().st_size}


def polish_batch(pid: str, ids: Optional[List[int]] = None, force: bool = False,
                 progress=None) -> Dict[str, Any]:
    """用 LLM 批量润色译文。默认跳过「已通过」的条目；force=True 时全部润色。"""
    proj = store.get_project(pid)
    if not proj:
        raise RuntimeError("项目不存在")
    segs = store.get_segments(pid)
    if ids is not None:
        idset = set(ids)
        segs = [s for s in segs if s["id"] in idset]
    if not force:
        segs = [s for s in segs if s["status"] != "approved"]
    items = [{"id": s["id"], "text": str(s.get("final") or "").strip()}
             for s in segs if str(s.get("final") or "").strip()]
    if not items:
        return {"updated": 0}
    settings = load_settings()
    tr = build_translator(dict(settings["translate"]))
    if not isinstance(tr, OpenAICompatTranslator):
        raise RuntimeError("润色只支持 OpenAI/Ollama 大模型接口")
    result = tr.refine(items, "polish", progress=progress)
    sub_cfg = _sub_cfg_for(proj)
    updated = 0
    for s in segs:
        t = (result.get(s["id"]) or "").strip()
        if t and t != str(s.get("final") or "").strip():
            flags = _flags(s, t, sub_cfg)
            store.update_segment(s["id"], final=t, mt=t, flags=flags)
            updated += 1
    return {"updated": updated}


def export_srt(pid: str, bilingual: bool = False) -> Path:
    proj = store.get_project(pid)
    segs = store.get_segments(pid)
    # 中英对照和仅译文不能写同一个文件，否则后导出的会把前一个覆盖掉
    suffix = f".{proj.get('dst_lang')}{'.bi' if bilingual else ''}.srt"
    out = project_dir(pid) / f"{safe_filename(proj['name'])}{suffix}"
    return build_srt(segs, out, bilingual=bilingual)


def export_xlsx(pid: str, path: Optional[Path] = None) -> Path:
    """导出翻译表（xlsx），供人工审核或外发。"""
    proj = store.get_project(pid)
    segs = store.get_segments(pid)
    pdir = project_dir(pid)
    path = path or (pdir / f"{safe_filename(proj['name'])}-翻译表.xlsx")
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter
    except Exception as exc:
        raise RuntimeError("缺少 openpyxl") from exc

    wb = Workbook()
    ws = wb.active
    ws.title = "翻译表"
    headers = ["#", "开始", "结束", "原文", "机器译文", "人工终稿", "状态", "标记", "备注"]
    ws.append(headers)
    head_fill = PatternFill("solid", fgColor="E8EEF9")
    for c in ws[1]:
        c.font = Font(bold=True)
        c.fill = head_fill
        c.alignment = Alignment(horizontal="center", vertical="center")
    for s in segs:
        ws.append([s["idx"] + 1,
                   round(s["start_ms"] / 1000, 2),
                   round(s["end_ms"] / 1000, 2),
                   s["source"], s["mt"], s["final"], s["status"], s["flags"], s["note"]])
    widths = [5, 8, 8, 46, 46, 46, 10, 10, 20]
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    # 起止时间写成数值（带两位小数格式），Excel 里才能排序/求和
    for r in range(2, len(segs) + 2):
        for col in (2, 3):
            cell = ws.cell(row=r, column=col)
            cell.number_format = "0.00"
    ws.freeze_panes = "A2"
    wb.save(path)
    return path
