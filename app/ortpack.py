"""GPU 加速包（只给「无痕擦除」用）。

默认打包的是 CPU 版 onnxruntime；有 NVIDIA 显卡时，下这个包换成 GPU 版，
LaMa 单帧从 ~1.8 秒降到 ~0.2 秒。包里是官方 wheel，不是自建服务器：

    onnxruntime-gpu         → data/runtime/ort-gpu/onnxruntime/
    nvidia-cufft-cu12       → data/runtime/cuda/*.dll   （ORT 的 CUDA 提供程序依赖 cuFFT）
    nvidia-cuda-runtime-cu12→ data/runtime/cuda/*.dll   （cudart）

cuBLAS / cuDNN 由原来的「显卡加速包」（gpupack）提供，这里不重复下。
"""
from __future__ import annotations

import os
import re
import threading
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from .common import DATA_DIR, RUNTIME_DIR, ensure_dir

MIRRORS = [
    "https://mirrors.aliyun.com/pypi/simple/{pkg}/",
    "https://mirrors.huaweicloud.com/repository/pypi/simple/{pkg}/",
    "https://pypi.org/simple/{pkg}/",
]
ORT_DIR = DATA_DIR / "runtime" / "ort-gpu"
# 固定用 1.25.x：它对应 CUDA 12 + cuDNN 9（1.32 开始要求 CUDA 13，装了会起不来）
ORT_VERSION = "1.25.1"
WHEEL_DIR = DATA_DIR / "cache" / "wheels"

# (包名, 是否要 cp312/win_amd64 专用轮子, 解压目标)
PACKAGES: Tuple[Tuple[str, str], ...] = (
    ("onnxruntime-gpu", "ort"),
    ("nvidia-cufft-cu12", "dll"),
    ("nvidia-cuda-runtime-cu12", "dll"),
)

JOB: Dict[str, Any] = {"running": False, "progress": 0.0, "message": "",
                       "error": "", "done": False}
_lock = threading.Lock()


def _dlls_ok() -> bool:
    """这个包自己负责的 DLL：cuFFT + cudart（cuBLAS/cuDNN 由 gpupack 提供）。"""
    try:
        names = {f.name.lower() for f in RUNTIME_DIR.glob("*.dll")}
    except OSError:
        return False
    return "cufft64_11.dll" in names and "cudart64_12.dll" in names


def runtime_ready() -> bool:
    """cuBLAS / cuDNN 有没有（没有的话 CUDA 还是起不来，会自动退回 CPU）。"""
    try:
        from .gpupack import _ready as gpupack_ready
        return bool(gpupack_ready())
    except Exception:
        return False


def ready() -> bool:
    capi = ORT_DIR / "onnxruntime" / "capi"
    try:
        if not (capi / "onnxruntime_providers_cuda.dll").exists():
            return False
    except OSError:
        return False
    return _dlls_ok()


def status() -> Dict[str, Any]:
    from .gpupack import _has_nvidia

    return {"gpu": _has_nvidia(), "ready": ready(), "runtime": runtime_ready(),
            "size_mb": 405 + (0 if runtime_ready() else 1200),
            "dir": str(ORT_DIR), **JOB}


def _pick_wheel(pkg: str, need_win: bool, version: str = "") -> str:
    """从镜像的 simple 页面挑一个最新的 wheel 链接。"""
    last_err: Optional[Exception] = None
    for tpl in MIRRORS:
        try:
            url = tpl.format(pkg=pkg)
            html = urllib.request.urlopen(url, timeout=40).read().decode("utf-8", "replace")
            # 兼容相对链接（aliyun/huawei）和绝对链接（pypi.org/files.pythonhosted.org）
            links = re.findall(r'href="([^"]+\.whl[^"]*)"', html)
            if need_win:
                links = [l for l in links if "cp312-cp312-win_amd64" in l]
            if version:
                exact = [l for l in links if "-" + version + "-" in l]
                if not exact:
                    raise RuntimeError(f"镜像里没有固定版本 {version} 的 wheel")
                links = exact
            else:
                # nvidia-* 是 py3-none-win_amd64；别选到 manylinux 的包
                links = [l for l in links if "win_amd64" in l]
            if not links:
                raise RuntimeError("镜像里没有合适的 wheel")

            def ver(link: str) -> Tuple[int, ...]:
                m = re.search(r"-(\d+(?:\.\d+)+)-", link)
                return tuple(int(x) for x in m.group(1).split(".")) if m else (0,)

            best = max(links, key=ver)
            return urllib.parse.urljoin(url, best.split("#")[0])
        except Exception as exc:      # noqa: BLE001
            last_err = exc
            continue
    raise RuntimeError(f"找不到 {pkg} 的下载地址：{last_err}")


