"""Kindle 传输工具的 sidecar 入口。

与 Electron 主进程通过 stdin/stdout 的 JSON 行协议通信：
  * 每个请求是一行 JSON：{"id": 1, "cmd": "convert", "args": {...}}
  * 每个响应是一行 JSON：{"id": 1, "ok": true, "result": {...}}
  * 进度作为事件推送：{"event": "progress", "job": "xxx", "data": {...}}

stdout 只写协议内容，日志走 stderr。
"""

from __future__ import annotations

import json
import os
import platform
import queue
import re
import secrets
import shutil
import subprocess
import sys
import threading
import traceback
from pathlib import Path
from urllib.parse import quote

# 让 kindletool 可被导入
sys.path.insert(0, str(Path(__file__).resolve().parent))

# 协议行统一用 UTF-8：Windows 上管道默认按本地代码页编码，中文会直接抛
# UnicodeEncodeError（或解码成乱码）。
for _stream in (sys.stdin, sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):  # pragma: no cover - 非 TextIOWrapper
        pass

# 测试可以改这个变量来模拟不同平台，逻辑不要直接读 sys.platform。
CURRENT_PLATFORM = sys.platform

# 从 Finder 启动的 .app 只有很短的 PATH（/usr/bin:/bin:/usr/sbin:/sbin）。
# 自带工具不再依赖 Homebrew，但开发环境仍可能需要系统 7z/bsdtar 作后备。
if os.name != "nt":
    _EXTRA_PATHS = (
        "/opt/homebrew/bin",
        "/opt/homebrew/sbin",
        "/usr/local/bin",
        "/usr/local/sbin",
    )
    _current_path = os.environ.get("PATH", "")
    _missing = [p for p in _EXTRA_PATHS if p not in _current_path.split(os.pathsep)]
    if _missing:
        os.environ["PATH"] = (
            os.pathsep.join([_current_path, *_missing])
            if _current_path
            else os.pathsep.join(_missing)
        )

from kindletool.devices import list_devices  # noqa: E402
from kindletool.pipeline import SUPPORTED_INPUTS, ConvertJob, Converter, work_dir_for  # noqa: E402
from kindletool.readers import IMAGE_EXTS, probe  # noqa: E402
from kindletool import tooling  # noqa: E402
from kindletool.library import (  # noqa: E402
    FoundBook,
    book_thumbnail_name,
    cleanup_mounted_book,
    cover_index_path,
    parse_mtp_library,
    parse_remove_status,
    resolve_mounted_target,
    scan_mounted,
    scan_mtp,
)

_write_lock = threading.Lock()
_jobs: dict[str, Converter] = {}
_jobs_lock = threading.Lock()

# 所有会打开或写入设备的操作共用这把锁。传输可以等待，设备书籍操作拿不到
# 就立即返回忙，避免两个 MTP 会话叠在一起，或传输与删除互相踩。
_device_lock = threading.Lock()

# 最近一次设备书籍快照。公开 ID 到真实对象只保存在这里，前端无法伪造路径。
_library_snapshot: dict | None = None


def emit(obj: dict) -> None:
    """写一行 JSON 到 stdout。"""
    with _write_lock:
        sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
        sys.stdout.flush()


def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


# --------------------------------------------------------------------------
# 设备与工具探测
# --------------------------------------------------------------------------

def cmd_devices(_args: dict) -> dict:
    return {"devices": list_devices()}


def cmd_probe(args: dict) -> dict:
    return probe(args["path"])


def cmd_abilities(_args: dict) -> dict:
    """报告运行环境的各项能力。"""
    tools = {}
    for name in ("7z", "unrar", "bsdtar", "mtp-sendfile"):
        tools[name] = shutil.which(name) or None
    helper = _mtp_helper()
    seven_zip = tooling.find_seven_zip()
    return {
        "python": sys.version.split()[0],
        "platform": CURRENT_PLATFORM,
        "arch": platform.machine(),
        "tools": tools,
        "seven_zip": seven_zip,
        "mtp_helper": helper,
        # macOS/Linux 有自带 helper 或系统 mtp-sendfile；Windows 只认自带 WPD helper。
        "mtp_available": helper is not None
        or (CURRENT_PLATFORM != "win32" and tools["mtp-sendfile"] is not None),
    }


def cmd_scan(args: dict) -> dict:
    """递归扫描目录，找出所有漫画文件与图片文件夹。

    批量处理时逐个手选很费事；一次扫一个目录把整批带进来。
    图片文件夹按「目录里图片占多数」判定，整本扫进来。
    """
    root = Path(args["path"])
    if not root.is_dir():
        return {"ok": False, "error": f"不是目录: {root}"}

    max_depth = int(args.get("max_depth", 4))
    found: list[str] = []
    skipped = 0

    def is_comic_dir(path: Path) -> bool:
        """目录里图片占多数就当它是本漫画。"""
        try:
            entries = [p for p in path.iterdir() if not p.name.startswith(".")]
        except (PermissionError, OSError):
            return False
        if not entries:
            return False
        files = [p for p in entries if p.is_file()]
        if not files:
            return False
        images = [p for p in files if p.suffix.lower() in IMAGE_EXTS]
        return len(images) >= max(3, len(files) * 0.6)

    def walk(path: Path, depth: int) -> None:
        nonlocal skipped
        if depth > max_depth:
            return
        try:
            entries = sorted(path.iterdir())
        except (PermissionError, OSError):
            skipped += 1
            return
        for entry in entries:
            if entry.name.startswith(".") or entry.name in ("node_modules", "__pycache__"):
                continue
            if entry.is_symlink():
                continue
            if entry.is_file():
                if entry.suffix.lower() in SUPPORTED_INPUTS:
                    found.append(str(entry))
            elif entry.is_dir():
                if is_comic_dir(entry):
                    found.append(str(entry))
                else:
                    walk(entry, depth + 1)

    if is_comic_dir(root):
        found.append(str(root))
    else:
        walk(root, 1)

    found.sort()
    return {"ok": True, "files": found, "count": len(found), "skipped_dirs": skipped}


