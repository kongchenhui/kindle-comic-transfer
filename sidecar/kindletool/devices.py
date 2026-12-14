"""Kindle 设备分辨率预设。

数据来源：KCC (Kindle Comic Converter) master 分支 kindlecomicconverter/image.py
的 ProfilesKindlePDOC 表，以及各机型官方规格页。分辨率指屏幕原生像素（竖屏）。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Device:
    """一台 Kindle 的显示参数。"""

    key: str
    name: str
    width: int          # 竖屏宽（短边）
    height: int         # 竖屏高（长边）
    color: bool = False  # 彩色墨水屏
    mtp: bool = False    # 2024+ 机型与 Scribe 走 MTP，macOS 不能直接挂载
    ppi: int = 300

    @property
    def aspect(self) -> float:
        """长边/短边。"""
        return self.height / self.width


DEVICES: dict[str, Device] = {
    "kpw6": Device("kpw6", "Kindle Paperwhite 6 (2026)", 1272, 1696, mtp=True),
    "colorsoft": Device("colorsoft", "Kindle Colorsoft", 1272, 1696, color=True, mtp=True),
    "kpw5": Device("kpw5", "Kindle Paperwhite 5 / Signature", 1236, 1648),
    "scribe12": Device("scribe12", "Kindle Scribe 1/2", 1860, 2480, mtp=True),
    "scribe3": Device("scribe3", "Kindle Scribe 3", 1986, 2648, mtp=True),
    "scribe_colorsoft": Device(
        "scribe_colorsoft", "Kindle Scribe Colorsoft", 1986, 2648, color=True, mtp=True
    ),
    "kv": Device("kv", "Kindle Voyage / Paperwhite 3/4", 1072, 1448),
    "k11": Device("k11", "Kindle 11 (2026)", 1072, 1448, mtp=True),
    "oasis": Device("oasis", "Kindle Oasis 2/3", 1264, 1680),
    "k810": Device("k810", "Kindle 8/10 入门款", 600, 800, ppi=167),
    "custom": Device("custom", "自定义分辨率", 0, 0),
}


def get_device(key: str, custom_width: int = 0, custom_height: int = 0) -> Device:
    """取设备预设；key 为 custom 时使用传入的宽高。"""
    if key == "custom":
        if custom_width <= 0 or custom_height <= 0:
            raise ValueError("自定义分辨率需要同时指定宽和高")
        return Device("custom", f"自定义 {custom_width}×{custom_height}", custom_width, custom_height)
    try:
        return DEVICES[key]
    except KeyError:
        raise ValueError(f"未知设备: {key}") from None


def list_devices() -> list[dict]:
    """给 GUI 用的设备列表。"""
    return [
        {
            "key": d.key,
            "name": d.name,
            "width": d.width,
            "height": d.height,
            "color": d.color,
            "mtp": d.mtp,
            "ppi": d.ppi,
        }
        for d in DEVICES.values()
        if d.key != "custom"
    ]