def _fetch(url: str, dest: Path, progress=None, base: float = 0.0, span: float = 1.0,
           label: str = "") -> None:
    from .asr import _fetch_file

    def _p(f: float, m: str) -> None:
        if progress:
            progress(base + span * float(f), m)

    _fetch_file(url, dest, progress=_p, label=label)


def _extract(whl: Path, kind: str) -> None:
    with zipfile.ZipFile(whl) as z:
        if kind == "ort":
            root = ORT_DIR
            ensure_dir(root)
            for name in z.namelist():
                if not name.startswith("onnxruntime/"):
                    continue
                # 这些子包用不到，跳过省空间
                if name.startswith(("onnxruntime/transformers/", "onnxruntime/tools/",
                                    "onnxruntime/datasets/", "onnxruntime/quantization/",
                                    "onnxruntime/backend/", "onnxruntime/test")):
                    continue
                if name.endswith("/"):
                    ensure_dir(root / name)
                    continue
                dest = root / name
                ensure_dir(dest.parent)
                with z.open(name) as src, open(dest, "wb") as out:
                    out.write(src.read())
        else:
            ensure_dir(RUNTIME_DIR)
            for name in z.namelist():
                if name.lower().endswith(".dll"):
                    dest = RUNTIME_DIR / Path(name).name
                    with z.open(name) as src, open(dest, "wb") as out:
                        out.write(src.read())


def download(progress=None) -> bool:
    """下载并解压三个 wheel。返回是否成功。"""
    ensure_dir(WHEEL_DIR)
    total = len(PACKAGES)
    for i, (pkg, kind) in enumerate(PACKAGES):
        whl = WHEEL_DIR / f"{pkg}.whl"
        if not whl.exists() or whl.stat().st_size < 1_000_000:
            is_ort = pkg == "onnxruntime-gpu"
            url = _pick_wheel(pkg, need_win=is_ort,
                              version=ORT_VERSION if is_ort else "")
            fname = url.split("/")[-1]
            whl = WHEEL_DIR / fname
            if progress:
                progress(i / total, f"下载 {pkg}（{i + 1}/{total}）")
            _fetch(url, whl, progress=progress, base=i / total, span=1.0 / total, label=pkg)
        if progress:
            progress((i + 0.5) / total, f"解压 {pkg}")
        _extract(whl, kind)
    return ready()


def start_download_job() -> bool:
    if JOB.get("running"):
        return False
    if ready():
        JOB.update(running=False, done=True, progress=1.0, message="已就绪", error="")
        return False

    def _run():
        JOB.update(running=True, done=False, progress=0.0, message="准备下载", error="")
        try:
            ok = download(lambda f, m: JOB.update(progress=f, message=m))
            if ok:
                JOB.update(running=False, done=True, progress=1.0, message="完成，重启软件后生效")
                try:
                    from . import inpaint
                    inpaint.reset_session()
                except Exception:
                    pass
            else:
                JOB.update(running=False, error="解压后仍缺少文件", message="失败")
        except Exception as exc:      # noqa: BLE001
            JOB.update(running=False, error=str(exc), message="下载失败")

    threading.Thread(target=_run, daemon=True).start()
    return True