# --------------------------------------------------------------------------
# USB / MTP 传输
# --------------------------------------------------------------------------

# Kindle 挂载成磁盘时的特征：根目录有 documents，且带 Kindle 的系统文件/目录。
_KINDLE_VOLUME_MARKERS = ("system", "system/fonts", "kindle_version.txt", "version.txt")


def _kindle_volume(vol: Path) -> dict | None:
    """检查一个挂载目录是不是 Kindle，是的话返回描述信息。"""
    try:
        if not vol.is_dir():
            return None
        docs = None
        for name in ("documents", "Documents"):
            candidate = vol / name
            if candidate.is_dir():
                docs = candidate
                break
        if docs is None:
            return None
        if not any((vol / marker).exists() for marker in _KINDLE_VOLUME_MARKERS):
            return None
        return {
            "type": "mass-storage",
            "volume": str(vol),
            "documents": str(docs),
            "name": vol.name or "Kindle",
        }
    except OSError:
        return None


def _find_mounted_kindle_macos() -> dict | None:
    """macOS：扫描 /Volumes。"""
    try:
        volumes = list(Path("/Volumes").iterdir())
    except OSError:
        return None
    for vol in volumes:
        found = _kindle_volume(vol)
        if found:
            return found
    return None


def _find_mounted_kindle_linux() -> dict | None:
    """Linux：扫描常见的自动挂载目录（/media、/run/media、/mnt）。"""
    roots: list[Path] = []
    try:
        import getpass

        user = getpass.getuser()
    except Exception:  # noqa: BLE001
        user = os.environ.get("USER", "")
    if user:
        roots.extend([Path("/media") / user, Path("/run/media") / user])
    roots.extend([Path("/media"), Path("/run/media"), Path("/mnt")])

    seen: set[str] = set()
    for root in roots:
        try:
            children = sorted(root.iterdir())
        except OSError:
            continue
        for child in children:
            found = _kindle_volume(child)
            if found:
                return found
            # /media、/run/media 下还可能是 <user>/<label> 两层
            if root in (Path("/media"), Path("/run/media")):
                try:
                    grandchildren = sorted(child.iterdir())
                except OSError:
                    continue
                for grandchild in grandchildren:
                    if str(grandchild) in seen:
                        continue
                    seen.add(str(grandchild))
                    found = _kindle_volume(grandchild)
                    if found:
                        return found
    return None


def _find_mounted_kindle_windows() -> dict | None:
    """Windows：只扫描可移动盘符（Kindle 老机型显示为 U 盘）。"""
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        get_drives = kernel32.GetLogicalDrives
        get_drives.restype = wintypes.DWORD
        get_drive_type = kernel32.GetDriveTypeW
        get_drive_type.argtypes = [wintypes.LPCWSTR]
        get_drive_type.restype = wintypes.UINT
        get_volume_info = kernel32.GetVolumeInformationW
        get_volume_info.argtypes = [
            wintypes.LPCWSTR,
            wintypes.LPWSTR,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            ctypes.POINTER(wintypes.DWORD),
            ctypes.POINTER(wintypes.DWORD),
            wintypes.LPWSTR,
            wintypes.DWORD,
        ]
        get_volume_info.restype = wintypes.BOOL
    except (ImportError, AttributeError, OSError):
        return None

    mask = get_drives()
    for index in range(26):
        if not mask & (1 << index):
            continue
        root = f"{chr(ord('A') + index)}:\\"
        if get_drive_type(root) != 2:  # DRIVE_REMOVABLE
            continue
        found = _kindle_volume(Path(root))
        if not found:
            continue
        label = ctypes.create_unicode_buffer(256)
        if get_volume_info(root, label, len(label), None, None, None, None, 0) and label.value:
            found["name"] = label.value
        return found
    return None


def _find_mounted_kindle() -> dict | None:
    """找挂载成卷的 Kindle（2024 年前的机型走 USB 大容量存储）。"""
    if CURRENT_PLATFORM == "darwin":
        return _find_mounted_kindle_macos()
    if CURRENT_PLATFORM.startswith("linux"):
        return _find_mounted_kindle_linux()
    if CURRENT_PLATFORM == "win32":
        return _find_mounted_kindle_windows()
    return None


def _hidden_window_kwargs() -> dict:
    """Windows 下不弹终端窗口；其他平台传空。"""
    return tooling.hidden_window_kwargs()


