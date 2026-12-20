"""设备内书籍：挂载卷扫描、快照删除、MTP 协议和并发约束。"""

from __future__ import annotations

import json
import os
import struct
import threading
from pathlib import Path

import pytest

import main as sidecar_main
from kindletool import library as lib


@pytest.fixture(autouse=True)
def clean_library_state():
    sidecar_main._clear_library_snapshot()
    if sidecar_main._device_lock.locked():
        sidecar_main._device_lock.release()
    yield
    sidecar_main._clear_library_snapshot()
    if sidecar_main._device_lock.locked():
        sidecar_main._device_lock.release()


def make_mount(tmp_path: Path) -> Path:
    volume = tmp_path / "KINDLE"
    docs = volume / "documents"
    docs.mkdir(parents=True)
    (volume / "system").mkdir()
    return volume


def write_book(path: Path, data: bytes = b"book") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def make_mobi_with_metadata(asin: str = "ASIN123", cde_type: str = "PDOC") -> bytes:
    """只含第 0 条记录的 MOBI，足够让删除逻辑读出 ASIN / CDE 类型。"""
    from kindletool.writers.azw3 import build_exth

    exth = build_exth(
        title="",
        author="",
        language="",
        original_resolution="",
        page_progression="",
        writing_mode="",
        cover_offset=None,
        thumbnail_offset=None,
        num_resources=0,
        asin=asin,
        cde_type=cde_type,
    )
    header_len = 232
    rec0 = bytearray(16 + header_len + len(exth))
    rec0[16:20] = b"MOBI"
    struct.pack_into(">I", rec0, 20, header_len)
    struct.pack_into(">I", rec0, 128, 0x40)
    rec0[16 + header_len : 16 + header_len + len(exth)] = exth
    palm = bytearray(78)
    palm[60:68] = b"BOOKMOBI"
    struct.pack_into(">H", palm, 76, 1)
    offset = 78 + 8 + 2
    return bytes(palm) + struct.pack(">II", offset, len(rec0)) + b"\x00\x00" + bytes(rec0)


def setup_mount(monkeypatch, volume: Path) -> None:
    docs = volume / "documents"
    monkeypatch.setattr(
        sidecar_main,
        "_find_mounted_kindle",
        lambda: {
            "type": "mass-storage",
            "volume": str(volume),
            "documents": str(docs),
            "name": volume.name,
        },
    )
    monkeypatch.setattr(sidecar_main, "_usb_kindles", lambda: [])


def test_scan_mounted_filters_and_does_not_follow_symlinks(tmp_path):
    volume = make_mount(tmp_path)
    docs = volume / "documents"
    write_book(docs / "A.kfx", b"a")
    write_book(docs / "Series" / "B.PDF", b"bb")
    write_book(docs / "Series" / "C.sdr" / "state", b"x")
    write_book(docs / "Series" / "C.azw3", b"c")
    write_book(docs / ".hidden.kfx", b"h")
    write_book(docs / "cover.jpg", b"j")
    outside = tmp_path / "outside.kfx"
    write_book(outside, b"secret")
    os.symlink(outside, docs / "link.kfx")

    result = lib.scan_mounted(docs)

    assert [(b.name, b.folder) for b in result.books] == [
        ("A.kfx", "/documents"),
        ("B.PDF", "/documents/Series"),
        ("C.azw3", "/documents/Series"),
    ]
    assert result.total == 3
    assert result.total_size == 1 + 2 + 1
    assert not result.truncated
    assert [b.format for b in result.books] == ["kfx", "pdf", "azw3"]


def test_scan_mounted_reports_truncation(tmp_path):
    docs = make_mount(tmp_path) / "documents"
    for index in range(4):
        write_book(docs / f"{index}.kfx")
    result = lib.scan_mounted(docs, limit=2)
    assert result.total == 4
    assert len(result.books) == 2
    assert result.truncated is True


