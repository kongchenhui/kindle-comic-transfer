"""KF8（AZW3）固定版式漫画写入器。

自研实现，不依赖 kindlegen / Kindle Previewer（kindlegen 是已停更的 Intel
二进制，arm64 Mac 上要 Rosetta）。

容器：PalmDB + MOBI 头 + EXTH。每页一个 XHTML，图片作为独立记录存放，
XHTML 里用 kindle:embed:XXXX 引用图片记录号。

文本流的布局（KF8 的骨架/块模型）：
  对每个文件：先写骨架（挖掉图片标签的 XHTML），再把该文件的块依次追加在后面。
  块在文本里的物理位置是「文件末尾」，而 insert_pos 记录它「本该插入骨架的
  位置」——后者用于位置映射。SKEL 索引记录每个文件的骨架起点、长度、块数；
  CHNK 索引记录每块的 insert_pos、所属文件、序号、在块区内的偏移与长度。

固定版式由 EXTH 122/123/126/127/128 声明，页面原始分辨率写在 viewport 里，
这决定了 Kindle 按原生像素渲染、不产生白边。
"""

from __future__ import annotations

import io
import random
import struct
import time
import uuid
from dataclasses import dataclass
from html import escape
from io import BytesIO

from PIL import Image

RECORD_SIZE = 0x1000
NULL_INDEX = 0xFFFFFFFF
PALMDOC_COMPRESSION = 2
UNCOMPRESSED = 1

# MOBI 头字段偏移（相对记录 0 起始）
OFF_COMPRESSION = 0
OFF_TEXT_LENGTH = 4
OFF_LAST_TEXT_RECORD = 8
OFF_RECORD_SIZE = 10
OFF_MOBI_MAGIC = 16
OFF_HEADER_LENGTH = 20
OFF_BOOK_TYPE = 24
OFF_ENCODING = 28
OFF_UID = 32
OFF_FILE_VERSION = 36
OFF_FIRST_NON_TEXT = 80
OFF_TITLE_OFFSET = 84
OFF_TITLE_LENGTH = 88
OFF_LANGUAGE = 92
OFF_MIN_VERSION = 104
OFF_FIRST_IMAGE = 108
OFF_EXTH_FLAGS = 128
# 以下字段规范要求填 0xFFFFFFFF（表示「没有」）。留 0 会被解读成记录号 0。
OFF_UNKNOWN_164 = 164
OFF_DRM_OFFSET = 168
OFF_DRM_COUNT = 172
OFF_FDST_RECORD = 192
OFF_FDST_COUNT = 196
OFF_FCIS_RECORD = 200
OFF_FCIS_COUNT = 204
OFF_FLIS_RECORD = 208
OFF_FLIS_COUNT = 212
OFF_UNKNOWN_E0 = 224
OFF_UNKNOWN_E8 = 232
OFF_UNKNOWN_EC = 236
OFF_EXTRA_DATA_FLAGS = 240
OFF_NCX_INDEX = 244
OFF_CHUNK_INDEX = 248
OFF_SKEL_INDEX = 252
OFF_DATP_INDEX = 256
OFF_GUIDE_INDEX = 260

# MOBI 头的 Locale 字段只放主语言号（低字节），Windows LANGID 的主语言部分
_LOCALE_BY_LANGUAGE = {
    "zh": 0x0004, "ja": 0x11, "en": 0x09, "ko": 0x12,
    "fr": 0x0C, "de": 0x07, "es": 0x0A, "ru": 0x19,
    "pt": 0x16, "it": 0x10,
}

# MOBI 头固定 264 字节，从记录 0 起始算起（不含前面 16 字节的 PalmDOC 头）。
# EXTH 紧跟在 MOBI 头之后，所以它的绝对偏移是 16 + 264 = 280。
# 早先写成 264，漏算了 PalmDOC 头——Kindle 按 16 + header_length 定位 EXTH，
# 于是读到垃圾数据，所有元数据失效，书在图书馆里不显示。
MOBI_HEADER_LENGTH = 264
PALMDOC_HEADER_LENGTH = 16
OFF_EXTH = PALMDOC_HEADER_LENGTH + MOBI_HEADER_LENGTH

# EXTH 记录号
EXTH_AUTHOR = 100
EXTH_ASIN = 113
EXTH_FIXED_LAYOUT = 122
EXTH_BOOK_TYPE = 123
EXTH_ORIENTATION_LOCK = 124
EXTH_ORIGINAL_RESOLUTION = 126
EXTH_ZERO_GUTTER = 127
EXTH_ZERO_MARGIN = 128
EXTH_REGION_MAGNIFICATION = 132
EXTH_NUM_RESOURCES = 125
EXTH_COVER_OFFSET = 201
EXTH_THUMB_OFFSET = 202
EXTH_FAKE_COVER = 203
EXTH_CDE_TYPE = 501
EXTH_UPDATED_TITLE = 503
EXTH_LANGUAGE = 524
EXTH_WRITING_MODE = 525
EXTH_PAGE_PROGRESSION = 527
EXTH_OVERRIDE_FONTS = 528
EXTH_THUMBNAIL_URI = 129

