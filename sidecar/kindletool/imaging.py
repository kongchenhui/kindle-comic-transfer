"""图像处理流水线：裁切 → 跨页处理 → 画质优化 → 适配设备分辨率 → 居中合成。

输入一页图片，输出最终要写进电子书的页面图片。版面几何由 layout.py 计算。
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field

import numpy as np
from PIL import Image, ImageOps

from .crop import CropOptions, compute_crop
from .layout import LayoutOptions, LayoutResult, compute_layout, is_spread

Image.MAX_IMAGE_PIXELS = 400_000_000

# 墨水屏灰阶数（16 灰阶 = 4 bit）
GRAY_LEVELS = 16


@dataclass
class ProcessOptions:
    """一页的处理选项。"""

    device_w: int
    device_h: int
    layout: LayoutOptions = field(default_factory=LayoutOptions)
    crop: CropOptions = field(default_factory=CropOptions)

    # 画质优化
    grayscale: bool = True           # 黑白屏转灰阶
    quantize: int = 0                # 量化灰阶数，0 表示不量化
    autocontrast: bool = True        # 拉伸对比度
    autolevel: bool = False          # 把最暗像素压到纯黑
    gamma: float = 1.0               # 伽马校正，>1 提亮中间调
    sharpen: bool = False            # 缩放后锐化

    # 输出
    jpeg_quality: int = 85
    keep_color: bool = False         # 彩色屏保留彩色
    output_format: str = "JPEG"      # JPEG | PNG

    def __post_init__(self) -> None:
        if self.device_w <= 0 or self.device_h <= 0:
            raise ValueError(f"设备分辨率非法: {self.device_w}x{self.device_h}")


@dataclass
class PageResult:
    """一页的处理结果。"""

    index: int
    source: str
    data: bytes
    width: int
    height: int
    format: str
    layout: LayoutResult
    spread: bool = False
    crop_reason: str = ""
    rotated: bool = False
    part: int = 0        # 跨页拆分后的第几半，0 表示未拆分
    parts_total: int = 1


def _apply_gamma(image: Image.Image, gamma: float) -> Image.Image:
    """伽马校正。gamma > 1 提亮中间调（Kindle 漫画渲染偏暗时用）。"""
    if abs(gamma - 1.0) < 1e-3:
        return image
    lut = np.array(
        [int(round(255 * ((i / 255) ** (1.0 / gamma)))) for i in range(256)], dtype=np.uint8
    )
    if image.mode == "L":
        return Image.fromarray(lut[np.asarray(image)], "L")
    if image.mode in ("RGB", "RGBA"):
        arr = np.asarray(image)
        out = lut[arr[..., :3]]
        if arr.shape[-1] == 4:
            out = np.dstack([out, arr[..., 3:]])
        return Image.fromarray(out, image.mode)
    return image


def _autolevel(image: Image.Image) -> Image.Image:
    """把最常见的暗像素值压成纯黑，修掉发灰的黑位。"""
    gray = image.convert("L")
    hist = gray.histogram()
    # 找最暗的非零峰值
    dark = next((v for v, c in enumerate(hist) if c > 0 and v < 200), None)
    if dark is None or dark < 8:
        return image
    lut = np.zeros(256, dtype=np.uint8)
    for i in range(256):
        lut[i] = int(round(255 * max(0, (i - dark)) / (255 - dark)))
    if image.mode == "L":
        return Image.fromarray(lut[np.asarray(image)], "L")
    arr = np.asarray(image)
    out = lut[arr[..., :3]]
    if arr.shape[-1] == 4:
        out = np.dstack([out, arr[..., 3:]])
    return Image.fromarray(out, image.mode)


def _quantize_gray(image: Image.Image, levels: int) -> Image.Image:
    """量化到指定灰阶数，模拟墨水屏的有限灰阶。"""
    if levels <= 1 or image.mode != "L":
        return image
    step = 255 / (levels - 1)
    lut = np.array([int(round(round(i / step) * step)) for i in range(256)], dtype=np.uint8)
    return Image.fromarray(lut[np.asarray(image)], "L")


def _resample_for(scale: float) -> Image.Resampling:
    """放大用 BICUBIC，缩小用 LANCZOS。"""
    return Image.Resampling.BICUBIC if scale > 1.0 else Image.Resampling.LANCZOS


def split_spread(image: Image.Image, right_to_left: bool = True) -> list[Image.Image]:
    """把跨页拆成左右两半。

    right_to_left=True（日漫）：右半先读，作为第一页。
    """
    w, h = image.size
    half = w // 2
    right = image.crop((half, 0, w, h))
    left = image.crop((0, 0, half, h))
    return [right, left] if right_to_left else [left, right]


def rotate_spread(image: Image.Image, right: bool = False) -> Image.Image:
    """把跨页旋转 90 度竖起来。"""
    return image.rotate(-90 if right else 90, Image.Resampling.BICUBIC, expand=True)


def optimize_quality(image: Image.Image, opts: ProcessOptions) -> Image.Image:
    """画质优化：灰阶化、对比度、黑位、伽马、量化。"""
    if opts.grayscale and not opts.keep_color and image.mode not in ("L", "LA"):
        image = image.convert("L")
    elif image.mode in ("P", "CMYK", "I;16", "I"):
        image = image.convert("RGB")

    if opts.autocontrast:
        image = ImageOps.autocontrast(image, cutoff=0.5)
    if opts.autolevel:
        image = _autolevel(image)
    if abs(opts.gamma - 1.0) > 1e-3:
        image = _apply_gamma(image, opts.gamma)
    if opts.quantize and image.mode == "L":
        image = _quantize_gray(image, opts.quantize)
    return image


def compose_page(image: Image.Image, layout: LayoutResult, fill: tuple[int, ...]) -> Image.Image:
    """把内容按版面结果合成到画布上，内容居中，四周填背景色。"""
    if layout.crop_box:
        image = image.crop(layout.crop_box)

    if (image.size[0], image.size[1]) != (layout.content_w, layout.content_h):
        image = image.resize(
            (layout.content_w, layout.content_h), _resample_for(layout.scale)
        )

    background = Image.new(
        "L" if image.mode == "L" else "RGB",
        (layout.canvas_w, layout.canvas_h),
        fill if image.mode != "L" else fill[0],
    )
    background.paste(image, (layout.offset_x, layout.offset_y))
    return background


def encode_page(image: Image.Image, opts: ProcessOptions) -> tuple[bytes, str]:
    """编码成最终字节。"""
    fmt = opts.output_format.upper()
    buf = io.BytesIO()
    if fmt == "JPEG":
        if image.mode not in ("L", "RGB"):
            image = image.convert("RGB")
        image.save(buf, "JPEG", quality=opts.jpeg_quality, optimize=True, progressive=False)
        return buf.getvalue(), "JPEG"
    if fmt == "PNG":
        image.save(buf, "PNG", optimize=True)
        return buf.getvalue(), "PNG"
    raise ValueError(f"不支持的输出格式: {opts.output_format}")


def process_page(
    source: str,
    data: bytes,
    index: int,
    opts: ProcessOptions,
    right_to_left: bool = True,
) -> list[PageResult]:
    """处理一页，返回一个或多个结果（跨页拆分时返回两页）。"""
    image = Image.open(io.BytesIO(data))
    image.load()

    # 跨页检测在裁切之前：裁切会改变宽高比，可能误判
    spread = is_spread(image.size[0], image.size[1], opts.layout.spread_threshold)
    spread_mode = opts.layout.spread_mode

    results: list[PageResult] = []
    parts: list[tuple[Image.Image, int, int, bool]] = []  # (图, part序号, 总数, 是否旋转)

    if spread and spread_mode == "split":
        halves = split_spread(image, right_to_left)
        for i, half in enumerate(halves):
            parts.append((half, i + 1, 2, False))
    elif spread and spread_mode == "rotate":
        parts.append((rotate_spread(image, opts.layout.rotate_right), 1, 1, True))
    else:
        parts.append((image, 0, 1, False))

    for part_img, part_no, total, rotated in parts:
        crop = compute_crop(part_img, opts.crop)
        cropped = part_img.crop(crop.box) if crop.box != (0, 0, *part_img.size) else part_img

        optimized = optimize_quality(cropped, opts)

        layout = compute_layout(
            optimized.size[0],
            optimized.size[1],
            opts.device_w,
            opts.device_h,
            opts.layout,
        )

        fill = (255, 255, 255) if optimized.mode == "L" else (255, 255, 255)
        composed = compose_page(optimized, layout, fill)

        if opts.sharpen:
            from PIL import ImageFilter

            composed = composed.filter(ImageFilter.UnsharpMask(radius=1, percent=60, threshold=2))

        encoded, fmt = encode_page(composed, opts)
        results.append(
            PageResult(
                index=index,
                source=source,
                data=encoded,
                width=composed.size[0],
                height=composed.size[1],
                format=fmt,
                layout=layout,
                spread=spread,
                crop_reason=crop.reason,
                rotated=rotated,
                part=part_no,
                parts_total=total,
            )
        )

    return results
