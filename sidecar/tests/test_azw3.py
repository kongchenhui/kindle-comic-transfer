"""AZW3（KF8）写入：容器结构、固定版式元数据、索引自洽、往返。"""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

from kindletool.mobi import (
    MobiError,
    parse_mobi_records,
    parse_records,
)
from kindletool.writers.azw3 import (
    EXTH_BOOK_TYPE as W_BOOK_TYPE,
    EXTH_CDE_TYPE as W_CDE_TYPE,
    EXTH_FIXED_LAYOUT as W_FIXED_LAYOUT,
    EXTH_ORIENTATION_LOCK as W_ORIENTATION_LOCK,
    EXTH_ORIGINAL_RESOLUTION as W_ORIGINAL_RESOLUTION,
    EXTH_PAGE_PROGRESSION as W_PAGE_PROGRESSION,
    EXTH_WRITING_MODE as W_WRITING_MODE,
    EXTH_ZERO_GUTTER as W_ZERO_GUTTER,
    EXTH_ZERO_MARGIN as W_ZERO_MARGIN,
    Azw3Error,
    Azw3Options,
    align_block,
    decint,
    encint,
    page_xhtml,
    reconstruct_text,
    split_text_records,
    to_base,
    write_azw3,
)

from .conftest import make_page, page_bytes


def _opts(**kwargs) -> Azw3Options:
    base = {
        "title": "测试漫画",
        "author": "测试作者",
        "device_w": 1272,
        "device_h": 1696,
        "right_to_left": True,
    }
    base.update(kwargs)
    return Azw3Options(**base)


# --------------------------------------------------------------------------
# 基础编码
# --------------------------------------------------------------------------

@pytest.mark.parametrize("value", range(0, 5000))
def test_encint_roundtrip(value):
    assert decint(encint(value))[0] == value


def test_encint_terminator_on_last_byte():
    """变宽整数的结束标志在末字节最高位。"""
    for value in (0, 1, 127, 128, 300, 16384):
        encoded = encint(value)
        assert encoded[-1] & 0x80
        if len(encoded) > 1:
            assert not any(b & 0x80 for b in encoded[:-1])


def test_encint_rejects_negative():
    with pytest.raises(ValueError):
        encint(-1)


def test_decint_incomplete_raises():
    with pytest.raises(Azw3Error):
        decint(b"\x01\x02")  # 没有结束标志


@pytest.mark.parametrize("value", [0, 1, 31, 32, 1000, 65535])
def test_to_base_roundtrip(value):
    text = to_base(value, 32)
    assert int(text, 32) == value


def test_to_base_min_digits():
    assert len(to_base(0, 32, 4)) == 4
    assert len(to_base(1, 32, 4)) == 4
    assert to_base(1000, 32, 4) == "00V8"


def test_align_block():
    assert len(align_block(b"abc")) == 4
    assert len(align_block(b"abcd")) == 4
    assert len(align_block(b"abcde")) == 8


# --------------------------------------------------------------------------
# 文本记录
# --------------------------------------------------------------------------

def test_split_text_records_exact_multiple():
    text = b"a" * 8192
    records = split_text_records(text)
    assert len(records) == 2
    assert all(len(r) == 4096 for r in records)


def test_split_text_records_partial_last():
    text = b"a" * 5000
    records = split_text_records(text)
    assert len(records) == 2
    assert len(records[0]) == 4096
    assert len(records[1]) == 904


def test_split_text_records_rejects_non_ascii():
    with pytest.raises(Azw3Error):
        split_text_records("中文".encode("utf-8"))


def test_page_xhtml_is_ascii_and_centered():
    xhtml = page_xhtml(1272, 1696, "page0001")
    assert xhtml.isascii()
    assert 'text-align:center' in xhtml.decode()
    assert 'name="viewport" content="width=1272, height=1696"' in xhtml.decode()
    assert "margin:0" in xhtml.decode()


def test_page_xhtml_has_image_placeholder():
    xhtml = page_xhtml(1272, 1696, "p")
    assert b"<!--IMG-->" in xhtml


