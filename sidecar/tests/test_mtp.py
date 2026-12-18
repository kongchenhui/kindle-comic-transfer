"""USB 检测与 MTP 传输。

样本全部取自 libmtp 1.1.23 与 macOS ioreg 的真实输出，不是凭想象写的格式
——最初就是照着想象写的，结果设备连着也检测不到，传输还会把设备踢出传输页。

关键约束（实测得出，改动时务必保持）：
  * 检测只能用 ioreg 读注册表。mtp-detect / mtp-folders 会打开 MTP 会话，
    Kindle 会退出连接页面。
  * 传输只跑一次 mtp-sendfile。它自己会「开设备 → 列文件 → 列文件夹 → 发送」，
    不要在前面加任何预检——两次会话会让第二次 open session 失败
    （PTP_ERROR_IO），libusb 随即重置 USB 接口。
  * 失败后不重试。重置接口后设备需要重新插拔才能恢复。
"""

from __future__ import annotations

import os

import pytest

import main as sidecar_main
from kindletool import tooling

# ioreg -p IOUSB -w0 -l 的真实输出（截取 Kindle 节点）
IOREG_WITH_KINDLE = """+-o Root  <class IORegistryEntry, id 0x100000100>
  +-o AppleT8152USBXHCI@01000000  <class AppleT8152USBXHCI>
      +-o Kindle Paperwhite Signature Edition@02110000  <class IOUSBHostDevice, id 0x1000422d2>
        {
          "IOObjectClass" = "IOUSBHostDevice"
          "bDeviceClass" = 0
          "USB Serial Number" = "SERIAL0000000000"
          "USB Vendor Name" = "Amazon"
          "USB Product Name" = "Kindle Paperwhite Signature Edition"
          "idVendor" = 6473
          "idProduct" = 39297
        }
"""

IOREG_NO_KINDLE = """+-o Root  <class IORegistryEntry, id 0x100000100>
  +-o AppleT8152USBXHCI@01000000  <class AppleT8152USBXHCI>
      +-o USB3.1 Hub@02200000  <class IOUSBHostDevice, id 0x100000b20>
        {
          "IOObjectClass" = "IOUSBHostDevice"
          "USB Product Name" = "USB3.1 Hub"
          "idVendor" = 1452
          "idProduct" = 32784
        }
"""

# mtp-sendfile 成功
SENDFILE_OK = "Sending /tmp/a.kfx to documents/a.kfx\nSending file...\nNew file ID: 42\n"

# 真实失败输出：第二次会话 open session 失败，libusb 重置接口
SENDFILE_SESSION_FAILED = """Sending /tmp/a.kfx to documents/a.kfx
LIBMTP libusb: Attempt to reset device
LIBMTP libusb: Device reset requested
PTP_ERROR_IO: failed to open session, trying again after resetting USB interface
LIBMTP libusb: Attempt to reset device
LIBMTP libusb: Device reset requested
Error sending file.
"""


@pytest.fixture
def spy(monkeypatch):
    """记录所有子进程调用，并按命令返回预设输出。"""
    calls: list[list[str]] = []
    responses: dict[str, tuple[int, str, str]] = {}

    def install(
        mapping: dict[str, tuple[int, str, str]],
        helper: str | None = None,
        platform: str = "darwin",
    ) -> list[list[str]]:
        responses.clear()
        responses.update(mapping)
        # 大部分用例验证的是 macOS ioreg 路径；其他平台用显式参数覆盖
        monkeypatch.setattr(sidecar_main, "CURRENT_PLATFORM", platform)

        def fake(cmd, timeout=60):
            calls.append(list(cmd))
            name = cmd[0]
            if name in responses:
                return responses[name]
            raise AssertionError(f"不应执行的命令: {cmd}")

        def fake_streaming(cmd, on_line=None, timeout=1800):
            code, out, err = fake(cmd)
            if on_line is not None:
                for line in out.splitlines():
                    on_line(line)
            return code, out, err

        monkeypatch.setattr(sidecar_main, "_run", fake)
        monkeypatch.setattr(sidecar_main, "_run_streaming", fake_streaming)
        monkeypatch.setattr(sidecar_main, "_find_mounted_kindle", lambda: None)
        # 不依赖机器上是否真的装了 libmtp 的命令行工具
        monkeypatch.setattr(
            sidecar_main.shutil,
            "which",
            lambda name: "/usr/bin/mtp-sendfile" if name == "mtp-sendfile" else None,
        )
        # helper 默认不存在，测试按 mtp-sendfile 断言；需要时显式传 helper
        monkeypatch.setattr(sidecar_main, "_mtp_helper", lambda: helper)
        return calls

    return install


