"""自动裁切：去掉扫描白边和页码，让画面尽量占满屏幕。

裁切直接决定「居中」的效果——白边裁得越干净，内容能放得越大。

背景色判定、边缘噪声抑制、页码检测都是自行实现的启发式算法，
思路参考 KCC 的 page_number_crop_alg（ISC 许可），但代码与参数独立。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageFilter, ImageOps

# 背景判定：取四周边带像素的中位数，与纯白/纯黑比较
_BORDER_BAND = 0.02
# 边缘噪声带宽度（相对尺寸），带内的零星黑点不计入内容
_EDGE_NOISE = 0.02
_EDGE_INNER = 0.025
# 边缘带内「脏点」占比低于此值时，视为扫描噪点直接忽略
_NOISE_RATIO = 0.001

# 页码几何假设（相对整页尺寸）
_PN_MAX_W = 0.045      # 页码（含 1-3 位数字）最大宽度
_PN_MAX_H = 0.02       # 页码最大高度
_PN_MIN_W = 0.003
_PN_MIN_H = 0.006
_PN_WINDOW_H = 0.025   # 检查底部这么高的窗口
_PN_GAP_X = 0.01       # 数字之间的最大水平间距


@dataclass
class CropOptions:
    """裁切选项。"""

    crop_margins: bool = True        # 裁白边
    crop_page_numbers: bool = True   # 去页码
    power: float = 1.0               # 阈值力度，越大裁得越紧
    preserve: float = 0.0            # 裁切后回退保留的比例，0 表示裁到最紧
    # 单页最多裁掉的边距比例（按边长算，不是面积）。真实扫描页白边常占
    # 20%-30%，设太紧会把内容框 clamp 回去，反而裁不干净。
    max_crop_ratio: float = 0.5
    min_area_ratio: float = 0.0      # 裁切后面积占比低于此值则放弃裁切


@dataclass
class CropResult:
    """裁切结果。"""

    box: tuple[int, int, int, int]
    original: tuple[int, int]
    removed_ratio: float
    page_number_removed: bool
    reason: str = ""

    @property
    def width(self) -> int:
        return self.box[2] - self.box[0]

    @property
    def height(self) -> int:
        return self.box[3] - self.box[1]


def _threshold_from_power(power: float) -> int:
    """把 power（0-3）映射成灰度阈值。

    白底下，灰度 <= 阈值 的像素算「有内容」。阈值越高，浅灰也被算作内容，
    裁得越少；阈值越低，只有很暗的像素才算内容，裁得越紧。

    power 越大阈值越低，裁得越紧。范围 48-240：power=0 → 240（最保守），
    power=1 → 176，power=3 → 48（最激进）。扫描页纸色通常在 200-240，
    power=1 的 176 能干净地分开纸色与墨迹。
    """
    power = max(0.0, min(3.0, power))
    return int(240 - power * 64)


def detect_background(image: Image.Image) -> str:
    """判断页面背景是白底还是黑底，返回 'white' 或 'black'。"""
    small = image.convert("L")
    small = small.resize((64, 64), Image.Resampling.BILINEAR)
    arr = np.asarray(small, dtype=np.uint8)
    band = max(1, int(64 * _BORDER_BAND) + 1)
    border = np.concatenate(
        [arr[:band].ravel(), arr[-band:].ravel(), arr[:, :band].ravel(), arr[:, -band:].ravel()]
    )
    median = float(np.median(border))
    return "white" if median >= 128 else "black"


def _content_mask(gray: np.ndarray, threshold: int, background: str) -> np.ndarray:
    """内容掩码：True 表示有内容（墨迹）。"""
    if background == "white":
        return gray <= threshold
    return gray >= 255 - threshold


def _suppress_edge_noise(mask: np.ndarray) -> None:
    """原地清掉四周边带内的零星噪点。

    扫描页边缘常有孤立的黑点（纸边、装订线阴影），会把内容框撑大。
    规则：外侧 2% 带内若黑点占比极低则清空；内侧窄带内占比极低也清空。
    """
    h, w = mask.shape
    if int(0.02 * h) == int(0.025 * h) or int(0.02 * w) == int(0.025 * w):
        return  # 图太小，分不出内外带

    edge = int(_EDGE_NOISE * h), int(_EDGE_NOISE * w)
    inner_h, inner_w = int(_EDGE_INNER * h), int(_EDGE_INNER * w)

    bands = [
        ((0, 0, w, edge[0]), (edge[1], edge[0], w - edge[1], inner_h)),               # 上
        ((0, h - edge[0], w, h), (edge[1], h - inner_h, w - edge[1], h - edge[0])),   # 下
        ((0, 0, edge[1], h), (edge[1], edge[0], inner_w, h - edge[0])),               # 左
        ((w - edge[1], 0, w, h), (w - inner_w, edge[0], w - edge[1], h - edge[0])),   # 右
    ]

    for (ex0, ey0, ex1, ey1), (ix0, iy0, ix1, iy1) in bands:
        if ex1 <= ex0 or ey1 <= ey0 or ix1 <= ix0 or iy1 <= iy0:
            continue
        inner = mask[iy0:iy1, ix0:ix1]
        ratio = inner.mean() if inner.size else 0.0
        if ratio >= _NOISE_RATIO:
            continue  # 内侧有真实内容，不能动外侧
        mask[ey0:ey1, ex0:ex1] = False


def _bbox(mask: np.ndarray) -> tuple[int, int, int, int] | None:
    rows = np.flatnonzero(mask.any(axis=1))
    cols = np.flatnonzero(mask.any(axis=0))
    if rows.size == 0 or cols.size == 0:
        return None
    return int(cols[0]), int(rows[0]), int(cols[-1]) + 1, int(rows[-1]) + 1


def _find_page_number(mask: np.ndarray, bbox: tuple[int, int, int, int]) -> int | None:
    """在内容框底部找孤立的小字块，返回应裁掉的 y 坐标；找不到返回 None。

    页码位于主画面下方的留白里，所以要从内容框底边往上取窗口，而不是
    从整页底边——否则纯留白页底部根本没有墨迹，检测不到。

    判定条件（全部满足才裁）：
      1. 是底部窗口里最低的一段墨迹，且紧贴内容框底边；
      2. 宽度在页码范围内、高度在页码范围内；
      3. 同一水平高度上的内容块不超过 3 组（1-3 位数字）。
    """
    h, w = mask.shape
    _, _, _, bbox_bottom = bbox
    window_h = int(h * _PN_WINDOW_H)
    if window_h < 4 or bbox_bottom - window_h < 0:
        return None

    window = mask[bbox_bottom - window_h : bbox_bottom]
    if not window.any():
        return None

    # 按行找出连续的墨迹带
    row_has = window.any(axis=1)
    runs: list[tuple[int, int]] = []
    start = None
    for y, flag in enumerate(row_has):
        if flag and start is None:
            start = y
        elif not flag and start is not None:
            runs.append((start, y))
            start = None
    if start is not None:
        runs.append((start, len(row_has)))

    # 最低的一段
    lowest_start, lowest_end = runs[-1]
    # 它必须紧贴内容框底边
    if lowest_end != window_h:
        return None

    # 这一段的水平范围
    cols = np.flatnonzero(window[lowest_start:lowest_end].any(axis=0))
    if cols.size == 0:
        return None
    x0, x1 = int(cols[0]), int(cols[-1]) + 1
    block_w = x1 - x0
    block_h = lowest_end - lowest_start

    max_w, max_h = w * _PN_MAX_W, max(h * _PN_MAX_H, 3)
    min_w, min_h = w * _PN_MIN_W, h * _PN_MIN_H
    if not (min_w <= block_w <= max_w and min_h <= block_h <= max_h):
        return None

    # 同一高度范围内不能有太多内容块
    span = window[lowest_start:lowest_end]
    gap = int(w * _PN_GAP_X)
    occupied = np.flatnonzero(span.any(axis=0))
    groups = 1
    for i in range(1, occupied.size):
        if occupied[i] - occupied[i - 1] > gap:
            groups += 1
    if groups > 3:
        return None

    return bbox_bottom - window_h + lowest_start


def compute_crop(image: Image.Image, opts: CropOptions | None = None) -> CropResult:
    """计算裁切框。"""
    opts = opts or CropOptions()
    w, h = image.size
    original = (w, h)
    full = (0, 0, w, h)

    if not opts.crop_margins and not opts.crop_page_numbers:
        return CropResult(full, original, 0.0, False, "未启用裁切")

    gray_img = ImageOps.autocontrast(image.convert("L"), 1).filter(ImageFilter.BoxBlur(1))
    gray = np.asarray(gray_img, dtype=np.uint8)
    background = detect_background(image)
    threshold = _threshold_from_power(opts.power)
    mask = _content_mask(gray, threshold, background).copy()
    _suppress_edge_noise(mask)

    bbox = _bbox(mask)
    if bbox is None:
        return CropResult(full, original, 0.0, False, "整页无内容，放弃裁切")

    left, top, right, bottom = bbox
    page_number_removed = False

    if opts.crop_page_numbers:
        cut_y = _find_page_number(mask, bbox)
        if cut_y is not None and cut_y > top:
            page_number_removed = True
            # 重新在裁掉页码后的区域内求内容框
            sub = mask[:cut_y, :]
            sub_bbox = _bbox(sub)
            if sub_bbox:
                left, top, right, bottom = sub_bbox

    if right <= left or bottom <= top:
        return CropResult(full, original, 0.0, False, "内容框为空，放弃裁切")

    # 保留一点边距，避免贴着画面裁
    if opts.preserve > 0:
        pad_x = int((right - left) * opts.preserve)
        pad_y = int((bottom - top) * opts.preserve)
        left = max(0, left - pad_x)
        top = max(0, top - pad_y)
        right = min(w, right + pad_x)
        bottom = min(h, bottom + pad_y)

    # 单页最多裁掉 max_crop_ratio，超出则按比例回退
    removed_w = (left + (w - right)) / w
    removed_h = (top + (h - bottom)) / h
    if removed_w > opts.max_crop_ratio:
        keep = w * (1 - opts.max_crop_ratio)
        cx = (left + right) / 2
        left = int(max(0, round(cx - keep / 2)))
        right = int(min(w, left + keep))
    if removed_h > opts.max_crop_ratio:
        keep = h * (1 - opts.max_crop_ratio)
        cy = (top + bottom) / 2
        top = int(max(0, round(cy - keep / 2)))
        bottom = int(min(h, top + keep))

    area_ratio = ((right - left) * (bottom - top)) / (w * h)
    if area_ratio < opts.min_area_ratio:
        return CropResult(full, original, 0.0, False, f"裁切后面积占比 {area_ratio:.2%} 过小，放弃")

    removed = 1.0 - area_ratio
    reason = f"裁掉 {removed:.1%} 面积" + ("，含页码" if page_number_removed else "")
    return CropResult((left, top, right, bottom), original, removed, page_number_removed, reason)
