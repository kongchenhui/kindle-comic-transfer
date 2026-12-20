"""KFX 写入与解析：结构、往返、阅读顺序、对开页。"""

from __future__ import annotations

import io
import struct
from pathlib import Path

import pytest
from PIL import Image

from kindletool import ion
from kindletool.kfx import (
    LOCAL_SID_BASE,
    SYM_DOCUMENT_DATA,
    SYM_EXTERNAL_RESOURCE,
    SYM_FIXED_LAYOUT_MODE_LTR,
    SYM_FIXED_LAYOUT_MODE_RTL,
    SYM_RAW_MEDIA,
    SYM_SECTION,
    SYM_STORYLINE,
    KfxError,
    base32,
    detect_format,
    generate_kfx,
    group_pages,
    kfx_book_key_from_file,
    parse_kfx,
    read_page_info,
    section_display_box,
)

from .conftest import make_page, page_bytes


def _pages(tmp_path: Path, count: int = 5, size=(900, 1280)) -> list[str]:
    paths = []
    for i in range(count):
        image = make_page(size[0], size[1], i + 1, margin=40, page_number=False)
        p = tmp_path / f"{i:04d}.jpg"
        p.write_bytes(page_bytes(image))
        paths.append(str(p))
    return paths


def test_base32_uses_kindle_alphabet():
    """Kindle 的 32 进制去掉易混淆的 I L O Q。"""
    assert "I" not in "".join(base32(i) for i in range(200))
    assert "L" not in "".join(base32(i) for i in range(200))
    assert "O" not in "".join(base32(i) for i in range(200))
    assert "Q" not in "".join(base32(i) for i in range(200))
    assert base32(0) == "0"
    assert base32(31) == "Z"
    assert base32(32) == "10"


def test_detect_format():
    assert detect_format(b"\xff\xd8\xff\xe0" + b"\x00" * 20) == "jpg"
    assert detect_format(b"\x89PNG\r\n\x1a\n" + b"\x00" * 20) == "png"
    with pytest.raises(KfxError):
        detect_format(b"GIF89a" + b"\x00" * 20)


def test_group_pages_single():
    assert group_pages(5, False, "single") == [[0], [1], [2], [3], [4]]


def test_group_pages_facing_single_start():
    """封面单独一页，之后两两配对。"""
    assert group_pages(5, True, "single") == [[0], [1, 2], [3, 4]]


def test_group_pages_facing_double_start():
    assert group_pages(5, True, "double") == [[0, 1], [2, 3], [4]]


def test_group_pages_facing_odd_count():
    assert group_pages(4, True, "single") == [[0], [1, 2], [3]]


def test_section_display_box_single():
    pages = [{"width": 900, "height": 1280}]
    infos = [_info(900, 1280)]
    w, h, sw, sh = section_display_box(infos, [0], False)
    assert (w, h, sw, sh) == ([900], [1280], 900, 1280)


def test_section_display_box_facing_sums_widths():
    """对开页的画布宽度是两页宽度之和，不能取最大值。"""
    infos = [_info(900, 1280), _info(900, 1280)]
    w, h, sw, sh = section_display_box(infos, [0, 1], True)
    assert sw == 1800
    assert sh == 1280


def test_section_display_box_equalizes_heights():
    """两页高度不同时，矮的按比例放大到等高。"""
    infos = [_info(900, 1280), _info(900, 640)]
    w, h, sw, sh = section_display_box(infos, [0, 1], True)
    assert h[0] == h[1] == 1280
    assert w[1] == 1800  # 900 * (1280/640)
    assert sw == 900 + 1800


def _info(width: int, height: int):
    from kindletool.kfx import PageInfo

    return PageInfo(path="", data=b"", width=width, height=height, format="jpg")


