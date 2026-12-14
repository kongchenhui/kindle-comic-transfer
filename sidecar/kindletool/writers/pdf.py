"""PDF 写入器：每页一张图，页面尺寸等于设备分辨率对应的物理尺寸。

PDF 是最稳妥的输出——Send to Kindle 和 USB 都能保版式，KCC 作者在 5.19.2
白边问题后也推荐 PDF。缺点是不支持虚拟面板和双页，非彩屏机型不同步进度。

页面尺寸按设备像素与 300 ppi 换算，图像按原始像素内嵌（不二次压缩），
由阅读器缩放到屏幕。
"""

from __future__ import annotations

import io
from dataclasses import dataclass

import pymupdf
from PIL import Image


@dataclass
class PdfOptions:
    title: str = ""
    author: str = ""
    language: str = "en-US"
    ppi: int = 300
    # 页面尺寸来源：device 按设备分辨率换算，image 按图片原始尺寸
    page_size: str = "device"
    device_w: int = 0
    device_h: int = 0


def _page_size(image_w: int, image_h: int, opts: PdfOptions) -> tuple[float, float]:
    """返回页面尺寸（PDF 点，1/72 英寸）。"""
    if opts.page_size == "device" and opts.device_w and opts.device_h:
        # 设备分辨率按 ppi 换算成物理尺寸，保持设备宽高比
        ppi = opts.ppi or 300
        return (opts.device_w * 72.0 / ppi, opts.device_h * 72.0 / ppi)
    return (image_w * 72.0 / opts.ppi, image_h * 72.0 / opts.ppi)


def write_pdf(pages: list[tuple[str, bytes]], output_path: str, opts: PdfOptions) -> None:
    """把页面图片写成 PDF。

    pages: [(格式, 数据)]，格式为 'jpg' 或 'png'。
    """
    if not pages:
        raise ValueError("至少需要一页")

    doc = pymupdf.open()
    try:
        for ext, data in pages:
            with Image.open(io.BytesIO(data)) as im:
                iw, ih = im.size

            page_w, page_h = _page_size(iw, ih, opts)
            page = doc.new_page(width=page_w, height=page_h)

            # 图像居中铺满页面：按页面宽高比决定用宽还是高对齐
            scale = min(page_w / iw, page_h / ih)
            draw_w = iw * scale
            draw_h = ih * scale
            x0 = (page_w - draw_w) / 2
            y0 = (page_h - draw_h) / 2

            # JPEG 直接内嵌（不重编码），PNG 也按原样插入
            page.insert_image(
                pymupdf.Rect(x0, y0, x0 + draw_w, y0 + draw_h),
                stream=data,
                keep_proportion=True,
            )

        doc.set_metadata(
            {
                "title": opts.title,
                "author": opts.author,
                "producer": "kindletool",
                "creator": "kindletool",
            }
        )
        doc.set_language(opts.language)
        doc.save(output_path, garbage=4, deflate=True)
    finally:
        doc.close()


def write_pdf_from_results(results, output_path: str, opts: PdfOptions) -> None:
    """从 PageResult 列表写 PDF。"""
    pages = [(r.format.lower().replace("jpeg", "jpg"), r.data) for r in results]
    write_pdf(pages, output_path, opts)