def test_page_xhtml_panel_view_adds_hidden_div():
    plain = page_xhtml(1272, 1696, "p", panel_view=False)
    panel = page_xhtml(1272, 1696, "p", panel_view=True)
    assert b"display:none" not in plain
    assert b"display:none" in panel


# --------------------------------------------------------------------------
# 容器
# --------------------------------------------------------------------------

def test_write_and_parse_roundtrip(tmp_path, simple_pages):
    out = tmp_path / "out.azw3"
    write_azw3(simple_pages, str(out), _opts())

    parsed = parse_mobi_records(str(out))
    assert parsed.title == "测试漫画"
    assert parsed.author == "测试作者"
    assert len(parsed.images) == len(simple_pages)
    for i, (_, data) in enumerate(simple_pages):
        assert parsed.images[i][1] == data


def test_fixed_layout_exth(tmp_path, simple_pages):
    """固定版式声明必须齐全，否则 Kindle 会按流式书渲染、产生白边。"""
    out = tmp_path / "out.azw3"
    write_azw3(simple_pages, str(out), _opts())

    parsed = parse_mobi_records(str(out))
    assert parsed.exth[W_FIXED_LAYOUT] == [b"true"]
    assert parsed.exth[W_BOOK_TYPE] == [b"comic"]
    assert parsed.exth[W_ORIENTATION_LOCK] == [b"none"]
    assert parsed.exth[W_ORIGINAL_RESOLUTION] == [b"1272x1696"]
    assert parsed.exth[W_ZERO_GUTTER] == [b"true"]
    assert parsed.exth[W_ZERO_MARGIN] == [b"true"]


def test_reading_direction_exth(tmp_path, simple_pages):
    rtl = tmp_path / "rtl.azw3"
    ltr = tmp_path / "ltr.azw3"
    write_azw3(simple_pages, str(rtl), _opts(right_to_left=True))
    write_azw3(simple_pages, str(ltr), _opts(right_to_left=False))

    assert parse_mobi_records(str(rtl)).exth[W_PAGE_PROGRESSION] == [b"rtl"]
    assert parse_mobi_records(str(rtl)).exth[W_WRITING_MODE] == [b"horizontal-rl"]
    assert parse_mobi_records(str(ltr)).exth[W_PAGE_PROGRESSION] == [b"ltr"]
    assert parse_mobi_records(str(ltr)).exth[W_WRITING_MODE] == [b"horizontal-lr"]


def test_record_layout(tmp_path, simple_pages):
    """记录顺序：头 | 文本 | SKEL | CHNK | 图片 | 缩略图 | FDST | FLIS | FCIS | EOF。"""
    out = tmp_path / "out.azw3"
    write_azw3(simple_pages, str(out), _opts())

    data = out.read_bytes()
    records = parse_records(data)
    n = len(simple_pages)

    assert data[records[0].offset + 16 : records[0].offset + 20] == b"MOBI"
    # 文本记录
    assert data[records[1].offset : records[1].offset + 5] == b"<?xml"
    # 索引记录
    indx = [i for i in range(len(records)) if data[records[i].offset : records[i].offset + 4] == b"INDX"]
    assert len(indx) >= 4  # SKEL 头+记录，CHNK 头+记录
    # 图片记录数 = 页数 + 1（缩略图）
    first_image = struct.unpack_from(">I", data, records[0].offset + 108)[0]
    images = [
        i
        for i in range(first_image, len(records))
        if data[records[i].offset : records[i].offset + 3] == b"\xff\xd8\xff"
    ]
    assert len(images) == n + 1
    # 尾部记录
    tail = [data[records[i].offset : records[i].offset + 4] for i in range(len(records) - 4, len(records))]
    assert tail[0] == b"FDST"
    assert tail[1] == b"FLIS"
    assert tail[2] == b"FCIS"
    assert tail[3] == b"\xe9\x8e\r\n"


