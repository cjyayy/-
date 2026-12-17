# -*- coding: utf-8 -*-
"""说话人分离：谁在什么时候说话（sherpa-onnx 的 pyannote 分割 + 声纹聚类）。"""
from __future__ import annotations

import json
import ctypes
import os
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path
from typing import Callable, Dict, List, Optional

import numpy as np

from . import common
from .common import ensure_dir

def _diar_dir() -> Path:
    # 现算，方便测试/切换数据目录
    return Path(common.MODELS_DIR) / "diar"


_DIAR_DIR = None
_SEG_URL = ("https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-segmentation-models/"
            "sherpa-onnx-pyannote-segmentation-3-0.tar.bz2")
_EMB_URL = ("https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/"
            "3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx")
_SD = None


def ready() -> bool:
    d = _diar_dir()
    seg = d / "segmentation.onnx"
    emb = d / "embedding.onnx"
    # 0 字节/半截文件不能算 ready，否则取消下载后会误判为可用。
    return seg.exists() and seg.stat().st_size > 1_000_000 and \
        emb.exists() and emb.stat().st_size > 1_000_000


def download(progress: Optional[Callable[[float, str], None]] = None) -> Path:
    """下载分割模型（6MB）+ 声纹模型（38MB）。"""
    import tarfile
    import shutil

    from .asr_ext import _download_tar

    d = _diar_dir()
    ensure_dir(d)
    if ready():
        return d
    # 旧版本取消/崩溃可能留下 0 字节或半截文件；不能只看“文件存在”。
    for _name in ("segmentation.onnx", "embedding.onnx"):
        _f = d / _name
        if _f.exists() and _f.stat().st_size <= 1_000_000:
            try:
                _f.unlink()
            except OSError:
                pass
    if progress:
        progress(0.02, "下载说话人模型")
    if not (d / "segmentation.onnx").exists():
        tar = _download_tar(_SEG_URL, d, lambda f, m: progress and progress(0.02 + f * 0.2, m))
        with tarfile.open(tar, "r:bz2") as tf:
            tf.extractall(d, filter="data")
        tar.unlink(missing_ok=True)
        for f in list(d.rglob("model.onnx")):
            if f.parent != d:
                shutil.copy2(f, d / "segmentation.onnx")
        for sub in [p for p in d.iterdir() if p.is_dir()]:
            shutil.rmtree(sub, ignore_errors=True)
    if not (d / "embedding.onnx").exists():
        # _EMB_URL 是单个 .onnx 文件，不是 tar；以前用 _download_tar 会只留下
        # 一个 _dl.tar.bz2，embedding.onnx 永远不存在，说话人分离被静默禁用。
        from .asr import _fetch_file
        _fetch_file(_EMB_URL, d / "embedding.onnx",
                    progress=lambda f, m: progress and progress(0.25 + f * 0.7, m),
                    label="下载声纹模型")
    if progress:
        progress(1.0, "说话人模型就绪")
    if not ready():
        raise RuntimeError("说话人模型文件不完整，请重试下载")
    return d


def _engine(device: str = "cpu"):
    global _SD
    if _SD is None:
        import sherpa_onnx as so

        d = _diar_dir()
        seg = so.OfflineSpeakerSegmentationModelConfig()
        seg.pyannote.model = str(d / "segmentation.onnx")
        seg.num_threads = 2
        emb = so.SpeakerEmbeddingExtractorConfig()
        emb.model = str(d / "embedding.onnx")
        emb.num_threads = 2
        cl = so.lib._sherpa_onnx.FastClusteringConfig()
        cl.num_clusters = -1
        cl.threshold = 0.5
        cfg = so.OfflineSpeakerDiarizationConfig(segmentation=seg, embedding=emb, clustering=cl)
        _SD = so.OfflineSpeakerDiarization(cfg)
    return _SD


class DiarizeCancelled(Exception):
    pass


def _diarize_local(wav: str | Path) -> List[Dict[str, object]]:
    """返回 [{start, end, speaker}]，speaker 是 0 起的聚类编号。"""
    if not ready():
        return []
    with wave.open(str(wav), "rb") as f:
        sr = f.getframerate()
        nch = f.getnchannels()
        raw = f.readframes(f.getnframes())
    x = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if nch > 1:
        x = x.reshape(-1, nch).mean(axis=1)
    if len(x) < sr:
        return []
    out: List[Dict[str, object]] = []
    for s in _engine().process(x).sort_by_start_time():
        if float(s.end) - float(s.start) < 0.2:
            continue
        out.append({"start": round(float(s.start), 3), "end": round(float(s.end), 3),
                    "speaker": int(s.speaker)})
    return out