FLIS = (
    b"FLIS\0\0\0\x08\0\x41\0\0\0\0\0\0\xff\xff\xff\xff"
    b"\0\x01\0\x03\0\0\0\x03\0\0\0\x01" + b"\xff" * 4
)


class Azw3Error(ValueError):
    pass


# --------------------------------------------------------------------------
# 基础编码
# --------------------------------------------------------------------------

def align_block(raw: bytes, multiple: int = 4, pad: bytes = b"\0") -> bytes:
    extra = len(raw) % multiple
    return raw if extra == 0 else raw + pad * (multiple - extra)


def encint(value: int) -> bytes:
    """变宽整数：每字节低 7 位是数据，高位在前，末字节最高位为 1 标记结束。"""
    if value < 0:
        raise ValueError("变宽整数不能为负")
    groups = []
    while True:
        groups.append(value & 0x7F)
        value >>= 7
        if not value:
            break
    groups.reverse()
    out = bytearray(groups)
    out[-1] |= 0x80
    return bytes(out)


def decint(raw: bytes, pos: int = 0) -> tuple[int, int]:
    """解码变宽整数，返回 (值, 消耗的字节数)。"""
    value = 0
    consumed = 0
    while pos + consumed < len(raw):
        b = raw[pos + consumed]
        consumed += 1
        value = (value << 7) | (b & 0x7F)
        if b & 0x80:
            return value, consumed
    raise Azw3Error("变宽整数数据不完整")


def to_base(num: int, base: int = 32, min_digits: int = 0) -> str:
    """转成 Kindle 的 base-N 字符串（数字 + 大写字母）。"""
    digits = "0123456789ABCDEFGHIJKLMNOPQRSTUV"
    if num == 0:
        return "0" * max(1, min_digits)
    ans = []
    while num:
        ans.append(digits[num % base])
        num //= base
    if len(ans) < min_digits:
        ans.extend("0" * (min_digits - len(ans)))
    ans.reverse()
    return "".join(ans)


def _exth_record(code: int, payload: bytes) -> bytes:
    return struct.pack(">II", code, len(payload) + 8) + payload


def _exth_int(code: int, value: int) -> bytes:
    return struct.pack(">III", code, 12, value)


def _exth_text(code: int, value: str) -> bytes:
    return _exth_record(code, value.encode("utf-8"))


def build_exth(
    title: str,
    author: str,
    language: str,
    original_resolution: str,
    page_progression: str,
    writing_mode: str,
    cover_offset: int | None,
    thumbnail_offset: int | None,
    num_resources: int,
    asin: str,
    cde_type: str = "PDOC",
) -> bytes:
    """构造 EXTH 段。"""
    out = BytesIO()
    nrecs = 0

    def put(raw: bytes) -> None:
        nonlocal nrecs
        out.write(raw)
        nrecs += 1

    if author:
        put(_exth_text(EXTH_AUTHOR, author))
    if title:
        put(_exth_text(EXTH_UPDATED_TITLE, title))
    if language:
        put(_exth_text(EXTH_LANGUAGE, language))
    put(_exth_text(EXTH_ASIN, asin))

    # 固定版式声明：漫画能全屏显示的关键
    put(_exth_text(EXTH_FIXED_LAYOUT, "true"))
    put(_exth_text(EXTH_BOOK_TYPE, "comic"))
    put(_exth_text(EXTH_ORIENTATION_LOCK, "none"))
    put(_exth_text(EXTH_ORIGINAL_RESOLUTION, original_resolution))
    put(_exth_text(EXTH_ZERO_GUTTER, "true"))
    put(_exth_text(EXTH_ZERO_MARGIN, "true"))
    put(_exth_text(EXTH_REGION_MAGNIFICATION, "true"))

    if writing_mode:
        put(_exth_text(EXTH_WRITING_MODE, writing_mode))
    if page_progression:
        put(_exth_text(EXTH_PAGE_PROGRESSION, page_progression))
    put(_exth_text(EXTH_OVERRIDE_FONTS, "true"))
    put(_exth_text(EXTH_CDE_TYPE, cde_type))

    if cover_offset is not None:
        put(_exth_int(EXTH_COVER_OFFSET, cover_offset))
        put(_exth_int(EXTH_FAKE_COVER, 0))
    if thumbnail_offset is not None:
        put(_exth_int(EXTH_THUMB_OFFSET, thumbnail_offset))
        put(_exth_record(EXTH_THUMBNAIL_URI, f"kindle:embed:{to_base(thumbnail_offset, 32, 4)}".encode()))

    put(_exth_int(EXTH_NUM_RESOURCES, num_resources))

    body = out.getvalue()
    pad = b"\0" * (4 - len(body) % 4)
    return b"EXTH" + struct.pack(">II", len(body) + 12, nrecs) + body + pad


# --------------------------------------------------------------------------
# XHTML
# --------------------------------------------------------------------------

IMG_MARKER = b"<!--IMG-->"


