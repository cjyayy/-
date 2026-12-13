# -*- coding: utf-8 -*-
"""实时字幕：Windows WASAPI loopback 采集 + 分段识别 + 可选翻译。

只在单机版启用。团队版/多用户版不暴露这些接口。
"""
from __future__ import annotations

import math
import os
import queue
import tempfile
import threading
import time
import wave
import ctypes
from typing import Any, Dict, List, Optional

import numpy as np

from .common import DATA_DIR, load_settings
from . import store
from .asr import ASREngine, MODELS, is_ready
from .translate import build_translator, LANG_NAMES, to_traditional

SAMPLE_RATE = 16000
BLOCK_SECONDS = 0.02
SILENCE_SECONDS = 0.30
MIN_SPEECH_SECONDS = 0.55
MAX_SPEECH_SECONDS = 3.0
PRE_ROLL_SECONDS = 0.25


def _free_ram_gb() -> float:
    """Windows 可用物理内存（GB），用于在 mkl_malloc 之前给出可读的错误。"""
    if os.name != "nt":
        return 99.0
    try:
        class _MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]
        st = _MEMORYSTATUSEX()
        st.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
            return float(st.ullAvailPhys) / (1024 ** 3)
    except Exception:
        pass
    return 99.0

LANG_OPTIONS = [
    ("auto", "自动识别"), ("zh", "中文"), ("en", "英语"), ("ja", "日语"),
    ("ko", "韩语"), ("fr", "法语"), ("de", "德语"), ("es", "西班牙语"),
    ("ru", "俄语"), ("pt", "葡萄牙语"), ("it", "意大利语"), ("ar", "阿拉伯语"),
    ("th", "泰语"), ("vi", "越南语"),
]


def _resample(x: np.ndarray, src_rate: int) -> np.ndarray:
    if src_rate == SAMPLE_RATE or x.size == 0:
        return x.astype(np.float32, copy=False)
    n = max(1, int(round(x.size * SAMPLE_RATE / float(src_rate))))
    idx = np.linspace(0.0, float(x.size - 1), n, dtype=np.float32)
    return np.interp(idx, np.arange(x.size, dtype=np.float32), x).astype(np.float32)


def _write_wav(path: str, samples: np.ndarray) -> None:
    pcm = np.clip(samples, -1.0, 1.0)
    pcm = (pcm * 32767.0).astype("<i2")
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(pcm.tobytes())