# --------------------------------------------------------------------------
# 被动检测
# --------------------------------------------------------------------------

def test_detect_parses_real_kindle_node(spy):
    spy({"ioreg": (0, IOREG_WITH_KINDLE, "")})
    devices = sidecar_main._usb_kindles()
    assert len(devices) == 1
    d = devices[0]
    assert d["vid"] == 6473
    assert d["pid"] == 39297
    assert d["name"] == "Kindle Paperwhite Signature Edition"
    assert d["serial"] == "SERIAL0000000000"


def test_detect_ignores_non_amazon_devices(spy):
    spy({"ioreg": (0, IOREG_NO_KINDLE, "")})
    assert sidecar_main._usb_kindles() == []


def test_detect_never_touches_mtp(spy):
    """检测只允许跑 ioreg，任何会开 MTP 会话的命令都不能出现。"""
    calls = spy({"ioreg": (0, IOREG_WITH_KINDLE, "")})
    sidecar_main.cmd_detect_kindle({})
    names = [c[0] for c in calls]
    assert names == ["ioreg"]
    assert "mtp-detect" not in names
    assert "mtp-folders" not in names


def test_detect_reports_any_true(spy):
    spy({"ioreg": (0, IOREG_WITH_KINDLE, "")})
    r = sidecar_main.cmd_detect_kindle({})
    assert r["any"]
    assert r["usb"][0]["name"] == "Kindle Paperwhite Signature Edition"


def test_detect_reports_any_false(spy):
    spy({"ioreg": (0, IOREG_NO_KINDLE, "")})
    assert not sidecar_main.cmd_detect_kindle({})["any"]


def test_detect_handles_ioreg_failure(spy):
    spy({"ioreg": (1, "", "boom")})
    assert sidecar_main._usb_kindles() == []


# --------------------------------------------------------------------------
# 传输
# --------------------------------------------------------------------------

def test_transfer_opens_session_once(spy, tmp_path):
    """传输过程只能有 mtp-sendfile 一个会开 MTP 会话的命令。"""
    book = tmp_path / "漫画.kfx"
    book.write_bytes(b"x" * 100)
    calls = spy({
        "ioreg": (0, IOREG_WITH_KINDLE, ""),
        "mtp-sendfile": (0, SENDFILE_OK, ""),
    })

    result = sidecar_main.cmd_transfer({"files": [str(book)]})
    assert result["ok"], result
    assert result["method"] == "mtp"

    names = [c[0] for c in calls]
    assert names.count("mtp-sendfile") == 1
    # 绝不能有预检
    assert "mtp-folders" not in names
    assert "mtp-detect" not in names