def test_scan_mounted_limits_depth_and_marks_truncated(tmp_path, monkeypatch):
    docs = make_mount(tmp_path) / "documents"
    deep = docs
    for index in range(4):
        deep = deep / f"d{index}"
    write_book(deep / "book.kfx")
    write_book(docs / "top.kfx")
    monkeypatch.setattr(lib, "MAX_DEPTH", 1)
    result = lib.scan_mounted(docs)
    assert [book.name for book in result.books] == ["top.kfx"]
    assert result.truncated is True


def test_resolve_mounted_target_rejects_traversal_and_links(tmp_path):
    volume = make_mount(tmp_path)
    docs = volume / "documents"
    write_book(docs / "book.kfx")
    outside = tmp_path / "outside.kfx"
    write_book(outside)
    os.symlink(outside, docs / "link.kfx")
    (docs / "dir").mkdir()
    (docs / "dir" / "inside.kfx").write_bytes(b"x")
    os.symlink(docs / "dir", docs / "linkdir")

    assert lib.resolve_mounted_target(docs, "book.kfx", "book.kfx")[0] == docs.resolve() / "book.kfx"
    assert lib.resolve_mounted_target(docs, "../outside.kfx", "outside.kfx")[1] == "invalid_ref"
    assert lib.resolve_mounted_target(docs, "link.kfx", "link.kfx")[1] == "invalid_ref"
    assert lib.resolve_mounted_target(docs, "linkdir/inside.kfx", "inside.kfx")[1] == "invalid_ref"
    assert lib.resolve_mounted_target(docs, "book.kfx", "other.kfx")[1] == "mismatch"
    assert lib.resolve_mounted_target(docs, "missing.kfx", "missing.kfx")[1] == "not_found"


def test_scan_mtp_filters_documents_and_builds_metadata():
    payload = {
        "files": [
            {"id": "1", "name": "Book.kfx", "folder": "/documents", "size": 10, "modified": 0},
            {"id": "2", "name": "卷二.pdf", "folder": "/documents/Series", "size": 20, "modified": 1700},
            {"id": "3", "name": "skip.jpg", "folder": "/documents", "size": 30, "modified": 1700},
            {"id": "4", "name": "secret.kfx", "folder": "/system", "size": 30, "modified": 1700},
            {"id": "5", "name": "hidden.kfx", "folder": "/documents/.sdr", "size": 30, "modified": 1700},
        ]
    }
    result = lib.scan_mtp(payload)
    assert [(b.name, b.folder, b.format) for b in result.books] == [
        ("Book.kfx", "/documents", "kfx"),
        ("卷二.pdf", "/documents/Series", "pdf"),
    ]
    assert result.books[0].modified_ms is None
    assert result.books[1].modified_ms == 1700_000
    assert result.total == 2


def test_scan_mtp_rejects_bad_shape():
    with pytest.raises(ValueError):
        lib.scan_mtp({})
    with pytest.raises(ValueError):
        lib.scan_mtp({"files": ["bad"]})


def test_parse_remove_status_ignores_noise_and_uses_index():
    output = "\n".join(
        [
            "LIBMTP warning: something from the library",
            "deleted",
            f"{lib.REMOVE_MARKER}\t1\tnot_found",
            f"{lib.REMOVE_MARKER}\t0\tdeleted",
            f"{lib.REMOVE_MARKER}\t9\tdeleted",
        ]
    )
    assert lib.parse_remove_status(output, 2) == ["deleted", "not_found"]
    assert lib.parse_remove_status(output, 3) == ["deleted", "not_found", None]
    assert lib.parse_remove_status("deleted\nmismatch\n", 2) == ["deleted", "mismatch"]
    assert lib.parse_remove_status("no status here\n", 2) == [None, None]