class LiveManager:
    """单例实时字幕管理器。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._audio_q: "queue.Queue[Optional[np.ndarray]]" = queue.Queue(maxsize=6)
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._running = False
        self._status = "idle"
        self._message = "未开始"
        self._error = ""
        self._captions: List[Dict[str, Any]] = []
        self._next_id = 1
        self._cfg: Dict[str, Any] = {}
        self._stream = None
        self._pyaudio = None
        self._engine_key = ""
        self._asr_device = ""
        self._compute_type = ""
        self._worker_thread: Optional[threading.Thread] = None

    # ---------- 设备 ----------
    def devices(self, mode: str = "system") -> List[Dict[str, Any]]:
        """mode=system 返回播放设备回环；mode=microphone 返回麦克风输入。"""
        want_mic = str(mode or "system").lower() in ("mic", "microphone", "input")
        try:
            import pyaudiowpatch as pa
            p = pa.PyAudio()
            out = []
            try:
                if want_mic:
                    try:
                        default = p.get_default_input_device_info()
                    except Exception:
                        default = {}
                else:
                    default = p.get_default_wasapi_loopback()
                default_idx = int(default.get("index", -1))
            except Exception:
                default_idx = -1
            try:
                wasapi_hosts = set()
                if want_mic:
                    try:
                        for h in range(p.get_host_api_count()):
                            hinfo = p.get_host_api_info_by_index(h)
                            if "wasapi" in str(hinfo.get("name") or "").lower():
                                wasapi_hosts.add(int(hinfo.get("index")))
                    except Exception:
                        wasapi_hosts = set()
                for i in range(p.get_device_count()):
                    d = p.get_device_info_by_index(i)
                    if want_mic:
                        if int(d.get("maxInputChannels") or 0) <= 0:
                            continue
                        if d.get("isLoopbackDevice"):
                            continue
                        if wasapi_hosts and int(d.get("hostApi", -1)) not in wasapi_hosts:
                            continue
                    else:
                        if not d.get("isLoopbackDevice"):
                            continue
                    out.append({
                        "index": i,
                        "name": str(d.get("name") or (f"麦克风 {i}" if want_mic else f"Loopback {i}")),
                        "channels": int(d.get("maxInputChannels") or 1),
                        "rate": int(round(float(d.get("defaultSampleRate") or 48000))),
                        "default": i == default_idx,
                    })
            finally:
                p.terminate()
            return out
        except Exception as exc:
            kind = "麦克风" if want_mic else "系统声音"
            raise RuntimeError(f"无法读取{kind}设备：{exc}") from exc

    # ---------- 状态 ----------
    def state(self, after: int = 0) -> Dict[str, Any]:
        with self._lock:
            caps = [dict(c) for c in self._captions if int(c.get("id") or 0) > int(after or 0)]
            return {
                "ok": True,
                "running": self._running,
                "status": self._status,
                "message": self._message,
                "error": self._error,
                "captions": caps,
                "last_id": self._next_id - 1,
                "device": self._cfg.get("device_name", ""),
                "capture_mode": self._cfg.get("capture_mode", "system"),
                "mode": self._cfg.get("mode", "translate"),
                "source_lang": self._cfg.get("source_lang", "auto"),
                "target_lang": self._cfg.get("target_lang", "zh-CN"),
                "bilingual": bool(self._cfg.get("bilingual", True)),
                "engine": self._engine_key,
                "asr_device": self._asr_device,
                "compute_type": self._compute_type,
            }

    def _set(self, status: Optional[str] = None, message: Optional[str] = None,
             error: Optional[str] = None) -> None:
        with self._lock:
            if status is not None:
                self._status = status
            if message is not None:
                self._message = message
            if error is not None:
                self._error = error

    def _append(self, original: str, translated: str, lang: str) -> None:
        with self._lock:
            self._captions.append({
                "id": self._next_id,
                "time": time.strftime("%H:%M:%S"),
                "original": original,
                "translated": translated,
                "lang": lang,
            })
            self._next_id += 1
            if len(self._captions) > 300:
                self._captions = self._captions[-300:]

    # ---------- 控制 ----------
    def start(self, opts: Dict[str, Any]) -> Dict[str, Any]:
        # 上一次翻译线程可能还在跑（例如 Ollama 超时）；先彻底停掉，避免
        # 两个识别模型/两个翻译请求同时占内存，最后报 mkl_malloc。
        if self._thread is not None and self._thread.is_alive():
            if self._running:
                raise RuntimeError("实时字幕已经在运行")
            self.stop()
        if self._worker_thread is not None and self._worker_thread.is_alive():
            self.stop()
        with self._lock:
            if self._running:
                raise RuntimeError("实时字幕已经在运行")
            mode = str(opts.get("mode") or "translate")
            if mode not in ("translate", "transcribe"):
                raise ValueError("模式不正确")
            capture_mode = str(opts.get("capture_mode") or "system").lower()
            if capture_mode not in ("system", "microphone"):
                capture_mode = "system"
            target = str(opts.get("target_lang") or "zh-CN")
            if mode == "translate" and target in ("", "auto"):
                raise ValueError("翻译模式必须选择目标语言")
            bilingual = bool(opts.get("bilingual", True)) if mode == "translate" else False
            device_index = int(opts.get("device_index", -1))
            devices = self.devices(capture_mode)
            if not devices:
                raise RuntimeError("没有找到麦克风输入设备" if capture_mode == "microphone"
                                   else "没有找到系统声音回环设备")
            chosen = None
            for d in devices:
                if device_index >= 0 and d["index"] == device_index:
                    chosen = d
                    break
            if chosen is None:
                chosen = next((d for d in devices if d.get("default")), devices[0])
            settings = load_settings()
            live_cfg = settings.get("live") or {}
            live_asr = dict(live_cfg.get("asr") or {})
            asr_prompt = str(live_asr.get("prompt") or "").strip()
            asr_skill_id = str(live_asr.get("skill") or "").strip()
            if asr_skill_id:
                _sk = store.get_skill(asr_skill_id) or {}
                _sk_txt = str(_sk.get("content") or "").strip()
                if _sk_txt:
                    asr_prompt = "\n".join(x for x in (asr_prompt, _sk_txt) if x)
            kind = str(live_asr.get("engine") or "whisper")
            key = str(live_asr.get("model") or "large-v3-turbo")
            if kind == "auto":
                src_hint = str(opts.get("source_lang") or "auto").lower()
                if src_hint.startswith(("zh", "en")):
                    # 中/英优先用中文最准的 FireRedASR2；没装再退回 SenseVoice
                    from .asr_ext import ready as sherpa_ready
                    from .asr_sense import sense_ready
                    if sherpa_ready("fireredasr2"):
                        kind = "fireredasr2"
                    elif sense_ready():
                        kind = "sensevoice"
                    else:
                        kind = "whisper"
                elif src_hint == "auto":
                    # 源语言未知时用多语言 Whisper；要中文高质量请把源语言选“中文”
                    kind = "whisper"
                else:
                    from .asr_ext import ready as sherpa_ready
                    kind = "dolphin" if sherpa_ready("dolphin") else "whisper"
            device_pref = str(live_asr.get("device") or "auto")
            compute_pref = str(live_asr.get("compute_type") or "auto")
            try:
                segment_secs = max(2.0, min(10.0, float(live_asr.get("segment_secs") or MAX_SPEECH_SECONDS)))
            except Exception:
                segment_secs = MAX_SPEECH_SECONDS
            if kind == "whisper":
                if key not in MODELS:
                    key = "large-v3-turbo"
                if not is_ready(key):
                    raise RuntimeError(f"Whisper 模型 {key} 还没有下载，请先在设置 → 模型管理里下载")
            elif kind == "sensevoice":
                from .asr_sense import sense_ready
                if not sense_ready():
                    raise RuntimeError("SenseVoice 模型还没有下载")
            elif kind in ("fireredasr2", "dolphin"):
                from .asr_ext import ready as sherpa_ready
                if not sherpa_ready(kind):
                    raise RuntimeError(f"{kind} 模型还没有下载")
            elif kind in ("moss", "external"):
                runner = str(live_asr.get("moss_runner") or "").strip()
                model = str(live_asr.get("moss_model") or "").strip()
                if kind == "moss" and not runner:
                    try:
                        from . import moss_pack
                        managed = moss_pack.defaults()
                        runner = managed.get("moss_runner", "")
                        model = managed.get("moss_model", "")
                    except Exception:
                        pass
                if not runner:
                    raise RuntimeError("外部 ASR/MOSS 引擎未配置 runner，请在实时字幕配置里填写")
                from pathlib import Path as _Path
                if not _Path(runner).exists():
                    raise RuntimeError(f"外部 ASR/MOSS runner 不存在：{runner}")
                if kind == "moss" and model and not _Path(model).exists():
                    raise RuntimeError("MOSS 模型还没有下载，请先在设置 → 模型管理里下载")
            else:
                raise ValueError("不支持的实时识别方式")
            need_gb = 2.5 if kind != "whisper" else 1.2
            free_gb = _free_ram_gb()
            if free_gb < need_gb:
                raise RuntimeError(
                    f"可用内存不足（{free_gb:.1f}GB，至少需要约 {need_gb:.1f}GB）。"
                    "请先关闭 Ollama、浏览器标签页或其他占内存的程序后重试"
                    "（mkl_malloc 失败通常是内存被占满）。")
            self._cfg = {
                "device_index": chosen["index"],
                "device_name": chosen["name"],
                "device_rate": chosen["rate"],
                "device_channels": chosen["channels"],
                "capture_mode": capture_mode,
                "mode": mode,
                "source_lang": str(opts.get("source_lang") or "auto"),
                "target_lang": target,
                "bilingual": bilingual,
                "settings": settings,
                "engine_kind": kind,
                "model_key": key,
                "device_pref": device_pref,
                "compute_pref": compute_pref,
                "segment_secs": segment_secs,
                "asr_prompt": asr_prompt,
            }
            self._engine_key = f"{kind}:{key}" if kind == "whisper" else kind
            self._captions = []
            self._next_id = 1
            self._error = ""
            self._running = True
            self._status = "starting"
            self._message = ("正在准备音频和转写模型…" if mode == "transcribe"
                             else "正在准备音频和识别模型…")
            self._stop.clear()
            while True:
                try:
                    self._audio_q.get_nowait()
                except queue.Empty:
                    break
            self._thread = threading.Thread(target=self._run, name="live-caption", daemon=True)
            self._thread.start()
            try:
                from .overlay import launch as launch_overlay
                launch_overlay()
            except Exception:
                pass
            return self.state()

    def stop(self) -> Dict[str, Any]:
        self._stop.set()
        with self._lock:
            self._running = False
            self._status = "idle"
            self._message = "已停止"
        # 不要从主线程强关正在 read() 的 WASAPI 流：让采集线程自己退出并在
        # finally 里关闭，避免 PortAudio 在并发 close/read 时崩溃。
        try:
            self._audio_q.put_nowait(None)
        except queue.Full:
            pass
        th = self._thread
        if th and th.is_alive():
            th.join(timeout=3.0)
        wt = self._worker_thread
        if wt and wt.is_alive():
            wt.join(timeout=3.0)
        self._thread = None
        self._worker_thread = None
        with self._lock:
            self._running = False
            self._status = "idle"
            self._message = "已停止"
        return self.state()

    # ---------- 采集 ----------
    def _capture_loop(self, stream, rate: int, ch: int) -> None:
        frames = max(256, int(rate * BLOCK_SECONDS))
        max_sec = float(self._cfg.get("segment_secs") or MAX_SPEECH_SECONDS)
        speech: List[np.ndarray] = []
        pre: List[np.ndarray] = []
        speech_seconds = 0.0
        silence_seconds = 0.0
        in_speech = False
        pre_max = max(1, int(round(PRE_ROLL_SECONDS / BLOCK_SECONDS)))
        while not self._stop.is_set():
            try:
                data = stream.read(frames, exception_on_overflow=False)
            except Exception as exc:
                self._set(status="error", error=str(exc), message="麦克风采集中断" if self._cfg.get("capture_mode") == "microphone" else "系统声音采集中断")
                break
            if not data:
                continue
            a = np.frombuffer(data, dtype=np.float32)
            if a.size % ch:
                a = a[: a.size - (a.size % ch)]
            if a.size == 0:
                continue
            a = a.reshape(-1, ch).mean(axis=1)
            a = _resample(a, rate)
            block_sec = a.size / float(SAMPLE_RATE)
            rms = float(np.sqrt(np.mean(np.square(a))) if a.size else 0.0)
            # 回环信号通常是 0~1；低于约 -48dB 认为静音
            voiced = rms >= 0.004
            if voiced:
                if not in_speech:
                    in_speech = True
                    if pre:
                        speech.extend(pre)
                        speech_seconds += sum(x.size for x in pre) / SAMPLE_RATE
                    pre = []
                speech.append(a)
                speech_seconds += block_sec
                silence_seconds = 0.0
                if speech_seconds >= max_sec:
                    self._flush(speech)
                    speech, pre = [], []
                    speech_seconds = silence_seconds = 0.0
                    in_speech = False
            else:
                pre.append(a)
                pre = pre[-pre_max:]
                if in_speech:
                    speech.append(a)
                    speech_seconds += block_sec
                    silence_seconds += block_sec
                    if silence_seconds >= SILENCE_SECONDS and speech_seconds >= MIN_SPEECH_SECONDS:
                        self._flush(speech)
                        speech, pre = [], []
                        speech_seconds = silence_seconds = 0.0
                        in_speech = False
                    elif speech_seconds >= max_sec:
                        self._flush(speech)
                        speech, pre = [], []
                        speech_seconds = silence_seconds = 0.0
                        in_speech = False
            if len(speech) > 800:
                self._flush(speech)
                speech, pre = [], []
                speech_seconds = silence_seconds = 0.0
                in_speech = False

    def _flush(self, speech: List[np.ndarray]) -> None:
        if not speech:
            return
        audio = np.concatenate(speech).astype(np.float32)
        if audio.size < SAMPLE_RATE * MIN_SPEECH_SECONDS * 0.8:
            return
        try:
            self._audio_q.put_nowait(audio)
        except queue.Full:
            # 识别跟不上时丢最旧的段，避免延迟越积越大
            try:
                self._audio_q.get_nowait()
                self._audio_q.put_nowait(audio)
            except Exception:
                pass

    # ---------- 识别/翻译 ----------
    def _worker(self) -> None:
        settings = self._cfg.get("settings") or load_settings()
        key = str(self._cfg.get("model_key") or "large-v3-turbo")
        kind = str(self._cfg.get("engine_kind") or "whisper")
        self._set(status="loading", message="正在加载转写模型…" if self._cfg.get("mode") == "transcribe" else "正在加载识别模型…")
        if kind == "whisper":
            engine = ASREngine(key=key,
                               device=str(self._cfg.get("device_pref") or "auto"),
                               compute_type=str(self._cfg.get("compute_pref") or "auto"),
                               beam_size=1, vad_mode="off", recheck=False)
        elif kind == "sensevoice":
            from .asr_sense import SenseVoiceEngine
            engine = SenseVoiceEngine(device="cpu", use_itn=True)
        elif kind in ("moss", "external"):
            from .asr_moss import MossRunnerEngine
            engine = MossRunnerEngine(dict((settings.get("live") or {}).get("asr") or {}))
        else:
            from .asr_ext import SherpaEngine
            engine = SherpaEngine(kind, device="cpu")
        try:
            engine.load()
            self._asr_device = str(getattr(engine, "device", "") or "")
            self._compute_type = str(getattr(engine, "compute_type", "") or "")
            self._set(status="running",
                      message=f"模型已就绪（{self._asr_device or 'CPU'}），正在听{'麦克风' if self._cfg.get('capture_mode') == 'microphone' else '系统声音'}…")
        except Exception as exc:
            self._set(status="error", error=str(exc), message="识别模型加载失败")
            with self._lock:
                self._running = False
            return
        live_tr_cfg = dict((settings.get("live") or {}).get("translate") or {})
        if not live_tr_cfg:
            live_tr_cfg = dict(settings.get("translate") or {})
        tr_skill_id = str(live_tr_cfg.get("skill") or "").strip()
        if tr_skill_id:
            _sk = store.get_skill(tr_skill_id) or {}
            _sk_txt = str(_sk.get("content") or "").strip()
            if _sk_txt:
                live_tr_cfg["prompt"] = "\n".join(
                    x for x in (str(live_tr_cfg.get("prompt") or "").strip(), _sk_txt) if x)
        try:
            translator = build_translator(live_tr_cfg)
        except Exception:
            translator = None
        mode = str(self._cfg.get("mode") or "translate")
        src_sel = str(self._cfg.get("source_lang") or "auto")
        dst = str(self._cfg.get("target_lang") or "zh")
        bilingual = bool(self._cfg.get("bilingual", True))
        while not self._stop.is_set():
            try:
                item = self._audio_q.get(timeout=0.5)
            except queue.Empty:
                continue
            if item is None:
                break
            tmp = ""
            try:
                fd, tmp = tempfile.mkstemp(prefix="live-", suffix=".wav",
                                           dir=str(DATA_DIR / "cache"))
                import os
                os.close(fd)
                _write_wav(tmp, item)
                self._set(status="transcribing", message="转录中…" if mode == "transcribe" else "识别中…")
                result = engine.transcribe(tmp, language=("auto" if src_sel == "auto" else src_sel),
                                          initial_prompt=(self._cfg.get("asr_prompt") or None))
                texts = [str(s.get("text") or "").strip() for s in (result.get("segments") or [])]
                original = " ".join(t for t in texts if t).strip()
                lang = str(result.get("language") or ("" if src_sel == "auto" else src_sel) or "auto")
                if not original:
                    continue
                if self._stop.is_set():
                    break
                translated = ""
                tr_error = ""
                if mode == "translate":
                    if translator is None:
                        tr_error = "翻译器不可用，只显示原文"
                    else:
                        try:
                            self._set(status="translating", message="翻译中…")
                            tr_src = lang if lang and lang != "auto" else (src_sel if src_sel != "auto" else "auto")
                            if tr_src == "auto":
                                tr_src = "en"
                            items = [{"id": 1, "text": original}]
                            out = translator.translate(items, tr_src, dst)
                            if isinstance(out, dict):
                                translated = str(out.get(1) or "").strip()
                            elif out:
                                translated = str(out[0].get("text") or "").strip()
                            if not translated:
                                tr_error = "翻译结果为空，只显示原文"
                        except Exception as exc:
                            tr_error = f"翻译失败：{exc}"
                if dst.lower().startswith("zh-tw") and translated:
                    translated = to_traditional(translated)
                self._append(original, translated, lang)
                if self._stop.is_set():
                    break
                self._set(status="running",
                          message=("转录中，正在监听麦克风…" if mode == "transcribe" and self._cfg.get("capture_mode") == "microphone" else "转录中，正在监听系统声音…" if mode == "transcribe"
                                   else "正在监听麦克风…" if self._cfg.get("capture_mode") == "microphone" else "正在监听系统声音…"), error=tr_error)
            except Exception as exc:
                self._set(error=str(exc))
            finally:
                if tmp:
                    try:
                        import os
                        os.unlink(tmp)
                    except Exception:
                        pass
        try:
            engine.unload()
        except Exception:
            pass

    def _run(self) -> None:
        # 采集线程启动后，再启动识别 worker；两者共享队列。
        try:
            self._start_worker()
            import pyaudiowpatch as pa
            self._pyaudio = pa.PyAudio()
            rate = int(self._cfg["device_rate"])
            ch = max(1, int(self._cfg["device_channels"]))
            stream = self._pyaudio.open(
                format=pa.paFloat32,
                channels=ch,
                rate=rate,
                input=True,
                frames_per_buffer=max(256, int(rate * BLOCK_SECONDS)),
                input_device_index=int(self._cfg["device_index"]),
            )
            self._stream = stream
            self._set(status="capturing", message="正在监听麦克风…" if self._cfg.get("capture_mode") == "microphone" else "正在监听系统声音…")
            self._capture_loop(stream, rate, ch)
        except Exception as exc:
            self._set(status="error", error=str(exc), message="实时字幕启动失败")
            with self._lock:
                self._running = False
        finally:
            try:
                if self._stream is not None:
                    self._stream.stop_stream()
                    self._stream.close()
            except Exception:
                pass
            try:
                if self._pyaudio is not None:
                    self._pyaudio.terminate()
            except Exception:
                pass
            self._stream = None
            self._pyaudio = None
            try:
                self._audio_q.put_nowait(None)
            except queue.Full:
                pass

    def _start_worker(self) -> None:
        # worker 与采集同生命周期；放入独立线程
        wt = threading.Thread(target=self._worker, name="live-asr", daemon=True)
        wt.start()
        self._worker_thread = wt


LIVE = LiveManager()
