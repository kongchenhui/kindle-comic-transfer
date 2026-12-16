"""查找随应用分发的二进制工具（7-Zip、MTP 助手）。

打包后这些文件与 sidecar 可执行文件（kindletool）位于同一目录：
  resources/sidecar/kindletool(.exe)
  resources/sidecar/kindlemtp(.exe)
  resources/sidecar/7zz / 7z.exe(+7z.dll)
开发时放在 sidecar/bin/ 下。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

def _is_file(path: Path) -> bool:
    if not path.is_file():
        return False
    if os.name == "nt":
        return True
    return os.access(path, os.X_OK)


def search_dirs() -> list[Path]:
    """按优先级列出可能存放自带二进制的目录。"""
    dirs: list[Path] = []
    env = os.environ.get("KINDLE_BIN_DIR")
    if env:
        dirs.append(Path(env))
    # 开发布局：sidecar/kindletool/tooling.py -> sidecar/bin
    dirs.append(Path(__file__).resolve().parent.parent / "bin")
    # 打包布局：PyInstaller 单文件程序所在目录（extraResources 的 sidecar/）
    dirs.append(Path(sys.executable).resolve().parent)

    out: list[Path] = []
    for d in dirs:
        try:
            resolved = d.resolve()
        except OSError:
            resolved = d
        if resolved not in out:
            out.append(resolved)
    return out


def find_binary(*names: str) -> str | None:
    """在自带目录里按名称找可执行文件，找不到再退回 PATH。"""
    for directory in search_dirs():
        for name in names:
            candidate = directory / name
            if _is_file(candidate):
                return str(candidate)
    for name in names:
        hit = shutil.which(name)
        if hit:
            return hit
    return None


def find_seven_zip() -> str | None:
    """返回可用的 7-Zip 命令行程序。

    优先用随应用分发的版本；开发环境允许退回系统安装的 7z/7zz。
    """
    override = os.environ.get("KINDLE_7Z")
    if override and Path(override).is_file():
        return override
    if os.name == "nt":
        names = ("7z.exe", "7za.exe", "7zz.exe")
    else:
        names = ("7zz", "7zzs", "7z")
    return find_binary(*names)


def find_mtp_helper() -> str | None:
    """返回 MTP 传输助手 kindlemtp(.exe)。"""
    override = os.environ.get("KINDLEMTP_HELPER")
    if override and Path(override).is_file():
        return override
    names = ("kindlemtp.exe",) if os.name == "nt" else ("kindlemtp",)
    return find_binary(*names)


def hidden_window_kwargs() -> dict:
    """Windows 下不弹出命令行窗口；其他平台不需要额外参数。"""
    if os.name == "nt":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    return {}