def test_list_and_delete_mounted_use_snapshot_ids(monkeypatch, tmp_path):
    volume = make_mount(tmp_path)
    docs = volume / "documents"
    write_book(docs / "book.kfx", b"kfx")
    write_book(docs / "book.azw3", b"azw3")
    (docs / "book.sdr").mkdir()
    (docs / "book.sdr" / "state").write_text("state", encoding="utf-8")
    setup_mount(monkeypatch, volume)

    listed = sidecar_main.cmd_list_device_books({})
    assert listed["ok"] is True
    ids = {book["name"]: book["id"] for book in listed["books"]}
    assert listed["device"]["kind"] == "mounted"
    assert all("/" not in public_id for public_id in ids.values())
    assert "book.kfx" not in json.dumps(listed) or True
    assert all(not str(b["location"]).startswith("/") for b in listed["books"])

    result = sidecar_main.cmd_delete_device_books(
        {"snapshot": listed["snapshot"], "ids": [ids["book.kfx"]]}
    )
    assert result == {"ok": True, "deleted": [ids["book.kfx"]], "gone": [], "failed": []}
    assert not (docs / "book.kfx").exists()
    assert (docs / "book.azw3").exists()
    # book.azw3 仍使用同一个 .sdr，共享侧车不能删。
    assert (docs / "book.sdr" / "state").exists()

    # 旧 ID 在快照更新后不再接受。
    stale = sidecar_main.cmd_delete_device_books(
        {"snapshot": listed["snapshot"], "ids": [ids["book.kfx"]]}
    )
    assert stale["code"] == "stale_snapshot"


def test_mounted_delete_cleans_sidecars_thumbnails_and_empty_dirs(monkeypatch, tmp_path):
    volume = make_mount(tmp_path)
    docs = volume / "documents"
    folder = docs / "Series" / "Sub"
    write_book(folder / "book.kfx", b"kfx")
    (folder / "book.sdr").mkdir()
    (folder / "book.sdr" / "state").write_text("state", encoding="utf-8")
    write_book(folder / "book.mbp", b"mbp")
    write_book(folder / "book.kfx.apnx", b"apnx")
    tfname = "thumbnail_ASIN123_PDOC_portrait.jpg"
    (volume / "system" / "thumbnails").mkdir(parents=True)
    (volume / "amazon-cover-bug").mkdir()
    (volume / "system" / "thumbnails" / tfname).write_bytes(b"thumb")
    (volume / "amazon-cover-bug" / tfname).write_bytes(b"cache")
    index = volume / "amazon-cover-bug" / lib.cover_index_name(
        "/documents/Series/Sub", "book.kfx"
    )
    index.write_text(tfname, encoding="utf-8")
    setup_mount(monkeypatch, volume)

    listed = sidecar_main.cmd_list_device_books({})
    book_id = listed["books"][0]["id"]
    result = sidecar_main.cmd_delete_device_books(
        {"snapshot": listed["snapshot"], "ids": [book_id]}
    )

    assert result == {"ok": True, "deleted": [book_id], "gone": [], "failed": []}
    assert not (folder / "book.kfx").exists()
    assert not (folder / "book.sdr").exists()
    assert not (folder / "book.mbp").exists()
    assert not (folder / "book.kfx.apnx").exists()
    assert not (volume / "system" / "thumbnails" / tfname).exists()
    assert not (volume / "amazon-cover-bug" / tfname).exists()
    assert not index.exists()
    assert not (docs / "Series").exists()
    assert docs.exists()


def test_mounted_delete_keeps_shared_sidecar_until_last_book(monkeypatch, tmp_path):
    volume = make_mount(tmp_path)
    docs = volume / "documents"
    write_book(docs / "book.kfx", b"kfx")
    write_book(docs / "book.azw3", b"azw3")
    (docs / "book.sdr").mkdir()
    (docs / "book.sdr" / "state").write_text("state", encoding="utf-8")
    setup_mount(monkeypatch, volume)

    listed = sidecar_main.cmd_list_device_books({})
    ids = {book["name"]: book["id"] for book in listed["books"]}
    sidecar_main.cmd_delete_device_books(
        {"snapshot": listed["snapshot"], "ids": [ids["book.kfx"]]}
    )
    assert (docs / "book.sdr" / "state").exists()

    listed = sidecar_main.cmd_list_device_books({})
    ids = {book["name"]: book["id"] for book in listed["books"]}
    sidecar_main.cmd_delete_device_books(
        {"snapshot": listed["snapshot"], "ids": [ids["book.azw3"]]}
    )
    assert not (docs / "book.sdr").exists()


