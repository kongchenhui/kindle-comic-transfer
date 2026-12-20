"""MOBI / AZW3 容器：读（解析记录）与写（生成固定版式漫画）。

格式事实（字段偏移、记录布局）来自公开的 MOBI 格式描述，
实现为自行编写的解析与序列化代码。

容器结构：
  PalmDB 头（78 字节）
  记录信息表（每条 8 字节：4 字节偏移 + 1 字节属性 + 3 字节 ID）
  2 字节填充
  记录数据

第 0 条记录是 MOBI 头：前 16 字节是 PalmDOC 头，之后是 MOBI 头与 EXTH。
图片作为独立记录存放，MOBI 头的 first_image_index 指向第一条图片记录。
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

PALMDB_HEADER_LEN = 78
RECORD_INFO_LEN = 8
SIGNATURE = b"BOOKMOBI"

# MOBI 头内字段偏移（相对记录 0 起始）
OFF_PALMDOC_COMPRESSION = 0
OFF_TEXT_LENGTH = 4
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
OFF_FIRST_IMAGE = 108
OFF_EXTH_FLAGS = 128
OFF_FDST_RECORD = 192
OFF_FDST_COUNT = 196
OFF_FCIS_RECORD = 200
OFF_FLIS_RECORD = 208
OFF_EXTRA_DATA_FLAGS = 240
OFF_NCX_INDEX = 244
OFF_CHUNK_INDEX = 248
OFF_SKEL_INDEX = 252
OFF_GUIDE_INDEX = 260
OFF_EXTH = 264

# EXTH 记录号
EXTH_AUTHOR = 100
EXTH_PUBLISHER = 101
EXTH_DESCRIPTION = 103
EXTH_ASIN = 113
EXTH_KF8_HEADER_INDEX = 121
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

NULL_INDEX = 0xFFFFFFFF

# 非图片记录的开头特征
NON_IMAGE_MAGICS = (
    b"FLIS", b"FCIS", b"FDST", b"DATP", b"SRCS", b"PAGE", b"CMET",
    b"AUDI", b"VIDE", b"RESC", b"BOUNDARY", b"CRES", b"CONT", b"kindle:",
    b"\xe9\x8e\r\n",
)


class MobiError(ValueError):
    pass


def detect_image_ext(data: bytes) -> str | None:
    """按魔数判断图片类型。"""
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:4] == b"GIF8":
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data[:2] == b"BM":
        return "bmp"
    return None


@dataclass
class MobiRecord:
    """一条 PalmDB 记录。"""

    index: int
    offset: int
    end: int


@dataclass
class MobiParsed:
    """解析结果。"""

    title: str = ""
    author: str = ""
    images: list[tuple[str, bytes]] = field(default_factory=list)
    page_progression: str = ""
    writing_mode: str = ""
    record_count: int = 0
    file_version: int = 0
    exth: dict[int, list[bytes]] = field(default_factory=dict)
    first_image_index: int = 0


def parse_records(data: bytes) -> list[MobiRecord]:
    """解析 PalmDB 记录表。"""
    if data[60:68] != SIGNATURE:
        raise MobiError("不是 MOBI 文件（缺少 BOOKMOBI 签名）")
    (num_records,) = struct.unpack_from(">H", data, 76)
    offsets = []
    for i in range(num_records):
        (off,) = struct.unpack_from(">I", data, PALMDB_HEADER_LEN + i * RECORD_INFO_LEN)
        offsets.append(off)
    offsets.append(len(data))
    return [MobiRecord(i, offsets[i], offsets[i + 1]) for i in range(num_records)]


def parse_exth(rec0: bytes, header_length: int) -> dict[int, list[bytes]]:
    """解析 EXTH 记录。

    EXTH 紧跟在 MOBI 头之后，位置是 16 + header_length：header_length 只计
    MOBI 头本身（通常 264），前面还有 16 字节的 PalmDOC 头。
    """
    exth_start = 16 + header_length
    if rec0[exth_start : exth_start + 4] != b"EXTH":
        return {}
    (count,) = struct.unpack_from(">I", rec0, exth_start + 8)
    pos = exth_start + 12
    out: dict[int, list[bytes]] = {}
    for _ in range(count):
        if pos + 8 > len(rec0):
            break
        rec_type, rec_len = struct.unpack_from(">II", rec0, pos)
        if rec_len < 8 or pos + rec_len > len(rec0):
            break
        out.setdefault(rec_type, []).append(rec0[pos + 8 : pos + rec_len])
        pos += rec_len
    return out


def mobi_book_key_from_file(path: str) -> tuple[str, str]:
    """只读第 0 条记录，取 Kindle 缩略图需要的 ASIN 与 CDE 类型。

    不加载图片记录；非 MOBI/AZW3 文件抛 MobiError。
    """
    with open(path, "rb") as f:
        header = f.read(PALMDB_HEADER_LEN)
        if len(header) < PALMDB_HEADER_LEN or header[60:68] != SIGNATURE:
            raise MobiError("不是 MOBI 文件（缺少 BOOKMOBI 签名）")
        # 记录表紧跟在 PalmDB 头后；第 0 条记录的偏移/长度就是最前面的 8 字节。
        rec_info = f.read(RECORD_INFO_LEN)
        if len(rec_info) < RECORD_INFO_LEN:
            raise MobiError("MOBI 记录表缺失")
        (rec0_offset, rec0_length) = struct.unpack_from(">II", rec_info, 0)
        f.seek(rec0_offset)
        rec0 = f.read(rec0_length)
    if rec0[OFF_MOBI_MAGIC : OFF_MOBI_MAGIC + 4] != b"MOBI":
        raise MobiError("第 0 条记录不是 MOBI 头")
    (header_length,) = struct.unpack_from(">I", rec0, OFF_HEADER_LENGTH)
    (exth_flags,) = struct.unpack_from(">I", rec0, OFF_EXTH_FLAGS)
    exth = parse_exth(rec0, header_length) if exth_flags & 0x40 else {}
    return _exth_text(exth, EXTH_ASIN), _exth_text(exth, EXTH_CDE_TYPE)


def _exth_text(exth: dict[int, list[bytes]], code: int) -> str:
    values = exth.get(code)
    if not values:
        return ""
    return values[0].decode("utf-8", "ignore").strip("\x00").strip()


def parse_mobi_records(path: str) -> MobiParsed:
    """从 MOBI/AZW3 直接读出页面图片（按阅读顺序）。"""
    with open(path, "rb") as f:
        data = f.read()

    records = parse_records(data)
    if not records:
        raise MobiError("MOBI 没有记录")

    r0 = data[records[0].offset : records[0].end]
    if r0[OFF_MOBI_MAGIC : OFF_MOBI_MAGIC + 4] != b"MOBI":
        raise MobiError("第 0 条记录不是 MOBI 头")

    (header_length,) = struct.unpack_from(">I", r0, OFF_HEADER_LENGTH)
    (file_version,) = struct.unpack_from(">I", r0, OFF_FILE_VERSION)
    (first_image,) = struct.unpack_from(">I", r0, OFF_FIRST_IMAGE)

    (exth_flags,) = struct.unpack_from(">I", r0, OFF_EXTH_FLAGS)
    exth = parse_exth(r0, header_length) if exth_flags & 0x40 else {}

    # 标题：优先 EXTH 503，其次 MOBI 头里的 title
    title = _exth_text(exth, EXTH_UPDATED_TITLE)
    if not title:
        try:
            (t_off,) = struct.unpack_from(">I", r0, OFF_TITLE_OFFSET)
            (t_len,) = struct.unpack_from(">I", r0, OFF_TITLE_LENGTH)
            title = r0[t_off : t_off + t_len].decode("utf-8", "ignore")
        except struct.error:
            title = ""

    if first_image == NULL_INDEX or first_image >= len(records):
        raise MobiError("MOBI 头未声明图片记录")

    # EXTH 声明的封面与缩略图
    cover_index = None
    excluded: set[int] = set()
    for value in exth.get(EXTH_COVER_OFFSET, []):
        if len(value) == 4:
            (off,) = struct.unpack(">I", value)
            cover_index = first_image + off
    for value in exth.get(EXTH_THUMB_OFFSET, []):
        if len(value) == 4:
            (off,) = struct.unpack(">I", value)
            excluded.add(first_image + off)

    images: list[tuple[str, bytes]] = []
    cover_payload: tuple[str, bytes] | None = None
    for rec in records[first_image:]:
        if rec.index in excluded:
            continue
        payload = data[rec.offset : rec.end]
        if any(payload.startswith(m) for m in NON_IMAGE_MAGICS):
            continue
        ext = detect_image_ext(payload)
        if ext is None:
            continue
        if rec.index == cover_index:
            cover_payload = (ext, payload)
            continue
        images.append((ext, payload))

    # 封面记录排到最前
    if cover_payload is not None:
        images.insert(0, cover_payload)

    if not images:
        raise MobiError("MOBI 中没有找到页面图片")

    return MobiParsed(
        title=title,
        author=_exth_text(exth, EXTH_AUTHOR),
        images=images,
        page_progression=_exth_text(exth, EXTH_PAGE_PROGRESSION),
        writing_mode=_exth_text(exth, EXTH_WRITING_MODE),
        record_count=len(records),
        file_version=file_version,
        exth=exth,
        first_image_index=first_image,
    )


def read_mobi(path: str) -> MobiParsed:
    """parse_mobi_records 的别名。"""
    return parse_mobi_records(path)