def test_text_reconstruction(tmp_path, simple_pages):
    """按 KF8 读取器的逻辑重建文本，验证 SKEL/CHNK 索引自洽。"""
    out = tmp_path / "out.azw3"
    write_azw3(simple_pages, str(out), _opts())

    result = reconstruct_text(str(out))
    assert result["text_length"] == result["actual_text_length"]
    assert result["file_count"] == len(simple_pages)
    assert result["chunk_count"] == len(simple_pages)
    assert len(result["parts"]) == len(simple_pages)

    import re

    for i, part in enumerate(result["parts"]):
        text = part.decode("utf-8")
        assert 'text-align:center' in text
        assert 'name="viewport"' in text
        m = re.search(r'kindle:embed:([0-9A-V]+)', text)
        assert m, text[:300]
        # 图片引用从 1 开始编号，第 N 个资源 = 记录 first_image + (N - 1)
        num = int(m.group(1), 32)
        assert num == i + 1
        assert result["first_image"] + (num - 1) == result["first_image"] + i


def test_cncx_contains_chunk_selectors(tmp_path, simple_pages):
    out = tmp_path / "out.azw3"
    write_azw3(simple_pages, str(out), _opts())
    from kindletool.writers.azw3 import to_base

    result = reconstruct_text(str(out))
    # CNCX 选择器必须是 "P-//*[@aid='XXXX']"：读取器用固定切片 [12:-2] 取 aid
    aids = {to_base(i, 32, 4) for i in range(len(simple_pages))}
    expected = {f"P-//*[@aid='{a}']" for a in aids}
    assert set(result["cncx"].values()) == expected
    # 读取器用固定切片 [12:-2] 取 aid
    for value in result["cncx"].values():
        assert value[12:-2] in aids


def test_embed_numbers_match_image_records(tmp_path, simple_pages):
    out = tmp_path / "out.azw3"
    write_azw3(simple_pages, str(out), _opts())

    data = out.read_bytes()
    records = parse_records(data)
    first_image = struct.unpack_from(">I", data, records[0].offset + 108)[0]
    result = reconstruct_text(str(out))

    import re

    for i, part in enumerate(result["parts"]):
        m = re.search(r"kindle:embed:([0-9A-V]+)", part.decode())
        num = int(m.group(1), 32)
        # 编号从 1 开始，对应资源区第 N 项 = 记录 first_image + (N - 1)
        record_no = first_image + (num - 1)
        payload = data[records[record_no].offset : records[record_no].end]
        # 记录尾部可能带对齐填充，比对图片数据本身
        assert payload.startswith(simple_pages[i][1]), f"第 {i} 页引用了错误的图片记录"


def test_single_page(tmp_path):
    image = make_page(1272, 1696, 1, margin=40, page_number=False)
    pages = [("jpg", page_bytes(image))]
    out = tmp_path / "one.azw3"
    write_azw3(pages, str(out), _opts())

    parsed = parse_mobi_records(str(out))
    assert len(parsed.images) == 1
    result = reconstruct_text(str(out))
    assert result["file_count"] == 1


def test_many_pages(tmp_path):
    """多页时索引与记录号仍要对得上。"""
    pages = []
    for i in range(30):
        image = make_page(1272, 1696, i + 1, margin=40, page_number=False)
        pages.append(("jpg", page_bytes(image, quality=60)))
    out = tmp_path / "many.azw3"
    write_azw3(pages, str(out), _opts())

    parsed = parse_mobi_records(str(out))
    assert len(parsed.images) == 30
    result = reconstruct_text(str(out))
    assert result["file_count"] == 30
    assert result["text_length"] == result["actual_text_length"]


def test_png_pages(tmp_path):
    pages = []
    for i in range(2):
        image = make_page(800, 1200, i + 1, margin=40, page_number=False)
        pages.append(("png", page_bytes(image, "PNG")))
    out = tmp_path / "png.azw3"
    write_azw3(pages, str(out), _opts(device_w=800, device_h=1200))

    parsed = parse_mobi_records(str(out))
    assert len(parsed.images) == 2
    assert all(ext == "png" for ext, _ in parsed.images)


def test_requires_device_resolution(tmp_path, simple_pages):
    with pytest.raises(Azw3Error):
        write_azw3(simple_pages, str(tmp_path / "x.azw3"), _opts(device_w=0, device_h=0))