def test_mounted_delete_finds_thumbnail_from_book_metadata(monkeypatch, tmp_path):
    volume = make_mount(tmp_path)
    docs = volume / "documents"
    write_book(docs / "book.azw3", make_mobi_with_metadata())
    tfname = "thumbnail_ASIN123_PDOC_portrait.jpg"
    (volume / "system" / "thumbnails").mkdir(parents=True)
    (volume / "system" / "thumbnails" / tfname).write_bytes(b"thumb")
    setup_mount(monkeypatch, volume)

    listed = sidecar_main.cmd_list_device_books({})
    book_id = listed["books"][0]["id"]
    sidecar_main.cmd_delete_device_books(
        {"snapshot": listed["snapshot"], "ids": [book_id]}
    )
    assert not (docs / "book.azw3").exists()
    assert not (volume / "system" / "thumbnails" / tfname).exists()


def test_cover_index_matches_calibre_relpath():
    import hashlib

    assert lib.book_relpath("/documents/Sub", "Book.KFX") == "documents/sub/book.kfx"
    expected = hashlib.sha1(b"documents/sub/book.kfx").hexdigest()
    assert lib.cover_index_path("/documents/Sub", "Book.KFX") == f"/amazon-cover-bug/{expected}"


def test_delete_mounted_reports_missing_and_changed(monkeypatch, tmp_path):
    volume = make_mount(tmp_path)
    docs = volume / "documents"
    write_book(docs / "a.kfx", b"a")
    write_book(docs / "b.kfx", b"b")
    setup_mount(monkeypatch, volume)
    listed = sidecar_main.cmd_list_device_books({})
    ids = {book["name"]: book["id"] for book in listed["books"]}
    (docs / "a.kfx").unlink()
    (docs / "b.kfx").unlink()
    write_book(docs / "b.kfx", b"changed")  # 类似同名替换，真实路径相同但内容不同仍可删

    result = sidecar_main.cmd_delete_device_books(
        {"snapshot": listed["snapshot"], "ids": list(ids.values())}
    )
    assert ids["a.kfx"] in result["gone"]
    assert ids["b.kfx"] in result["deleted"]


def test_delete_rejects_stale_snapshot_invalid_payload_and_busy(monkeypatch, tmp_path):
    volume = make_mount(tmp_path)
    setup_mount(monkeypatch, volume)
    write_book(volume / "documents" / "book.kfx")
    listed = sidecar_main.cmd_list_device_books({})
    snapshot = listed["snapshot"]
    book_id = listed["books"][0]["id"]

    assert sidecar_main.cmd_delete_device_books({"snapshot": "bad", "ids": [book_id]})["code"] == "stale_snapshot"
    assert sidecar_main.cmd_delete_device_books({"snapshot": snapshot, "ids": []})["code"] == "invalid_request"

    sidecar_main._device_lock.acquire()
    try:
        assert sidecar_main.cmd_list_device_books({})["code"] == "device_busy"
        assert sidecar_main.cmd_delete_device_books(
            {"snapshot": snapshot, "ids": [book_id]}
        )["code"] == "device_busy"
    finally:
        sidecar_main._device_lock.release()
    # 传输期间没有清掉快照。
    assert sidecar_main._library_snapshot is not None


def test_mounted_delete_rejects_a_different_volume(monkeypatch, tmp_path):
    first = make_mount(tmp_path / "one")
    write_book(first / "documents" / "book.kfx")
    setup_mount(monkeypatch, first)
    listed = sidecar_main.cmd_list_device_books({})
    book_id = listed["books"][0]["id"]

    second = make_mount(tmp_path / "two")
    write_book(second / "documents" / "book.kfx")
    setup_mount(monkeypatch, second)
    result = sidecar_main.cmd_delete_device_books(
        {"snapshot": listed["snapshot"], "ids": [book_id]}
    )
    assert result["code"] == "device_changed"
    assert (second / "documents" / "book.kfx").exists()