def test_transfer_uses_positional_args(spy, tmp_path):
    """mtp-sendfile 的用法是 <本地文件> <远程路径>，不是 -s/-p 选项。

    mtp-sendtr 才有 -s；给 mtp-sendfile 传选项会被当成文件名。
    """
    book = tmp_path / "漫画.kfx"
    book.write_bytes(b"x" * 100)
    calls = spy({
        "ioreg": (0, IOREG_WITH_KINDLE, ""),
        "mtp-sendfile": (0, SENDFILE_OK, ""),
    })

    sidecar_main.cmd_transfer({"files": [str(book)]})
    send = [c for c in calls if c[0] == "mtp-sendfile"][0]
    # 第二个参数是「目标文件夹的绝对路径」。带文件名的相对路径会被 libmtp 的
    # parse_path 解析成 0（存储根目录），文件就落到根目录、图书馆看不到。
    assert send == ["mtp-sendfile", str(book), "/documents"]
    assert send[2].startswith("/")
    assert not any(arg.startswith("-") for arg in send)


def test_transfer_does_not_retry_after_session_failure(spy, tmp_path):
    """open session 失败后绝不能重试——libusb 重置接口后设备已掉线。"""
    book = tmp_path / "a.kfx"
    book.write_bytes(b"x" * 100)
    calls = spy({
        "ioreg": (0, IOREG_WITH_KINDLE, ""),
        "mtp-sendfile": (1, SENDFILE_SESSION_FAILED, ""),
    })

    result = sidecar_main.cmd_transfer({"files": [str(book)]})
    assert not result["ok"]
    assert result["retryable"] is False
    # 只调了一次 sendfile，没有重试
    assert [c[0] for c in calls].count("mtp-sendfile") == 1


def test_transfer_explains_session_failure(spy, tmp_path):
    """失败信息要告诉用户怎么恢复。"""
    book = tmp_path / "a.kfx"
    book.write_bytes(b"x" * 100)
    spy({
        "ioreg": (0, IOREG_WITH_KINDLE, ""),
        "mtp-sendfile": (1, SENDFILE_SESSION_FAILED, ""),
    })
    result = sidecar_main.cmd_transfer({"files": [str(book)]})
    assert "PTP_ERROR_IO" in result["error"] or "open session" in result["error"]
    assert "重新插" in result["error"]  # 给出恢复办法
    assert "其他工具" in result["error"]  # 提醒别同时用别的工具


def test_transfer_detects_failure_with_zero_exit_code(spy, tmp_path):
    """sendfile 可能返回码为 0 但输出里有失败信息。"""
    book = tmp_path / "a.kfx"
    book.write_bytes(b"x" * 100)
    spy({
        "ioreg": (0, IOREG_WITH_KINDLE, ""),
        "mtp-sendfile": (0, "Sending file...\nParent folder could not be found, skipping\n", ""),
    })
    result = sidecar_main.cmd_transfer({"files": [str(book)]})
    assert not result["ok"]


def test_transfer_stops_at_first_failure(spy, tmp_path):
    """多文件时第一个失败就停，不能继续往已掉线的设备发。"""
    a = tmp_path / "a.kfx"
    b = tmp_path / "b.kfx"
    a.write_bytes(b"x")
    b.write_bytes(b"y")
    calls = spy({
        "ioreg": (0, IOREG_WITH_KINDLE, ""),
        "mtp-sendfile": (1, SENDFILE_SESSION_FAILED, ""),
    })

    result = sidecar_main.cmd_transfer({"files": [str(a), str(b)]})
    assert not result["ok"]
    assert [c[0] for c in calls].count("mtp-sendfile") == 1


def test_transfer_without_device_gives_guidance(spy, tmp_path):
    book = tmp_path / "b.kfx"
    book.write_bytes(b"x")
    spy({"ioreg": (0, IOREG_NO_KINDLE, "")})
    result = sidecar_main.cmd_transfer({"files": [str(book)]})
    assert not result["ok"]
    assert "数据线" in result["error"]
    # 没设备时不该去碰 MTP
    assert "mtp-sendfile" not in result["error"]


def test_transfer_validates_files_before_touching_device(spy, tmp_path):
    """文件不存在时直接报错，不去占用设备。"""
    calls = spy({"ioreg": (0, IOREG_WITH_KINDLE, "")})
    result = sidecar_main.cmd_transfer({"files": [str(tmp_path / "nope.kfx")]})
    assert not result["ok"]
    assert "不存在" in result["error"]
    assert calls == []  # 一次子进程都没跑