def page_xhtml(width: int, height: int, title: str, panel_view: bool = False) -> bytes:
    """生成一页的 XHTML，图片标签位置放占位符 IMG_MARKER。

    viewport 设为图片像素尺寸，Kindle 据此按原生分辨率渲染；
    零边距 + text-align:center 保证图片居中无白边。
    """
    extra = '<div style="display:none;">.</div>\n' if panel_view else ""
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<!DOCTYPE html>\n"
        '<html xmlns="http://www.w3.org/1999/xhtml">\n'
        "<head>\n"
        f"<title>{escape(title, quote=True)}</title>\n"
        f'<meta name="viewport" content="width={width}, height={height}"/>\n'
        "</head>\n"
        '<body style="margin:0;padding:0;">\n'
        '<div style="text-align:center;">\n'
        f"{extra}"
        f"{IMG_MARKER.decode()}\n"
        "</div>\n"
        "</body>\n"
        "</html>\n"
    ).encode("utf-8")


# --------------------------------------------------------------------------
# 文本记录
# --------------------------------------------------------------------------

def split_text_records(text: bytes) -> list[bytes]:
    """把文本切成 4096 字节的记录。

    文本流是纯 ASCII 的 XHTML（标题也限定为 ASCII），所以不会出现跨记录的
    多字节字符，每条记录后跟一个字节表示重叠长度（恒为 0）——extra_data_flags
    的最低位声明了这个尾随长度字节的存在。

    文本记录不压缩：XHTML 每页只有几百字节，图片才占体积，而 PalmDOC 的
    「空格 + 字符」打包码与回溯引用码空间重叠，自行实现容易出错。
    """
    if not text.isascii():
        raise Azw3Error("文本流必须为纯 ASCII")
    return [text[i : i + RECORD_SIZE] for i in range(0, len(text), RECORD_SIZE)]


# --------------------------------------------------------------------------
# 索引表
# --------------------------------------------------------------------------

@dataclass
class IndexEntry:
    """索引表里的一条记录。"""

    key: bytes
    tags: dict[int, list[int]]