def _run(cmd: list[str], timeout: int = 60) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            timeout=timeout,
            **_hidden_window_kwargs(),
        )
        return proc.returncode, proc.stdout, proc.stderr
    except FileNotFoundError:
        return 127, "", f"命令不存在: {cmd[0]}"
    except subprocess.TimeoutExpired:
        return 124, "", "超时"


def _run_with_input(cmd: list[str], text: str, timeout: int = 60) -> tuple[int, str, str]:
    """带 stdin 的一次性命令，用于把删除目标交给 MTP 助手。"""
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            input=text,
            timeout=timeout,
            **_hidden_window_kwargs(),
        )
        return proc.returncode, proc.stdout, proc.stderr
    except FileNotFoundError:
        return 127, "", f"命令不存在: {cmd[0]}"
    except subprocess.TimeoutExpired:
        return 124, "", "超时"


def _run_streaming(
    cmd: list[str], on_line=None, timeout: int = 1800
) -> tuple[int, str, str]:
    """跑命令并逐行回调 stdout，用于传输进度。

    subprocess.run 要等进程退出才给输出，传大文件时界面只能干等；这里用
    Popen 边读边解析。stderr 交给线程排空，避免管道写满把子进程卡住。
    """
    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            **_hidden_window_kwargs(),
        )
    except FileNotFoundError:
        return 127, "", f"命令不存在: {cmd[0]}"

    err_chunks: list[str] = []

    def drain_stderr() -> None:
        try:
            for line in proc.stderr:
                err_chunks.append(line)
        except Exception:  # noqa: BLE001
            pass

    t = threading.Thread(target=drain_stderr, daemon=True)
    t.start()

    out_chunks: list[str] = []
    timed_out = False
    try:
        for line in proc.stdout:
            out_chunks.append(line)
            if on_line is not None:
                try:
                    on_line(line.rstrip("\r\n"))
                except Exception:  # noqa: BLE001
                    pass
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        proc.kill()
    t.join(timeout=2)
    code = 124 if timed_out else (proc.returncode if proc.returncode is not None else 124)
    return code, "".join(out_chunks), "".join(err_chunks) or ("超时" if timed_out else "")


AMAZON_VENDOR_ID = 6473  # 0x1949

# Linux 的 USB 设备信息目录；测试可替换为假的 sysfs 目录。
_SYSFS_USB = Path("/sys/bus/usb/devices")


def _usb_kindles_macos() -> list[dict]:
    """被动检测 USB 总线上的 Kindle。

    用 ioreg 读 IORegistry，不打开 MTP 接口——这点很关键：mtp-detect 会
    打开并关闭设备，Kindle 会因此退出「连接页面」，屏幕上显示的连接状态
    消失，用户以为「检测不到」。检测只应该看，不应该碰。

    ioreg -p IOUSB -w0 -l 的输出形如：

        +-o Kindle Paperwhite Signature Edition@02110000  <class IOUSBHostDevice, ...>
            "USB Vendor Name" = "Amazon"
            "idVendor" = 6473
            "idProduct" = 39297
            "USB Serial Number" = "SERIAL0000000000"

    按 idVendor == 6473（Amazon）筛选，而不是按名字——产品名可能是
    「Kindle Scribe」「Kindle Paperwhite Signature Edition」等各式各样。
    """
    code, out, err = _run(["ioreg", "-p", "IOUSB", "-w0", "-l"], timeout=15)
    if code != 0 or not out:
        return []

    devices: list[dict] = []
    current: dict | None = None

    def flush(node: dict) -> None:
        try:
            if int(node.get("idVendor", -1)) == AMAZON_VENDOR_ID:
                devices.append(
                    {
                        "name": node.get("USB Product Name", "Kindle"),
                        "vendor": node.get("USB Vendor Name", "Amazon"),
                        "vid": int(node["idVendor"]),
                        # idProduct 可能在 idVendor 之后才出现，所以要等整个节点读完
                        "pid": int(node.get("idProduct", 0) or 0),
                        "serial": node.get("USB Serial Number", ""),
                    }
                )
        except ValueError:
            pass

    for line in out.splitlines():
        # 新节点开始：下一个 IOUSBHostDevice，或下一个 "+-o xxx@..." 标题行
        if '"IOObjectClass" = "IOUSBHostDevice"' in line or line.lstrip().startswith("+-o "):
            if current is not None:
                flush(current)
            current = {} if "IOUSBHostDevice" in line or "@" in line else None
            continue
        if current is None:
            continue
        match = re.match(r'\s*"([^"]+)"\s*=\s*(.+?)\s*$', line)
        if not match:
            continue
        key, value = match.group(1), match.group(2).strip().strip('"')
        current[key] = value

    if current is not None:
        flush(current)
    return devices


