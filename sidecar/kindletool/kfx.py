"""KFX 固定版式漫画：写（生成单容器 KFX）与读（解析本软件生成的文件）。

KFX 是 Kindle 的原生格式，漫画在 5.19.2+ 固件上只有 KFX 能全屏显示
且没有白边；侧载的 MOBI/AZW3 会出现白边和空白页。

容器布局（CONT 格式）：
  "CONT" | u16 版本 | u32 头长 | u32 info 偏移 | u32 info 长度
  实体索引表：每条 (u32 id 符号, u32 类型符号, u64 偏移, u64 长度)
  文档符号表（$ion_symbol_table，导入 YJ_symbols v10）
  格式能力（$593 注解的空列表）
  容器信息（Ion struct）
  kfxgen 信息（key/value 均为裸词的 JSON）
  实体数据："ENTY" | u16 版本 | u32 头长 | Ion {$410:0,$411:0} | 负载

字段名全部以 YJ_symbols 共享符号表里的符号 ID 表示，符号 ID 是格式事实，
定义在 YJ_SYMBOLS 里。EID 编号规则见 _build_model 的注释。
"""

from __future__ import annotations

import hashlib
import io
import random
import re
import string
import struct
import uuid
from dataclasses import dataclass, field

from PIL import Image

from . import ion
from .ion import (
    IonAnnotation,
    IonDecimal,
    IonStruct,
    IonSymbol,
    enc_annotation,
    enc_bool,
    enc_decimal_int,
    enc_int,
    enc_list,
    enc_string,
    enc_struct,
    enc_symbol,
)

# --------------------------------------------------------------------------
# YJ_symbols 共享符号表（版本 10，$10-$851）中用到的符号 ID
# --------------------------------------------------------------------------

SYM_FORMAT_VERSION = 16
SYM_WIDTH = 56
SYM_HEIGHT = 57
SYM_PAGE_WIDTH = 66
SYM_PAGE_HEIGHT = 67
SYM_PAGE_TEMPLATE_TYPE = 140
SYM_SECTION_CONTENT = 141
SYM_COUNT = 144
SYM_CHILDREN = 146
SYM_OFFSET = 143
SYM_LAYOUT_TYPE = 156
SYM_NODE_TYPE = 159
SYM_FORMAT = 161
SYM_EXTERNAL_RESOURCE = 164
SYM_LOCATION = 165
SYM_READING_ORDERS = 169
SYM_SECTIONS = 170
SYM_SECTION_ID = 174
SYM_RESOURCE_ID = 175
SYM_STORYLINE_ID = 176
SYM_READING_ORDER_NAME = 178
SYM_POSITION_MAP = 181
SYM_LOCATION_MAP_ENTRIES = 182
SYM_FIT_TYPE = 183
SYM_POSITION_INDEX = 184
SYM_EID = 185
SYM_LAYOUT = 192
SYM_METADATA = 258
SYM_STORYLINE = 259
SYM_SECTION = 260
SYM_POSITION_ID_MAP = 264
SYM_POSITION_EID_MAP = 265
SYM_LOCATION_MAP = 550
SYM_CONTAINER = 270
SYM_LEAF = 271
SYM_PNG = 284
SYM_JPG = 285
SYM_VALUE = 307
SYM_FIXED = 320
SYM_BLOCK = 323
SYM_FIT_BOTH = 324
SYM_FIXED_LAYOUT = 326
SYM_SINGLETON = 348
SYM_DEFAULT = 351
SYM_FIXED_LAYOUT_MODE_RTL = 375
SYM_FIXED_LAYOUT_MODE_LTR = 376
SYM_ABSOLUTE = 377
SYM_BOOK_NAVIGATION = 389
SYM_IMAGE_WIDTH = 422
SYM_IMAGE_HEIGHT = 423
SYM_VIRTUAL_PANEL_DIR = 434
SYM_SPREAD_LAYOUT = 437
SYM_RIGHT_TO_LEFT_BINDING = 441
SYM_LEFT_TO_RIGHT_BINDING = 442
SYM_BOOK_METADATA = 490
SYM_CATEGORIES = 491
SYM_KEY = 492
SYM_CATEGORY_NAME = 495
SYM_DOCUMENT_DATA = 538
SYM_POSITION_TYPE = 546
SYM_RIGHT_TO_LEFT_PAGE = 557
SYM_LEFT_TO_RIGHT_PAGE = 558
SYM_PAGE_PROGRESSION_DIR = 560
SYM_BINDING = 581
SYM_CONTENT_FEATURES = 585
SYM_NAMESPACE = 586
SYM_MAJOR_VERSION = 587
SYM_MINOR_VERSION = 588
SYM_PROPERTIES = 589
SYM_FEATURES_LIST = 590
SYM_FORMAT_CAPABILITIES = 593
SYM_FC_OFFSET = 594
SYM_FC_LENGTH = 595
SYM_ELEMENT_ID = 155          # $155：实体内的 EID 持有者

# 导航相关
SYM_NAV_CONTAINERS = 392
SYM_NAV_CONTAINER = 391
SYM_NAV_UNIT = 393
SYM_NAV_395 = 395
SYM_NAV_UNITS = 247
SYM_NAV_TYPE = 235
SYM_NAV_TYPE_TOC = 212
SYM_NAV_CONTAINER_NAME = 239
SYM_NAV_REPRESENTATION = 241
SYM_NAV_LABEL = 244
SYM_NAV_TARGET = 246

# 容器头
SYM_RAW_MEDIA = 417
SYM_CONTAINER_ENTITY_MAP = 419
SYM_CONTAINER_ID = 409
SYM_COMPRESSION_TYPE = 410
SYM_DRM_SCHEME = 411
SYM_CHUNK_SIZE = 412
SYM_INDEX_TAB_OFFSET = 413
SYM_INDEX_TAB_LENGTH = 414
SYM_DOC_SYMBOL_OFFSET = 415
SYM_DOC_SYMBOL_LENGTH = 416
SYM_ENTITY_IDS = 252
SYM_ENTITY_DEPS = 253
SYM_ENTITY_DEP_LIST = 254