def test_generate_and_parse_roundtrip(tmp_path):
    paths = _pages(tmp_path, 5)
    out = tmp_path / "out.kfx"
    generate_kfx(paths, str(out), reading_direction="rtl")

    assert out.read_bytes()[:4] == b"CONT"

    parsed = parse_kfx(str(out))
    assert len(parsed.images) == 5
    assert parsed.reading_direction == "rtl"
    assert parsed.section_count == 5
    # 图片字节原样保留，顺序正确
    for i, path in enumerate(paths):
        assert parsed.images[i][1] == Path(path).read_bytes()


def test_container_structure(tmp_path):
    """容器头、索引表、符号表的偏移自洽。"""
    paths = _pages(tmp_path, 3)
    out = tmp_path / "out.kfx"
    generate_kfx(paths, str(out))

    data = out.read_bytes()
    version, header_len, info_off, info_len = struct.unpack_from("<HLLL", data, 4)
    assert version == 2
    assert info_off + info_len <= len(data)

    info = ion.decode(data[info_off : info_off + info_len])
    assert isinstance(info, ion.IonStruct)
    index_off = info.get(413)
    index_len = info.get(414)
    doc_sym_off = info.get(415)
    doc_sym_len = info.get(416)

    # 索引表：每条 24 字节
    assert index_len % 24 == 0
    assert index_off == 18
    # 符号表紧跟在索引表之后
    assert doc_sym_off == index_off + index_len
    # 容器信息段之前还有格式能力段与 kfxgen 信息段，所以 header_len > info_off
    assert doc_sym_off + doc_sym_len <= info_off
    assert info_off + info_len <= header_len
    assert header_len <= len(data)


def test_entities_are_well_formed(tmp_path):
    paths = _pages(tmp_path, 3)
    out = tmp_path / "out.kfx"
    generate_kfx(paths, str(out))

    data = out.read_bytes()
    _, header_len, info_off, info_len = struct.unpack_from("<HLLL", data, 4)
    info = ion.decode(data[info_off : info_off + info_len])
    index_off, index_len = info.get(413), info.get(414)
    count = index_len // 24

    type_counts: dict[int, int] = {}
    for i in range(count):
        id_sid, type_sid, off, length = struct.unpack_from("<LLQQ", data, index_off + i * 24)
        blob = data[header_len + off : header_len + off + length]
        assert blob[:4] == b"ENTY", f"实体 {i} 缺少 ENTY 签名"
        _, enty_hdr_len = struct.unpack_from("<HL", blob, 4)
        payload = blob[enty_hdr_len:]
        type_counts[type_sid] = type_counts.get(type_sid, 0) + 1

        if type_sid != SYM_RAW_MEDIA:
            assert payload[:4] == ion.BVM, f"实体 {i} 的 Ion 负载缺少 BVM"

    # 3 页：3 个 section、3 个 storyline、3 个资源、3 个媒体
    assert type_counts[SYM_SECTION] == 3
    assert type_counts[SYM_STORYLINE] == 3
    assert type_counts[SYM_EXTERNAL_RESOURCE] == 3
    assert type_counts[SYM_RAW_MEDIA] == 3
    assert type_counts[SYM_DOCUMENT_DATA] == 1


def test_local_symbols_start_at_852(tmp_path):
    paths = _pages(tmp_path, 2)
    out = tmp_path / "out.kfx"
    generate_kfx(paths, str(out))

    data = out.read_bytes()
    _, _, info_off, info_len = struct.unpack_from("<HLLL", data, 4)
    info = ion.decode(data[info_off : info_off + info_len])
    doc_sym_off, doc_sym_len = info.get(415), info.get(416)
    table = ion.decode(data[doc_sym_off : doc_sym_off + doc_sym_len])

    assert isinstance(table, ion.IonAnnotation)
    assert table.annotations == [3]  # $ion_symbol_table
    body = table.value
    imports = body.get(6)
    assert imports[0].get(4) == "YJ_symbols"
    assert imports[0].get(5) == 10
    assert imports[0].get(8) == 851
    # max_id = 851 + 本地符号数
    symbols = body.get(7)
    assert body.get(8) == 851 + len(symbols)
    # 本地符号从 852 起，名字是 c/l/e/resource 开头
    assert all(
        n[0] in "cle" or n.startswith("resource/") for n in symbols
    ), symbols


