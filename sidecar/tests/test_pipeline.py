"""图像处理流水线与转换管线（含断点续传）。"""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from PIL import Image

from kindletool.crop import CropOptions
from kindletool.imaging import (
    ProcessOptions,
    encode_page,
    optimize_quality,
    process_page,
    rotate_spread,
    split_spread,
)
from kindletool.layout import LayoutOptions
from kindletool.pipeline import (
    ConvertError,
    ConvertJob,
    Converter,
    convert,
    work_dir_for,
)

from .conftest import make_page, page_bytes


def _opts(**kwargs) -> ProcessOptions:
    base = {"device_w": 1272, "device_h": 1696}
    base.update(kwargs)
    return ProcessOptions(**base)


# --------------------------------------------------------------------------
# 跨页
# --------------------------------------------------------------------------

def test_split_spread_rtl():
    """日漫从右到左：右半先读。"""
    image = Image.new("L", (2000, 1000), 255)
    from PIL import ImageDraw

    draw = ImageDraw.Draw(image)
    draw.rectangle([1500, 100, 1900, 900], fill=0)   # 右半涂黑
    halves = split_spread(image, right_to_left=True)
    assert len(halves) == 2
    assert halves[0].size == (1000, 1000)
    # 第一页应是右半（涂黑的那半）
    assert halves[0].getpixel((700, 500)) == 0
    assert halves[1].getpixel((700, 500)) == 255


def test_split_spread_ltr():
    image = Image.new("L", (2000, 1000), 255)
    from PIL import ImageDraw

    draw = ImageDraw.Draw(image)
    draw.rectangle([100, 100, 500, 900], fill=0)   # 左半涂黑
    halves = split_spread(image, right_to_left=False)
    assert halves[0].getpixel((300, 500)) == 0
    assert halves[1].getpixel((300, 500)) == 255


def test_split_spread_preserves_pixels():
    image = make_page(2400, 1600, margin=60, page_number=False)
    halves = split_spread(image)
    assert halves[0].size == (1200, 1600)
    assert halves[1].size == (1200, 1600)


def test_rotate_spread():
    image = Image.new("L", (2000, 1000), 255)
    rotated = rotate_spread(image)
    assert rotated.size == (1000, 2000)


def test_rotate_spread_right():
    image = Image.new("L", (2000, 1000), 255)
    from PIL import ImageDraw

    draw = ImageDraw.Draw(image)
    draw.rectangle([0, 0, 200, 100], fill=0)  # 左上角
    ccw = rotate_spread(image, right=False)
    cw = rotate_spread(image, right=True)
    assert ccw.size == cw.size == (1000, 2000)
    # 方向不同，黑块落在不同角
    assert ccw.getpixel((10, 1990)) != cw.getpixel((10, 1990))


# --------------------------------------------------------------------------
# 画质
# --------------------------------------------------------------------------

def test_grayscale_conversion():
    image = make_page(color=True)
    result = optimize_quality(image, _opts(grayscale=True, autocontrast=False))
    assert result.mode == "L"


def test_keep_color():
    image = make_page(color=True)
    result = optimize_quality(image, _opts(grayscale=True, keep_color=True, autocontrast=False))
    assert result.mode == "RGB"


def test_quantize_reduces_levels():
    image = Image.new("L", (100, 100), 0)
    from PIL import ImageDraw

    draw = ImageDraw.Draw(image)
    for x in range(100):
        draw.line([(x, 0), (x, 99)], fill=x * 2)
    result = optimize_quality(image, _opts(quantize=4, autocontrast=False))
    levels = set(result.get_flattened_data())
    assert len(levels) <= 4


def test_gamma_brightens_midtones():
    image = Image.new("L", (10, 10), 128)
    result = optimize_quality(image, _opts(gamma=1.8, autocontrast=False, grayscale=False))
    assert result.getpixel((0, 0)) > 128


def test_gamma_darkens_when_below_one():
    image = Image.new("L", (10, 10), 128)
    result = optimize_quality(image, _opts(gamma=0.6, autocontrast=False, grayscale=False))
    assert result.getpixel((0, 0)) < 128


def test_autolevel_pushes_darkest_to_black():
    image = Image.new("L", (10, 10), 60)
    result = optimize_quality(image, _opts(autolevel=True, autocontrast=False))
    assert result.getpixel((0, 0)) <= 5


def test_encode_jpeg_and_png():
    image = Image.new("L", (100, 100), 255)
    data, fmt = encode_page(image, _opts(output_format="JPEG"))
    assert fmt == "JPEG" and data[:3] == b"\xff\xd8\xff"
    data, fmt = encode_page(image, _opts(output_format="PNG"))
    assert fmt == "PNG" and data[:8] == b"\x89PNG\r\n\x1a\n"