class Index:
    """KF8 的 INDX 索引表。"""

    HEADER_LENGTH = 192
    control_byte_count = 1

    # (标签号, 每条值数, 位掩码, 是否结束标志)
    tag_types: tuple = ((0, 0, 0, 1),)

    _MASK_SHIFTS = {1: 0, 2: 1, 3: 0, 4: 2, 8: 3, 12: 2, 16: 4, 32: 5, 48: 4, 64: 6, 128: 7, 192: 6}

    def __init__(self, entries: list[IndexEntry], cncx_strings: list[str] | None = None) -> None:
        self.entries = entries
        self.cncx_strings = cncx_strings or []

    @classmethod
    def generate_tagx(cls) -> bytes:
        byts = bytearray()
        for number, vpe, mask, end in cls.tag_types:
            byts += struct.pack(">BBBB", number, vpe, mask, end)
        return b"TAGX" + struct.pack(">II", 12 + len(byts), cls.control_byte_count) + bytes(byts)

    def _control_bytes(self, entry: IndexEntry) -> list[int]:
        cbs = []
        ans = 0
        for number, vpe, mask, end in self.tag_types:
            if end == 1:
                cbs.append(ans)
                ans = 0
                continue
            values = entry.tags.get(number, [])
            nentries = len(values) // vpe
            ans |= mask & (nentries << self._MASK_SHIFTS[mask])
        if len(cbs) != self.control_byte_count:
            raise Azw3Error("索引条目控制字节数不匹配")
        return cbs

    def build(self) -> list[bytes]:
        index_blocks = [BytesIO()]
        idxt_blocks = [BytesIO()]
        record_counts = [0]
        last_indices = [b""]
        RECORD_LIMIT = 0x10000 - self.HEADER_LENGTH - 1048

        for entry in self.entries:
            buf = BytesIO()
            buf.write(bytes([len(entry.key)]) + entry.key)
            buf.write(bytes(self._control_bytes(entry)))
            for number, _vpe, _mask, _end in self.tag_types:
                for val in entry.tags.get(number, []):
                    buf.write(encint(val))
            raw = buf.getvalue()

            offset = index_blocks[-1].tell()
            idxt_pos = idxt_blocks[-1].tell()
            if offset + idxt_pos + len(raw) + 2 > RECORD_LIMIT:
                index_blocks.append(BytesIO())
                idxt_blocks.append(BytesIO())
                record_counts.append(0)
                offset = idxt_pos = 0
                last_indices.append(b"")
            record_counts[-1] += 1
            idxt_blocks[-1].write(struct.pack(">H", self.HEADER_LENGTH + offset))
            index_blocks[-1].write(raw)
            last_indices[-1] = entry.key

        index_records = []
        for block, idxt, count in zip(index_blocks, idxt_blocks, record_counts):
            block_bytes = align_block(block.getvalue())
            idxt_bytes = align_block(b"IDXT" + idxt.getvalue())
            header = BytesIO()
            header.write(b"INDX")                                    # 0-4   签名
            header.write(struct.pack(">I", self.HEADER_LENGTH))       # 4-8   头长
            header.write(b"\0" * 4)                                   # 8-12  未知
            header.write(struct.pack(">I", 1))                        # 12-16 类型：1 = 索引记录
            header.write(b"\0" * 4)                                   # 16-20 未知
            header.write(struct.pack(">I", self.HEADER_LENGTH + len(block_bytes)))
            header.write(struct.pack(">I", count))
            header.write(b"\xff" * 8)
            header.write(b"\0" * 156)
            index_records.append(header.getvalue() + block_bytes + idxt_bytes)

        tagx = self.generate_tagx()

        # 索引头里的几何信息：每个索引记录一条 (末键, 条目数)
        geometry = BytesIO()
        idxt_parts = [b"IDXT"]
        pos = self.HEADER_LENGTH + len(tagx)
        for last_idx, num in zip(last_indices, record_counts):
            start = geometry.tell()
            idxt_parts.append(struct.pack(">H", pos))
            geometry.write(bytes([len(last_idx)]) + last_idx)
            geometry.write(struct.pack(">H", num))
            pos += geometry.tell() - start
        geometry_bytes = align_block(geometry.getvalue())
        idxt = align_block(b"".join(idxt_parts))

        cncx_records, cncx_offsets = self._build_cncx()

        header = BytesIO()
        header.write(b"INDX")
        header.write(struct.pack(">I", self.HEADER_LENGTH))        # 4-8   头长
        header.write(b"\0" * 8)                                    # 8-16  未知
        header.write(struct.pack(">I", 2))                         # 16-20 类型
        header.write(struct.pack(">I", self.HEADER_LENGTH + len(tagx) + len(geometry_bytes)))
        header.write(struct.pack(">I", len(index_records)))        # 24-28 记录数
        header.write(struct.pack(">I", 65001))                     # 28-32 编码
        header.write(b"\xff" * 4)                                  # 32-36 未知
        header.write(struct.pack(">I", sum(record_counts)))        # 36-40 条目数
        header.write(struct.pack(">I", 0))                         # 40-44 ORDT 偏移
        header.write(struct.pack(">I", 0))                         # 44-48 LIGT 偏移
        header.write(struct.pack(">I", 0))                         # 48-52 ORDT/LIGT 条目数
        header.write(struct.pack(">I", len(cncx_records)))         # 52-56 CNCX 记录数
        header.write(b"\0" * 124)                                  # 56-180 未知
        header.write(struct.pack(">I", self.HEADER_LENGTH))        # 180-184 TAGX 偏移
        header.write(b"\0" * 8)                                    # 184-192 未知
        header.write(align_block(tagx))
        header.write(geometry_bytes)
        header.write(idxt)

        return [header.getvalue()] + index_records + cncx_records

    def _build_cncx(self) -> tuple[list[bytes], dict[str, int]]:
        """CNCX 记录：每个字符串是 <变宽长度><UTF-8>，返回记录与各字符串的偏移。"""
        if not self.cncx_strings:
            return [], {}
        records: list[bytes] = []
        offsets: dict[str, int] = {}
        buf = BytesIO()
        RECORD_LIMIT = 0x10000 - 1024
        base = 0
        for s in self.cncx_strings:
            utf8 = s[:500].encode("utf-8")
            raw = encint(len(utf8)) + utf8
            if buf.tell() + len(raw) > RECORD_LIMIT:
                records.append(align_block(buf.getvalue()))
                base = len(records) * 0x10000
                buf.seek(0)
                buf.truncate(0)
            offsets[s] = base + buf.tell()
            buf.write(raw)
        val = buf.getvalue()
        if val:
            records.append(align_block(val))
        return records, offsets

    def cncx_offsets(self) -> dict[str, int]:
        """各 CNCX 字符串的偏移（不构建索引记录）。"""
        return self._build_cncx()[1]


class SkelIndex(Index):
    tag_types = (
        (1, 1, 3, 0),    # chunk_count
        (6, 2, 12, 0),   # geometry (start_pos, length)
        (0, 0, 0, 1),
    )


class ChunkIndex(Index):
    tag_types = (
        (2, 1, 1, 0),    # cncx_offset
        (3, 1, 2, 0),    # file_number
        (4, 1, 4, 0),    # sequence_number
        (6, 2, 8, 0),    # geometry (start_pos, length)
        (0, 0, 0, 1),
    )


# --------------------------------------------------------------------------
# 写入器
# --------------------------------------------------------------------------

@dataclass
class Azw3Options:
    title: str = ""
    author: str = ""
    language: str = "zh-CN"
    device_w: int = 0
    device_h: int = 0
    right_to_left: bool = True
    panel_view: bool = False
    asin: str = ""


@dataclass
class _Page:
    xhtml: bytes
    image: bytes
    image_fmt: str
    width: int
    height: int


