"""测试夹具：生成各种漫画源文件。"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

FONT_CANDIDATES = [
    # macOS
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
    "/Library/Fonts/Arial.ttf",
    # Windows
    "C:/Windows/Fonts/arial.ttf",
    # Linux（大多来自 fonts-dejavu-core / fonts-liberation，GitHub runner 自带）
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
]


def _font(size: int = 34):
    for path in FONT_CANDIDATES:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return None


def make_page(
    width: int = 1100,
    height: int = 1600,
    number: int = 1,
    margin: int = 100,
    page_number: bool = True,
    color: bool = False,
    black_background: bool = False,
) -> Image.Image:
    """生成一页带白边、边框和页码的测试页。"""
    if color:
        image = Image.new("RGB", (width, height), (250, 245, 235))
        fill = (20, 20, 20)
    elif black_background:
        image = Image.new("L", (width, height), 0)
        fill = 255
    else:
        image = Image.new("L", (width, height), 255)
        fill = 0

    draw = ImageDraw.Draw(image)
    draw.rectangle(
        [margin, margin, width - margin, height - margin], outline=fill, width=8
    )
    draw.line([margin, margin, width - margin, height - margin], fill=fill, width=4)

    font = _font()
    draw.text((width // 2 - 40, height // 2 - 20), str(number), fill=fill, font=font)
    if page_number:
        # 页码位于画面下方、页面底边之上的留白里
        panel_bottom = height - margin
        y = panel_bottom + (height - panel_bottom) // 3
        draw.text((width // 2 - 20, y), str(number * 7 % 100), fill=fill, font=font)
    return image


def page_bytes(image: Image.Image, fmt: str = "JPEG", quality: int = 90) -> bytes:
    buf = io.BytesIO()
    if fmt.upper() == "JPEG":
        image.save(buf, "JPEG", quality=quality)
    else:
        image.save(buf, fmt)
    return buf.getvalue()


@pytest.fixture
def comic_folder(tmp_path: Path) -> Path:
    """10 页竖图 + 1 页跨页 + 1 页彩图。"""
    folder = tmp_path / "comic"
    folder.mkdir()

    sizes = [(1000, 1600), (1200, 1400), (1100, 1600), (1100, 1500), (1200, 1400)]
    for i in range(10):
        w, h = sizes[i % len(sizes)]
        image = make_page(w, h, i + 1)
        (folder / f"{i + 1:03d}.jpg").write_bytes(page_bytes(image))

    spread = make_page(2400, 1600, 99, margin=60)
    (folder / "011_spread.jpg").write_bytes(page_bytes(spread))

    colored = make_page(1100, 1500, 12, color=True)
    (folder / "012_color.jpg").write_bytes(page_bytes(colored))

    return folder


@pytest.fixture
def comic_cbz(tmp_path: Path, comic_folder: Path) -> Path:
    """把文件夹打成 CBZ。"""
    out = tmp_path / "test.cbz"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(comic_folder.iterdir()):
            z.write(p, p.name)
    return out


@pytest.fixture
def simple_pages() -> list[tuple[str, bytes]]:
    """3 页已适配设备的图片，直接喂给写入器。"""
    pages = []
    for i in range(3):
        image = Image.new("L", (1272, 1696), 255)
        draw = ImageDraw.Draw(image)
        draw.rectangle([60, 60, 1212, 1636], outline=0, width=8)
        draw.text((600, 800), str(i + 1), fill=0, font=_font())
        pages.append(("jpg", page_bytes(image)))
    return pages
