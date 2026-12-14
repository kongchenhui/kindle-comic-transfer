"""Amazon Ion 二进制编解码。

Ion 是亚马逊公开的序列化规范（https://amzn.github.io/ion-docs/），
本模块按规范独立实现 KFX 所需的子集：null、bool、int、decimal、symbol、
string、blob、list、struct、annotation。结构体字段名一律用符号 ID 表示，
因为 KFX 全靠 YJ_symbols 共享符号表里的 ID 引用字段名。

编码规则（规范原文要点）：
  * 每个值以一个类型描述字节开头：高 4 位是类型，低 4 位是长度或标志；
    低 4 位为 14 时后面跟 VarUInt 长度，为 15 表示 null。
  * VarUInt：每字节低 7 位是数据，最高位为 1 表示结束。
  * VarInt：首字节第 6 位是符号位，第 7 位同样是结束标志。
  * struct 的字段名以 VarUInt 形式的符号 ID 出现。
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

BVM = b"\xe0\x01\x00\xea"

# 类型号
T_NULL = 0
T_BOOL = 1
T_POSINT = 2
T_NEGINT = 3
T_FLOAT = 4
T_DECIMAL = 5
T_TIMESTAMP = 6
T_SYMBOL = 7
T_STRING = 8
T_CLOB = 9
T_BLOB = 10
T_LIST = 11
T_SEXP = 12
T_STRUCT = 13
T_ANNOTATION = 14


class IonError(ValueError):
    pass


# --------------------------------------------------------------------------
# 编码
# --------------------------------------------------------------------------

def varuint(value: int) -> bytes:
    """无符号变长整数，高位为 1 标记结束。"""
    if value < 0:
        raise IonError("VarUInt 不能编码负数")
    groups = [value & 0x7F]
    value >>= 7
    while value:
        groups.append(value & 0x7F)
        value >>= 7
    groups.reverse()
    out = bytearray(groups)
    out[-1] |= 0x80
    return bytes(out)


def varint(value: int) -> bytes:
    """有符号变长整数。

    首字节比较特殊：第 7 位是结束标志，第 6 位是符号位，只剩低 6 位放数据。
    后续字节每字节放 7 位。所以最高一组超过 6 位时要在前面补一个 0 组。
    """
    negative = value < 0
    magnitude = abs(value)
    groups = [magnitude & 0x7F]
    magnitude >>= 7
    while magnitude:
        groups.append(magnitude & 0x7F)
        magnitude >>= 7
    groups.reverse()
    if groups[0] > 0x3F:
        groups.insert(0, 0)  # 首字节只有 6 位数据可用
    out = bytearray(groups)
    out[-1] |= 0x80
    if negative:
        out[0] |= 0x40
    else:
        out[0] &= ~0x40
    return bytes(out)


def _td(type_id: int, length: int) -> bytes:
    """类型描述字节（+ 可选长度）。"""
    if length < 14:
        return bytes([(type_id << 4) | length])
    return bytes([(type_id << 4) | 14]) + varuint(length)


def _int_bytes(value: int) -> bytes:
    """把非负整数编码成大端字节串。"""
    if value == 0:
        return b""
    length = (value.bit_length() + 7) // 8
    return value.to_bytes(length, "big")


def enc_null() -> bytes:
    return b"\x0f"


def enc_bool(value: bool) -> bytes:
    return b"\x11" if value else b"\x10"


def enc_int(value: int) -> bytes:
    if value == 0:
        return b"\x20"
    if value > 0:
        data = _int_bytes(value)
        return _td(T_POSINT, len(data)) + data
    data = _int_bytes(-value)
    return _td(T_NEGINT, len(data)) + data


def enc_decimal_int(value: int) -> bytes:
    """指数为 0 的十进制数。

    KFX 的图片尺寸等字段必须写成 decimal 而不是 int，Kindle 漫画渲染器
    按 decimal 解析这些字段，类型不对会被忽略。
    """
    if value == 0:
        return _td(T_DECIMAL, 0)
    coeff = _int_bytes(value)
    if coeff[0] & 0x80:
        coeff = b"\x00" + coeff  # 保持符号位为正
    payload = b"\x80" + coeff    # VarInt 指数 0
    return _td(T_DECIMAL, len(payload)) + payload


def enc_symbol(sid: int) -> bytes:
    if sid == 0:
        return b"\x70"
    data = _int_bytes(sid)
    return _td(T_SYMBOL, len(data)) + data


def enc_string(value: str) -> bytes:
    raw = value.encode("utf-8")
    return _td(T_STRING, len(raw)) + raw


def enc_blob(value: bytes) -> bytes:
    return _td(T_BLOB, len(value)) + value


def enc_list(items: list[bytes]) -> bytes:
    body = b"".join(items)
    return _td(T_LIST, len(body)) + body


def enc_struct(fields: list[tuple[int, bytes]]) -> bytes:
    """字段按给定顺序写入；字段名是符号 ID。"""
    body = b"".join(varuint(sid) + value for sid, value in fields)
    return _td(T_STRUCT, len(body)) + body


def enc_annotation(sids: list[int], value: bytes) -> bytes:
    """给值加上注解（KFX 用注解标记 fragment 类型和 EID 引用）。"""
    annot = b"".join(varuint(sid) for sid in sids)
    inner = varuint(len(annot)) + annot + value
    return _td(T_ANNOTATION, len(inner)) + inner


# --------------------------------------------------------------------------
# 解码
# --------------------------------------------------------------------------

@dataclass
class IonStruct:
    """解码后的结构体，键是字段符号 ID。"""

    fields: dict[int, object]

    def get(self, sid: int, default: object = None) -> object:
        return self.fields.get(sid, default)

    def __contains__(self, sid: int) -> bool:
        return sid in self.fields


@dataclass
class IonAnnotation:
    """带注解的值。"""

    annotations: list[int]
    value: object


@dataclass
class IonDecimal:
    exponent: int
    coefficient: int

    def as_float(self) -> float:
        return self.coefficient * (10.0 ** self.exponent)


@dataclass
class IonSymbol:
    sid: int


class Reader:
    """Ion 二进制读取器。"""

    def __init__(self, data: bytes, pos: int = 0) -> None:
        self.data = data
        self.pos = pos

    def _byte(self) -> int:
        if self.pos >= len(self.data):
            raise IonError("数据提前结束")
        b = self.data[self.pos]
        self.pos += 1
        return b

    def _take(self, n: int) -> bytes:
        if self.pos + n > len(self.data):
            raise IonError("数据提前结束")
        out = self.data[self.pos : self.pos + n]
        self.pos += n
        return out

    def read_varuint(self) -> int:
        value = 0
        while True:
            b = self._byte()
            value = (value << 7) | (b & 0x7F)
            if b & 0x80:
                return value

    def read_varint(self) -> int:
        first = self._byte()
        negative = bool(first & 0x40)
        value = first & 0x3F
        if not (first & 0x80):
            while True:
                b = self._byte()
                value = (value << 7) | (b & 0x7F)
                if b & 0x80:
                    break
        return -value if negative else value

    def _length(self, nibble: int) -> int | None:
        """低 4 位的含义：15 是 null，14 是后续 VarUInt，其余就是长度。"""
        if nibble == 15:
            return None
        if nibble == 14:
            return self.read_varuint()
        return nibble

    def read(self) -> object:
        """读一个值。"""
        desc = self._byte()
        type_id = desc >> 4
        nibble = desc & 0x0F

        if type_id == T_NULL:
            return None
        if type_id == T_BOOL:
            return nibble == 1
        if type_id in (T_POSINT, T_NEGINT):
            length = self._length(nibble)
            if length is None:
                return None
            raw = self._take(length)
            value = int.from_bytes(raw, "big") if raw else 0
            return -value if type_id == T_NEGINT else value
        if type_id == T_FLOAT:
            length = self._length(nibble)
            if length is None:
                return None
            if length == 4:
                return struct.unpack(">f", self._take(4))[0]
            if length == 8:
                return struct.unpack(">d", self._take(8))[0]
            raise IonError(f"非法 float 长度 {length}")
        if type_id == T_DECIMAL:
            length = self._length(nibble)
            if length is None:
                return None
            if length == 0:
                return IonDecimal(0, 0)
            end = self.pos + length
            exponent = self.read_varint()
            coeff_raw = self.data[self.pos : end]
            self.pos = end
            if not coeff_raw:
                return IonDecimal(exponent, 0)
            negative = bool(coeff_raw[0] & 0x80)
            magnitude = int.from_bytes(coeff_raw, "big")
            if negative:
                magnitude &= (1 << (8 * len(coeff_raw) - 1)) - 1
                magnitude = -magnitude
            return IonDecimal(exponent, magnitude)
        if type_id == T_SYMBOL:
            length = self._length(nibble)
            if length is None:
                return IonSymbol(0)
            raw = self._take(length)
            return IonSymbol(int.from_bytes(raw, "big") if raw else 0)
        if type_id == T_STRING:
            length = self._length(nibble)
            if length is None:
                return None
            return self._take(length).decode("utf-8", "replace")
        if type_id in (T_CLOB, T_BLOB):
            length = self._length(nibble)
            if length is None:
                return None
            return self._take(length)
        if type_id == T_LIST or type_id == T_SEXP:
            length = self._length(nibble)
            if length is None:
                return None
            end = self.pos + length
            items = []
            while self.pos < end:
                items.append(self.read())
            return items
        if type_id == T_STRUCT:
            length = self._length(nibble)
            if length is None:
                return None
            end = self.pos + length
            fields: dict[int, object] = {}
            while self.pos < end:
                sid = self.read_varuint()
                fields[sid] = self.read()
            return IonStruct(fields)
        if type_id == T_ANNOTATION:
            length = self._length(nibble)
            if length is None:
                return None
            end = self.pos + length
            annot_len = self.read_varuint()
            annot_end = self.pos + annot_len
            annotations = []
            while self.pos < annot_end:
                annotations.append(self.read_varuint())
            value = self.read()
            self.pos = end
            return IonAnnotation(annotations, value)
        if type_id == T_TIMESTAMP:
            length = self._length(nibble)
            if length is None:
                return None
            return self._take(length)
        raise IonError(f"未知 Ion 类型 {type_id}")


def decode(data: bytes, skip_bvm: bool = True) -> object:
    """解码一段 Ion 数据。"""
    pos = 0
    if skip_bvm and data[:4] == BVM:
        pos = 4
    reader = Reader(data, pos)
    return reader.read()