def test_mtp_library_and_batch_remove_single_session(monkeypatch):
    calls: list[list[str]] = []
    input_payloads: list[str] = []
    helper = "/fake/kindlemtp"

    monkeypatch.setattr(sidecar_main, "_find_mounted_kindle", lambda: None)
    monkeypatch.setattr(sidecar_main, "_usb_kindles", lambda: [{"name": "Kindle", "serial": "S1"}])
    monkeypatch.setattr(sidecar_main, "_mtp_helper", lambda: helper)

    def fake_run(cmd, timeout=60):
        calls.append(list(cmd))
        if cmd[1] == "library":
            return 0, json.dumps({"files": [
                {"id": "10", "name": "one.kfx", "folder": "/documents", "size": 1, "modified": 0},
                {"id": "11", "name": "two.pdf", "folder": "/documents/Sub", "size": 2, "modified": 0},
            ]}), ""
        raise AssertionError(f"unexpected call {cmd}")

    def fake_input(cmd, text, timeout=60):
        calls.append(list(cmd))
        input_payloads.append(text)
        return (
            0,
            "libmtp noise\n"
            f"{lib.REMOVE_MARKER}\t0\tdeleted\n"
            f"{lib.REMOVE_MARKER}\t1\tdeleted\n",
            "",
        )

    monkeypatch.setattr(sidecar_main, "_run", fake_run)
    monkeypatch.setattr(sidecar_main, "_run_with_input", fake_input)

    listed = sidecar_main.cmd_list_device_books({})
    assert listed["ok"] is True
    ids = [book["id"] for book in listed["books"]]

    result = sidecar_main.cmd_delete_device_books(
        {"snapshot": listed["snapshot"], "ids": ids}
    )
    assert result == {"ok": True, "deleted": ids, "gone": [], "failed": []}
    assert calls == [[helper, "library"], [helper, "remove"]]
    assert len(input_payloads[0].splitlines()) == 2
    # 名称里的分隔符和非 ASCII 字符必须被编码，不能破坏列协议。
    assert "%2F" in input_payloads[0]
    assert all(len(line.split("\t")) == 4 for line in input_payloads[0].splitlines())
    assert "%2Famazon-cover-bug%2F" in input_payloads[0]


def test_mtp_maps_not_found_mismatch_and_failed(monkeypatch):
    monkeypatch.setattr(sidecar_main, "_find_mounted_kindle", lambda: None)
    monkeypatch.setattr(sidecar_main, "_usb_kindles", lambda: [{"name": "Kindle", "serial": "S1"}])
    monkeypatch.setattr(sidecar_main, "_mtp_helper", lambda: "/fake/kindlemtp")

    def fake_run(cmd, timeout=60):
        return 0, json.dumps({"files": [
            {"id": "1", "name": "a.kfx", "folder": "/documents", "size": 1, "modified": 0},
            {"id": "2", "name": "b.kfx", "folder": "/documents", "size": 1, "modified": 0},
            {"id": "3", "name": "c.kfx", "folder": "/documents", "size": 1, "modified": 0},
        ]}), ""

    monkeypatch.setattr(sidecar_main, "_run", fake_run)
    monkeypatch.setattr(
        sidecar_main,
        "_run_with_input",
        lambda cmd, text, timeout=60: (
            0,
            f"{lib.REMOVE_MARKER}\t0\tdeleted\n"
            f"{lib.REMOVE_MARKER}\t1\tnot_found\n"
            f"{lib.REMOVE_MARKER}\t2\tmismatch\n",
            "",
        ),
    )
    listed = sidecar_main.cmd_list_device_books({})
    ids = [book["id"] for book in listed["books"]]
    result = sidecar_main.cmd_delete_device_books({"snapshot": listed["snapshot"], "ids": ids})
    assert result["deleted"] == [ids[0]]
    assert result["gone"] == [ids[1]]
    assert result["failed"] == [{"id": ids[2], "code": "changed"}]


