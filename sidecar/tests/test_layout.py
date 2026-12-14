"""版面几何：居中、缩放、裁切铺满。"""

from __future__ import annotations

import pytest

from kindletool.layout import (
    DEFAULT_SPREAD_THRESHOLD,
    LayoutOptions,
    compute_layout,
    effective_canvas,
    is_spread,
)

DEVICES = [(1272, 1696), (1236, 1648), (1860, 2480), (1986, 2648), (1072, 1448), (600, 800)]


@pytest.mark.parametrize("device", DEVICES)
@pytest.mark.parametrize(
    "src",
    [(1000, 1500), (1200, 1600), (800, 800), (2000, 1000), (500, 700), (3000, 4000)],
)
def test_content_is_always_centered(src, device):
    """任何源图、任何设备，内容都在画布上精确居中。"""
    result = compute_layout(src[0], src[1], device[0], device[1])
    assert result.is_centered, f"{src} -> {device}: {result.as_dict()}"


@pytest.mark.parametrize("device", DEVICES)
@pytest.mark.parametrize(
    "src",
    [(1000, 1500), (1200, 1600), (800, 800), (500, 700)],
)
def test_content_never_exceeds_canvas(src, device):
    result = compute_layout(src[0], src[1], device[0], device[1])
    assert result.content_w <= result.canvas_w
    assert result.content_h <= result.canvas_h
    assert result.offset_x >= 0 and result.offset_y >= 0


@pytest.mark.parametrize("device", DEVICES)
def test_contain_preserves_aspect_ratio(device):
    """contain 模式不改变宽高比。"""
    src = (1000, 1433)
    result = compute_layout(src[0], src[1], device[0], device[1], LayoutOptions(mode="contain"))
    ratio_src = src[1] / src[0]
    ratio_out = result.content_h / result.content_w
    assert abs(ratio_src - ratio_out) < 0.01


def test_fill_mode_fills_canvas_completely():
    result = compute_layout(1000, 1400, 1272, 1696, LayoutOptions(mode="fill"))
    assert result.content_w == 1272
    assert result.content_h == 1696
    assert result.offset_x == 0 and result.offset_y == 0
    assert result.crop_box is not None


def test_fill_mode_crop_is_centered():
    """裁切框在源图上居中。"""
    src_w, src_h = 1000, 1500
    result = compute_layout(src_w, src_h, 1272, 1696, LayoutOptions(mode="fill"))
    left, top, right, bottom = result.crop_box
    # 左右裁掉的量应相等（允许 1 像素取整误差）
    assert abs(left - (src_w - right)) <= 1
    assert abs(top - (src_h - bottom)) <= 1


def test_auto_mode_picks_fill_when_ratio_close():
    """宽高比接近设备时自动裁切铺满。"""
    # 1272x1696 的宽高比是 1.3333
    result = compute_layout(1200, 1600, 1272, 1696, LayoutOptions(mode="auto"))
    assert result.mode == "fill"


def test_auto_mode_picks_contain_when_ratio_far():
    result = compute_layout(800, 800, 1272, 1696, LayoutOptions(mode="auto"))
    assert result.mode == "contain"


def test_stretch_fills_but_changes_ratio():
    result = compute_layout(800, 800, 1272, 1696, LayoutOptions(mode="stretch"))
    assert result.content_w == 1272 and result.content_h == 1696
    assert result.mode == "stretch"
    # 拉伸会改变比例，notes 里必须提示
    assert any("拉伸" in n or "比例" in n for n in result.notes)


def test_no_upscale_by_default_when_disabled():
    result = compute_layout(500, 700, 1272, 1696, LayoutOptions(upscale=False))
    assert result.scale == 1.0
    assert result.content_w == 500 and result.content_h == 700
    assert not result.upscaled


def test_upscale_enabled_scales_up():
    result = compute_layout(500, 700, 1272, 1696, LayoutOptions(upscale=True))
    assert result.scale > 1.0
    assert result.upscaled
    # 放大后仍居中
    assert result.is_centered


def test_margin_reduces_available_area():
    result = compute_layout(1000, 1400, 1272, 1696, LayoutOptions(margin_px=50))
    assert result.offset_x >= 50 and result.offset_y >= 50
    assert result.content_w <= 1272 - 100
    assert result.content_h <= 1696 - 100


def test_margin_keeps_centering_within_available_area():
    margin = 40
    result = compute_layout(1000, 1400, 1272, 1696, LayoutOptions(margin_px=margin))
    avail_w = result.canvas_w - 2 * margin
    avail_h = result.canvas_h - 2 * margin
    assert result.offset_x == margin + (avail_w - result.content_w) // 2
    assert result.offset_y == margin + (avail_h - result.content_h) // 2


def test_max_long_edge_limits_canvas():
    canvas = effective_canvas(1860, 2480, 1920)
    assert max(canvas) == 1920
    assert abs(canvas[0] / canvas[1] - 1860 / 2480) < 0.01


def test_spread_detection():
    # 竖页不是跨页
    assert not is_spread(1100, 1600)
    # 两页并排是跨页
    assert is_spread(2400, 1600)
    # 刚好在阈值上
    assert is_spread(1200, 1000, 1.2)
    assert not is_spread(1190, 1000, 1.2)
    # 非法尺寸
    assert not is_spread(0, 0)


def test_spread_threshold_default_covers_common_scans():
    """常见的日漫跨页扫图（两页并排）应被判为跨页。"""
    for w, h in [(2200, 1600), (2400, 1700), (2000, 1500), (1800, 1300)]:
        assert is_spread(w, h, DEFAULT_SPREAD_THRESHOLD), f"{w}x{h} 应判为跨页"


@pytest.mark.parametrize("bad", [(0, 100), (100, 0), (-1, 100)])
def test_invalid_source_size_raises(bad):
    with pytest.raises(ValueError):
        compute_layout(bad[0], bad[1], 1272, 1696)


@pytest.mark.parametrize("bad", [(0, 100), (100, 0)])
def test_invalid_device_size_raises(bad):
    with pytest.raises(ValueError):
        compute_layout(1000, 1400, bad[0], bad[1])


def test_canvas_equals_device_by_default():
    result = compute_layout(1000, 1400, 1272, 1696)
    assert (result.canvas_w, result.canvas_h) == (1272, 1696)