def _usb_kindles_linux() -> list[dict]:
    """读 sysfs 检测 USB 总线上的 Kindle，不打开任何 USB 接口。"""
    try:
        entries = sorted(_SYSFS_USB.iterdir())
    except OSError:
        return []

    devices: list[dict] = []
    for entry in entries:
        try:
            vid = int((entry / "idVendor").read_text(encoding="ascii").strip(), 16)
        except (OSError, ValueError):
            continue
        if vid != AMAZON_VENDOR_ID:
            continue
        try:
            pid = int((entry / "idProduct").read_text(encoding="ascii").strip(), 16)
        except (OSError, ValueError):
            pid = 0

        def read(name: str, default: str = "") -> str:
            try:
                return (entry / name).read_text(encoding="utf-8", errors="replace").strip() or default
            except OSError:
                return default

        devices.append(
            {
                "name": read("product", "Kindle"),
                "vendor": read("manufacturer", "Amazon"),
                "vid": vid,
                "pid": pid,
                "serial": read("serial"),
            }
        )
    return devices


def _usb_kindles_windows() -> list[dict]:
    """Windows：由自带 WPD 助手枚举系统 MTP 设备（只查设备列表，不打开会话）。

    助手输出用制表符分隔：name、vendor、vid、pid、serial。
    """
    helper = _mtp_helper()
    if not helper:
        return []
    code, out, err = _run([helper, "detect"], timeout=30)
    if code != 0 or not out:
        if err:
            log(f"[detect] kindlemtp detect 失败: {err.strip()[:300]}")
        return []

    devices: list[dict] = []
    for line in out.splitlines():
        parts = line.rstrip("\r\n").split("\t")
        if len(parts) < 5:
            continue
        name, vendor, vid_text, pid_text, serial = parts[:5]
        try:
            vid = int(vid_text)
            pid = int(pid_text)
        except ValueError:
            continue
        devices.append(
            {
                "name": name or "Kindle",
                "vendor": vendor or "Amazon",
                "vid": vid,
                "pid": pid,
                "serial": serial,
            }
        )
    return devices


def _usb_kindles() -> list[dict]:
    """按当前平台被动检测 USB 总线上的 Kindle。"""
    if CURRENT_PLATFORM == "darwin":
        return _usb_kindles_macos()
    if CURRENT_PLATFORM.startswith("linux"):
        return _usb_kindles_linux()
    if CURRENT_PLATFORM == "win32":
        return _usb_kindles_windows()
    return []


def _mtp_helper() -> str | None:
    """本项目自带的 kindlemtp 程序，优先于系统的 mtp-sendfile。

    macOS/Linux：它调 libmtp，但在打开设备前清掉 FORCE_RESET_ON_CLOSE——
    libmtp 把这个 PID 当成 Android 设备并带上该标志，关闭会话后会
    libusb_reset_device，Kindle 因此退出连接页面、从 USB 总线消失。
    Windows：它是基于系统 WPD 的实现，不需要 libusb 驱动（详见
    sidecar/tools/kindlemtp_win.cpp）。
    """
    return tooling.find_mtp_helper()


UDEV_RULE_NAME = "69-kindle-comic-transfer.rules"