def test_transfer_uses_mounted_volume_when_available(monkeypatch, tmp_path):
    """老机型挂载成卷时直接拷贝，完全不碰 libmtp。"""
    docs = tmp_path / "documents"
    docs.mkdir()
    book = tmp_path / "a.kfx"
    book.write_bytes(b"hello")

    monkeypatch.setattr(
        sidecar_main,
        "_find_mounted_kindle",
        lambda: {"type": "mass-storage", "documents": str(docs), "name": "KINDLE"},
    )
    called = []
    monkeypatch.setattr(sidecar_main, "_run", lambda cmd, timeout=60: called.append(cmd) or (0, "", ""))

    result = sidecar_main.cmd_transfer({"files": [str(book)]})
    assert result["ok"]
    assert result["method"] == "mass-storage"
    assert (docs / "a.kfx").read_bytes() == b"hello"
    assert called == []  # 没有跑任何子进程


def test_transfer_reports_copied_count(spy, tmp_path):
    a = tmp_path / "a.kfx"
    a.write_bytes(b"x" * 10)
    spy({
        "ioreg": (0, IOREG_WITH_KINDLE, ""),
        "mtp-sendfile": (0, SENDFILE_OK, ""),
    })
    result = sidecar_main.cmd_transfer({"files": [str(a)]})
    assert result["ok"]
    assert len(result["copied"]) == 1
    assert result["copied"][0]["size"] == 10


# --------------------------------------------------------------------------
# kindlemtp helper（清掉 FORCE_RESET_ON_CLOSE）
# --------------------------------------------------------------------------

def test_transfer_prefers_helper_when_available(spy, tmp_path):
    """有 kindlemtp helper 时优先用它——它关闭会话后不复位 USB。"""
    book = tmp_path / "a.kfx"
    book.write_bytes(b"x")
    calls = spy(
        {"ioreg": (0, IOREG_WITH_KINDLE, ""), "/fake/kindlemtp": (0, "New file ID: 7\n", "")},
        helper="/fake/kindlemtp",
    )

    result = sidecar_main.cmd_transfer({"files": [str(book)]})
    assert result["ok"], result

    send = [c for c in calls if c[0] == "/fake/kindlemtp"][0]
    assert send == ["/fake/kindlemtp", "send", str(book), "/documents"]
    # 不能用系统的 mtp-sendfile
    assert not any(c[0] == "mtp-sendfile" for c in calls)


def test_helper_is_found_in_dev_layout(tmp_path, monkeypatch):
    """开发布局：sidecar/bin/kindlemtp(.exe) 会被找到。"""
    name = "kindlemtp.exe" if os.name == "nt" else "kindlemtp"
    fake = tmp_path / "bin" / name
    fake.parent.mkdir()
    fake.write_text("stub")
    if os.name != "nt":
        fake.chmod(0o755)

    monkeypatch.setattr(tooling, "__file__", str(tmp_path / "kindletool" / "tooling.py"))
    monkeypatch.delenv("KINDLEMTP_HELPER", raising=False)
    assert sidecar_main._mtp_helper() == str(fake)


def test_transfer_emits_progress_events(spy, tmp_path, monkeypatch):
    """传输过程中要发 transfer-progress 事件，界面才能显示进度。"""
    book = tmp_path / "a.kfx"
    book.write_bytes(b"x" * 100)
    events: list[dict] = []
    monkeypatch.setattr(sidecar_main, "emit", lambda e: events.append(e))

    spy({
        "ioreg": (0, IOREG_WITH_KINDLE, ""),
        "mtp-sendfile": (
            0,
            "Progress: 50 of 100 (50%)\nProgress: 100 of 100 (100%)\nNew file ID: 9\n",
            "",
        ),
    })
    result = sidecar_main.cmd_transfer({"files": [str(book)]})
    assert result["ok"], result

    pcts = [e["data"]["percent"] for e in events if e.get("event") == "transfer-progress"]
    # 起始 0%，随后随 Progress 行更新到 50、100
    assert pcts[0] == 0
    assert 50 in pcts
    assert 100 in pcts
    # 事件里带文件名，便于界面显示
    assert any(e["data"].get("file") == "a.kfx" for e in events if e.get("event") == "transfer-progress")