# Ion 系统符号
SYM_ION_SYMBOL_TABLE = 3
SYM_IMPORT_NAME = 4
SYM_IMPORT_VERSION = 5
SYM_IMPORTS = 6
SYM_SYMBOLS = 7
SYM_SYS_MAX_ID = 8

# YJ_symbols v10 占 $10-$851，$1-$9 是系统符号，本地符号从 852 起
YJ_SYMBOLS_MAX_ID = 851
LOCAL_SID_BASE = 852

CONTAINER_VERSION = 2
CHUNK_SIZE = 4096
TOC_NAV_CONTAINER_NAME = "toc"

# Kindle 内部 ID 用的 32 进制字母表（去掉易混淆的 I L O Q）
BASE32_CHARS = "0123456789ABCDEFGHJKMNPRSTUVWXYZ"

ID_ALPHABET = string.ascii_uppercase + string.digits


class KfxError(ValueError):
    pass


def base32(n: int) -> str:
    """按 Kindle 的 32 进制字母表编码。"""
    if n == 0:
        return BASE32_CHARS[0]
    digits = []
    while n > 0:
        digits.append(BASE32_CHARS[n % 32])
        n //= 32
    return "".join(reversed(digits))


def _random_id(length: int) -> str:
    return "".join(random.choice(ID_ALPHABET) for _ in range(length))


def _natural_key(s: str) -> str:
    """自然排序键：数字段补零，保证符号表里 SID 的分配顺序可复现。"""
    return "".join(
        "00000000"[len(c) :] + c if c.isdigit() else c
        for c in re.split(r"([0-9]+)", s.lower())
    )


class LocalSymbols:
    """本地符号表：按注册顺序从 852 分配 SID。"""

    def __init__(self) -> None:
        self._names: list[str] = []
        self._sids: dict[str, int] = {}

    def sid(self, name: str) -> int:
        if name not in self._sids:
            self._sids[name] = LOCAL_SID_BASE + len(self._names)
            self._names.append(name)
        return self._sids[name]

    @property
    def names(self) -> list[str]:
        return list(self._names)


# --------------------------------------------------------------------------
# 页面信息与分组
# --------------------------------------------------------------------------

@dataclass
class PageInfo:
    path: str
    data: bytes
    width: int
    height: int
    format: str   # "jpg" | "png"

    @property
    def size(self) -> int:
        return len(self.data)


def read_page_info(image_paths: list[str]) -> list[PageInfo]:
    out = []
    for path in image_paths:
        with open(path, "rb") as f:
            data = f.read()
        with Image.open(io.BytesIO(data)) as im:
            w, h = im.size
        out.append(PageInfo(path, data, w, h, detect_format(data)))
    return out


def detect_format(data: bytes) -> str:
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    raise KfxError("KFX 只支持 JPEG 与 PNG 图片")


def group_pages(num_pages: int, facing_pages: bool, facing_start: str) -> list[list[int]]:
    """把页分组到 section（单页或对开两页）。

    facing_start="single" 时封面单独一页，之后两两配对；"double" 从第 0 页直接配对。
    """
    groups: list[list[int]] = []
    if facing_pages and num_pages > 1:
        if facing_start == "double":
            i = 0
        else:
            groups.append([0])
            i = 1
        while i < num_pages:
            if i + 1 < num_pages:
                groups.append([i, i + 1])
                i += 2
            else:
                groups.append([i])
                i += 1
    else:
        for i in range(num_pages):
            groups.append([i])
    return groups


def section_display_box(
    pages: list[PageInfo], indices: list[int], is_facing: bool
) -> tuple[list[int], list[int], int, int]:
    """计算一个 section 的显示盒尺寸。

    对开页两页高度不一致时，把矮的那页按比例放大到与高页等高（只改声明的
    显示盒，图片字节不动，FIT_BOTH 让 Kindle 缩放到盒内）。

    对开页的画布宽度是两页宽度之和；用 max() 会把跨页挤进单页宽的画布，
    触发 Kindle 缩小一半分辨率。
    """
    disp_w = [pages[i].width for i in indices]
    disp_h = [pages[i].height for i in indices]
    if is_facing and disp_h[0] != disp_h[1]:
        target_h = max(disp_h)
        for idx in range(2):
            if disp_h[idx] != target_h:
                scale = target_h / disp_h[idx]
                disp_w[idx] = round(disp_w[idx] * scale)
                disp_h[idx] = target_h
    section_h = max(disp_h)
    section_w = sum(disp_w) if is_facing else disp_w[0]
    return disp_w, disp_h, section_w, section_h


def _build_model(
    pages: list[PageInfo], facing_pages: bool, facing_start: str
) -> list[dict]:
    """分组并分配名字与整数 EID。

    EID 的编号规则（由格式行为推导并与官方工具链产物比对得出）：
      * 从 LOCAL_SID_BASE + 4 起跳——前 3 个本地符号是 yj.authoring.*，
        第 4 个是全局辅助数据 d0；
      * 接着为每个 section 名字和每张图片的辅助数据各占一个槽位；
      * 之后每个 section 一块，步长 3 + 4×图片数：页面结构在 +0，
        每张图片的容器/叶子在 +3/+4（对开第二页在 +5/+6）。
    """
    groups = group_pages(len(pages), facing_pages, facing_start)
    sections = []
    img_idx = 0
    eid = LOCAL_SID_BASE + 4 + len(groups) + len(pages)
    for si, group in enumerate(groups):
        sec = {
            "page_indices": group,
            "is_facing": len(group) == 2,
            "section_name": "c" + base32(si),
            "storyline_name": "l" + base32(si),
            "struct_eid": eid,
            "images": [],
        }
        for j in range(len(group)):
            sec["images"].append(
                {
                    "container_eid": eid + 3 + 2 * j,
                    "leaf_eid": eid + 4 + 2 * j,
                    "resource_name": "e" + base32(img_idx),
                    "media_name": "resource/rsrc" + base32(img_idx),
                }
            )
            img_idx += 1
        eid += 3 + 4 * len(group)
        sections.append(sec)
    return sections


