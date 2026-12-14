"""版面几何计算：把一页漫画放到设备画布上，并保证居中。

本模块只做纯几何计算，不碰图像数据，便于单元测试。
实际像素操作在 imaging.py。

三种适配模式：
  contain  等比缩放到画布内（不裁切），四周用背景色填充并居中
  fill     等比缩放到铺满画布，超出部分居中裁掉
  stretch  拉伸到画布（会变形，一般不用）

auto 模式下，内容宽高比与设备宽高比相差不到 threshold 时用 fill
（只裁掉极窄的一条，换来真正的全屏），否则用 contain。
"""

from __future__ import annotations

from dataclasses import dataclass, field

# 内容宽高比与设备宽高比的相对差在此阈值内时，自动裁切铺满。
# 1.5% 取自 KCC 的 AUTO_CROP_THRESHOLD。
AUTO_FILL_THRESHOLD = 0.015

# 宽高比超过此值视为横跨两页。
# 单页漫画的宽高比通常在 0.6-0.9（竖长），跨页是两页并排，约 1.2-1.6。
# 取 1.2 能覆盖大多数扫描件；KCC 用 1.8 是因为它只在「明显不是单页」时才拆，
# 但对已经合成的跨页图（常见于日漫扫图）1.8 会漏判。
DEFAULT_SPREAD_THRESHOLD = 1.2


@dataclass
class LayoutOptions:
    """影响版面计算的选项。"""

    mode: str = "auto"                 # auto | contain | fill | stretch
    # 源图小于画布时是否放大。漫画默认放大：扫描件裁掉白边后往往比设备
    # 分辨率小，不放大只占屏幕一半，读者要频繁缩放。
    upscale: bool = True
    auto_fill_threshold: float = AUTO_FILL_THRESHOLD
    margin_px: int = 0                 # 画布四周保留的安全边距（像素）
    # 横屏跨页处理：split 拆成两页，rotate 旋转 90 度，none 不处理
    spread_mode: str = "split"
    spread_threshold: float = DEFAULT_SPREAD_THRESHOLD
    rotate_right: bool = False         # 旋转方向（False = 逆时针，日漫常用）
    max_long_edge: int = 0             # 输出长边上限，0 表示不限制


@dataclass
class LayoutResult:
    """一页的版面结果。"""

    canvas_w: int
    canvas_h: int
    content_w: int
    content_h: int
    offset_x: int
    offset_y: int
    scale: float
    mode: str
    # 缩放前先从源图裁掉的区域 (left, top, right, bottom)，未裁切为 None
    crop_box: tuple[int, int, int, int] | None = None
    upscaled: bool = False
    notes: list[str] = field(default_factory=list)

    @property
    def is_centered(self) -> bool:
        """内容在画布上是否精确居中。"""
        return (
            self.offset_x == (self.canvas_w - self.content_w) // 2
            and self.offset_y == (self.canvas_h - self.content_h) // 2
        )

    def as_dict(self) -> dict:
        return {
            "canvas": [self.canvas_w, self.canvas_h],
            "content": [self.content_w, self.content_h],
            "offset": [self.offset_x, self.offset_y],
            "scale": round(self.scale, 4),
            "mode": self.mode,
            "crop_box": list(self.crop_box) if self.crop_box else None,
            "upscaled": self.upscaled,
            "notes": self.notes,
        }


def is_spread(width: int, height: int, threshold: float = DEFAULT_SPREAD_THRESHOLD) -> bool:
    """判断是否横跨两页的宽幅图。"""
    if width <= 0 or height <= 0:
        return False
    return width / height >= threshold


def effective_canvas(device_w: int, device_h: int, max_long_edge: int = 0) -> tuple[int, int]:
    """画布尺寸，必要时按长边上限等比缩小。"""
    if max_long_edge and max(device_w, device_h) > max_long_edge:
        scale = max_long_edge / max(device_w, device_h)
        return max(1, round(device_w * scale)), max(1, round(device_h * scale))
    return device_w, device_h


