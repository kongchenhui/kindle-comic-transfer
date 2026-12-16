"""sidecar JSON 行协议与设备预设。"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from kindletool.devices import DEVICES, get_device, list_devices

SIDECAR = Path(__file__).resolve().parent.parent / "main.py"


# --------------------------------------------------------------------------
# 设备预设
# --------------------------------------------------------------------------

def test_all_required_devices_present():
    """用户要求的六类设备都要有预设。"""
    required = {
        "kpw6": (1272, 1696),
        "kpw5": (1236, 1648),
        "scribe12": (1860, 2480),
        "scribe3": (1986, 2648),
        "kv": (1072, 1448),
        "k810": (600, 800),
    }
    for key, (w, h) in required.items():
        dev = get_device(key)
        assert (dev.width, dev.height) == (w, h), key


def test_mtp_flags_match_reality():
    """2024+ 机型与 Scribe 走 MTP，老机型走 USB 大容量存储。"""
    for key in ("kpw6", "colorsoft", "scribe12", "scribe3", "k11"):
        assert get_device(key).mtp, key
    for key in ("kpw5", "kv", "oasis", "k810"):
        assert not get_device(key).mtp, key


def test_color_flags():
    assert get_device("colorsoft").color
    assert get_device("scribe_colorsoft").color
    assert not get_device("kpw6").color


def test_custom_device():
    dev = get_device("custom", 1500, 2000)
    assert (dev.width, dev.height) == (1500, 2000)


def test_custom_device_requires_dimensions():
    with pytest.raises(ValueError):
        get_device("custom")


def test_unknown_device():
    with pytest.raises(ValueError):
        get_device("nope")


def test_list_devices_excludes_custom():
    keys = [d["key"] for d in list_devices()]
    assert "custom" not in keys
    assert len(keys) == len(DEVICES) - 1


# --------------------------------------------------------------------------
# 协议
# --------------------------------------------------------------------------

@pytest.fixture
def sidecar():
    proc = subprocess.Popen(
        [sys.executable, str(SIDECAR)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )
    # call() 等响应时可能先收到异步事件（progress/done/error）。不能直接丢弃，
    # 否则事件先于响应到达时，后面的测试会永远等不到该事件。
    proc.events = []
    # 握手
    ready = json.loads(proc.stdout.readline())
    assert ready["event"] == "ready"
    yield proc
    proc.stdin.close()
    proc.wait(timeout=10)


def call(proc, cmd, args=None, req_id=1):
    proc.stdin.write(json.dumps({"id": req_id, "cmd": cmd, "args": args or {}}) + "\n")
    proc.stdin.flush()
    while True:
        line = proc.stdout.readline()
        if not line:
            raise RuntimeError("sidecar 意外退出")
        msg = json.loads(line)
        if msg.get("id") == req_id:
            return msg
        # 事件，继续读
        proc.events.append(msg)


def next_message(proc):
    """按到达顺序取下一条消息，优先取 call() 期间暂存的事件。"""
    if proc.events:
        return proc.events.pop(0)
    line = proc.stdout.readline()
    if not line:
        raise RuntimeError("sidecar 意外退出")
    return json.loads(line)


def test_devices_command(sidecar):
    msg = call(sidecar, "devices")
    assert msg["ok"]
    assert len(msg["result"]["devices"]) >= 6


def test_probe_command(sidecar, comic_cbz):
    msg = call(sidecar, "probe", {"path": str(comic_cbz)})
    assert msg["ok"]
    assert msg["result"]["ok"]
    assert msg["result"]["pages"] == 12


def test_probe_error(sidecar, tmp_path):
    fake = tmp_path / "x.txt"
    fake.write_text("hi")
    msg = call(sidecar, "probe", {"path": str(fake)})
    assert msg["ok"]
    assert not msg["result"]["ok"]


def test_abilities_command(sidecar):
    msg = call(sidecar, "abilities")
    assert msg["ok"]
    assert "python" in msg["result"]
    assert "tools" in msg["result"]
    assert isinstance(msg["result"]["mtp_available"], bool)


def test_detect_kindle_command(sidecar):
    msg = call(sidecar, "detect_kindle")
    assert msg["ok"]
    assert "mounted" in msg["result"]
    assert "mtp" in msg["result"]
    assert "any" in msg["result"]


def test_unknown_command(sidecar):
    msg = call(sidecar, "no_such_command")
    assert not msg["ok"]
    assert "未知命令" in msg["error"]


def test_invalid_json_is_reported(sidecar):
    sidecar.stdin.write("这不是 JSON\n")
    sidecar.stdin.flush()
    msg = json.loads(sidecar.stdout.readline())
    assert not msg["ok"]
    assert "JSON" in msg["error"]


def test_convert_async_emits_progress(sidecar, comic_cbz, tmp_path):
    out = tmp_path / "async.kfx"
    job = {
        "input_path": str(comic_cbz),
        "output_path": str(out),
        "output_format": "kfx",
        "device": "kpw6",
    }
    msg = call(sidecar, "convert_async", {"id": "j1", "job": job})
    assert msg["ok"]
    assert msg["result"]["started"]

    stages = []
    while True:
        event = next_message(sidecar)
        if event.get("event") == "progress":
            stages.append(event["data"]["stage"])
        elif event.get("event") == "done":
            assert event["data"]["ok"]
            # KFX 文件名带 ASIN 后缀，实际路径以结果里的 output 为准
            assert Path(event["data"]["output"]).exists()
            break
        elif event.get("event") == "error":
            raise AssertionError(event["data"]["message"])

    assert "read" in stages
    assert "process" in stages
    assert "write" in stages
    assert "done" in stages


def test_convert_async_error_event(sidecar, tmp_path):
    job = {
        "input_path": str(tmp_path / "missing.cbz"),
        "output_path": str(tmp_path / "o.kfx"),
        "output_format": "kfx",
        "device": "kpw6",
    }
    call(sidecar, "convert_async", {"id": "bad", "job": job})
    while True:
        event = next_message(sidecar)
        if event.get("event") == "error":
            assert event["job"] == "bad"
            assert "message" in event["data"]
            break


def test_preview_command(sidecar, comic_cbz, tmp_path):
    job = {
        "input_path": str(comic_cbz),
        "output_path": str(tmp_path / "unused.kfx"),
        "output_format": "kfx",
        "device": "kpw6",
    }
    msg = call(sidecar, "preview", {"job": job, "page": 0})
    assert msg["ok"]
    result = msg["result"]
    assert result["ok"]
    assert result["results"][0]["width"] == 1272
    assert result["results"][0]["data_url"].startswith("data:image/")
    L = result["results"][0]["layout"]
    assert L["offset"][0] == (L["canvas"][0] - L["content"][0]) // 2


def test_preview_spread_page(sidecar, comic_cbz, tmp_path):
    job = {
        "input_path": str(comic_cbz),
        "output_path": str(tmp_path / "unused.kfx"),
        "output_format": "kfx",
        "device": "kpw6",
    }
    msg = call(sidecar, "preview", {"job": job, "page": 10})
    assert msg["ok"]
    assert len(msg["result"]["results"]) == 2


def test_preview_out_of_range(sidecar, comic_cbz, tmp_path):
    job = {
        "input_path": str(comic_cbz),
        "output_path": str(tmp_path / "unused.kfx"),
        "output_format": "kfx",
        "device": "kpw6",
    }
    msg = call(sidecar, "preview", {"job": job, "page": 999})
    assert msg["ok"]
    assert not msg["result"]["ok"]


def test_transfer_missing_file(sidecar, tmp_path):
    """文件不存在时直接报错，不去碰设备（MTP 设备只能被一个进程独占）。"""
    msg = call(sidecar, "transfer", {"files": [str(tmp_path / "nope.kfx")]})
    assert msg["ok"]
    assert not msg["result"]["ok"]
    assert "不存在" in msg["result"]["error"]


def test_cancel_unknown_job(sidecar):
    msg = call(sidecar, "cancel", {"id": "nope"})
    assert msg["ok"]
    assert not msg["result"]["ok"]


def test_concurrent_requests(sidecar, comic_cbz):
    """并发请求的响应按 id 正确配对。"""
    for i in range(3):
        sidecar.stdin.write(json.dumps({"id": 100 + i, "cmd": "devices"}) + "\n")
    sidecar.stdin.flush()
    got = {}
    for _ in range(3):
        msg = json.loads(sidecar.stdout.readline())
        got[msg["id"]] = msg
    assert set(got) == {100, 101, 102}
    assert all(m["ok"] for m in got.values())
