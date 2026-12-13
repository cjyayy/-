# -*- coding: utf-8 -*-
"""用 PyInstaller 打包成免安装的 Windows 程序。"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BUILD = Path(os.environ.get("SUBSTUDIO_BUILD", ROOT.parent / "_build"))
PYLIBS = BUILD / "pylibs"
DIST = Path(os.environ.get("SUBSTUDIO_DIST", ROOT / "dist"))
WORK = Path(os.environ.get("SUBSTUDIO_WORK", ROOT / "build"))


def ensure_ffmpeg() -> Path:
    """打包前确认 pylibs 里有 ffmpeg 可执行文件。

    踩过一次坑：pylibs/imageio_ffmpeg/binaries 里只剩 README，打出来的包
    没有 ffmpeg，用户任何处理都会失败。这里缺了就从常见位置补一份，补不到
    直接中止打包，避免再发一个残包。
    """
    binaries = PYLIBS / "imageio_ffmpeg" / "binaries"
    found = sorted(binaries.glob("ffmpeg*.exe")) if binaries.exists() else []
    if found:
        return found[0]
    candidates = [
        BUILD.parent / ".tools" / "py" / "imageio_ffmpeg" / "binaries",
        Path(r"D:\字幕工坊\_internal\imageio_ffmpeg\binaries"),
    ]
    for c in candidates:
        if c.exists():
            exe = sorted(c.glob("ffmpeg*.exe"))
            if exe:
                binaries.mkdir(parents=True, exist_ok=True)
                shutil.copy2(exe[0], binaries / exe[0].name)
                print(f"[build] 已从 {c} 补回 {exe[0].name}")
                return binaries / exe[0].name
    # CI / pip 安装时，ffmpeg 在 site-packages/imageio_ffmpeg 下，不在 _build/pylibs。
    try:
        import imageio_ffmpeg  # type: ignore
        candidates2 = []
        try:
            candidates2.append(Path(imageio_ffmpeg.get_ffmpeg_exe()).parent)
        except Exception:
            pass
        candidates2.append(Path(imageio_ffmpeg.__file__).resolve().parent / "binaries")
        for src in candidates2:
            if not src.exists():
                continue
            exe = sorted(src.glob("ffmpeg*.exe"))
            if exe:
                binaries.mkdir(parents=True, exist_ok=True)
                shutil.copy2(exe[0], binaries / exe[0].name)
                print(f"[build] 已从 site-packages 补回 {exe[0].name}")
                return binaries / exe[0].name
    except Exception:
        pass
    raise SystemExit(
        "打包中止：pylibs/imageio_ffmpeg/binaries 里没有 ffmpeg 可执行文件。"
        "请把 ffmpeg-win-x86_64-*.exe 放进去再打包（否则成片/识别都会失败）。")


def main() -> None:
    ensure_ffmpeg()
    sys.path.insert(0, str(PYLIBS))
    import PyInstaller.__main__ as pyi

    args = [
        str(ROOT / "main.py"),
        "--name", "SubStudio",
        "--distpath", str(DIST),
        "--workpath", str(WORK),
        "--specpath", str(WORK),
        "--noconfirm", "--clean",
        "--onedir",
        "--noconsole",
        "--paths", str(PYLIBS),
        "--paths", str(ROOT),
        "--add-data", f"{ROOT / 'web'}{os.pathsep}web",
        "--collect-all", "faster_whisper",
        "--collect-all", "ctranslate2",
        "--collect-all", "onnxruntime",
        "--collect-all", "av",
        "--collect-all", "tokenizers",
        "--collect-all", "huggingface_hub",
        "--collect-all", "imageio_ffmpeg",
        "--collect-all", "openpyxl",
        "--collect-all", "sherpa_onnx",
        "--collect-all", "pyaudiowpatch",
        "--collect-all", "opencc",
        "--collect-all", "webview",
        "--collect-all", "clr_loader",
        "--collect-all", "pythonnet",
        "--hidden-import", "webview.platforms.edgechromium",
        "--hidden-import", "app.ui_host",
        "--hidden-import", "tkinter",
        "--hidden-import", "tkinter.font",
        "--hidden-import", "tkinter.ttk",
        # 硬字幕 OCR（RapidOCR 自带 PP-OCR 模型）
        "--collect-all", "rapidocr_onnxruntime",
        "--collect-all", "cv2",
        "--collect-all", "PIL",
        "--collect-all", "pyclipper",
        "--collect-all", "shapely",
        "--collect-all", "yaml",
        "--collect-all", "tqdm",
        "--hidden-import", "app.ocr",
        "--hidden-import", "app.tray",
        "--hidden-import", "huggingface_hub",
        "--hidden-import", "openpyxl",
        "--exclude-module", "matplotlib",
        "--exclude-module", "scipy",
        "--exclude-module", "pandas",
        "--exclude-module", "IPython",
        "--exclude-module", "pytest",
    ]
    pyi.run(args)
    print("built ->", DIST / "SubStudio" / "SubStudio.exe")


if __name__ == "__main__":
    main()
