"""PDF 写入与读取器（压缩包、PDF、EPUB、MOBI、KFX）。"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pymupdf
import pytest
from PIL import Image

from kindletool.readers import SourceError, natural_key, open_source, probe
from kindletool.writers.pdf import PdfOptions, write_pdf

from .conftest import make_page, page_bytes


# --------------------------------------------------------------------------
# 自然排序
# --------------------------------------------------------------------------

def test_natural_key_orders_numbers_correctly():
    names = ["10.jpg", "2.jpg", "1.jpg", "20.jpg", "3.jpg"]
    assert sorted(names, key=natural_key) == ["1.jpg", "2.jpg", "3.jpg", "10.jpg", "20.jpg"]


def test_natural_key_mixed_text():
    names = ["ch2_p10.jpg", "ch2_p2.jpg", "ch10_p1.jpg", "ch1_p1.jpg"]
    assert sorted(names, key=natural_key) == [
        "ch1_p1.jpg", "ch2_p2.jpg", "ch2_p10.jpg", "ch10_p1.jpg"
    ]


# --------------------------------------------------------------------------
# 读取器
# --------------------------------------------------------------------------

def test_read_folder(comic_folder):
    src = open_source(str(comic_folder))
    assert src.page_count == 12
    assert src.title == comic_folder.name
    # 按文件名自然排序
    assert src.pages[0].name == "001.jpg"
    assert src.pages[10].name == "011_spread.jpg"


def test_read_cbz(comic_cbz):
    src = open_source(str(comic_cbz))
    assert src.page_count == 12
    assert src.pages[0].name == "001.jpg"


def test_read_cbz_skips_non_images(tmp_path):
    cbz = tmp_path / "mixed.cbz"
    with zipfile.ZipFile(cbz, "w") as z:
        z.writestr("001.jpg", page_bytes(make_page(400, 600)))
        z.writestr("notes.txt", b"hello")
        z.writestr("__MACOSX/._001.jpg", b"junk")
        z.writestr(".hidden.jpg", b"junk")
        z.writestr("002.png", page_bytes(make_page(400, 600), "PNG"))
    src = open_source(str(cbz))
    assert src.page_count == 2
    assert [p.name for p in src.pages] == ["001.jpg", "002.png"]


def test_read_cb7(tmp_path):
    """CB7 用内置 py7zr 读取，不依赖系统安装 7z。"""
    import py7zr

    page = tmp_path / "001.jpg"
    page.write_bytes(page_bytes(make_page(400, 600)))
    cb7 = tmp_path / "book.cb7"
    with py7zr.SevenZipFile(cb7, "w") as archive:
        archive.write(page, "001.jpg")

    src = open_source(str(cb7))
    assert src.page_count == 1
    assert src.pages[0].name == "001.jpg"


def test_read_comicinfo(tmp_path):
    cbz = tmp_path / "meta.cbz"
    with zipfile.ZipFile(cbz, "w") as z:
        z.writestr("001.jpg", page_bytes(make_page(400, 600)))
        z.writestr(
            "ComicInfo.xml",
            '<?xml version="1.0"?><ComicInfo>'
            "<Title>标题</Title><Writer>作者</Writer><Manga>Yes</Manga>"
            "</ComicInfo>",
        )
    src = open_source(str(cbz))
    assert src.title == "标题"
    assert src.author == "作者"
    assert src.right_to_left is True


def test_read_pdf_roundtrip(tmp_path, simple_pages):
    pdf = tmp_path / "src.pdf"
    write_pdf(
        simple_pages,
        str(pdf),
        PdfOptions(device_w=1272, device_h=1696, ppi=300, page_size="device"),
    )
    src = open_source(str(pdf))
    assert src.page_count == len(simple_pages)


def test_read_epub(tmp_path):
    """手工构造一个固定版式 EPUB。"""
    epub = tmp_path / "book.epub"
    img = page_bytes(make_page(600, 800))
    with zipfile.ZipFile(epub, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0"?>'
            '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0">'
            '<rootfiles><rootfile full-path="OEBPS/content.opf" '
            'media-type="application/oebps-package+xml"/></rootfiles></container>',
        )
        z.writestr(
            "OEBPS/content.opf",
            '<?xml version="1.0"?>'
            '<package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
            '<manifest>'
            '<item id="p1" href="p1.xhtml" media-type="application/xhtml+xml"/>'
            '<item id="p2" href="p2.xhtml" media-type="application/xhtml+xml"/>'
            '<item id="i1" href="images/1.jpg" media-type="image/jpeg"/>'
            '<item id="i2" href="images/2.jpg" media-type="image/jpeg"/>'
            '</manifest>'
            '<spine><itemref idref="p1"/><itemref idref="p2"/></spine>'
            "</package>",
        )
        for i in (1, 2):
            z.writestr(
                f"OEBPS/p{i}.xhtml",
                '<?xml version="1.0"?>'
                '<html xmlns="http://www.w3.org/1999/xhtml"><body>'
                f'<img src="images/{i}.jpg"/></body></html>',
            )
            z.writestr(f"OEBPS/images/{i}.jpg", img)

    src = open_source(str(epub))
    assert src.page_count == 2
    assert src.pages[0].data == img


def test_read_azw3(tmp_path, simple_pages):
    from kindletool.writers.azw3 import Azw3Options, write_azw3

    out = tmp_path / "book.azw3"
    write_azw3(
        simple_pages, str(out), Azw3Options(title="书", device_w=1272, device_h=1696)
    )
    src = open_source(str(out))
    assert src.page_count == len(simple_pages)
    for i, (_, data) in enumerate(simple_pages):
        assert src.pages[i].data == data


def test_read_kfx(tmp_path, simple_pages):
    from kindletool.kfx import write_kfx_from_pages

    out = tmp_path / "book.kfx"
    write_kfx_from_pages(simple_pages, str(out))
    src = open_source(str(out))
    assert src.page_count == len(simple_pages)


def test_all_outputs_can_be_inputs(tmp_path, simple_pages):
    """用户要求：输出格式也能当输入。"""
    from kindletool.kfx import write_kfx_from_pages
    from kindletool.writers.azw3 import Azw3Options, write_azw3

    azw3 = tmp_path / "a.azw3"
    kfx = tmp_path / "a.kfx"
    pdf = tmp_path / "a.pdf"
    write_azw3(simple_pages, str(azw3), Azw3Options(device_w=1272, device_h=1696))
    write_kfx_from_pages(simple_pages, str(kfx))
    write_pdf(simple_pages, str(pdf), PdfOptions(device_w=1272, device_h=1696))

    for path in (azw3, kfx, pdf):
        src = open_source(str(path))
        assert src.page_count == len(simple_pages), path.suffix


def test_unsupported_format_raises(tmp_path):
    fake = tmp_path / "x.txt"
    fake.write_text("hi")
    with pytest.raises(SourceError):
        open_source(str(fake))


def test_missing_path_raises():
    with pytest.raises(SourceError):
        open_source("/nonexistent/path.cbz")


def test_empty_archive_raises(tmp_path):
    cbz = tmp_path / "empty.cbz"
    with zipfile.ZipFile(cbz, "w") as z:
        z.writestr("readme.txt", b"nothing here")
    with pytest.raises(SourceError):
        open_source(str(cbz))


def test_probe_ok(comic_cbz):
    result = probe(str(comic_cbz))
    assert result["ok"]
    assert result["pages"] == 12


def test_probe_error(tmp_path):
    fake = tmp_path / "x.txt"
    fake.write_text("hi")
    result = probe(str(fake))
    assert not result["ok"]
    assert "error" in result


# --------------------------------------------------------------------------
# PDF 写入
# --------------------------------------------------------------------------

def test_pdf_roundtrip(tmp_path, simple_pages):
    out = tmp_path / "out.pdf"
    write_pdf(
        simple_pages,
        str(out),
        PdfOptions(title="标题", author="作者", device_w=1272, device_h=1696, ppi=300),
    )
    with pymupdf.open(out) as doc:
        assert doc.page_count == len(simple_pages)
        meta = doc.metadata
        assert meta["title"] == "标题"
        assert meta["author"] == "作者"
        # 页面尺寸按 300 ppi 换算
        rect = doc[0].rect
        assert abs(rect.width - 1272 * 72 / 300) < 1
        assert abs(rect.height - 1696 * 72 / 300) < 1


def test_pdf_images_are_embedded(tmp_path, simple_pages):
    out = tmp_path / "out.pdf"
    write_pdf(simple_pages, str(out), PdfOptions(device_w=1272, device_h=1696))
    with pymupdf.open(out) as doc:
        images = doc[0].get_images(full=True)
        assert len(images) >= 1


def test_pdf_page_size_from_image(tmp_path, simple_pages):
    out = tmp_path / "out.pdf"
    write_pdf(simple_pages, str(out), PdfOptions(page_size="image", ppi=300))
    with pymupdf.open(out) as doc:
        rect = doc[0].rect
        assert abs(rect.width - 1272 * 72 / 300) < 1


def test_pdf_empty_raises(tmp_path):
    with pytest.raises(ValueError):
        write_pdf([], str(tmp_path / "x.pdf"), PdfOptions())


def test_pdf_png_pages(tmp_path):
    pages = [("png", page_bytes(make_page(600, 800), "PNG"))]
    out = tmp_path / "png.pdf"
    write_pdf(pages, str(out), PdfOptions(device_w=600, device_h=800))
    with pymupdf.open(out) as doc:
        assert doc.page_count == 1


def test_is_page_member_filters_metadata():
    from kindletool.readers import is_page_member

    assert is_page_member("dir/001.jpg")
    assert is_page_member("001.PNG")
    assert not is_page_member("__MACOSX/._001.jpg")
    assert not is_page_member(".hidden.jpg")
    assert not is_page_member("dir/notes.txt")
    assert not is_page_member("dir/.hidden/001.jpg")


def test_read_rar_fixture():
    """真实 RAR5 样本（两个 JPG）。打包后由自带 7-Zip 解压。"""
    import shutil

    from kindletool import tooling

    if tooling.find_seven_zip() is None and not (
        shutil.which("unrar") or shutil.which("bsdtar")
    ):
        pytest.skip("环境中没有可用的 RAR 解压工具")

    rar = Path(__file__).parent / "fixtures" / "sample.rar"
    src = open_source(str(rar))
    assert src.page_count == 2
    assert [p.name for p in src.pages] == ["001.jpg", "002.jpg"]


def test_extract_with_7z_skips_macos_metadata(tmp_path):
    """自带 7-Zip 解压后同样过滤 __MACOSX/._* 与隐藏文件。"""
    import py7zr

    from kindletool import tooling
    from kindletool.readers import _extract_with_7z

    tool = tooling.find_seven_zip()
    if tool is None:
        pytest.skip("需要先构建自带 7-Zip（node scripts/build-7zip.mjs）")

    src = tmp_path / "src"
    src.mkdir()
    page = src / "001.jpg"
    page.write_bytes(page_bytes(make_page(400, 600)))
    apple = tmp_path / "._001.jpg"
    apple.write_bytes(b"resource fork")
    hidden = tmp_path / ".hidden.jpg"
    hidden.write_bytes(b"hidden")

    archive_path = tmp_path / "book.cb7"
    with py7zr.SevenZipFile(archive_path, "w") as archive:
        archive.write(page, "001.jpg")
        archive.write(apple, "__MACOSX/._001.jpg")
        archive.write(hidden, ".hidden.jpg")

    pages = _extract_with_7z(tool, str(archive_path))
    assert [name for name, _ in pages] == ["001.jpg"]
