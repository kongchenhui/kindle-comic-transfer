"""裁切：白边、页码、黑底、误判防护。"""

from __future__ import annotations

import io

import pytest
from PIL import Image

from kindletool.crop import CropOptions, compute_crop, detect_background

from .conftest import make_page


def test_detects_white_background():
    assert detect_background(make_page()) == "white"


def test_detects_black_background():
    assert detect_background(make_page(black_background=True)) == "black"


def test_crops_white_margins():
    image = make_page(1200, 1700, margin=150, page_number=False)
    result = compute_crop(image, CropOptions())
    left, top, right, bottom = result.box
    # 边框线在 150 处（线宽 8），裁切框应贴近它
    assert 140 <= left <= 160
    assert 140 <= top <= 160
    assert 1040 <= right <= 1060
    assert 1540 <= bottom <= 1560
    assert result.removed_ratio > 0.2


def test_removes_page_number():
    """画面下方的页码应被裁掉。"""
    with_pn = make_page(1200, 1700, number=6, margin=100, page_number=True)
    without = make_page(1200, 1700, number=6, margin=100, page_number=False)

    r_with = compute_crop(with_pn, CropOptions())
    r_without = compute_crop(without, CropOptions())

    assert r_with.page_number_removed
    assert not r_without.page_number_removed
    # 裁掉页码后，底边应与无页码版本基本一致
    assert abs(r_with.box[3] - r_without.box[3]) <= 12


def test_does_not_crop_number_inside_panel():
    """画面内部的数字不是页码，不能裁。"""
    image = Image.new("L", (1200, 1700), 255)
    from PIL import ImageDraw, ImageFont

    draw = ImageDraw.Draw(image)
    draw.rectangle([100, 100, 1100, 1620], outline=0, width=8)
    try:
        font = ImageFont.truetype("/System/Library/Fonts/Supplemental/Arial.ttf", 34)
    except OSError:
        font = None
    draw.text((560, 1560), "42", fill=0, font=font)

    result = compute_crop(image, CropOptions())
    assert not result.page_number_removed
    # 底边应保留到画面边缘
    assert result.box[3] > 1600


def test_black_background_crops_dark_margins():
    image = make_page(1000, 1400, margin=100, black_background=True, page_number=False)
    result = compute_crop(image, CropOptions())
    assert result.removed_ratio > 0.15
    left, top, right, bottom = result.box
    assert left >= 90 and top >= 90


def test_no_crop_when_disabled():
    image = make_page()
    result = compute_crop(image, CropOptions(crop_margins=False, crop_page_numbers=False))
    assert result.box == (0, 0, *image.size)
    assert result.removed_ratio == 0.0


def test_blank_page_is_not_cropped():
    """纯白页没有内容，放弃裁切。"""
    image = Image.new("L", (1000, 1400), 255)
    result = compute_crop(image, CropOptions())
    assert result.box == (0, 0, 1000, 1400)
    assert result.removed_ratio == 0.0


def test_full_bleed_image_is_untouched():
    """画面铺满整页时不应裁掉任何东西。"""
    image = Image.new("L", (1000, 1400), 255)
    from PIL import ImageDraw

    draw = ImageDraw.Draw(image)
    draw.rectangle([2, 2, 997, 1397], fill=0)

    result = compute_crop(image, CropOptions())
    removed = result.removed_ratio
    assert removed < 0.02, f"铺满的图被裁掉了 {removed:.1%}"


def test_preserve_keeps_padding():
    image = make_page(1200, 1700, margin=150, page_number=False)
    tight = compute_crop(image, CropOptions(preserve=0.0))
    padded = compute_crop(image, CropOptions(preserve=0.05))
    # 保留边距后内容框更大
    assert (padded.box[2] - padded.box[0]) > (tight.box[2] - tight.box[0])
    assert (padded.box[3] - padded.box[1]) > (tight.box[3] - tight.box[1])


def test_max_crop_ratio_limits_removal():
    """白边极宽时，裁切量受 max_crop_ratio 限制。"""
    image = Image.new("L", (1000, 1400), 255)
    from PIL import ImageDraw

    draw = ImageDraw.Draw(image)
    draw.rectangle([400, 500, 600, 700], outline=0, width=6)

    result = compute_crop(image, CropOptions(max_crop_ratio=0.3))
    left, top, right, bottom = result.box
    # 上下左右裁掉的量都不超过 30%
    assert left / 1000 <= 0.31
    assert (1000 - right) / 1000 <= 0.31
    assert top / 1400 <= 0.31
    assert (1400 - bottom) / 1400 <= 0.31


def test_min_area_ratio_rejects_overcrop():
    """裁切后面积太小则放弃。"""
    image = Image.new("L", (1000, 1400), 255)
    from PIL import ImageDraw

    draw = ImageDraw.Draw(image)
    draw.rectangle([450, 650, 550, 750], outline=0, width=4)

    result = compute_crop(image, CropOptions(min_area_ratio=0.5))
    assert result.box == (0, 0, 1000, 1400)


def test_higher_power_crops_tighter():
    """power 越大阈值越低，只有更暗的像素才算内容，裁得越紧。

    用一条浅灰带验证：阈值高时它算内容（裁不掉），阈值低时它算背景（被裁掉）。
    """
    import numpy as np
    from PIL import ImageDraw

    image = Image.new("L", (1200, 1700), 255)
    draw = ImageDraw.Draw(image)
    draw.rectangle([100, 100, 1100, 1600], outline=0, width=8)
    band = np.asarray(image).copy()
    band[40:60, 100:1100] = 200   # 白边里的浅灰带
    image = Image.fromarray(band, "L")

    loose = compute_crop(image, CropOptions(power=0.0))    # 阈值 240：灰带算内容
    tight = compute_crop(image, CropOptions(power=3.0))    # 阈值 48：灰带算背景
    assert tight.removed_ratio > loose.removed_ratio
    # 宽松时内容框把灰带也包进来了（上边更靠上）
    assert loose.box[1] < tight.box[1]


def test_crop_box_within_bounds():
    for margin in (0, 50, 200):
        image = make_page(1200, 1700, margin=margin)
        result = compute_crop(image, CropOptions())
        left, top, right, bottom = result.box
        assert 0 <= left < right <= 1200
        assert 0 <= top < bottom <= 1700