# --------------------------------------------------------------------------
# Fragment 构造（返回不含 BVM 的裸 Ion 值）
# --------------------------------------------------------------------------

def _feature(namespace: str, key: str, major: int, minor: int) -> bytes:
    return enc_struct(
        [
            (SYM_NAMESPACE, enc_string(namespace)),
            (SYM_KEY, enc_string(key)),
            (
                SYM_PROPERTIES,
                enc_struct(
                    [
                        (
                            SYM_IMPORT_VERSION,
                            enc_struct(
                                [
                                    (SYM_MAJOR_VERSION, enc_int(major)),
                                    (SYM_MINOR_VERSION, enc_int(minor)),
                                ]
                            ),
                        )
                    ]
                ),
            ),
        ]
    )


def _kv(key: str, value: bytes) -> bytes:
    return enc_struct([(SYM_KEY, enc_string(key)), (SYM_VALUE, value)])


def _build_content_features(virtual_panels: str) -> bytes:
    features = [_feature("com.amazon.yjconversion", "yj_non_pdf_fixed_layout", 2, 0)]
    if virtual_panels == "off":
        features.append(_feature("com.amazon.yjconversion", "yj_publisher_panels", 2, 0))
    features.append(_feature("SDK.Marker", "CanonicalFormat", 2, 0))
    return enc_struct([(SYM_FEATURES_LIST, enc_list(features))])


def _build_book_metadata(
    language: str,
    virtual_panels: str,
    cover_resource: str,
    book_id: str,
    asin: str,
    asset_id: str,
    container_id: str,
) -> bytes:
    panels_value = 0 if virtual_panels != "off" else 1
    cap = enc_struct(
        [
            (SYM_CATEGORY_NAME, enc_string("kindle_capability_metadata")),
            (
                SYM_METADATA,
                enc_list(
                    [
                        _kv("yj_publisher_panels", enc_int(panels_value)),
                        _kv("yj_fixed_layout", enc_int(1)),
                    ]
                ),
            ),
        ]
    )
    title = enc_struct(
        [
            (SYM_CATEGORY_NAME, enc_string("kindle_title_metadata")),
            (
                SYM_METADATA,
                enc_list(
                    [
                        _kv("ASIN", enc_string(asin)),
                        _kv("asset_id", enc_string(asset_id)),
                        _kv("book_id", enc_string(book_id)),
                        _kv("cde_content_type", enc_string("PDOC")),
                        _kv("content_id", enc_string(asin)),
                        _kv("cover_image", enc_string(cover_resource)),
                        _kv("is_sample", enc_bool(False)),
                        _kv("language", enc_string(language)),
                        _kv("override_kindle_font", enc_bool(False)),
                    ]
                ),
            ),
        ]
    )
    ebook = enc_struct(
        [
            (SYM_CATEGORY_NAME, enc_string("kindle_ebook_metadata")),
            (SYM_METADATA, enc_list([_kv("selection", enc_string("enabled"))])),
        ]
    )
    audit = enc_struct(
        [
            (SYM_CATEGORY_NAME, enc_string("kindle_audit_metadata")),
            (
                SYM_METADATA,
                enc_list(
                    [
                        _kv("file_creator", enc_string("KC")),
                        _kv("creator_version", enc_string("1.110.0.0")),
                    ]
                ),
            ),
        ]
    )
    return enc_struct([(SYM_CATEGORIES, enc_list([cap, title, ebook, audit]))])


def _reading_order(syms: LocalSymbols, sections: list[dict]) -> bytes:
    return enc_struct(
        [
            (SYM_READING_ORDER_NAME, enc_symbol(SYM_DEFAULT)),
            (
                SYM_SECTIONS,
                enc_list([enc_symbol(syms.sid(s["section_name"])) for s in sections]),
            ),
        ]
    )


def _build_metadata(syms: LocalSymbols, sections: list[dict]) -> bytes:
    return enc_struct([(SYM_READING_ORDERS, enc_list([_reading_order(syms, sections)]))])


def _build_document_data(
    syms: LocalSymbols,
    sections: list[dict],
    max_eid: int,
    reading_direction: str,
    virtual_panels: str,
) -> bytes:
    if virtual_panels == "vertical":
        page_dir = SYM_LEFT_TO_RIGHT_PAGE
    else:
        page_dir = SYM_RIGHT_TO_LEFT_PAGE
    layout_mode = (
        SYM_FIXED_LAYOUT_MODE_RTL if reading_direction == "rtl" else SYM_FIXED_LAYOUT_MODE_LTR
    )
    return enc_struct(
        [
            (SYM_FORMAT_VERSION, enc_decimal_int(16)),
            (SYM_PAGE_PROGRESSION_DIR, enc_symbol(page_dir)),
            (SYM_SYS_MAX_ID, enc_int(max_eid)),
            (SYM_LAYOUT, enc_symbol(layout_mode)),
            (SYM_BINDING, enc_symbol(SYM_RIGHT_TO_LEFT_BINDING)),
            (SYM_READING_ORDERS, enc_list([_reading_order(syms, sections)])),
        ]
    )


def _build_section(
    syms: LocalSymbols,
    sec: dict,
    section_w: int,
    section_h: int,
    virtual_panels: str,
) -> bytes:
    layout = SYM_SPREAD_LAYOUT if sec["is_facing"] else SYM_FIXED_LAYOUT
    inline = enc_struct(
        [
            (SYM_ELEMENT_ID, enc_int(sec["struct_eid"])),
            (SYM_STORYLINE_ID, enc_symbol(syms.sid(sec["storyline_name"]))),
            (SYM_PAGE_WIDTH, enc_int(section_w)),
            (SYM_PAGE_HEIGHT, enc_int(section_h)),
            (SYM_LAYOUT_TYPE, enc_symbol(layout)),
            (SYM_PAGE_TEMPLATE_TYPE, enc_symbol(SYM_FIXED)),
            (SYM_NODE_TYPE, enc_symbol(SYM_CONTAINER)),
        ]
    )
    fields = [
        (SYM_SECTION_ID, enc_symbol(syms.sid(sec["section_name"]))),
        (SYM_SECTION_CONTENT, enc_list([inline])),
    ]
    if virtual_panels != "off":
        fields.append((SYM_VIRTUAL_PANEL_DIR, enc_symbol(SYM_RIGHT_TO_LEFT_BINDING)))
    return enc_struct(fields)


