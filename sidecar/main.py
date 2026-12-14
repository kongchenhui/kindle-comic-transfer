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
import queue
import re
import shutil
import subprocess
import sys
import threading
import traceback
from pathlib import Path

# 让 kindletool 可被导入
sys.path.insert(0, str(Path(__file__).resolve().parent))

# 从 Finder 启动的 .app 只有很短的 PATH（/usr/bin:/bin:/usr/sbin:/sbin），
# 找不到 Homebrew 装在 /opt/homebrew/bin 的 7z 和 libmtp 工具。
# 这里把常见的安装位置补进 PATH，命令查找与子进程都能用。
_EXTRA_PATHS = (
    "/opt/homebrew/bin",
    "/opt/homebrew/sbin",
    "/usr/local/bin",
    "/usr/local/sbin",
)
_current_path = os.environ.get("PATH", "")
_missing = [p for p in _EXTRA_PATHS if p not in _current_path.split(os.pathsep)]
if _missing:
    os.environ["PATH"] = os.pathsep.join([_current_path, *_missing]) if _current_path else os.pathsep.join(_missing)

from kindletool.devices import list_devices  # noqa: E402
from kindletool.pipeline import SUPPORTED_INPUTS, ConvertJob, Converter, work_dir_for  # noqa: E402
from kindletool.readers import IMAGE_EXTS, probe  # noqa: E402

_write_lock = threading.Lock()
_jobs: dict[str, Converter] = {}
_jobs_lock = threading.Lock()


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
    return {
        "python": sys.version.split()[0],
        "platform": sys.platform,
        "tools": tools,
        "mtp_helper": _mtp_helper(),
        # 有自带 helper 时不再需要系统 mtp-sendfile
        "mtp_available": _mtp_helper() is not None or tools["mtp-sendfile"] is not None,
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

MOUNT_MARKERS = ("documents", "Documents", "kindle", "Kindle")


def _find_mounted_kindle() -> dict | None:
    """找挂载成卷的 Kindle（2024 年前的机型走 USB 大容量存储）。"""
    volumes = Path("/Volumes")
    if not volumes.exists():
        return None
    for vol in volumes.iterdir():
        if not vol.is_dir():
            continue
        # 特征：有 documents 目录，且根目录有 Kindle 特有的文件
        docs = None
        for name in ("documents", "Documents"):
            if (vol / name).is_dir():
                docs = vol / name
                break
        if docs is None:
            continue
        markers = ("system", "system/fonts", "kindle_version.txt", "version.txt")
        if any((vol / m).exists() for m in markers):
            return {
                "type": "mass-storage",
                "volume": str(vol),
                "documents": str(docs),
                "name": vol.name,
            }
    return None


def _run(cmd: list[str], timeout: int = 60) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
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
            text=True,
            bufsize=1,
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


def _usb_kindles() -> list[dict]:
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


def _mtp_helper() -> str | None:
    """本项目自带的 kindlemtp 程序，优先于系统的 mtp-sendfile。

    它同样调 libmtp，但在打开设备前清掉 FORCE_RESET_ON_CLOSE —— libmtp 把
    这个 PID 当成 Android 设备并带上该标志，关闭会话后会 libusb_reset_device，
    Kindle 因此退出连接页面、从 USB 总线消失。清掉标志后关闭不再复位。
    """
    candidates = []
    env = os.environ.get("KINDLEMTP_HELPER")
    if env:
        candidates.append(Path(env))
    # 开发时：sidecar/bin/kindlemtp；打包后：与 kindletool 同目录（extraResources）
    candidates.append(Path(__file__).resolve().parent / "bin" / "kindlemtp")
    candidates.append(Path(sys.executable).resolve().parent / "kindlemtp")
    for c in candidates:
        if c.is_file() and os.access(c, os.X_OK):
            return str(c)
    return None


def cmd_detect_kindle(_args: dict) -> dict:
    """检测连接的 Kindle。

    只做被动检测（读 IORegistry、找挂载卷），不调用 mtp-detect——
    后者会打开并关闭 MTP 设备，Kindle 会退出连接页面。
    """
    mounted = _find_mounted_kindle()
    usb = _usb_kindles()
    return {
        "mounted": mounted,
        "usb": usb,
        # 兼容旧字段：界面读的是 mtp
        "mtp": usb,
        "any": bool(mounted or usb),
        "libmtp_available": shutil.which("mtp-sendfile") is not None,
    }


def cmd_transfer(args: dict) -> dict:
    """把文件传到 Kindle。

    优先走挂载卷（直接拷贝）；否则用 mtp-sendfile。
    """
    files = args["files"]
    destination = args.get("destination", "documents")

    # 先校验文件：不必为了一个不存在的文件去占用 MTP 设备（同一时刻只允许
    # 一个进程访问它，探测会短暂独占）。
    missing = [f for f in files if not Path(f).exists()]
    if missing:
        return {"ok": False, "error": f"文件不存在: {missing[0]}"}

    mounted = _find_mounted_kindle()
    if mounted:
        target = Path(mounted["documents"])
        copied = []
        for f in files:
            src = Path(f)
            dst = target / src.name
            shutil.copy2(src, dst)
            copied.append({"file": src.name, "size": dst.stat().st_size})
        return {"ok": True, "method": "mass-storage", "target": str(target), "copied": copied}

    helper = _mtp_helper()
    if not helper and not shutil.which("mtp-sendfile"):
        return {
            "ok": False,
            "error": "没有检测到挂载的 Kindle，且系统未安装 libmtp。"
                     "MTP 机型请先执行 brew install libmtp，或用亚马逊官方 USB File Manager 手动拷贝。",
            "files": files,
        }

    # 被动确认设备在总线上（ioreg 只读注册表，不碰 MTP 接口）。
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
    total_files = len(files)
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
            # helper 内部会清掉 FORCE_RESET_ON_CLOSE，关闭会话后不复位 USB
            command = [helper, "send", str(src), remote_folder]
        else:
            # 系统 mtp-sendfile 会在退出时复位 USB，Kindle 会退出连接页面
            command = ["mtp-sendfile", str(src), remote_folder]

        log(f"[transfer] {Path(command[0]).name} {src.name} ({size_mb:.1f} MB) -> {remote_folder}/")

        # 传输开始与进度：helper 每 1% 打一行 Progress，转成事件给界面
        emit({"event": "transfer-progress", "data": {
            "file": src.name, "index": index, "total": total_files, "percent": 0,
        }})

        def on_line(line, _name=src.name, _idx=index):
            m = re.search(r"Progress:\s*(\d+)\s+of\s+(\d+)\s*\((\d+)%\)", line)
            if m:
                emit({"event": "transfer-progress", "data": {
                    "file": _name, "index": _idx, "total": total_files,
                    "percent": int(m.group(3)),
                    "sent": int(m.group(1)), "bytes": int(m.group(2)),
                }})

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