def test_empty_pages_raises(tmp_path):
    with pytest.raises(Azw3Error):
        write_azw3([], str(tmp_path / "x.azw3"), _opts())


def test_parse_rejects_non_mobi(tmp_path):
    fake = tmp_path / "fake.azw3"
    fake.write_bytes(b"\x00" * 200)
    with pytest.raises(MobiError):
        parse_mobi_records(str(fake))


def test_reproducible_with_fixed_asin(tmp_path, simple_pages):
    a = tmp_path / "a.azw3"
    b = tmp_path / "b.azw3"
    opts = _opts(asin="FIXEDASIN")
    write_azw3(simple_pages, str(a), opts)
    write_azw3(simple_pages, str(b), opts)
    # UID 与时间戳是随机的，其余结构应一致
    assert parse_mobi_records(str(a)).exth[113] == parse_mobi_records(str(b)).exth[113]


def test_extra_data_flag_declares_trailing_byte(tmp_path, simple_pages):
    """文本记录尾随的重叠长度字节必须由 extra_data_flags 声明。"""
    out = tmp_path / "out.azw3"
    write_azw3(simple_pages, str(out), _opts())
    data = out.read_bytes()
    records = parse_records(data)
    flags = struct.unpack_from(">I", data, records[0].offset + 240)[0]
    assert flags & 1


def test_text_records_uncompressed(tmp_path, simple_pages):
    """文本记录不压缩（压缩标志为 1）。"""
    out = tmp_path / "out.azw3"
    write_azw3(simple_pages, str(out), _opts())
    data = out.read_bytes()
    records = parse_records(data)
    compression = struct.unpack_from(">H", data, records[0].offset)[0]
    assert compression == 1


def test_thumbnail_generated(tmp_path, simple_pages):
    out = tmp_path / "out.azw3"
    write_azw3(simple_pages, str(out), _opts())
    parsed = parse_mobi_records(str(out))
    # 缩略图在 EXTH 202 里声明，解析时应被排除在页面之外
    assert 202 in parsed.exth
    assert len(parsed.images) == len(simple_pages)


def test_cover_is_first_page(tmp_path, simple_pages):
    out = tmp_path / "out.azw3"
    write_azw3(simple_pages, str(out), _opts())
    parsed = parse_mobi_records(str(out))
    assert parsed.images[0][1] == simple_pages[0][1]


# --------------------------------------------------------------------------
# EXTH 位置：Kindle 按 16 + header_length 定位
# --------------------------------------------------------------------------

def test_exth_located_at_16_plus_header_length(tmp_path, simple_pages):
    """EXTH 必须在偏移 16 + header_length 处。

    header_length 只计 MOBI 头本身（264），不含前面 16 字节的 PalmDOC 头。
    早先把 EXTH 写在偏移 264（漏算 PalmDOC 头），Kindle 按 16 + 264 = 280
    去找时读到垃圾数据，所有元数据失效——书能传上去但图书馆里不显示。
    """
    out = tmp_path / "out.azw3"
    write_azw3(simple_pages, str(out), _opts())

    data = out.read_bytes()
    records = parse_records(data)
    r0 = data[records[0].offset : records[0].end]

    header_length = struct.unpack_from(">I", r0, 20)[0]
    assert header_length == 264

    exth_at = 16 + header_length
    assert r0[exth_at : exth_at + 4] == b"EXTH"
    # 偏移 264 处是 MOBI 头的最后一个字段，不能是 EXTH
    assert r0[264:268] != b"EXTH"


def test_exth_readable_by_calibre_style_parser(tmp_path, simple_pages):
    """按 calibre 的方式（从 16 + header_length 起解析）能读到全部 EXTH 记录。"""
    out = tmp_path / "out.azw3"
    write_azw3(simple_pages, str(out), _opts())

    data = out.read_bytes()
    records = parse_records(data)
    r0 = data[records[0].offset : records[0].end]

    header_length = struct.unpack_from(">I", r0, 20)[0]
    exth = 16 + header_length
    assert r0[exth : exth + 4] == b"EXTH"

    count = struct.unpack_from(">I", r0, exth + 8)[0]
    assert count > 0

    found = {}
    pos = exth + 12
    for _ in range(count):
        rec_type, rec_len = struct.unpack_from(">II", r0, pos)
        found[rec_type] = r0[pos + 8 : pos + rec_len]
        pos += rec_len

    # 固定版式与个人文档标记都必须能读到
    assert found[W_FIXED_LAYOUT] == b"true"
    assert found[W_CDE_TYPE] == b"PDOC"
    assert found[W_ORIGINAL_RESOLUTION] == b"1272x1696"