def _inline_leaf(syms: LocalSymbols, img: dict, disp_w: int, disp_h: int) -> bytes:
    return enc_struct(
        [
            (SYM_ELEMENT_ID, enc_int(img["leaf_eid"])),
            (SYM_WIDTH, enc_int(disp_w)),
            (SYM_HEIGHT, enc_int(disp_h)),
            (SYM_RESOURCE_ID, enc_symbol(syms.sid(img["resource_name"]))),
            (SYM_POSITION_TYPE, enc_symbol(SYM_ABSOLUTE)),
            (SYM_NODE_TYPE, enc_symbol(SYM_LEAF)),
            (SYM_FIT_TYPE, enc_symbol(SYM_FIT_BOTH)),
        ]
    )


def _inline_container(
    syms: LocalSymbols, img: dict, disp_w: int, disp_h: int, is_facing: bool
) -> bytes:
    leaf = _inline_leaf(syms, img, disp_w, disp_h)
    if is_facing:
        # 对开容器要声明页宽高和固定版式模板
        fields = [
            (SYM_ELEMENT_ID, enc_int(img["container_eid"])),
            (SYM_POSITION_TYPE, enc_symbol(SYM_ABSOLUTE)),
            (SYM_PAGE_WIDTH, enc_int(disp_w)),
            (SYM_PAGE_HEIGHT, enc_int(disp_h)),
            (SYM_LAYOUT_TYPE, enc_symbol(SYM_FIXED_LAYOUT)),
            (SYM_PAGE_TEMPLATE_TYPE, enc_symbol(SYM_FIXED)),
            (SYM_NODE_TYPE, enc_symbol(SYM_CONTAINER)),
            (SYM_CHILDREN, enc_list([leaf])),
        ]
    else:
        fields = [
            (SYM_ELEMENT_ID, enc_int(img["container_eid"])),
            (SYM_WIDTH, enc_int(disp_w)),
            (SYM_HEIGHT, enc_int(disp_h)),
            (SYM_POSITION_TYPE, enc_symbol(SYM_ABSOLUTE)),
            (SYM_LAYOUT_TYPE, enc_symbol(SYM_BLOCK)),
            (SYM_NODE_TYPE, enc_symbol(SYM_CONTAINER)),
            (SYM_CHILDREN, enc_list([leaf])),
        ]
    return enc_struct(fields)


def _build_storyline(
    syms: LocalSymbols, sec: dict, disp_w: list[int], disp_h: list[int]
) -> bytes:
    containers = [
        _inline_container(syms, img, disp_w[i], disp_h[i], sec["is_facing"])
        for i, img in enumerate(sec["images"])
    ]
    return enc_struct(
        [
            (SYM_STORYLINE_ID, enc_symbol(syms.sid(sec["storyline_name"]))),
            (SYM_CHILDREN, enc_list(containers)),
        ]
    )


def _section_eids(sec: dict) -> list[int]:
    eids = [sec["struct_eid"]]
    for img in sec["images"]:
        eids.append(img["container_eid"])
        eids.append(img["leaf_eid"])
    return eids


def _build_position_id_map(syms: LocalSymbols, sections: list[dict]) -> bytes:
    # EID 列表的顺序来自 Python set 的迭代顺序，与官方工具链产物一致。
    def set_order(eids: list[int]) -> list[int]:
        seen: set[int] = set()
        for e in eids:
            seen.add(e)
        return list(seen)

    return enc_list(
        [
            enc_struct(
                [
                    (
                        SYM_POSITION_MAP,
                        enc_list([enc_int(e) for e in set_order(_section_eids(sec))]),
                    ),
                    (SYM_SECTION_ID, enc_symbol(syms.sid(sec["section_name"]))),
                ]
            )
            for sec in sections
        ]
    )


def _build_position_eid_map(sections: list[dict]) -> bytes:
    entries = []
    pos = 0
    for sec in sections:
        for eid in _section_eids(sec):
            entries.append(
                enc_struct([(SYM_POSITION_INDEX, enc_int(pos)), (SYM_EID, enc_int(eid))])
            )
            pos += 1
    entries.append(enc_struct([(SYM_POSITION_INDEX, enc_int(pos)), (SYM_EID, enc_int(0))]))
    return enc_list(entries)


def _build_location_map(sections: list[dict]) -> bytes:
    return enc_list(
        [
            enc_struct(
                [
                    (
                        SYM_LOCATION_MAP_ENTRIES,
                        enc_list(
                            [
                                enc_struct(
                                    [
                                        (SYM_ELEMENT_ID, enc_int(sec["struct_eid"])),
                                        (SYM_OFFSET, enc_int(0)),
                                    ]
                                )
                                for sec in sections
                            ]
                        ),
                    )
                ]
            )
        ]
    )


def _build_external_resource(syms: LocalSymbols, img: dict, page: PageInfo) -> bytes:
    fmt_sym = SYM_JPG if page.format == "jpg" else SYM_PNG
    return enc_struct(
        [
            (SYM_FORMAT, enc_symbol(fmt_sym)),
            (SYM_LOCATION, enc_string(img["media_name"])),
            (SYM_IMAGE_WIDTH, enc_decimal_int(page.width)),
            (SYM_RESOURCE_ID, enc_symbol(syms.sid(img["resource_name"]))),
            (SYM_IMAGE_HEIGHT, enc_decimal_int(page.height)),
        ]
    )