def _suspend(proc, suspend: bool) -> bool:
    try:
        if os.name != "nt":
            return False
        fn = getattr(ctypes.windll.ntdll,
                     "NtSuspendProcess" if suspend else "NtResumeProcess")
        return int(fn(ctypes.c_void_p(int(proc._handle)))) == 0
    except Exception:
        return False


def diarize(wav: str | Path, cancel: Optional[Callable[[], bool]] = None,
            pause: Optional[Callable[[], bool]] = None,
            wait: Optional[Callable[[], None]] = None) -> List[Dict[str, object]]:
    """在独立子进程里做说话人分离。

    sherpa-onnx 的分割推理会长时间占用 GIL；直接在当前进程调用会让
    WinForms/HTTP 线程抢不到 GIL，整个窗口表现为“未响应”。放在独立
    进程里运行，界面仍能响应和取消。
    """
    if os.environ.get("SUBSTUDIO_DIARIZE_WORKER") == "1" or not ready():
        return _diarize_local(wav)
    cache = Path(common.DATA_DIR) / "cache"
    ensure_dir(cache)
    fd, out = tempfile.mkstemp(prefix="diar-", suffix=".json", dir=str(cache))
    os.close(fd)
    err = out + ".err"
    errf = open(err, "wb")
    if getattr(sys, "frozen", False):
        cmd = [sys.executable, "--diarize-worker", str(wav), out]
    else:
        cmd = [sys.executable, str(Path(__file__).resolve().parent.parent / "main.py"),
               "--diarize-worker", str(wav), out]
    env = os.environ.copy()
    env["SUBSTUDIO_DIARIZE_WORKER"] = "1"
    proc = None
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=errf,
                                env=env,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        suspended = False
        while proc.poll() is None:
            if cancel and cancel():
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except Exception:
                    proc.kill()
                raise DiarizeCancelled()
            if pause and pause():
                if not suspended:
                    suspended = _suspend(proc, True)
                try:
                    if wait:
                        wait()
                finally:
                    if suspended:
                        _suspend(proc, False)
                        suspended = False
                continue
            time.sleep(0.25)
        errf.close()
        if proc.returncode != 0:
            msg = ""
            try:
                msg = Path(err).read_text(encoding="utf-8", errors="replace")[-800:]
            except Exception:
                pass
            raise RuntimeError("说话人分离子进程失败：" + (msg or str(proc.returncode)))
        return json.loads(Path(out).read_text(encoding="utf-8"))
    finally:
        try:
            if proc is not None and proc.poll() is None:
                proc.kill()
        except Exception:
            pass
        try:
            errf.close()
        except Exception:
            pass
        for p in (out, err):
            try:
                os.unlink(p)
            except OSError:
                pass


def label_for(start: float, end: float, turns: List[Dict[str, object]],
              names: Optional[Dict[int, str]] = None) -> str:
    """按重叠时长给一句话分配说话人；分配不到返回空串。"""
    best, best_overlap = None, 0.0
    for t in turns or []:
        overlap = min(float(end), float(t["end"])) - max(float(start), float(t["start"]))
        if overlap > best_overlap:
            best, best_overlap = int(t["speaker"]), overlap
    if best is None or best_overlap < 0.05:
        return ""
    if names:
        # JSON 落库后字典键会变成字符串 "1"，这里两种都兼容。
        if best in names:
            return str(names[best])
        if str(best) in names:
            return str(names[str(best)])
    return chr(ord("A") + best) if best < 26 else f"S{best}"


def name_map(turns: List[Dict[str, object]]) -> Dict[int, str]:
    """把聚类编号映射成 A/B/C…（按首次出现顺序，稳定）。"""
    order: Dict[int, str] = {}
    for t in sorted(turns or [], key=lambda x: float(x["start"])):
        sp = int(t["speaker"])
        if sp not in order:
            order[sp] = chr(ord("A") + len(order)) if len(order) < 26 else f"S{sp}"
    return order
