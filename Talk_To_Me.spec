# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller recipe for Talk To Me.

Important: dashscope is imported lazily inside voice_core.py.  A plain
PyInstaller build does not see it and the packaged app goes silent.  collect_all
below is what keeps Qwen ASR / TTS inside the exe.
"""

from PyInstaller.utils.hooks import collect_all, collect_dynamic_libs

datas = [
    ("app_ui", "app_ui"),
    ("assets", "assets"),
]
binaries = []
hiddenimports = [
    "clr",
    "pythonnet",
    "clr_loader",
    "pyaudio",
    "websockets",
    "webview.platforms.edgechromium",
    "webview.platforms.winforms",
]

for package in ("dashscope", "webview", "pythonnet"):
    pkg_datas, pkg_binaries, pkg_hidden = collect_all(package)
    datas += pkg_datas
    binaries += pkg_binaries
    hiddenimports += pkg_hidden

binaries += collect_dynamic_libs("pyaudio")

a = Analysis(
    ["desktop_app.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "numpy", "pandas", "IPython", "pytest"],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Talk_To_Me",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon="assets/coco.ico",
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="Talk_To_Me",
)