def test_encode_rejects_unknown_format():
    image = Image.new("L", (10, 10))
    with pytest.raises(ValueError):
        encode_page(image, _opts(output_format="WEBP"))


# --------------------------------------------------------------------------
# 单页处理
# --------------------------------------------------------------------------

def test_process_page_outputs_device_size():
    image = make_page(1100, 1600)
    results = process_page("p.jpg", page_bytes(image), 0, _opts())
    assert len(results) == 1
    r = results[0]
    assert (r.width, r.height) == (1272, 1696)
    assert r.layout.is_centered


def test_process_page_splits_spread():
    image = make_page(2400, 1600, margin=60, page_number=False)
    results = process_page("spread.jpg", page_bytes(image), 0, _opts())
    assert len(results) == 2
    assert results[0].part == 1 and results[0].parts_total == 2
    assert results[1].part == 2
    assert all(r.spread for r in results)
    assert all((r.width, r.height) == (1272, 1696) for r in results)


def test_process_page_rotates_spread():
    image = make_page(2400, 1600, margin=60, page_number=False)
    opts = _opts(layout=LayoutOptions(spread_mode="rotate"))
    results = process_page("spread.jpg", page_bytes(image), 0, opts)
    assert len(results) == 1
    assert results[0].rotated


def test_process_page_ignores_spread_when_disabled():
    """spread_mode=none 时不拆分，但 spread 字段仍记录「检测到跨页」。"""
    image = make_page(2400, 1600, margin=60, page_number=False)
    opts = _opts(layout=LayoutOptions(spread_mode="none"))
    results = process_page("spread.jpg", page_bytes(image), 0, opts)
    assert len(results) == 1
    assert results[0].spread          # 检测到了
    assert results[0].parts_total == 1  # 但没拆
    assert not results[0].rotated


def test_process_page_crop_disabled():
    image = make_page(1200, 1700, margin=150, page_number=False)
    opts = _opts(crop=CropOptions(crop_margins=False, crop_page_numbers=False))
    results = process_page("p.jpg", page_bytes(image), 0, opts)
    assert "未启用裁切" in results[0].crop_reason


def test_process_page_no_upscale():
    """关闭放大时，内容保持裁切后的原始像素尺寸。"""
    image = make_page(500, 700, margin=30, page_number=False)
    opts = _opts(
        layout=LayoutOptions(upscale=False),
        crop=CropOptions(crop_margins=False, crop_page_numbers=False),
    )
    results = process_page("p.jpg", page_bytes(image), 0, opts)
    L = results[0].layout
    assert L.scale == 1.0
    assert (L.content_w, L.content_h) == (500, 700)
    assert not L.upscaled


def test_process_page_invalid_device():
    with pytest.raises(ValueError):
        ProcessOptions(device_w=0, device_h=100)


# --------------------------------------------------------------------------
# 转换管线
# --------------------------------------------------------------------------

@pytest.mark.parametrize("fmt", ["kfx", "azw3", "pdf"])
def test_convert_all_formats(comic_cbz, tmp_path, fmt):
    out = tmp_path / f"out.{fmt}"
    job = ConvertJob(
        input_path=str(comic_cbz), output_path=str(out), output_format=fmt, device="kpw6"
    )
    result = convert(job)
    assert result["ok"]
    # KFX 的文件名带 ASIN 后缀，所以实际产出路径以 result["output"] 为准
    produced = Path(result["output"])
    assert produced.exists()
    assert produced.suffix == f".{fmt}"
    assert result["pages"] == 13  # 12 页 + 跨页拆成 2 页
    assert all(m["width"] == 1272 and m["height"] == 1696 for m in result["meta"])


def test_convert_all_pages_centered(comic_cbz, tmp_path):
    out = tmp_path / "out.kfx"
    job = ConvertJob(input_path=str(comic_cbz), output_path=str(out), device="kpw6")
    result = convert(job)
    for m in result["meta"]:
        L = m["layout"]
        assert L["offset"][0] == (L["canvas"][0] - L["content"][0]) // 2
        assert L["offset"][1] == (L["canvas"][1] - L["content"][1]) // 2


@pytest.mark.parametrize("device", ["kpw6", "kpw5", "scribe12", "scribe3", "kv", "k810"])
def test_convert_every_device(comic_cbz, tmp_path, device):
    from kindletool.devices import get_device

    dev = get_device(device)
    out = tmp_path / f"{device}.kfx"
    job = ConvertJob(input_path=str(comic_cbz), output_path=str(out), device=device)
    result = convert(job)
    assert result["ok"]
    assert all(
        m["width"] == dev.width and m["height"] == dev.height for m in result["meta"]
    ), device