def write_azw3(pages: list[tuple[str, bytes]], output_path: str, opts: Azw3Options) -> None:
    """把页面图片写成 KF8 固定版式漫画。pages: [(格式, 数据)]。"""
    if not pages:
        raise Azw3Error("至少需要一页")
    if opts.device_w <= 0 or opts.device_h <= 0:
        raise Azw3Error("固定版式必须指定设备分辨率")

    built: list[_Page] = []
    for i, (fmt, data) in enumerate(pages):
        with Image.open(io.BytesIO(data)) as im:
            w, h = im.size
        title = "cover" if i == 0 else f"page{i:04d}"
        built.append(
            _Page(
                xhtml=page_xhtml(w, h, title, panel_view=opts.panel_view),
                image=data,
                image_fmt=fmt,
                width=w,
                height=h,
            )
        )

    # 记录布局：0 头 | 文本记录 | SKEL | CHNK | 图片 | 缩略图 | FDST | FLIS | FCIS | EOF
    # 图片记录号 = first_image + i，而 first_image 取决于文本记录数与索引记录数。
    # 索引记录数只跟页数有关（每页一条），所以先算一遍再定稿。
    def build_text(_unused: int = 0) -> tuple[bytes, list[IndexEntry], list[tuple]]:
        text = bytearray()
        skels: list[IndexEntry] = []
        rows: list[tuple[int, str, int, int, int, int]] = []
        seq = 0
        for file_no, page in enumerate(built):
            idx = page.xhtml.find(IMG_MARKER)
            skeleton = page.xhtml[:idx] + page.xhtml[idx + len(IMG_MARKER) :]
            # aid 必须是 base32 编码的字符串；CHNK 索引的 CNCX 选择器会引用它
            # （读取器用 idtext[12:-2] 从 "P-//*[@aid='XXXX']" 里取出来）。
            aid = to_base(file_no, 32, 4)
            # kindle:embed 的编号从 1 开始，对应资源区里的第 N 项（资源区从
            # first_image 那条记录起算）。用绝对记录号会让读取器索引错位——
            # calibre 的 resource_href 是 resource_map[num - 1]。
            # mime 参数不能省：读取器靠它区分图片与字体。
            mime = "image/png" if page.image_fmt == "png" else "image/jpeg"
            img_tag = (
                f'<img aid="{aid}" width="{page.width}" height="{page.height}" '
                f'src="kindle:embed:{to_base(file_no + 1, 32, 4)}?mime={mime}"/>'
            ).encode()
            skel_start = len(text)
            text += skeleton
            # geometry.start 是「该块在本文件块区内的偏移」。每个文件只有一块，
            # 所以恒为 0；写成骨架长度会让读取器把块放错位置。
            chunk_start = 0
            text += img_tag
            skels.append(
                IndexEntry(
                    key=f"SKEL{file_no:010}".encode(),
                    tags={
                        1: [1, 1],   # chunk_count 写两遍
                        6: [skel_start, len(skeleton), skel_start, len(skeleton)],
                    },
                )
            )
            # CHNK 的 CNCX 字符串格式是 "{前缀}-//*[@aid='{aid}']"，
            # 读取器靠固定的 [12:-2] 切片取出 aid，写成 "P-0" 会取到空串。
            selector = f"P-//*[@aid='{aid}']"
            rows.append((skel_start + idx, selector, file_no, seq, chunk_start, len(img_tag)))
            seq += 1
        return bytes(text), skels, rows

    # 用占位记录号生成一遍，量出文本记录数与索引记录数。
    # 注意：探测时索引表必须带真实条目——CHNK 的 CNCX 记录只有在有条目时才会产生，
    # 用空表探测会少算一条记录，导致 first_image 偏小、缩略图被当成页面。
    probe_text, probe_skels, probe_rows = build_text(0)
    probe_skel_records = len(SkelIndex(probe_skels).build())
    probe_chunk_entries = [
        IndexEntry(
            key=f"{c[0]:010}".encode(),
            tags={2: [0], 3: [c[2]], 4: [c[3]], 6: [c[4], c[5]]},
        )
        for c in probe_rows
    ]
    probe_chunk_records = len(
        ChunkIndex(probe_chunk_entries, [c[1] for c in probe_rows]).build()
    )
    text_record_count = len(split_text_records(probe_text))
    first_image = 1 + text_record_count + probe_skel_records + probe_chunk_records

    text_bytes, skel_entries, chunk_rows = build_text(first_image)

    # 文本记录：ASCII XHTML，不压缩，每条记录尾随一个重叠长度字节（恒为 0）
    records: list[bytes | None] = [None]
    for body in split_text_records(text_bytes):
        records.append(body + struct.pack(">B", 0))

    last_text_record = len(records) - 1
    first_non_text = last_text_record + 1

    # SKEL 索引
    skel_records = SkelIndex(skel_entries).build()
    skel_index_pos = len(records)
    records.extend(skel_records)

    # CHNK 索引：cncx_offset 要等 CNCX 建好才知道，所以建两遍
    chunk_strings = [c[1] for c in chunk_rows]
    chunk_entries = [
        IndexEntry(
            key=f"{c[0]:010}".encode(),
            tags={
                2: [0],                 # cncx_offset，下面回填
                3: [c[2]],              # file_number
                4: [c[3]],              # sequence_number
                6: [c[4], c[5]],        # geometry
            },
        )
        for c in chunk_rows
    ]
    offsets = ChunkIndex(chunk_entries, chunk_strings).cncx_offsets()
    for entry, row in zip(chunk_entries, chunk_rows):
        entry.tags[2] = [offsets.get(row[1], 0)]
    chunk_records_bytes = ChunkIndex(chunk_entries, chunk_strings).build()
    chunk_index_pos = len(records)
    records.extend(chunk_records_bytes)

    # 图片资源
    for page in built:
        records.append(page.image)

    cover_offset = 0
    thumb_offset = None
    try:
        with Image.open(io.BytesIO(built[0].image)) as im:
            thumb = im.convert("RGB")
            thumb.thumbnail((512, 512), Image.Resampling.LANCZOS)
            buf = BytesIO()
            thumb.save(buf, "JPEG", quality=70)
            records.append(buf.getvalue())
            thumb_offset = len(built)
    except Exception:
        thumb_offset = None

    num_resources = len(built) + (1 if thumb_offset is not None else 0)

    fdst_record = len(records)
    records.append(b"FDST" + struct.pack(">LL", 12, 1) + struct.pack(">LL", 0, len(text_bytes)))
    flis_record = len(records)
    records.append(FLIS)
    fcis_record = len(records)
    records.append(
        b"FCIS\x00\x00\x00\x14\x00\x00\x00\x10\x00\x00\x00\x02\x00\x00\x00\x00"
        + struct.pack(">L", len(text_bytes))
        + b"\x00\x00\x00\x00\x00\x00\x00\x28\x00\x00\x00\x00\x00\x00\x00"
        + b"\x28\x00\x00\x00\x08\x00\x01\x00\x01\x00\x00\x00\x00"
    )
    records.append(b"\xe9\x8e\r\n")

    # MOBI 头
    full_title = (opts.title or "comic").encode("utf-8")
    # ASIN 用 32 位小写十六进制：设备上能正常显示的 AZW3 文件名后缀就是这个
    # 形式（KFX 用的是大写 base32，两者不同）。
    asin = opts.asin or uuid.uuid4().hex

    exth = build_exth(
        title=opts.title or "comic",
        author=opts.author,
        language=opts.language,
        original_resolution=f"{opts.device_w}x{opts.device_h}",
        page_progression="rtl" if opts.right_to_left else "ltr",
        writing_mode="horizontal-rl" if opts.right_to_left else "horizontal-lr",
        cover_offset=cover_offset,
        thumbnail_offset=thumb_offset,
        num_resources=num_resources,
        asin=asin,
    )

    rec0 = bytearray(OFF_EXTH)
    struct.pack_into(">H", rec0, OFF_COMPRESSION, UNCOMPRESSED)
    struct.pack_into(">I", rec0, OFF_TEXT_LENGTH, len(text_bytes))
    struct.pack_into(">H", rec0, OFF_LAST_TEXT_RECORD, last_text_record)
    struct.pack_into(">H", rec0, OFF_RECORD_SIZE, RECORD_SIZE)
    rec0[OFF_MOBI_MAGIC : OFF_MOBI_MAGIC + 4] = b"MOBI"
    # header_length 只计 MOBI 头本身（264），不含前面的 PalmDOC 头
    struct.pack_into(">I", rec0, OFF_HEADER_LENGTH, MOBI_HEADER_LENGTH)
    struct.pack_into(">I", rec0, OFF_BOOK_TYPE, 2)
    struct.pack_into(">I", rec0, OFF_ENCODING, 65001)
    struct.pack_into(">I", rec0, OFF_UID, random.randint(0, 0xFFFFFFFF))
    struct.pack_into(">I", rec0, OFF_FILE_VERSION, 8)
    for off in (40, 44, 48, 52, 56, 60, 64, 68, 72, 76):
        struct.pack_into(">I", rec0, off, NULL_INDEX)
    struct.pack_into(">I", rec0, OFF_FIRST_NON_TEXT, first_non_text)
    struct.pack_into(">I", rec0, OFF_TITLE_OFFSET, OFF_EXTH + len(exth))
    struct.pack_into(">I", rec0, OFF_TITLE_LENGTH, len(full_title))
    locale = _LOCALE_BY_LANGUAGE.get((opts.language or "").split("-")[0].lower(), 0x09)
    struct.pack_into(">I", rec0, OFF_LANGUAGE, locale)
    # min version = 8：读取器靠它判定这是 KF8 文件。留 0 会被当旧 MOBI，
    # 于是 SKEL/CHNK 索引全部忽略，书没有内容、图书馆里也不显示。
    struct.pack_into(">I", rec0, OFF_MIN_VERSION, 8)
    struct.pack_into(">I", rec0, OFF_FIRST_IMAGE, first_image)
    struct.pack_into(">I", rec0, OFF_EXTH_FLAGS, 0b1010000)
    # 规范要求「没有」的字段填 0xFFFFFFFF，留 0 会被误解为记录号 0
    for off in (OFF_UNKNOWN_164, OFF_DRM_OFFSET, OFF_DRM_COUNT,
                OFF_UNKNOWN_E0, OFF_UNKNOWN_E8, OFF_UNKNOWN_EC, OFF_DATP_INDEX):
        struct.pack_into(">I", rec0, off, NULL_INDEX)
    struct.pack_into(">I", rec0, OFF_FDST_RECORD, fdst_record)
    struct.pack_into(">I", rec0, OFF_FDST_COUNT, 1)
    struct.pack_into(">I", rec0, OFF_FCIS_RECORD, fcis_record)
    struct.pack_into(">I", rec0, OFF_FCIS_COUNT, 1)
    struct.pack_into(">I", rec0, OFF_FLIS_RECORD, flis_record)
    struct.pack_into(">I", rec0, OFF_FLIS_COUNT, 1)
    struct.pack_into(">I", rec0, OFF_EXTRA_DATA_FLAGS, 0b1)
    struct.pack_into(">I", rec0, OFF_NCX_INDEX, NULL_INDEX)
    struct.pack_into(">I", rec0, OFF_CHUNK_INDEX, chunk_index_pos)
    struct.pack_into(">I", rec0, OFF_SKEL_INDEX, skel_index_pos)
    struct.pack_into(">I", rec0, OFF_GUIDE_INDEX, NULL_INDEX)

    records[0] = align_block(bytes(rec0) + exth + full_title)

    # PalmDB
    db_title = (opts.title or "comic").encode("ascii", "ignore")[:31].replace(b" ", b"_")
    db_title += b"\0" * (32 - len(db_title))
    now = int(time.time())
    nrecords = len(records)
    with open(output_path, "wb") as f:
        f.write(db_title)
        f.write(struct.pack(">HHIIIIII", 0, 0, now, now, 0, 0, 0, 0))
        f.write(b"BOOKMOBI")
        f.write(struct.pack(">IIH", (2 * nrecords) - 1, 0, nrecords))
        offset = f.tell() + (8 * nrecords) + 2
        for i, rec in enumerate(records):
            f.write(struct.pack(">I", offset))
            f.write(b"\0" + struct.pack(">I", 2 * i)[1:])
            offset += len(rec)  # type: ignore[arg-type]
        f.write(b"\0\0")
        for rec in records:
            f.write(rec)  # type: ignore[arg-type]


