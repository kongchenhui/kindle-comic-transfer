# -*- mode: python ; coding: utf-8 -*-
"""把 sidecar 打成单文件可执行程序。

用法（在 sidecar/ 目录下，激活 venv 后）：
    pyinstaller kindletool.spec --noconfirm

产物：dist/kindletool，electron-builder 会把它放进 .app 的 Resources/sidecar/。
"""

from pathlib import Path

ROOT = Path(SPECPATH).resolve()

a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    binaries=[],
    # PyMuPDF 和 Pillow 的数据文件必须显式带上，否则运行时找不到编解码器
    datas=[],
    hiddenimports=[
        "pymupdf",
        "fitz",
        "PIL",
        "PIL.Image",
        "PIL.ImageDraw",
        "PIL.ImageFilter",
        "PIL.ImageOps",
        "PIL._imaging",
        "py7zr",
        "numpy",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # 测试与构建工具不进包
    excludes=["pytest", "PyInstaller", "tkinter", "matplotlib", "IPython"],
    noarchive=False,
    optimize=1,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="kindletool",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    # sidecar 走 stdin/stdout 的 JSON 行协议，需要控制台子系统（Windows 上由
    # Electron 用 windowsHide 隐藏窗口）。
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