def test_ltr_direction(tmp_path):
    paths = _pages(tmp_path, 2)
    out = tmp_path / "out.kfx"
    generate_kfx(paths, str(out), reading_direction="ltr")
    assert parse_kfx(str(out)).reading_direction == "ltr"


def test_facing_pages_roundtrip(tmp_path):
    paths = _pages(tmp_path, 5)
    out = tmp_path / "out.kfx"
    generate_kfx(paths, str(out), facing_pages=True, facing_start="single")

    parsed = parse_kfx(str(out))
    assert parsed.section_count == 3  # 封面 + 两对
    assert len(parsed.images) == 5
    for i, path in enumerate(paths):
        assert parsed.images[i][1] == Path(path).read_bytes()


def test_virtual_panels_flag(tmp_path):
    """yj_publisher_panels 特性只在关闭面板时声明（表示「无出版者面板」）。"""
    paths = _pages(tmp_path, 2)
    out_off = tmp_path / "off.kfx"
    out_on = tmp_path / "on.kfx"
    generate_kfx(paths, str(out_off), virtual_panels="off")
    generate_kfx(paths, str(out_on), virtual_panels="horizontal")

    assert parse_kfx(str(out_off)).virtual_panels == "off"
    assert parse_kfx(str(out_on)).virtual_panels == "horizontal"


def test_png_pages_supported(tmp_path):
    paths = []
    for i in range(2):
        image = make_page(800, 1200, i + 1, margin=40, page_number=False)
        p = tmp_path / f"{i}.png"
        p.write_bytes(page_bytes(image, "PNG"))
        paths.append(str(p))

    out = tmp_path / "out.kfx"
    generate_kfx(paths, str(out))
    parsed = parse_kfx(str(out))
    assert len(parsed.images) == 2
    assert all(ext == "png" for ext, _ in parsed.images)


def test_mixed_sizes(tmp_path):
    """不同尺寸的页各自声明自己的显示盒。"""
    paths = []
    for i, (w, h) in enumerate([(800, 1200), (1000, 1400), (900, 1300)]):
        image = make_page(w, h, i + 1, margin=40, page_number=False)
        p = tmp_path / f"{i}.jpg"
        p.write_bytes(page_bytes(image))
        paths.append(str(p))

    out = tmp_path / "out.kfx"
    generate_kfx(paths, str(out))
    parsed = parse_kfx(str(out))
    assert len(parsed.images) == 3


def test_empty_input_raises(tmp_path):
    with pytest.raises(KfxError):
        generate_kfx([], str(tmp_path / "out.kfx"))


def test_parse_rejects_non_kfx(tmp_path):
    fake = tmp_path / "fake.kfx"
    fake.write_bytes(b"NOTKFX" + b"\x00" * 100)
    with pytest.raises(KfxError):
        parse_kfx(str(fake))


def test_book_key_from_generated_kfx(tmp_path):
    paths = _pages(tmp_path, 1)
    out = tmp_path / "out.kfx"
    generate_kfx(paths, str(out), asin="ASIN_KFX")
    assert kfx_book_key_from_file(str(out)) == ("ASIN_KFX", "PDOC")


def test_reproducible_ids(tmp_path):
    """指定 book_id/asin/container_id 时输出可复现。"""
    paths = _pages(tmp_path, 2)
    a = tmp_path / "a.kfx"
    b = tmp_path / "b.kfx"
    generate_kfx(paths, str(a), book_id="P_FIXED", asin="ASIN", container_id="CR!FIXED")
    generate_kfx(paths, str(b), book_id="P_FIXED", asin="ASIN", container_id="CR!FIXED")
    assert a.read_bytes() == b.read_bytes()


def test_book_id_is_embedded(tmp_path):
    paths = _pages(tmp_path, 2)
    out = tmp_path / "out.kfx"
    generate_kfx(paths, str(out), book_id="P_TESTBOOKID")
    assert parse_kfx(str(out)).book_id == "P_TESTBOOKID"