def _build_container_entity_map(
    syms: LocalSymbols, sections: list[dict], container_id: str
) -> bytes:
    entity_names = (
        sorted(s["section_name"] for s in sections)
        + sorted(s["storyline_name"] for s in sections)
        + sorted(img["resource_name"] for s in sections for img in s["images"])
        + sorted(img["media_name"] for s in sections for img in s["images"])
    )
    deps = []
    for sec in sorted(sections, key=lambda s: s["section_name"]):
        deps.append(
            enc_struct(
                [
                    (SYM_ELEMENT_ID, enc_symbol(syms.sid(sec["section_name"]))),
                    (
                        SYM_ENTITY_DEP_LIST,
                        enc_list(
                            [enc_symbol(syms.sid(img["resource_name"])) for img in sec["images"]]
                        ),
                    ),
                ]
            )
        )
    all_images = [img for s in sections for img in s["images"]]
    for img in sorted(all_images, key=lambda x: x["resource_name"]):
        deps.append(
            enc_struct(
                [
                    (SYM_ELEMENT_ID, enc_symbol(syms.sid(img["resource_name"]))),
                    (
                        SYM_ENTITY_DEP_LIST,
                        enc_list([enc_symbol(syms.sid(img["media_name"]))]),
                    ),
                ]
            )
        )
    return enc_struct(
        [
            (
                SYM_ENTITY_IDS,
                enc_list(
                    [
                        enc_struct(
                            [
                                (SYM_ELEMENT_ID, enc_string(container_id)),
                                (
                                    SYM_POSITION_MAP,
                                    enc_list([enc_symbol(syms.sid(n)) for n in entity_names]),
                                ),
                            ]
                        )
                    ]
                ),
            ),
            (SYM_ENTITY_DEPS, enc_list(deps)),
        ]
    )


def _build_toc_container(
    syms: LocalSymbols, sections: list[dict], toc: list[dict]
) -> bytes | None:
    """目录导航容器；没有可用条目时返回 None。"""
    section_of_page = {p: sec for sec in sections for p in sec["page_indices"]}

    def units(entries: list[dict]) -> list[bytes]:
        out = []
        for entry in entries:
            children = units(entry.get("children", []))
            sec = section_of_page.get(entry["page"])
            if sec is None:
                out.extend(children)
                continue
            fields = [
                (SYM_NAV_REPRESENTATION, enc_struct([(SYM_NAV_LABEL, enc_string(entry["title"]))])),
                (
                    SYM_NAV_TARGET,
                    enc_struct(
                        [
                            (SYM_ELEMENT_ID, enc_int(sec["struct_eid"])),
                            (SYM_OFFSET, enc_int(0)),
                        ]
                    ),
                ),
            ]
            if children:
                fields.append((SYM_NAV_UNITS, enc_list(children)))
            out.append(enc_annotation([SYM_NAV_UNIT], enc_struct(fields)))
        return out

    entries = units(toc)
    if not entries:
        return None
    return enc_annotation(
        [SYM_NAV_CONTAINER],
        enc_struct(
            [
                (SYM_NAV_TYPE, enc_symbol(SYM_NAV_TYPE_TOC)),
                (SYM_NAV_CONTAINER_NAME, enc_symbol(syms.sid(TOC_NAV_CONTAINER_NAME))),
                (SYM_NAV_UNITS, enc_list(entries)),
            ]
        ),
    )


def _build_book_navigation(toc_container: bytes | None) -> bytes:
    containers = [toc_container] if toc_container is not None else []
    return enc_list(
        [
            enc_struct(
                [
                    (SYM_READING_ORDER_NAME, enc_symbol(SYM_DEFAULT)),
                    (SYM_NAV_CONTAINERS, enc_list(containers)),
                ]
            )
        ]
    )


def _build_doc_symbol_table(syms: LocalSymbols) -> bytes:
    import_entry = enc_struct(
        [
            (SYM_IMPORT_NAME, enc_string("YJ_symbols")),
            (SYM_IMPORT_VERSION, enc_int(10)),
            (SYM_SYS_MAX_ID, enc_int(YJ_SYMBOLS_MAX_ID)),
        ]
    )
    return enc_annotation(
        [SYM_ION_SYMBOL_TABLE],
        enc_struct(
            [
                (SYM_SYS_MAX_ID, enc_int(YJ_SYMBOLS_MAX_ID + len(syms.names))),
                (SYM_IMPORTS, enc_list([import_entry])),
                (SYM_SYMBOLS, enc_list([enc_string(n) for n in syms.names])),
            ]
        ),
    )


# --------------------------------------------------------------------------
# 容器序列化
# --------------------------------------------------------------------------

def _enty(payload: bytes) -> bytes:
    """给实体负载套上 ENTY 头。"""
    info = ion.BVM + enc_struct(
        [(SYM_COMPRESSION_TYPE, enc_int(0)), (SYM_DRM_SCHEME, enc_int(0))]
    )
    return b"ENTY" + struct.pack("<HL", 1, 10 + len(info)) + info + payload


def _kfxgen_info(app_version: str, payload_sha1: str, container_id: str) -> bytes:
    """kfxgen 信息段：key/value 是裸词的类 JSON，Kindle 解析器认这种写法。"""
    return (
        '[{key:"kfxgen_package_version",value:""},'
        '{key:"kfxgen_application_version",value:"%s"},'
        '{key:"kfxgen_payload_sha1",value:"%s"},'
        '{key:"kfxgen_acr",value:"%s"}]' % (app_version, payload_sha1, container_id)
    ).encode("ascii")