def test_transfer_tags_progress_with_request_id(spy, tmp_path, monkeypatch):
    """原始数据直传带 id 时，进度事件要能与之对应，不能串到转换队列。"""
    book = tmp_path / "a.kfx"
    book.write_bytes(b"x" * 100)
    events: list[dict] = []
    monkeypatch.setattr(sidecar_main, "emit", lambda e: events.append(e))

    spy({
        "ioreg": (0, IOREG_WITH_KINDLE, ""),
        "mtp-sendfile": (
            0,
            "Progress: 50 of 100 (50%)\nProgress: 100 of 100 (100%)\n",
            "",
        ),
    })
    result = sidecar_main.cmd_transfer({"files": [str(book)], "id": "raw-1"})
    assert result["ok"], result

    progress_events = [e for e in events if e.get("event") == "transfer-progress"]
    assert progress_events
    assert all(e["data"].get("transfer_id") == "raw-1" for e in progress_events)


def test_mounted_transfer_emits_progress_and_request_id(monkeypatch, tmp_path):
    """挂载卷直传同样要发进度事件，界面不会一直停在 0%。"""
    docs = tmp_path / "documents"
    docs.mkdir()
    book = tmp_path / "a.kfx"
    book.write_bytes(b"hello")
    events: list[dict] = []
    monkeypatch.setattr(sidecar_main, "emit", lambda e: events.append(e))
    monkeypatch.setattr(
        sidecar_main,
        "_find_mounted_kindle",
        lambda: {"type": "mass-storage", "documents": str(docs), "name": "KINDLE"},
    )

    result = sidecar_main.cmd_transfer({"files": [str(book)], "id": "raw-2"})
    assert result["ok"], result

    progress_events = [e for e in events if e.get("event") == "transfer-progress"]
    assert [e["data"]["percent"] for e in progress_events] == [0, 100]
    assert all(e["data"].get("transfer_id") == "raw-2" for e in progress_events)


# --------------------------------------------------------------------------
# 跨平台检测
# --------------------------------------------------------------------------

def _fake_sysfs(root, *, vid="1949", pid="9981", product="Kindle Paperwhite", serial="SERIAL0000000000"):
    entry = root / "1-1"
    entry.mkdir(parents=True)
    (entry / "idVendor").write_text(vid)
    (entry / "idProduct").write_text(pid)
    (entry / "product").write_text(product)
    (entry / "manufacturer").write_text("Amazon")
    (entry / "serial").write_text(serial)
    return entry


def test_linux_usb_detection_reads_sysfs(spy, tmp_path, monkeypatch):
    """Linux 只读 sysfs，不执行任何会打开 USB 的命令。"""
    sysfs = tmp_path / "usb"
    sysfs.mkdir()
    _fake_sysfs(sysfs)
    calls = spy({}, platform="linux")
    monkeypatch.setattr(sidecar_main, "_SYSFS_USB", sysfs)

    devices = sidecar_main._usb_kindles()
    assert len(devices) == 1
    assert devices[0]["name"] == "Kindle Paperwhite"
    assert devices[0]["pid"] == 0x9981
    assert calls == []