def test_convert_custom_resolution(comic_cbz, tmp_path):
    out = tmp_path / "custom.kfx"
    job = ConvertJob(
        input_path=str(comic_cbz),
        output_path=str(out),
        device="custom",
        custom_width=1500,
        custom_height=2000,
    )
    result = convert(job)
    assert all(m["width"] == 1500 and m["height"] == 2000 for m in result["meta"])


def test_convert_resumes_after_interrupt(comic_cbz, tmp_path):
    """中断后重新运行应跳过已完成的页。"""
    out = tmp_path / "resume.kfx"
    job = ConvertJob(input_path=str(comic_cbz), output_path=str(out), device="kpw6")

    converter = Converter(job, work_dir_for(str(out)))
    original = converter._save_state
    calls = {"n": 0}

    def interrupt_after_five(state):
        original(state)
        calls["n"] += 1
        if calls["n"] == 5:
            raise KeyboardInterrupt("模拟中断")

    converter._save_state = interrupt_after_five
    with pytest.raises(KeyboardInterrupt):
        converter.run()

    assert not out.exists()  # 还没写出
    assert (Path(work_dir_for(str(out))) / "state.json").exists()

    # 重新跑：应从断点继续
    events = []
    converter2 = Converter(job, work_dir_for(str(out)), lambda p: events.append(p))
    result = converter2.run()
    assert result["ok"]
    assert result["resumed"] >= 4
    assert result["pages"] == 13


def test_convert_restarts_when_options_change(comic_cbz, tmp_path):
    """参数变了就不能续传，应重新处理。"""
    out = tmp_path / "change.kfx"
    job = ConvertJob(input_path=str(comic_cbz), output_path=str(out), device="kpw6")
    convert(job)

    job2 = ConvertJob(input_path=str(comic_cbz), output_path=str(out), device="kpw5")
    result = convert(job2)
    assert result["resumed"] == 0
    assert all(m["width"] == 1236 for m in result["meta"])


def test_convert_cancel(comic_cbz, tmp_path):
    out = tmp_path / "cancel.kfx"
    job = ConvertJob(input_path=str(comic_cbz), output_path=str(out), device="kpw6")
    converter = Converter(job, work_dir_for(str(out)))

    original = converter._emit

    def cancel_early(stage=None, message=""):
        original(stage, message)
        if stage == "process":
            converter.cancel()

    converter._emit = cancel_early
    result = converter.run()
    assert not result["ok"]
    assert result["cancelled"]
    assert not out.exists()


def test_convert_reports_progress(comic_cbz, tmp_path):
    out = tmp_path / "progress.kfx"
    job = ConvertJob(input_path=str(comic_cbz), output_path=str(out), device="kpw6")
    events = []
    convert(job, on_progress=events.append)
    stages = [e["stage"] for e in events]
    assert "read" in stages
    assert "process" in stages
    assert "write" in stages
    assert "done" in stages
    assert events[-1]["pages_done"] == events[-1]["pages_total"]


def test_convert_missing_input(tmp_path):
    job = ConvertJob(input_path=str(tmp_path / "nope.cbz"), output_path=str(tmp_path / "o.kfx"))
    with pytest.raises(ConvertError):
        convert(job)


def test_convert_unsupported_format(comic_cbz, tmp_path):
    job = ConvertJob(
        input_path=str(comic_cbz), output_path=str(tmp_path / "o.xyz"), output_format="xyz"
    )
    with pytest.raises(ConvertError):
        convert(job)


def test_fingerprint_ignores_paths(comic_cbz, tmp_path):
    """指纹只跟处理参数有关，换输出路径不影响续传判断。"""
    a = ConvertJob(input_path=str(comic_cbz), output_path=str(tmp_path / "a.kfx"))
    b = ConvertJob(input_path=str(comic_cbz), output_path=str(tmp_path / "b.kfx"))
    assert a.fingerprint() == b.fingerprint()


def test_fingerprint_changes_with_options(comic_cbz, tmp_path):
    a = ConvertJob(input_path=str(comic_cbz), output_path=str(tmp_path / "a.kfx"))
    b = ConvertJob(input_path=str(comic_cbz), output_path=str(tmp_path / "a.kfx"), gamma=1.8)
    assert a.fingerprint() != b.fingerprint()


def test_color_device_keeps_color(comic_cbz, tmp_path):
    """彩屏机型默认保留彩色。"""
    out = tmp_path / "color.kfx"
    job = ConvertJob(
        input_path=str(comic_cbz), output_path=str(out), device="colorsoft", grayscale=False
    )
    opts = job.process_options()
    assert opts.keep_color


def test_color_source_on_bw_device_is_grayscale(comic_cbz, tmp_path):
    out = tmp_path / "bw.kfx"
    job = ConvertJob(input_path=str(comic_cbz), output_path=str(out), device="kpw6")
    opts = job.process_options()
    assert not opts.keep_color
    assert opts.grayscale
