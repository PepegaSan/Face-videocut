# -*- mode: python ; coding: utf-8 -*-
# PyInstaller — single EXE (one-file). If MediaPipe/OpenCV DLLs are missing at
# runtime, switch to a onedir COLLECT build or extend `binaries` / `datas` here.

import os

from PyInstaller.utils.hooks import collect_all, collect_dynamic_libs

block_cipher = None
_spec_dir = os.path.dirname(os.path.abspath(SPEC))

datas = []
binaries = []
hiddenimports = [
    "cvzone",
    "cvzone.FaceDetectionModule",
    "mediapipe",
    "customtkinter",
    "tkinterdnd2",
]

for pkg in ("mediapipe", "customtkinter", "cvzone", "tkinterdnd2"):
    try:
        tmp_d, tmp_b, tmp_h = collect_all(pkg)
        datas += tmp_d
        binaries += tmp_b
        hiddenimports += tmp_h
    except Exception:
        pass

binaries += collect_dynamic_libs("cv2")

a = Analysis(
    [os.path.join(_spec_dir, "app.py")],
    pathex=[_spec_dir],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="FaceSceneCut",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