def _serialize_container(
    entities: list[tuple[int, int, bytes]],
    doc_symbols: bytes,
    format_capabilities: bytes,
    container_id: str,
    app_version: str,
) -> bytes:
    """组装 CONT 容器。entities 的每项是 (id 符号, 类型符号, 负载)。"""
    entity_table = bytearray()
    entity_data = bytearray()
    for id_sid, type_sid, payload in entities:
        wrapped = _enty(payload)
        entity_table += struct.pack("<LLQQ", id_sid, type_sid, len(entity_data), len(wrapped))
        entity_data += wrapped

    header = bytearray(18)
    index_tab_offset = len(header)
    header += entity_table
    doc_sym_offset = len(header)
    header += doc_symbols
    fc_offset = len(header)
    header += format_capabilities

    container_info = ion.BVM + enc_struct(
        [
            (SYM_CONTAINER_ID, enc_string(container_id)),
            (SYM_COMPRESSION_TYPE, enc_int(0)),
            (SYM_DRM_SCHEME, enc_int(0)),
            (SYM_INDEX_TAB_OFFSET, enc_int(index_tab_offset)),
            (SYM_INDEX_TAB_LENGTH, enc_int(len(entity_table))),
            (SYM_DOC_SYMBOL_OFFSET, enc_int(doc_sym_offset)),
            (SYM_DOC_SYMBOL_LENGTH, enc_int(len(doc_symbols))),
            (SYM_CHUNK_SIZE, enc_int(CHUNK_SIZE)),
            (SYM_FC_OFFSET, enc_int(fc_offset)),
            (SYM_FC_LENGTH, enc_int(len(format_capabilities))),
        ]
    )

    info_offset = len(header)
    header += container_info
    payload_sha1 = hashlib.sha1(bytes(entity_data)).hexdigest()
    header += _kfxgen_info(app_version, payload_sha1, container_id)

    struct.pack_into("<4sHL", header, 0, b"CONT", CONTAINER_VERSION, len(header))
    struct.pack_into("<LL", header, 10, info_offset, len(container_info))

    return bytes(header) + bytes(entity_data)


# --------------------------------------------------------------------------
# 主入口
# --------------------------------------------------------------------------

def generate_kfx(
    image_paths: list[str],
    output_path: str,
    reading_direction: str = "rtl",
    language: str = "en-US",
    virtual_panels: str = "off",
    facing_pages: bool = False,
    facing_start: str = "single",
    toc: list[dict] | None = None,
    book_id: str | None = None,
    asin: str | None = None,
    container_id: str | None = None,
    app_version: str = "kindletool",
) -> None:
    """把一组图片写成单容器 KFX 漫画。

    title/author 不写进文件：KFX 的书名由设备图书馆元数据提供，写进
    fragment 反而与商店书的结构不一致。
    """
    if not image_paths:
        raise KfxError("至少需要一张图片")

    pages = read_page_info(image_paths)
    sections = _build_model(pages, facing_pages, facing_start)
    num_images = sum(len(s["images"]) for s in sections)

    book_id = book_id or ("P_" + uuid.uuid4().hex[:21])
    asin = asin or _random_id(32)
    container_id = container_id or ("CR!" + _random_id(28))

    all_names = (
        [s["section_name"] for s in sections]
        + [s["storyline_name"] for s in sections]
        + [img["resource_name"] for s in sections for img in s["images"]]
        + [img["media_name"] for s in sections for img in s["images"]]
    )
    syms = LocalSymbols()
    for name in sorted(all_names, key=_natural_key):
        syms.sid(name)
    toc_container = _build_toc_container(syms, sections, toc or [])

    # 与 ID 分配总数一致的计数：d0 + 每个 section 3 个 + 每张图片 5 个
    max_eid = 1 + 3 * len(sections) + 5 * num_images

    cover_resource = sections[0]["images"][0]["resource_name"]

    entities: list[tuple[int, int, bytes]] = []

    def add(id_sid: int, type_sid: int, value: bytes, raw: bool = False) -> None:
        entities.append((id_sid, type_sid, value if raw else ion.BVM + value))

    add(SYM_SINGLETON, SYM_CONTENT_FEATURES, _build_content_features(virtual_panels))
    add(
        SYM_SINGLETON,
        SYM_BOOK_METADATA,
        _build_book_metadata(
            language, virtual_panels, cover_resource, book_id, asin, asin, container_id
        ),
    )
    add(SYM_SINGLETON, SYM_METADATA, _build_metadata(syms, sections))
    add(
        SYM_SINGLETON,
        SYM_DOCUMENT_DATA,
        _build_document_data(syms, sections, max_eid, reading_direction, virtual_panels),
    )
    add(SYM_SINGLETON, SYM_BOOK_NAVIGATION, _build_book_navigation(toc_container))

    for sec in sections:
        disp_w, disp_h, sec_w, sec_h = section_display_box(
            pages, sec["page_indices"], sec["is_facing"]
        )
        sec["disp_box"] = (disp_w, disp_h, sec_w, sec_h)

    for sec in sorted(sections, key=lambda s: s["section_name"]):
        _, _, sec_w, sec_h = sec["disp_box"]
        add(
            syms.sid(sec["section_name"]),
            SYM_SECTION,
            _build_section(syms, sec, sec_w, sec_h, virtual_panels),
        )

    for sec in sorted(sections, key=lambda s: s["storyline_name"]):
        disp_w, disp_h, _, _ = sec["disp_box"]
        add(syms.sid(sec["storyline_name"]), SYM_STORYLINE, _build_storyline(syms, sec, disp_w, disp_h))

    add(SYM_SINGLETON, SYM_POSITION_ID_MAP, _build_position_id_map(syms, sections))
    add(SYM_SINGLETON, SYM_POSITION_EID_MAP, _build_position_eid_map(sections))
    add(SYM_SINGLETON, SYM_LOCATION_MAP, _build_location_map(sections))
    add(SYM_SINGLETON, SYM_NAV_395, enc_struct([(SYM_NAV_UNITS, enc_list([]))]))

    all_images = [
        (img, pages[sec["page_indices"][i]])
        for sec in sections
        for i, img in enumerate(sec["images"])
    ]

    for img, page in sorted(all_images, key=lambda x: x[0]["resource_name"]):
        add(
            syms.sid(img["resource_name"]),
            SYM_EXTERNAL_RESOURCE,
            _build_external_resource(syms, img, page),
        )

    for img, page in sorted(all_images, key=lambda x: x[0]["media_name"]):
        add(syms.sid(img["media_name"]), SYM_RAW_MEDIA, page.data, raw=True)

    add(
        SYM_SINGLETON,
        SYM_CONTAINER_ENTITY_MAP,
        _build_container_entity_map(syms, sections, container_id),
    )

    doc_symbols = ion.BVM + _build_doc_symbol_table(syms)
    format_capabilities = ion.BVM + enc_annotation([SYM_FORMAT_CAPABILITIES], enc_list([]))

    data = _serialize_container(
        entities, doc_symbols, format_capabilities, container_id, app_version
    )
    with open(output_path, "wb") as f:
        f.write(data)