def write_azw3_from_results(results, output_path: str, opts: Azw3Options) -> None:
    pages = [(r.format.lower().replace("jpeg", "jpg"), r.data) for r in results]
    write_azw3(pages, output_path, opts)


# --------------------------------------------------------------------------
# 校验：按 KF8 读取器的逻辑从 SKEL/CHNK 索引重建文本
# --------------------------------------------------------------------------

def _read_index_records(data: bytes, records, idx: int) -> tuple[dict[bytes, dict[int, list[int]]], dict[int, str]]:
    """读取一个 INDX 索引，返回 (条目表, CNCX 字符串表)。"""
    from ..mobi import parse_records  # 局部导入避免循环

    header = data[records[idx].offset : records[idx].end]
    if header[:4] != b"INDX":
        raise Azw3Error(f"记录 {idx} 不是 INDX 索引头")
    header_length = struct.unpack_from(">I", header, 4)[0]
    index_type = struct.unpack_from(">I", header, 16)[0]
    if index_type != 2:
        raise Azw3Error(f"记录 {idx} 的 INDX 类型应为 2，实际 {index_type}")
    idxt_offset = struct.unpack_from(">I", header, 20)[0]
    record_count = struct.unpack_from(">I", header, 24)[0]
    ncncx = struct.unpack_from(">I", header, 52)[0]

    # TAGX
    tagx_offset = struct.unpack_from(">I", header, 180)[0]
    tagx = header[tagx_offset:]
    if tagx[:4] != b"TAGX":
        raise Azw3Error("INDX 缺少 TAGX")
    first_entry_offset, control_byte_count = struct.unpack_from(">II", tagx, 4)
    tags = []
    for i in range(12, first_entry_offset, 4):
        tags.append(tuple(tagx[i : i + 4]))  # (标签号, 每条值数, 掩码, 结束标志)

    def read_tag_map(payload: bytes) -> dict[int, list[int]]:
        control = list(payload[:control_byte_count])
        rest = payload[control_byte_count:]
        ptags = []
        for number, vpe, mask, end in tags:
            if end == 1:
                control = control[1:]
                continue
            value = control[0] & mask
            if value == 0:
                continue
            if value == mask:
                if bin(mask).count("1") > 1:
                    # 变长字节数：先读一个变宽整数表示后续总字节数
                    byte_count, consumed = decint(rest)
                    rest = rest[consumed:]
                    values = []
                    total = 0
                    while total < byte_count:
                        v, c = decint(rest)
                        rest = rest[c:]
                        total += c
                        values.append(v)
                    ptags.append((number, values))
                    continue
                count = 1
            else:
                m = mask
                count = value
                while m & 1 == 0:
                    m >>= 1
                    count >>= 1
            values = []
            for _ in range(count * vpe):
                v, c = decint(rest)
                rest = rest[c:]
                values.append(v)
            ptags.append((number, values))
        return dict(ptags)

    table: dict[bytes, dict[int, list[int]]] = {}
    for i in range(idx + 1, idx + 1 + record_count):
        rec = data[records[i].offset : records[i].end]
        if rec[:4] != b"INDX":
            raise Azw3Error(f"索引记录 {i} 不是 INDX")
        rec_idxt = struct.unpack_from(">I", rec, 20)[0]
        if rec[rec_idxt : rec_idxt + 4] != b"IDXT":
            raise Azw3Error(f"索引记录 {i} 缺少 IDXT")
        entry_count = struct.unpack_from(">I", rec, 24)[0]
        positions = [struct.unpack_from(">H", rec, rec_idxt + 4 + 2 * j)[0] for j in range(entry_count)]
        positions.append(rec_idxt)
        for j in range(entry_count):
            start, end = positions[j], positions[j + 1]
            entry = rec[start:end]
            key_len = entry[0]
            key = entry[1 : 1 + key_len]
            table[key] = read_tag_map(entry[1 + key_len :])

    # CNCX
    cncx: dict[int, str] = {}
    if ncncx:
        base = idx + record_count + 1
        record_offset = 0
        for r in range(ncncx):
            raw = data[records[base + r].offset : records[base + r].end]
            pos = 0
            while pos < len(raw):
                # 尾部是 4 字节对齐填充（全 0），没有结束位，直接跳过
                if raw[pos] == 0:
                    break
                length, consumed = decint(raw, pos)
                text = raw[pos + consumed : pos + consumed + length].decode("utf-8", "replace")
                cncx[pos + record_offset] = text
                pos += consumed + length
            record_offset += 0x10000

    return table, cncx