def test_title_offset_points_after_exth(tmp_path, simple_pages):
    """title_offset 必须指向 EXTH 之后的完整标题。"""
    out = tmp_path / "out.azw3"
    write_azw3(simple_pages, str(out), _opts(title="测试标题"))

    data = out.read_bytes()
    records = parse_records(data)
    r0 = data[records[0].offset : records[0].end]

    header_length = struct.unpack_from(">I", r0, 20)[0]
    exth = 16 + header_length
    exth_len = struct.unpack_from(">I", r0, exth + 4)[0]

    title_offset = struct.unpack_from(">I", r0, 84)[0]
    title_length = struct.unpack_from(">I", r0, 88)[0]
    # EXTH 的长度字段不含尾部 4 字节对齐填充；标题必须落在 EXTH 之后且能正确解码
    assert title_offset >= exth + exth_len
    assert title_offset + title_length <= len(r0)
    assert r0[title_offset : title_offset + title_length].decode("utf-8") == "测试标题"


# --------------------------------------------------------------------------
# MOBI 头：KF8 必需字段
# --------------------------------------------------------------------------

def test_min_version_is_8(tmp_path, simple_pages):
    """偏移 104 的 min version 必须是 8。

    读取器靠它判断「这是 KF8」。留 0 时读取器按旧 MOBI 处理，SKEL/CHNK
    索引整表忽略——文件在设备上不显示，calibre 读出 0 个 part。
    """
    out = tmp_path / "out.azw3"
    write_azw3(simple_pages, str(out), _opts())

    data = out.read_bytes()
    records = parse_records(data)
    r0 = data[records[0].offset : records[0].end]
    assert struct.unpack_from(">I", r0, 104)[0] == 8


def test_locale_written(tmp_path, simple_pages):
    """Locale 字段不能是 0（读取器会当成未知语言）。"""
    out = tmp_path / "out.azw3"
    opts = Azw3Options(title="t", language="zh-CN", device_w=1272, device_h=1696)
    write_azw3(simple_pages, str(out), opts)

    data = out.read_bytes()
    records = parse_records(data)
    r0 = data[records[0].offset : records[0].end]
    assert struct.unpack_from(">I", r0, 92)[0] != 0


def test_absent_fields_use_null_index(tmp_path, simple_pages):
    """规范要求「没有」的字段填 0xFFFFFFFF，留 0 会被误解成记录号 0。"""
    out = tmp_path / "out.azw3"
    write_azw3(simple_pages, str(out), _opts())

    data = out.read_bytes()
    records = parse_records(data)
    r0 = data[records[0].offset : records[0].end]
    for off, name in (
        (164, "unknown 0xA4"),
        (168, "DRM offset"),
        (172, "DRM count"),
        (224, "unknown 0xE0"),
        (232, "unknown 0xE8"),
        (236, "unknown 0xEC"),
        (256, "DATP index"),
    ):
        assert struct.unpack_from(">I", r0, off)[0] == 0xFFFFFFFF, f"{name} 应为 0xFFFFFFFF"


def test_fcis_and_flis_counts(tmp_path, simple_pages):
    """FCIS/FLIS 记录数必须为 1，否则设备找不到这两个索引记录。"""
    out = tmp_path / "out.azw3"
    write_azw3(simple_pages, str(out), _opts())

    data = out.read_bytes()
    records = parse_records(data)
    r0 = data[records[0].offset : records[0].end]
    assert struct.unpack_from(">I", r0, 204)[0] == 1
    assert struct.unpack_from(">I", r0, 212)[0] == 1