# --------------------------------------------------------------------------
# 解析（仅限本软件生成的固定版式 KFX）
# --------------------------------------------------------------------------

@dataclass
class KfxParsed:
    images: list[tuple[str, bytes]] = field(default_factory=list)
    reading_direction: str = ""
    virtual_panels: str = ""
    book_id: str = ""
    container_id: str = ""
    entity_count: int = 0
    section_count: int = 0
    sections: list[dict] = field(default_factory=list)


def kfx_book_key_from_file(path: str) -> tuple[str, str]:
    """只读 KFX 容器里的 title metadata，取 ASIN/content_id 与 CDE 类型。

    用于删除时定位 Kindle 的封面缩略图；不解析页面与图片资源。
    """
    with open(path, "rb") as f:
        head = f.read(18)
        if len(head) < 18 or head[:4] != b"CONT":
            raise KfxError("不是 KFX 容器（缺少 CONT 签名）")
        _version, header_len, info_off, info_len = struct.unpack_from("<HLLL", head, 4)
        f.seek(info_off)
        container_info = ion.decode(f.read(info_len))
        if not isinstance(container_info, IonStruct):
            raise KfxError("容器信息段无法解析")

        def info_int(sid: int) -> int:
            value = container_info.get(sid)
            return int(value) if isinstance(value, int) else 0

        index_tab_offset = info_int(SYM_INDEX_TAB_OFFSET)
        index_tab_len = info_int(SYM_INDEX_TAB_LENGTH)
        if index_tab_len <= 0 or index_tab_len % 24 != 0:
            raise KfxError("实体索引表长度异常")
        f.seek(index_tab_offset)
        table = f.read(index_tab_len)
        if len(table) < index_tab_len:
            raise KfxError("实体索引表越界")

        asin = content_id = cde_type = ""
        for i in range(index_tab_len // 24):
            _id_sid, type_sid, offset, length = struct.unpack_from("<LLQQ", table, i * 24)
            if type_sid != SYM_BOOK_METADATA:
                continue
            f.seek(header_len + offset)
            blob = f.read(length)
            if blob[:4] != b"ENTY" or len(blob) < 10:
                continue
            _ev, enty_hdr_len = struct.unpack_from("<HL", blob, 4)
            try:
                value = ion.decode(blob[enty_hdr_len:])
            except ion.IonError:
                continue
            if not isinstance(value, IonStruct):
                continue
            categories = value.get(SYM_CATEGORIES)
            if not isinstance(categories, list):
                continue
            for category in categories:
                if not isinstance(category, IonStruct):
                    continue
                if category.get(SYM_CATEGORY_NAME) != "kindle_title_metadata":
                    continue
                metadata = category.get(SYM_METADATA)
                if not isinstance(metadata, list):
                    continue
                for item in metadata:
                    if not isinstance(item, IonStruct):
                        continue
                    key = item.get(SYM_KEY)
                    value = item.get(SYM_VALUE)
                    if not isinstance(key, str) or not isinstance(value, str):
                        continue
                    if key == "ASIN":
                        asin = value
                    elif key == "content_id":
                        content_id = value
                    elif key == "cde_content_type":
                        cde_type = value
    return content_id or asin, cde_type


def parse_kfx(path: str) -> KfxParsed:
    """解析单容器 KFX，按阅读顺序取出页面图片。

    只支持本软件生成的固定版式漫画；商店书或带 DRM 的 KFX 不在范围内。
    """
    with open(path, "rb") as f:
        data = f.read()

    if data[:4] != b"CONT":
        raise KfxError("不是单容器 KFX（缺少 CONT 签名）")

    _version, header_len, info_off, info_len = struct.unpack_from("<HLLL", data, 4)
    if info_off + info_len > len(data):
        raise KfxError("容器信息段越界")

    container_info = ion.decode(data[info_off : info_off + info_len])
    if not isinstance(container_info, IonStruct):
        raise KfxError("容器信息段无法解析")

    container_id = ""
    value = container_info.get(SYM_CONTAINER_ID)
    if isinstance(value, str):
        container_id = value

    # 偏移一律以容器信息里声明的为准，不靠推算
    def info_int(sid: int) -> int:
        v = container_info.get(sid)
        return int(v) if isinstance(v, int) else 0

    index_tab_offset = info_int(SYM_INDEX_TAB_OFFSET)
    index_tab_len = info_int(SYM_INDEX_TAB_LENGTH)
    doc_sym_offset = info_int(SYM_DOC_SYMBOL_OFFSET)
    doc_sym_len = info_int(SYM_DOC_SYMBOL_LENGTH)

    if index_tab_len <= 0 or index_tab_len % 24 != 0:
        raise KfxError("实体索引表长度异常")
    if doc_sym_len <= 0:
        raise KfxError("文档符号表缺失")

    entity_count = index_tab_len // 24

    # 文档符号表：本地符号名按 SID 顺序排列
    sym_table = ion.decode(data[doc_sym_offset : doc_sym_offset + doc_sym_len])
    names: list[str] = []
    if isinstance(sym_table, IonAnnotation) and isinstance(sym_table.value, IonStruct):
        symbols = sym_table.value.get(SYM_SYMBOLS)
        if isinstance(symbols, list):
            names = [s for s in symbols if isinstance(s, str)]

    def sid_name(sid: int) -> str:
        idx = sid - LOCAL_SID_BASE
        return names[idx] if 0 <= idx < len(names) else ""

    parsed = KfxParsed(container_id=container_id, entity_count=entity_count)

    media: dict[str, bytes] = {}
    resources: dict[str, str] = {}        # 资源名 -> 媒体名
    section_storyline: dict[str, str] = {}  # section 名 -> storyline 名
    storyline_children: dict[str, list[int]] = {}  # storyline 名 -> 子容器 EID
    container_resource: dict[int, str] = {}        # 容器 EID -> 资源名
    reading_order: list[str] = []                  # section 名的阅读顺序

    for i in range(entity_count):
        id_sid, type_sid, off, length = struct.unpack_from(
            "<LLQQ", data, index_tab_offset + i * 24
        )
        # 实体偏移相对实体数据起点，即 header_len
        start = header_len + off
        if start + length > len(data) or length < 10:
            continue
        blob = data[start : start + length]
        if blob[:4] != b"ENTY":
            continue
        _ev, enty_hdr_len = struct.unpack_from("<HL", blob, 4)
        payload = blob[enty_hdr_len:]
        name = sid_name(id_sid)

        if type_sid == SYM_RAW_MEDIA:
            media[name] = payload
            continue

        try:
            value = ion.decode(payload)
        except ion.IonError:
            continue

        if type_sid == SYM_EXTERNAL_RESOURCE and isinstance(value, IonStruct):
            location = value.get(SYM_LOCATION)
            if isinstance(location, str):
                resources[name] = location

        elif type_sid == SYM_SECTION and isinstance(value, IonStruct):
            content = value.get(SYM_SECTION_CONTENT)
            if isinstance(content, list) and content:
                inline = content[0]
                if isinstance(inline, IonStruct):
                    storyline = inline.get(SYM_STORYLINE_ID)
                    if isinstance(storyline, IonSymbol):
                        section_storyline[name] = sid_name(storyline.sid)

        elif type_sid == SYM_STORYLINE and isinstance(value, IonStruct):
            children = value.get(SYM_CHILDREN)
            if isinstance(children, list):
                eids = []
                for child in children:
                    if not isinstance(child, IonStruct):
                        continue
                    eid = child.get(SYM_ELEMENT_ID)
                    if isinstance(eid, int):
                        eids.append(eid)
                    # 资源引用在容器的叶子子节点上，容器自身只有 $155/$546/$156/$159/$146
                    leaves = child.get(SYM_CHILDREN)
                    if isinstance(leaves, list):
                        for leaf in leaves:
                            if not isinstance(leaf, IonStruct):
                                continue
                            res = leaf.get(SYM_RESOURCE_ID)
                            if isinstance(res, IonSymbol) and isinstance(eid, int):
                                container_resource[eid] = sid_name(res.sid)
                storyline_children[name] = eids

        elif type_sid == SYM_DOCUMENT_DATA and isinstance(value, IonStruct):
            layout = value.get(SYM_LAYOUT)
            if isinstance(layout, IonSymbol):
                parsed.reading_direction = (
                    "rtl" if layout.sid == SYM_FIXED_LAYOUT_MODE_RTL else "ltr"
                )
            orders = value.get(SYM_READING_ORDERS)
            if isinstance(orders, list) and orders:
                order = orders[0]
                if isinstance(order, IonStruct):
                    section_ids = order.get(SYM_SECTIONS)
                    if isinstance(section_ids, list):
                        reading_order = [
                            sid_name(s.sid) for s in section_ids if isinstance(s, IonSymbol)
                        ]

        elif type_sid == SYM_CONTENT_FEATURES and isinstance(value, IonStruct):
            # 特性列表只说明「本书用了哪些 Kindle 特性」，面板开关在
            # book_metadata 的 kindle_capability_metadata 里读，这里不处理。
            pass

        elif type_sid == SYM_BOOK_METADATA and isinstance(value, IonStruct):
            cats = value.get(SYM_CATEGORIES)
            if isinstance(cats, list):
                for cat in cats:
                    if not isinstance(cat, IonStruct):
                        continue
                    category = cat.get(SYM_CATEGORY_NAME)
                    meta = cat.get(SYM_METADATA)
                    if not isinstance(meta, list):
                        continue
                    for item in meta:
                        if not isinstance(item, IonStruct):
                            continue
                        key = item.get(SYM_KEY)
                        val = item.get(SYM_VALUE)
                        if category == "kindle_title_metadata" and key == "book_id":
                            if isinstance(val, str):
                                parsed.book_id = val
                        elif category == "kindle_capability_metadata" and key == "yj_publisher_panels":
                            # 写入器约定：0 = 启用面板，1 = 关闭
                            parsed.virtual_panels = "off" if val == 1 else "horizontal"

    # 按阅读顺序重建页面：section -> storyline -> 容器 -> 资源 -> 媒体
    parsed.section_count = len(reading_order)
    parsed.sections = [{"name": n} for n in reading_order]

    for section_name in reading_order:
        storyline = section_storyline.get(section_name)
        if storyline is None:
            continue
        for eid in storyline_children.get(storyline, []):
            res_name = container_resource.get(eid)
            if res_name is None:
                continue
            media_name = resources.get(res_name)
            if media_name is None:
                continue
            payload = media.get(media_name)
            if payload is None:
                continue
            try:
                ext = detect_format(payload)
            except KfxError:
                continue
            parsed.images.append((ext, payload))

    if not parsed.images:
        raise KfxError("KFX 中没有解析到页面图片（可能不是本软件生成的固定版式文件）")

    return parsed


def write_kfx_from_pages(
    pages: list[tuple[str, bytes]],
    output_path: str,
    reading_direction: str = "rtl",
    language: str = "en-US",
    virtual_panels: str = "off",
    facing_pages: bool = False,
    facing_start: str = "single",
) -> None:
    """从内存中的页面数据生成 KFX（写临时文件再调用 generate_kfx）。"""
    import os
    import tempfile

    with tempfile.TemporaryDirectory(prefix="kindletool-kfx-") as tmp:
        paths = []
        for i, (ext, data) in enumerate(pages):
            path = os.path.join(tmp, f"{i:05d}.{ext}")
            with open(path, "wb") as f:
                f.write(data)
            paths.append(path)
        generate_kfx(
            paths,
            output_path,
            reading_direction=reading_direction,
            language=language,
            virtual_panels=virtual_panels,
            facing_pages=facing_pages,
            facing_start=facing_start,
        )