def reconstruct_text(path: str) -> dict:
    """按 KF8 读取器的逻辑重建文本，验证 SKEL/CHNK 索引是否自洽。

    步骤与 calibre 的 Mobi8Reader 一致：
      1. 解出文本流（各文本记录去掉尾随的重叠长度字节后拼接）；
      2. 读 SKEL 表得到每个文件的骨架起点、长度、块数；
      3. 读 CHNK 表得到每块的 insert_pos、所属文件、序号、块区偏移、长度；
      4. 把每块插回骨架的 insert_pos 处，重建出原始 XHTML。
    """
    from ..mobi import parse_records

    with open(path, "rb") as f:
        data = f.read()
    records = parse_records(data)

    rec0 = data[records[0].offset : records[0].end]
    text_length = struct.unpack_from(">I", rec0, OFF_TEXT_LENGTH)[0]
    last_text_record = struct.unpack_from(">H", rec0, OFF_LAST_TEXT_RECORD)[0]
    compression = struct.unpack_from(">H", rec0, OFF_COMPRESSION)[0]
    extra_flags = struct.unpack_from(">I", rec0, OFF_EXTRA_DATA_FLAGS)[0]
    skel_idx = struct.unpack_from(">I", rec0, OFF_SKEL_INDEX)[0]
    chunk_idx = struct.unpack_from(">I", rec0, OFF_CHUNK_INDEX)[0]
    first_image = struct.unpack_from(">I", rec0, OFF_FIRST_IMAGE)[0]

    if compression != UNCOMPRESSED:
        raise Azw3Error("校验器只支持未压缩文本记录")

    # 1. 文本流
    text = bytearray()
    for i in range(1, last_text_record + 1):
        raw = data[records[i].offset : records[i].end]
        if extra_flags & 1:
            # 末尾一个字节是重叠长度（最低 2 位 + 1）
            raw = raw[: len(raw) - ((raw[-1] & 0x03) + 1)]
        text += raw
    text_bytes = bytes(text[:text_length])

    # 2/3. 索引
    skel_table, _ = _read_index_records(data, records, skel_idx)
    chunk_table, cncx = _read_index_records(data, records, chunk_idx)

    files = []
    for key, tags in skel_table.items():
        files.append(
            {
                "name": key.decode("utf-8"),
                "chunk_count": tags[1][0],
                "start": tags[6][0],
                "length": tags[6][1],
            }
        )
    files.sort(key=lambda x: x["name"])

    chunks = []
    for key, tags in chunk_table.items():
        chunks.append(
            {
                "insert_pos": int(key.decode("utf-8")),
                "cncx_offset": tags[2][0],
                "file_number": tags[3][0],
                "sequence": tags[4][0],
                "start": tags[6][0],
                "length": tags[6][1],
            }
        )
    chunks.sort(key=lambda c: c["sequence"])

    # 4. 重建
    parts = []
    ptr = 0
    for f in files:
        base = f["start"] + f["length"]
        skeleton = bytearray(text_bytes[f["start"] : base])
        for _ in range(f["chunk_count"]):
            c = chunks[ptr]
            piece = text_bytes[base : base + c["length"]]
            base += c["length"]
            insert = c["insert_pos"] - f["start"]
            skeleton[insert:insert] = piece
            ptr += 1
        parts.append(bytes(skeleton))

    return {
        "text_length": text_length,
        "actual_text_length": len(text_bytes),
        "file_count": len(files),
        "chunk_count": len(chunks),
        "first_image": first_image,
        "cncx": cncx,
        "parts": parts,
    }