def _udev_rule_path() -> Path:
    """随应用附带的 udev 规则文件位置（Linux 设备权限用）。"""
    candidates = [
        Path(sys.executable).resolve().parent / "udev" / UDEV_RULE_NAME,
        Path(__file__).resolve().parent / "udev" / UDEV_RULE_NAME,
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return candidates[0]


def cmd_detect_kindle(_args: dict) -> dict:
    """检测连接的 Kindle。

    只做被动检测（macOS 读 IORegistry、Linux 读 sysfs、Windows 查 WPD
    设备列表、找挂载卷），不打开 MTP 会话——打开再关闭会让 Kindle
    退出连接页面。
    """
    mounted = _find_mounted_kindle()
    usb = _usb_kindles()
    return {
        "mounted": mounted,
        "usb": usb,
        # 兼容旧字段：界面读的是 mtp
        "mtp": usb,
        "any": bool(mounted or usb),
        "libmtp_available": _mtp_transport_available(),
    }


def _mtp_transport_available() -> bool:
    """是否有可用的 MTP 传输实现（自带助手优先，mac/linux 可退回系统工具）。"""
    if _mtp_helper() is not None:
        return True
    if CURRENT_PLATFORM != "win32":
        return shutil.which("mtp-sendfile") is not None
    return False


def cmd_transfer(args: dict) -> dict:
    """串行执行设备传输；管理操作正在占用设备时等待它很快完成。"""
    with _device_lock:
        return _transfer_locked(args)


def _transfer_locked(args: dict) -> dict:
    """把文件传到 Kindle。

    优先走挂载卷（直接拷贝）；否则走 MTP：自带助手优先（macOS/Linux 是
    libmtp 封装，Windows 是 WPD 实现），macOS/Linux 开发环境可退回系统
    mtp-sendfile。
    """
    files = args["files"]
    destination = args.get("destination", "documents")
    transfer_id = args.get("id")
    if not isinstance(transfer_id, str) or not transfer_id:
        transfer_id = None
    total_files = len(files)

    def progress(data: dict) -> None:
        # 界面直传的请求带 id：事件带上它，主进程就能把它与转换队列的
        # 自动传输区分开，避免进度串到别的任务上。
        if transfer_id is not None:
            data = {**data, "transfer_id": transfer_id}
        emit({"event": "transfer-progress", "data": data})

    # 先校验文件：不必为了一个不存在的文件去占用 MTP 设备（同一时刻只允许
    # 一个进程访问它，探测会短暂独占）。
    missing = [f for f in files if not Path(f).exists()]
    if missing:
        return {"ok": False, "error": f"文件不存在: {missing[0]}"}

    mounted = _find_mounted_kindle()
    if mounted:
        target = Path(mounted["documents"])
        copied = []
        for index, f in enumerate(files):
            src = Path(f)
            dst = target / src.name
            progress({"file": src.name, "index": index, "total": total_files, "percent": 0})
            shutil.copy2(src, dst)
            progress({"file": src.name, "index": index, "total": total_files, "percent": 100})
            copied.append({"file": src.name, "size": dst.stat().st_size})
        return {"ok": True, "method": "mass-storage", "target": str(target), "copied": copied}

    helper = _mtp_helper()
    fallback = None if (helper or CURRENT_PLATFORM == "win32") else shutil.which("mtp-sendfile")
    if not helper and not fallback:
        return {
            "ok": False,
            "error": "没有检测到挂载的 Kindle，且内置 MTP 传输组件不可用。"
                     "请重新安装应用；如果设备是 MTP 机型，也可以先用亚马逊官方 USB File Manager 手动拷贝。",
            "files": files,
        }

    # 被动确认设备在总线上（macOS 只读注册表、Linux 读 sysfs、Windows 查
    # WPD 设备列表，都不打开 MTP 会话）。
    if not _usb_kindles():
        return {
            "ok": False,
            "error": "USB 总线上没有找到 Kindle。请确认已用数据线连接；"
                     "如果设备屏幕上没有显示连接页面，请重新插拔。",
            "files": files,
        }

    # 不做 mtp-folders 预检：mtp-sendfile 自己会打开设备、列文件、列文件夹、
    # 然后发送，一次完成。预检等于让 Kindle 的 MTP 栈连续开关两次会话——
    # 实测第二次 open session 会失败（PTP_ERROR_IO），libusb 随即重置 USB
    # 接口，设备就退出了传输页。
    copied = []
    for index, f in enumerate(files):
        src = Path(f)
        # mtp-sendfile 的第二个参数是「目标文件夹的绝对路径」，不是完整文件路径。
        # parse_path 对不以 / 开头的字符串按数字/文件名解析，解析不到就返回 0
        # ——0 是存储根目录。所以 "documents/xxx" 会把文件丢到根目录，而 Kindle
        # 图书馆只扫描 documents/，书就永远看不到。文件名由 mtp-sendfile 自己
        # 从本地路径取 basename，不用我们拼。
        remote_folder = "/" + destination.strip("/")
        size_mb = src.stat().st_size / 1048576

        if helper:
            # macOS/Linux helper 会清掉 FORCE_RESET_ON_CLOSE；Windows helper
            # 走系统 WPD，不需要 libusb 驱动。
            command = [helper, "send", str(src), remote_folder]
        else:
            # 系统 mtp-sendfile 会在退出时复位 USB，Kindle 会退出连接页面
            command = ["mtp-sendfile", str(src), remote_folder]

        log(f"[transfer] {Path(command[0]).name} {src.name} ({size_mb:.1f} MB) -> {remote_folder}/")

        # 传输开始与进度：helper 每 1% 打一行 Progress，转成事件给界面
        progress({
            "file": src.name, "index": index, "total": total_files, "percent": 0,
        })

        def on_line(line, _name=src.name, _idx=index):
            m = re.search(r"Progress:\s*(\d+)\s+of\s+(\d+)\s*\((\d+)%\)", line)
            if m:
                progress({
                    "file": _name, "index": _idx, "total": total_files,
                    "percent": int(m.group(3)),
                    "sent": int(m.group(1)), "bytes": int(m.group(2)),
                })

        code, out, err = _run_streaming(command, on_line, timeout=1800)
        combined = f"{out}\n{err}"
        # 完整输出落日志：传输失败往往要看 libmtp 的原始行才能定位
        log(f"[transfer] exit={code}\n--- stdout ---\n{out}\n--- stderr ---\n{err}")

        # 失败后绝不重试：libmtp 在 open session 失败时会重置 USB 接口，
        # 再试一次只会让设备更难恢复。
        if (
            code != 0
            or "Error sending file" in combined
            or "could not be found" in combined
            or "PTP_ERROR_IO" in combined
            or "failed to open session" in combined
        ):
            hint = ""
            if "PTP_ERROR_IO" in combined or "failed to open session" in combined:
                hint = (
                    " Kindle 的 MTP 会话被中断了——请拔掉数据线重新插上，"
                    "确认屏幕上出现传输页面后再试；传输期间不要用其他工具"
                    "（如亚马逊官方 USB Manager）访问设备。"
                )
            elif CURRENT_PLATFORM.startswith("linux") and any(
                token in combined.lower()
                for token in ("permission denied", "access denied", "libusb_error_access")
            ):
                rule = _udev_rule_path()
                hint = (
                    " 当前用户没有访问该 USB 设备的权限。安装随应用附带的 udev 规则后"
                    "重新插拔设备即可（只需一次）：\n"
                    f"sudo cp \"{rule}\" /etc/udev/rules.d/ && "
                    "sudo udevadm control --reload-rules && sudo udevadm trigger"
                )
            elif "LIBMTP_ERROR_" in combined or "error" in combined.lower():
                hint = " 详见应用日志里的 [transfer] 行。"
            return {
                "ok": False,
                "method": "mtp",
                "error": f"传输 {src.name} 失败: {combined.strip()[:280]}.{hint}",
                "copied": copied,
                "retryable": False,
            }
        copied.append({"file": src.name, "size": src.stat().st_size})

    return {"ok": True, "method": "mtp", "target": destination, "copied": copied}


# --------------------------------------------------------------------------
# 设备内书籍
# --------------------------------------------------------------------------

def _library_error(code: str, detail: str = "") -> dict:
    return {"ok": False, "code": code, "detail": detail[:400] if detail else ""}


def _clear_library_snapshot() -> None:
    global _library_snapshot
    _library_snapshot = None


def _manage_lock() -> bool:
    # 管理操作不能无限等传输；拿不到就让界面显示设备忙。
    return _device_lock.acquire(blocking=False)


def _helper_failure(code: int, stderr: str) -> dict:
    text = (stderr or "").lower()
    if code == 2 or "usage:" in text or "unknown command" in text:
        return _library_error("helper_outdated", stderr)
    return _library_error("read_failed", stderr)


def _store_snapshot(
    kind: str,
    identity: dict,
    device: dict,
    scan,
    scanned_at_ms: int,
) -> dict:
    global _library_snapshot
    token = secrets.token_urlsafe(12)
    entries: dict[str, FoundBook] = {}
    books = []
    for book in scan.books:
        public_id = secrets.token_urlsafe(9)
        while public_id in entries:
            public_id = secrets.token_urlsafe(9)
        entries[public_id] = book
        books.append(
            {
                "id": public_id,
                "name": book.name,
                "format": book.format,
                "size": book.size,
                "modified": book.modified_ms,
                "location": (book.folder.lstrip("/") + "/" + book.name).replace("//", "/"),
            }
        )
    _library_snapshot = {
        "token": token,
        "kind": kind,
        "identity": identity,
        "device": device,
        "entries": entries,
        "scanned_at": scanned_at_ms,
    }
    return {
        "ok": True,
        "snapshot": token,
        "device": device,
        "books": books,
        "total": scan.total,
        "total_size": scan.total_size,
        "truncated": scan.truncated,
        "scanned_at": scanned_at_ms,
    }


def _mounted_identity(mounted: dict) -> tuple[str, dict] | None:
    try:
        docs = Path(mounted["documents"]).resolve(strict=True)
    except OSError:
        return None
    return str(docs), {"documents": str(docs)}


def _mtp_identity() -> dict | None:
    usb = _usb_kindles()
    if not usb:
        return None
    serials = sorted({str(item.get("serial") or "") for item in usb} - {""})
    return {"serials": serials}


def cmd_list_device_books(_args: dict) -> dict:
    global _library_snapshot
    if not _manage_lock():
        return _library_error("device_busy")
    try:
        _library_snapshot = None
        mounted = _find_mounted_kindle()
        if mounted:
            identity = _mounted_identity(mounted)
            if identity is None:
                return _library_error("not_connected")
            docs_text, identity_payload = identity
            scan = scan_mounted(Path(docs_text))
            name = str(mounted.get("name") or "Kindle")
            return _store_snapshot(
                "mounted",
                identity_payload,
                {"kind": "mounted", "name": name},
                scan,
                _now_ms(),
            )

        mtp_identity = _mtp_identity()
        if mtp_identity is None:
            return _library_error("device_not_connected")
        helper = _mtp_helper()
        if not helper:
            return _library_error("helper_unavailable")
        code, out, err = _run([helper, "library"], timeout=180)
        if code != 0:
            return _helper_failure(code, err or out)
        try:
            payload = parse_mtp_library(out)
            scan = scan_mtp(payload)
        except (ValueError, json.JSONDecodeError) as exc:
            return _library_error("read_failed", str(exc))
        device_name = str(_usb_kindles()[0].get("name") or "Kindle") if _usb_kindles() else "Kindle"
        return _store_snapshot(
            "mtp",
            mtp_identity,
            {"kind": "mtp", "name": device_name},
            scan,
            _now_ms(),
        )
    except Exception as exc:  # noqa: BLE001
        log(traceback.format_exc())
        return _library_error("read_failed", str(exc))
    finally:
        _device_lock.release()


def _now_ms() -> int:
    import time

    return int(time.time() * 1000)


def _drop_snapshot_entries(ids: list[str]) -> None:
    global _library_snapshot
    if not _library_snapshot:
        return
    entries = _library_snapshot["entries"]
    for public_id in ids:
        entries.pop(public_id, None)


def _delete_mounted(snapshot: dict, targets: list[tuple[str, FoundBook]]) -> dict:
    mounted = _find_mounted_kindle()
    if not mounted:
        if _usb_kindles():
            return _library_error("device_changed")
        return _library_error("device_not_connected")
    identity = _mounted_identity(mounted)
    if identity is None:
        return _library_error("device_not_connected")
    docs_text, _ = identity
    if docs_text != snapshot["identity"].get("documents"):
        return _library_error("device_changed")
    root = Path(docs_text)
    deleted: list[str] = []
    gone: list[str] = []
    failed: list[dict] = []
    deleted_paths: list[tuple[Path, str | None]] = []
    for public_id, book in targets:
        target, reason = resolve_mounted_target(root, book.ref, book.name)
        if target is None:
            if reason == "not_found":
                gone.append(public_id)
            elif reason == "mismatch":
                failed.append({"id": public_id, "code": "changed"})
            elif reason == "invalid_ref":
                failed.append({"id": public_id, "code": "changed"})
            elif reason == "not_connected":
                failed.append({"id": public_id, "code": "device_error"})
            else:
                failed.append({"id": public_id, "code": "delete_failed"})
            continue
        thumbnail_name = book_thumbnail_name(target)
        try:
            target.unlink()
            deleted.append(public_id)
            deleted_paths.append((target, thumbnail_name))
        except FileNotFoundError:
            gone.append(public_id)
        except OSError as exc:
            log(f"[library] delete {book.name} failed: {exc}")
            failed.append({"id": public_id, "code": "delete_failed"})
    # 书文件先全部删掉，再按剩余文件判断共享的 .sdr 是否还需要保留。
    deleted_set = {path for path, _ in deleted_paths}
    for path, thumbnail_name in deleted_paths:
        try:
            cleanup_mounted_book(root, path, deleted_set, thumbnail_name)
        except Exception:  # noqa: BLE001 - 侧车清理失败不影响书已删除的结果
            log(f"[library] cleanup after deleting {path.name} failed:\n{traceback.format_exc()}")
    _drop_snapshot_entries(deleted + gone)
    return {"ok": True, "deleted": deleted, "gone": gone, "failed": failed}


def _delete_mtp(snapshot: dict, targets: list[tuple[str, FoundBook]]) -> dict:
    current_identity = _mtp_identity()
    if current_identity is None:
        return _library_error("device_not_connected")
    saved_serials = snapshot["identity"].get("serials") or []
    current_serials = current_identity.get("serials") or []
    if saved_serials and current_serials and set(saved_serials).isdisjoint(current_serials):
        return _library_error("device_changed")
    helper = _mtp_helper()
    if not helper:
        return _library_error("helper_unavailable")

    lines = []
    for _, book in targets:
        lines.append(
            "\t".join(
                (
                    quote(book.ref, safe=""),
                    quote(book.name, safe=""),
                    quote(book.folder, safe=""),
                    quote(cover_index_path(book.folder, book.name), safe=""),
                )
            )
        )
    payload = "\n".join(lines) + "\n"
    code, out, err = _run_with_input([helper, "remove"], payload, timeout=180)
    statuses = parse_remove_status(out, len(targets))
    if not any(statuses):
        if code == 2 or "usage:" in (err or "").lower() or "unknown command" in (err or "").lower():
            return _helper_failure(code, err or out)
        if code != 0 or err:
            log(f"[library] remove failed exit={code}: {err.strip()[:300]}")
        return _library_error("delete_failed", err)

    deleted: list[str] = []
    gone: list[str] = []
    failed: list[dict] = []
    status_map = {"deleted": "deleted", "not_found": "gone", "mismatch": "changed", "failed": "delete_failed"}
    for index, (public_id, book) in enumerate(targets):
        status = statuses[index] or "failed"
        outcome = status_map.get(status, "delete_failed")
        if outcome == "deleted":
            deleted.append(public_id)
        elif outcome == "gone":
            gone.append(public_id)
        else:
            failed.append({"id": public_id, "code": outcome})
    if code != 0:
        log(f"[library] remove exit={code} after {len(statuses)} statuses: {err.strip()[:300]}")
    _drop_snapshot_entries(deleted + gone)
    return {"ok": True, "deleted": deleted, "gone": gone, "failed": failed}


def cmd_delete_device_books(args: dict) -> dict:
    snapshot_token = args.get("snapshot")
    raw_ids = args.get("ids")
    if not isinstance(snapshot_token, str) or not isinstance(raw_ids, list):
        return _library_error("invalid_request")
    ids: list[str] = []
    for item in raw_ids:
        if not isinstance(item, str) or not item:
            return _library_error("invalid_request")
        if item not in ids:
            ids.append(item)
    if not ids:
        return _library_error("invalid_request")

    if not _manage_lock():
        return _library_error("device_busy")
    try:
        snapshot = _library_snapshot
        if not snapshot or snapshot["token"] != snapshot_token:
            return _library_error("stale_snapshot")
        entries = snapshot["entries"]
        if any(public_id not in entries for public_id in ids):
            return _library_error("stale_snapshot")
        targets = [(public_id, entries[public_id]) for public_id in ids]
        if snapshot["kind"] == "mounted":
            return _delete_mounted(snapshot, targets)
        return _delete_mtp(snapshot, targets)
    except Exception as exc:  # noqa: BLE001
        log(traceback.format_exc())
        return _library_error("delete_failed", str(exc))
    finally:
        _device_lock.release()


# --------------------------------------------------------------------------
# 转换
# --------------------------------------------------------------------------

def _job_progress(job_id: str):
    def handler(data: dict) -> None:
        emit({"event": "progress", "job": job_id, "data": data})
    return handler


def cmd_convert(args: dict) -> dict:
    """同步转换（适合小文件）；大文件用 convert_async。"""
    job = ConvertJob(**args["job"])
    converter = Converter(job, work_dir_for(job.output_path), _job_progress(args.get("id", "")))
    with _jobs_lock:
        _jobs[args.get("id", "")] = converter
    try:
        return converter.run()
    finally:
        with _jobs_lock:
            _jobs.pop(args.get("id", ""), None)


def cmd_convert_async(args: dict) -> dict:
    """异步转换：立即返回，进度通过事件推送。"""
    job_id = args["id"]
    job = ConvertJob(**args["job"])
    converter = Converter(job, work_dir_for(job.output_path), _job_progress(job_id))

    with _jobs_lock:
        _jobs[job_id] = converter

    def worker() -> None:
        try:
            result = converter.run()
            emit({"event": "done", "job": job_id, "data": result})
        except Exception as e:  # noqa: BLE001
            emit({
                "event": "error",
                "job": job_id,
                "data": {"message": str(e), "traceback": traceback.format_exc()},
            })
        finally:
            with _jobs_lock:
                _jobs.pop(job_id, None)

    threading.Thread(target=worker, daemon=True).start()
    return {"started": True, "job": job_id}


def cmd_cancel(args: dict) -> dict:
    job_id = args["id"]
    with _jobs_lock:
        converter = _jobs.get(job_id)
    if converter is None:
        return {"ok": False, "error": "任务不存在或已结束"}
    converter.cancel()
    return {"ok": True}


def cmd_preview(args: dict) -> dict:
    """处理单页并返回预览图（base64），用于 GUI 的效果对比。

    同时返回原图（缩小到适合预览的尺寸），这样「对比」视图能真正并排显示
    处理前后，而不是两张一样的图。
    """
    import base64
    import io

    from PIL import Image

    from kindletool.imaging import process_page
    from kindletool.readers import open_source

    job = ConvertJob(**args["job"])
    page_index = args.get("page", 0)
    source = open_source(job.input_path)
    if page_index < 0 or page_index >= source.page_count:
        return {"ok": False, "error": f"页码越界: {page_index}"}

    page = source.pages[page_index]
    opts = job.process_options()
    results = process_page(page.name, page.data, page.index, opts, job.right_to_left)

    # 原图：缩到长边 1400 以内再编码，避免大图撑爆消息
    with Image.open(io.BytesIO(page.data)) as im:
        src_w, src_h = im.size
        preview = im.copy()
        preview.thumbnail((1400, 1400), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        fmt = "JPEG" if preview.mode in ("L", "RGB") else "PNG"
        if fmt == "JPEG":
            if preview.mode not in ("L", "RGB"):
                preview = preview.convert("RGB")
            preview.save(buf, "JPEG", quality=82)
        else:
            preview.save(buf, "PNG")
        source_data = buf.getvalue()

    out = []
    for r in results:
        out.append({
            "width": r.width,
            "height": r.height,
            "format": r.format,
            "size": len(r.data),
            "layout": r.layout.as_dict(),
            "crop": r.crop_reason,
            "spread": r.spread,
            "part": r.part,
            "parts_total": r.parts_total,
            "data_url": f"data:image/{'jpeg' if r.format == 'JPEG' else 'png'};base64,"
                        + base64.b64encode(r.data).decode("ascii"),
        })

    return {
        "ok": True,
        "source": {
            "name": page.name,
            "index": page.index,
            "size": [src_w, src_h],
            "data_url": f"data:image/{'jpeg' if fmt == 'JPEG' else 'png'};base64,"
                        + base64.b64encode(source_data).decode("ascii"),
        },
        "results": out,
    }


COMMANDS = {
    "devices": cmd_devices,
    "probe": cmd_probe,
    "abilities": cmd_abilities,
    "detect_kindle": cmd_detect_kindle,
    "transfer": cmd_transfer,
    "list_device_books": cmd_list_device_books,
    "delete_device_books": cmd_delete_device_books,
    "convert": cmd_convert,
    "convert_async": cmd_convert_async,
    "cancel": cmd_cancel,
    "preview": cmd_preview,
    "scan": cmd_scan,
}


def handle(request: dict) -> None:
    req_id = request.get("id")
    cmd = request.get("cmd")
    args = request.get("args") or {}

    if cmd not in COMMANDS:
        emit({"id": req_id, "ok": False, "error": f"未知命令: {cmd}"})
        return

    try:
        result = COMMANDS[cmd](args)
        emit({"id": req_id, "ok": True, "result": result})
    except Exception as e:  # noqa: BLE001
        log(traceback.format_exc())
        emit({"id": req_id, "ok": False, "error": str(e), "traceback": traceback.format_exc()})


def main() -> None:
    # 握手：告诉主进程 sidecar 已就绪
    emit({"event": "ready", "data": {"abilities": cmd_abilities({})}})

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except json.JSONDecodeError as e:
            emit({"ok": False, "error": f"JSON 解析失败: {e}"})
            continue
        threading.Thread(target=handle, args=(request,), daemon=True).start()


if __name__ == "__main__":
    main()