def test_linux_usb_detection_ignores_non_amazon(spy, tmp_path, monkeypatch):
    sysfs = tmp_path / "usb"
    sysfs.mkdir()
    _fake_sysfs(sysfs, vid="05ac", pid="12a8")
    spy({}, platform="linux")
    monkeypatch.setattr(sidecar_main, "_SYSFS_USB", sysfs)
    assert sidecar_main._usb_kindles() == []


def test_windows_usb_detection_uses_wpd_helper(spy):
    """Windows 通过自带 WPD 助手的 detect 命令枚举设备，不打开 MTP 会话。"""
    calls = spy(
        {"C:/bin/kindlemtp.exe": (0, "Kindle Paperwhite\tAmazon\t6473\t9981\tSERIAL0000000000\n", "")},
        helper="C:/bin/kindlemtp.exe",
        platform="win32",
    )
    devices = sidecar_main._usb_kindles()
    assert devices == [
        {
            "name": "Kindle Paperwhite",
            "vendor": "Amazon",
            "vid": 6473,
            "pid": 9981,
            "serial": "SERIAL0000000000",
        }
    ]
    assert calls == [["C:/bin/kindlemtp.exe", "detect"]]


def test_windows_transfer_uses_wpd_helper_without_mtp_sendfile(spy, tmp_path, monkeypatch):
    book = tmp_path / "a.kfx"
    book.write_bytes(b"x" * 10)
    # 即使机器上恰好有 mtp-sendfile，Windows 也不能走 libmtp 路径
    monkeypatch.setattr(sidecar_main.shutil, "which", lambda name: "/usr/bin/mtp-sendfile")
    calls = spy(
        {"C:/bin/kindlemtp.exe": (0, "New file ID: 7\n", "")},
        helper="C:/bin/kindlemtp.exe",
        platform="win32",
    )
    monkeypatch.setattr(sidecar_main, "_usb_kindles", lambda: [{"name": "Kindle"}])

    result = sidecar_main.cmd_transfer({"files": [str(book)]})
    assert result["ok"], result
    assert result["method"] == "mtp"
    send = [c for c in calls if c[:2] == ["C:/bin/kindlemtp.exe", "send"]][0]
    assert send == ["C:/bin/kindlemtp.exe", "send", str(book), "/documents"]
    assert not any(c[0] == "mtp-sendfile" for c in calls)


def test_windows_without_helper_reports_missing_component(spy, tmp_path, monkeypatch):
    book = tmp_path / "a.kfx"
    book.write_bytes(b"x")
    monkeypatch.setattr(sidecar_main.shutil, "which", lambda name: "/usr/bin/mtp-sendfile")
    spy({}, helper=None, platform="win32")

    result = sidecar_main.cmd_transfer({"files": [str(book)]})
    assert not result["ok"]
    assert "MTP" in result["error"]
    assert "brew" not in result["error"]


def test_linux_falls_back_to_mtp_sendfile(spy, tmp_path, monkeypatch):
    book = tmp_path / "a.kfx"
    book.write_bytes(b"x")
    calls = spy(
        {"mtp-sendfile": (0, SENDFILE_OK, "")},
        helper=None,
        platform="linux",
    )
    monkeypatch.setattr(sidecar_main.shutil, "which", lambda name: "/usr/bin/mtp-sendfile")
    monkeypatch.setattr(sidecar_main, "_usb_kindles", lambda: [{"name": "Kindle"}])

    result = sidecar_main.cmd_transfer({"files": [str(book)]})
    assert result["ok"], result
    assert [c[0] for c in calls].count("mtp-sendfile") == 1


def test_mounted_kindle_volume_markers(tmp_path):
    vol = tmp_path / "KINDLE"
    vol.mkdir()
    (vol / "documents").mkdir()
    (vol / "system").mkdir()
    found = sidecar_main._kindle_volume(vol)
    assert found and found["documents"] == str(vol / "documents")

    other = tmp_path / "disk"
    other.mkdir()
    (other / "documents").mkdir()
    assert sidecar_main._kindle_volume(other) is None
