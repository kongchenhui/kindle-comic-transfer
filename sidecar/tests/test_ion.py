"""Ion 二进制编解码往返测试。"""

from __future__ import annotations

import pytest

from kindletool import ion


@pytest.mark.parametrize("value", [0, 1, 127, 128, 255, 256, 1696, 65535, 2**31, 2**40])
def test_int_roundtrip(value):
    assert ion.decode(ion.enc_int(value), skip_bvm=False) == value


@pytest.mark.parametrize("value", [-1, -127, -128, -1696, -(2**31)])
def test_negative_int_roundtrip(value):
    assert ion.decode(ion.enc_int(value), skip_bvm=False) == value


@pytest.mark.parametrize("value", [True, False])
def test_bool_roundtrip(value):
    assert ion.decode(ion.enc_bool(value), skip_bvm=False) is value


def test_null_roundtrip():
    assert ion.decode(ion.enc_null(), skip_bvm=False) is None


@pytest.mark.parametrize("value", ["", "ascii", "中文标题", "a" * 1000, "emoji 🎯"])
def test_string_roundtrip(value):
    assert ion.decode(ion.enc_string(value), skip_bvm=False) == value


@pytest.mark.parametrize("sid", [0, 1, 9, 10, 851, 852, 5000, 100000])
def test_symbol_roundtrip(sid):
    decoded = ion.decode(ion.enc_symbol(sid), skip_bvm=False)
    assert isinstance(decoded, ion.IonSymbol)
    assert decoded.sid == sid


@pytest.mark.parametrize("value", [0, 1, 1696, 2480, 100000])
def test_decimal_roundtrip(value):
    """KFX 的图片尺寸必须是 decimal 类型。"""
    decoded = ion.decode(ion.enc_decimal_int(value), skip_bvm=False)
    assert isinstance(decoded, ion.IonDecimal)
    assert decoded.exponent == 0
    assert decoded.coefficient == value
    assert decoded.as_float() == float(value)


def test_decimal_is_type_5():
    """decimal 的类型描述字节高 4 位必须是 5。"""
    encoded = ion.enc_decimal_int(1696)
    assert (encoded[0] >> 4) == 5


def test_list_roundtrip():
    encoded = ion.enc_list([ion.enc_int(1), ion.enc_string("x"), ion.enc_bool(True)])
    decoded = ion.decode(encoded, skip_bvm=False)
    assert decoded == [1, "x", True]


def test_struct_roundtrip_preserves_field_ids():
    fields = [(56, ion.enc_int(100)), (57, ion.enc_int(200)), (174, ion.enc_symbol(5))]
    decoded = ion.decode(ion.enc_struct(fields), skip_bvm=False)
    assert isinstance(decoded, ion.IonStruct)
    assert decoded.get(56) == 100
    assert decoded.get(57) == 200
    assert isinstance(decoded.get(174), ion.IonSymbol)
    assert decoded.get(174).sid == 5


def test_annotation_roundtrip():
    inner = ion.enc_struct([(174, ion.enc_symbol(5))])
    decoded = ion.decode(ion.enc_annotation([260], inner), skip_bvm=False)
    assert isinstance(decoded, ion.IonAnnotation)
    assert decoded.annotations == [260]
    assert isinstance(decoded.value, ion.IonStruct)


def test_bvm_prefix_is_skipped():
    assert ion.decode(ion.BVM + ion.enc_int(42)) == 42


@pytest.mark.parametrize("value", range(0, 3000))
def test_varuint_roundtrip(value):
    assert ion.Reader(ion.varuint(value)).read_varuint() == value


@pytest.mark.parametrize("value", list(range(-3000, 3000)))
def test_varint_roundtrip(value):
    assert ion.Reader(ion.varint(value)).read_varint() == value


def test_varuint_terminator_bit():
    """VarUInt 的最后一个字节最高位为 1。"""
    for value in (0, 1, 127, 128, 300, 100000):
        encoded = ion.varuint(value)
        assert encoded[-1] & 0x80
        if len(encoded) > 1:
            assert not any(b & 0x80 for b in encoded[:-1])


def test_varint_negative_sets_sign_bit():
    encoded = ion.varint(-5)
    assert encoded[0] & 0x40
    assert not (ion.varint(5)[0] & 0x40)


def test_varuint_rejects_negative():
    with pytest.raises(ion.IonError):
        ion.varuint(-1)


def test_truncated_data_raises():
    with pytest.raises(ion.IonError):
        ion.decode(b"\x8c\x68\x65", skip_bvm=False)  # 声明 12 字节但只有 3


def test_unknown_type_raises():
    with pytest.raises(ion.IonError):
        ion.decode(b"\xf0", skip_bvm=False)


def test_nested_structure():
    inner = ion.enc_struct([(141, ion.enc_list([ion.enc_struct([(66, ion.enc_int(960))])]))])
    decoded = ion.decode(inner, skip_bvm=False)
    assert decoded.get(141)[0].get(66) == 960