def compute_layout(
    src_w: int,
    src_h: int,
    device_w: int,
    device_h: int,
    opts: LayoutOptions | None = None,
) -> LayoutResult:
    """计算一页的版面。

    画布默认等于设备分辨率；内容等比缩放后精确居中。
    """
    opts = opts or LayoutOptions()
    if src_w <= 0 or src_h <= 0:
        raise ValueError(f"源图尺寸非法: {src_w}x{src_h}")
    if device_w <= 0 or device_h <= 0:
        raise ValueError(f"设备分辨率非法: {device_w}x{device_h}")

    canvas_w, canvas_h = effective_canvas(device_w, device_h, opts.max_long_edge)
    notes: list[str] = []
    if (canvas_w, canvas_h) != (device_w, device_h):
        notes.append(f"画布由 {device_w}x{device_h} 限制为 {canvas_w}x{canvas_h}")

    # 安全边距：内容只能放在画布内缩 margin 的区域内
    avail_w = max(1, canvas_w - 2 * opts.margin_px)
    avail_h = max(1, canvas_h - 2 * opts.margin_px)

    mode = opts.mode
    if mode == "auto":
        ratio_img = src_h / src_w
        ratio_dev = avail_h / avail_w
        rel = abs(ratio_img - ratio_dev) / ratio_dev
        mode = "fill" if rel < opts.auto_fill_threshold else "contain"
        if mode == "fill":
            notes.append(f"宽高比相差 {rel * 100:.2f}%，自动裁切铺满")

    if mode == "stretch":
        return LayoutResult(
            canvas_w=canvas_w,
            canvas_h=canvas_h,
            content_w=avail_w,
            content_h=avail_h,
            offset_x=opts.margin_px,
            offset_y=opts.margin_px,
            scale=avail_w / src_w,
            mode="stretch",
            notes=notes + ["拉伸模式会改变画面比例"],
        )

    if mode == "fill":
        # 铺满：按较大缩放比放大，再居中裁掉溢出部分
        scale = max(avail_w / src_w, avail_h / src_h)
        scaled_w = src_w * scale
        scaled_h = src_h * scale
        # 裁切框以源图像素表示，中心对齐
        crop_w = min(src_w, avail_w / scale)
        crop_h = min(src_h, avail_h / scale)
        left = (src_w - crop_w) / 2
        top = (src_h - crop_h) / 2
        crop_box = (
            int(round(left)),
            int(round(top)),
            int(round(left + crop_w)),
            int(round(top + crop_h)),
        )
        content_w = min(avail_w, round(scaled_w))
        content_h = min(avail_h, round(scaled_h))
        return LayoutResult(
            canvas_w=canvas_w,
            canvas_h=canvas_h,
            content_w=content_w,
            content_h=content_h,
            offset_x=opts.margin_px + (avail_w - content_w) // 2,
            offset_y=opts.margin_px + (avail_h - content_h) // 2,
            scale=scale,
            mode="fill",
            crop_box=crop_box,
            upscaled=scale > 1.0,
            notes=notes,
        )

    # contain：等比缩放，不裁切
    scale = min(avail_w / src_w, avail_h / src_h)
    upscaled = False
    if scale > 1.0 and not opts.upscale:
        scale = 1.0
        notes.append("源图小于画布，未放大（可开启放大）")
    else:
        upscaled = scale > 1.0

    content_w = max(1, round(src_w * scale))
    content_h = max(1, round(src_h * scale))
    # 防止四舍五入后超出可用区域
    content_w = min(content_w, avail_w)
    content_h = min(content_h, avail_h)

    return LayoutResult(
        canvas_w=canvas_w,
        canvas_h=canvas_h,
        content_w=content_w,
        content_h=content_h,
        offset_x=opts.margin_px + (avail_w - content_w) // 2,
        offset_y=opts.margin_px + (avail_h - content_h) // 2,
        scale=scale,
        mode="contain",
        upscaled=upscaled,
        notes=notes,
    )