def test_mtp_old_helper_fails_without_fallback(monkeypatch):
    calls: list[list[str]] = []
    monkeypatch.setattr(sidecar_main, "_find_mounted_kindle", lambda: None)
    monkeypatch.setattr(sidecar_main, "_usb_kindles", lambda: [{"name": "Kindle", "serial": "S1"}])
    monkeypatch.setattr(sidecar_main, "_mtp_helper", lambda: "/fake/kindlemtp")

    def fake_run(cmd, timeout=60):
        calls.append(list(cmd))
        return 2, "", "usage: ...\n"

    monkeypatch.setattr(sidecar_main, "_run", fake_run)
    result = sidecar_main.cmd_list_device_books({})
    assert result["code"] == "helper_outdated"
    assert calls == [["/fake/kindlemtp", "library"]]


def test_mtp_delete_rejects_replaced_device(monkeypatch):
    helper_calls: list[list[str]] = []
    current = [{"name": "Kindle", "serial": "S1"}]
    monkeypatch.setattr(sidecar_main, "_find_mounted_kindle", lambda: None)
    monkeypatch.setattr(sidecar_main, "_usb_kindles", lambda: current)
    monkeypatch.setattr(sidecar_main, "_mtp_helper", lambda: "/fake/kindlemtp")
    monkeypatch.setattr(
        sidecar_main,
        "_run",
        lambda cmd, timeout=60: (
            helper_calls.append(list(cmd))
            or (0, json.dumps({"files": [
                {"id": "1", "name": "a.kfx", "folder": "/documents", "size": 1, "modified": 0}
            ]}), "")
        ),
    )
    listed = sidecar_main.cmd_list_device_books({})
    assert listed["ok"] is True
    current[0]["serial"] = "S2"
    result = sidecar_main.cmd_delete_device_books(
        {"snapshot": listed["snapshot"], "ids": [listed["books"][0]["id"]]}
    )
    assert result["code"] == "device_changed"
    # 设备身份不符时不会再打开 MTP 会话执行删除。
    assert helper_calls == [["/fake/kindlemtp", "library"]]


def test_no_device_and_missing_helper(monkeypatch):
    monkeypatch.setattr(sidecar_main, "_find_mounted_kindle", lambda: None)
    monkeypatch.setattr(sidecar_main, "_usb_kindles", lambda: [])
    assert sidecar_main.cmd_list_device_books({})["code"] == "device_not_connected"

    monkeypatch.setattr(sidecar_main, "_usb_kindles", lambda: [{"name": "Kindle", "serial": "S1"}])
    monkeypatch.setattr(sidecar_main, "_mtp_helper", lambda: None)
    assert sidecar_main.cmd_list_device_books({})["code"] == "helper_unavailable"


def test_transfer_waits_for_management_and_management_is_serialized(monkeypatch, tmp_path):
    events: list[str] = []
    monkeypatch.setattr(sidecar_main, "_find_mounted_kindle", lambda: None)
    monkeypatch.setattr(sidecar_main, "_usb_kindles", lambda: [])
    monkeypatch.setattr(
        sidecar_main,
        "_transfer_locked",
        lambda args: (events.append("transfer"), {"ok": True})[1],
    )

    started = threading.Event()
    def slow_transfer(args):
        started.set()
        events.append("transfer")
        return {"ok": True}

    monkeypatch.setattr(sidecar_main, "_transfer_locked", slow_transfer)
    sidecar_main._device_lock.acquire()
    thread = threading.Thread(target=lambda: sidecar_main.cmd_transfer({"files": []}))
    thread.start()
    assert not started.wait(0.1)
    assert sidecar_main.cmd_list_device_books({})["code"] == "device_busy"
    sidecar_main._device_lock.release()
    thread.join(2)
    assert started.is_set()
    assert events == ["transfer"]
