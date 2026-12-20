"""设备内书籍的目录扫描与删除校验。

这里只做纯文件系统/协议数据转换：
  * 挂载卷按目录读取；
  * MTP 助手返回的 JSON 转成统一记录；
  * 删除前检查目标确实仍是 ``documents`` 下的同名普通文件。

设备会话、快照和并发控制由 sidecar 入口负责。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

BOOK_EXTENSIONS = {
    ".kfx",
    ".azw3",
    ".azw",
    ".mobi",
    ".prc",
    ".pdf",
    ".epub",
    ".txt",
}

MAX_BOOKS = 2000
MAX_DEPTH = 8

# 与 calibre 的 Kindle 驱动保持一致：删除书时一并清理这些后缀的侧车。
# `.sdr` 在设备上是目录，其余通常是文件；两种形态都处理。
SIDECAR_EXTS = (
    ".mbp",
    ".tan",
    ".pdr",
    ".ea",
    ".apnx",
    ".phl",
    ".mbp1",
    ".mbs",
    ".sdr",
    ".han",
)


@dataclass(frozen=True)
class FoundBook:
    """扫描得到的一本书；不包含面向前端的 ID。"""

    name: str
    format: str
    size: int
    modified_ms: int | None
    # 设备上的绝对目录，例如 /documents/Series
    folder: str
    # 挂载卷：相对 documents 的文件路径；MTP：设备对象 ID
    ref: str


@dataclass(frozen=True)
class ScanResult:
    books: list[FoundBook]
    total: int
    total_size: int
    truncated: bool


def book_format(name: str) -> str:
    return Path(name).suffix.lower().lstrip(".")


def is_book_name(name: str) -> bool:
    return Path(name).suffix.lower() in BOOK_EXTENSIONS


def _hidden_or_sidecar(name: str) -> bool:
    return name.startswith(".") or name.lower().endswith(".sdr")


def _ms(seconds: float | int | None) -> int | None:
    try:
        value = float(seconds) if seconds is not None else 0.0
    except (TypeError, ValueError):
        return None
    if value <= 0:
        return None
    return int(value * 1000)


def _folder_ok(folder: str) -> bool:
    """只接受 documents 本身或其子目录。"""
    parts = [part for part in PurePosixPath(folder).parts if part not in ("/", "")]
    return bool(parts) and parts[0].lower() == "documents"


def _normalize_folder(folder: str) -> str | None:
    text = str(folder or "").replace("\\", "/")
    if not text.startswith("/"):
        text = "/" + text
    path = PurePosixPath(text)
    if any(part in ("", ".", "..") for part in path.parts[1:]):
        return None
    normalized = "/" + "/".join(path.parts[1:])
    if normalized in ("", "/"):
        return None
    if not _folder_ok(normalized):
        return None
    return normalized


def scan_mounted(documents: Path, limit: int = MAX_BOOKS) -> ScanResult:
    """扫描挂载卷的 documents 目录，不跟随符号链接。"""
    root = documents.resolve(strict=False)
    try:
        root = documents.resolve(strict=True)
    except OSError:
        return ScanResult([], 0, 0, False)

    found: list[FoundBook] = []
    total = 0
    total_size = 0
    truncated = False
    stack: list[tuple[Path, tuple[str, ...], int]] = [(root, (), 0)]

    while stack:
        directory, relative_parts, depth = stack.pop()
        try:
            entries = sorted(os.scandir(directory), key=lambda item: item.name)
        except OSError:
            continue

        for entry in entries:
            if _hidden_or_sidecar(entry.name):
                continue
            try:
                if entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if depth >= MAX_DEPTH:
                        truncated = True
                        continue
                    stack.append((Path(entry.path), (*relative_parts, entry.name), depth + 1))
                    continue
                if not entry.is_file(follow_symlinks=False):
                    continue
                if entry.name.startswith(".") or not is_book_name(entry.name):
                    continue
                info = entry.stat(follow_symlinks=False)
                if not stat.S_ISREG(info.st_mode):
                    continue
            except OSError:
                continue

            total += 1
            total_size += max(0, info.st_size)
            if len(found) >= limit:
                truncated = True
                continue
            rel = "/".join((*relative_parts, entry.name))
            found.append(
                FoundBook(
                    name=entry.name,
                    format=book_format(entry.name),
                    size=max(0, info.st_size),
                    modified_ms=_ms(info.st_mtime),
                    folder="/documents" + ("/" + "/".join(relative_parts) if relative_parts else ""),
                    ref=rel,
                )
            )

    found.sort(key=lambda book: (book.folder, book.name))
    return ScanResult(found, total, total_size, truncated)


def _helper_files(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, dict) or not isinstance(payload.get("files"), list):
        raise ValueError("MTP 助手输出缺少 files 列表")
    files: list[dict[str, Any]] = []
    for item in payload["files"]:
        if not isinstance(item, dict):
            raise ValueError("MTP 助手输出包含非法文件记录")
        files.append(item)
    return files


def scan_mtp(payload: Any, limit: int = MAX_BOOKS) -> ScanResult:
    """把 MTP 助手的 library JSON 转成统一记录。"""
    files = _helper_files(payload)
    found: list[FoundBook] = []
    total = 0
    total_size = 0
    truncated = False

    for item in files:
        name = item.get("name")
        folder = item.get("folder")
        object_id = item.get("id")
        if not isinstance(name, str) or not isinstance(folder, str):
            continue
        if not isinstance(object_id, str) or not object_id:
            continue
        if "/" in name or "\\" in name or "\x00" in name or _hidden_or_sidecar(name):
            continue
        normalized = _normalize_folder(folder)
        if normalized is None:
            continue
        if not is_book_name(name):
            continue
        # 跳过路径中任一层以 . 开头或为 .sdr 的目录。
        parts = PurePosixPath(normalized).parts[1:]
        if any(_hidden_or_sidecar(part) for part in parts):
            continue
        try:
            size = max(0, int(item.get("size") or 0))
        except (TypeError, ValueError):
            size = 0
        modified = item.get("modified")
        modified_ms = _ms(modified) if isinstance(modified, (int, float)) else None

        total += 1
        total_size += size
        if len(found) >= limit:
            truncated = True
            continue
        found.append(
            FoundBook(
                name=name,
                format=book_format(name),
                size=size,
                modified_ms=modified_ms,
                folder=normalized,
                ref=object_id,
            )
        )

    found.sort(key=lambda book: (book.folder, book.name))
    return ScanResult(found, total, total_size, truncated)


# --------------------------------------------------------------------------
# 删除校验
# --------------------------------------------------------------------------

def resolve_mounted_target(
    documents: Path, relative_ref: str, expected_name: str
) -> tuple[Path | None, str | None]:
    """在 documents 内解析一个快照路径。

    返回 (目标, None) 或 (None, 原因)。不会跟随任何符号链接，也不接受
    绝对路径和 ``..``。
    """
    rel = PurePosixPath(relative_ref)
    if rel.is_absolute() or not rel.parts or any(part in ("", ".", "..") for part in rel.parts):
        return None, "invalid_ref"
    if rel.name != expected_name:
        return None, "mismatch"

    try:
        root = documents.resolve(strict=True)
    except OSError:
        return None, "not_connected"

    try:
        root_info = root.stat()
        if not stat.S_ISDIR(root_info.st_mode):
            return None, "not_connected"
    except OSError:
        return None, "not_connected"

    current = root
    for part in rel.parts:
        current = current / part
        try:
            info = current.lstat()
        except FileNotFoundError:
            return None, "not_found"
        except OSError:
            return None, "permission"
        if stat.S_ISLNK(info.st_mode):
            return None, "invalid_ref"
        if current != current.parent and part != rel.name and not stat.S_ISDIR(info.st_mode):
            return None, "invalid_ref"

    try:
        info = current.lstat()
    except OSError:
        return None, "not_found"
    if not stat.S_ISREG(info.st_mode):
        return None, "invalid_ref"
    if current.name != expected_name:
        return None, "mismatch"

    # 再按真实路径确认一次，防止父目录在检查后被替换。
    try:
        if not current.resolve(strict=False).is_relative_to(root):
            return None, "invalid_ref"
    except OSError:
        return None, "invalid_ref"
    return current, None


def parse_mtp_library(stdout: str) -> Any:
    """解析助手的 library 输出；只接受一个完整 JSON 对象。"""
    text = stdout.strip()
    if not text:
        raise ValueError("MTP 助手没有输出")
    start = text.find("{")
    if start < 0:
        raise ValueError("MTP 助手输出不是 JSON")
    # 助手只在 stdout 打印一个 JSON 对象；容忍 libmtp 不小心写到 stdout 的前缀日志。
    return json.loads(text[start:])


REMOVE_MARKER = "__kindlemtp_remove__"
REMOVE_STATUSES = {"deleted", "not_found", "mismatch", "failed"}


def parse_remove_status(stdout: str, count: int) -> list[str | None]:
    """读取 remove 的每本状态。

    新助手会带显式前缀、序号和状态，文档库日志或 libmtp 偶发的 stdout
    噪声会被忽略。旧格式只有按顺序的状态行，仍作为后备解析。
    """
    marked: dict[int, str] = {}
    plain: list[str] = []
    saw_marker = False
    for raw in stdout.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith(REMOVE_MARKER + "\t"):
            parts = line.split("\t")
            if len(parts) != 3:
                continue
            try:
                index = int(parts[1])
            except ValueError:
                continue
            if 0 <= index < count and parts[2] in REMOVE_STATUSES:
                marked[index] = parts[2]
                saw_marker = True
            continue
        if line in REMOVE_STATUSES:
            plain.append(line)

    if saw_marker:
        return [marked.get(index) for index in range(count)]
    if plain:
        return [plain[index] if index < len(plain) else None for index in range(count)]
    return [None] * count


# --------------------------------------------------------------------------
# 删除后的 Kindle 侧车、缩略图与空目录清理
# --------------------------------------------------------------------------

def cover_index_name(folder: str, name: str) -> str:
    """calibre 在 amazon-cover-bug 下使用的封面索引名。"""
    relpath = book_relpath(folder, name)
    return hashlib.sha1(relpath.encode("utf-8")).hexdigest()


def cover_index_path(folder: str, name: str) -> str:
    """MTP 助手里要清理的封面索引路径。"""
    return "/amazon-cover-bug/" + cover_index_name(folder, name)


def book_relpath(folder: str, name: str) -> str:
    """设备上的相对路径，格式与 calibre 的 mtp_relpath 一致：小写、无前导斜杠。"""
    parts = [part for part in PurePosixPath(folder).parts if part not in ("/", "")]
    return "/".join((*parts, name)).lower()


def thumbnail_filename(book_key: str, cde_type: str) -> str | None:
    """由 ASIN/content_id 与 CDE 类型得到 Kindle 封面缩略图文件名。"""
    if not book_key or not cde_type:
        return None
    return f"thumbnail_{book_key}_{cde_type}_portrait.jpg"


def safe_thumbnail_name(name: str) -> str | None:
    text = name.strip()
    if not text or len(text) > 255:
        return None
    if "/" in text or "\\" in text or "\x00" in text or text in (".", ".."):
        return None
    return text


def book_thumbnail_name(path: Path) -> str | None:
    """从书文件本身读取 ASIN 与 CDE 类型，推出 Kindle 的缩略图文件名。

    只支持 MOBI/AZW3 与 KFX；其他格式没有这种缩略图，返回 None。
    """
    try:
        with open(path, "rb") as f:
            header = f.read(68)
        if header[:4] == b"CONT":
            from .kfx import kfx_book_key_from_file

            book_key, cde_type = kfx_book_key_from_file(str(path))
        elif header[60:68] == b"BOOKMOBI":
            from .mobi import mobi_book_key_from_file

            book_key, cde_type = mobi_book_key_from_file(str(path))
        else:
            return None
    except Exception:  # noqa: BLE001 - 缩略图清理是尽力而为
        return None
    return thumbnail_filename(book_key, cde_type)


def _remove_file_or_tree(path: Path) -> None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if stat.S_ISLNK(info.st_mode) or stat.S_ISREG(info.st_mode):
        path.unlink()
    elif stat.S_ISDIR(info.st_mode):
        shutil.rmtree(path)


def _has_same_stem_book(
    directory: Path, stem: str, excluded: set[Path]
) -> bool:
    """同目录是否还有别的书使用同一个主文件名（共享 .sdr 时必须保留）。"""
    try:
        entries = os.scandir(directory)
    except OSError:
        return True
    with entries:
        for entry in entries:
            if entry.name.startswith(".") or not is_book_name(entry.name):
                continue
            path = Path(entry.path)
            if path in excluded:
                continue
            try:
                if entry.is_symlink() or not entry.is_file(follow_symlinks=False):
                    continue
            except OSError:
                continue
            if Path(entry.name).stem.lower() == stem.lower():
                return True
    return False


def _read_cover_index(index: Path) -> str | None:
    try:
        info = index.lstat()
        if not stat.S_ISREG(info.st_mode):
            return None
        with open(index, "rb") as f:
            data = f.read(512)
    except OSError:
        return None
    return safe_thumbnail_name(data.decode("utf-8", "ignore"))


def _prune_empty_parents(start: Path, root: Path) -> None:
    current = start
    while current != root and current.is_relative_to(root):
        try:
            current.rmdir()
        except OSError:
            break
        current = current.parent


def cleanup_mounted_book(
    documents: Path,
    target: Path,
    deleted_paths: set[Path],
    thumbnail_name: str | None = None,
) -> None:
    """删除挂载卷上一本书后，清理侧车、封面缩略图和空目录。

    ``deleted_paths`` 是本批次已经删除的全部书路径，用于判断共享 ``.sdr``
    是否仍有其他书在使用。清理是尽力而为，单步失败不抛给调用方。
    """
    root = documents
    volume_root = root.parent
    stem = target.with_suffix("")
    shared = _has_same_stem_book(target.parent, target.stem, deleted_paths)

    for ext in SIDECAR_EXTS:
        for base in (stem, target):
            candidate = Path(str(base) + ext)
            if ext == ".sdr" and shared:
                continue
            try:
                _remove_file_or_tree(candidate)
            except OSError:
                pass

    relpath = "documents/" + target.relative_to(root).as_posix().lower()
    index = volume_root / "amazon-cover-bug" / hashlib.sha1(relpath.encode("utf-8")).hexdigest()
    tfname = _read_cover_index(index)
    if tfname is None:
        tfname = thumbnail_name
    if tfname is None:
        tfname = book_thumbnail_name(target)
    if tfname is not None:
        for path in (
            volume_root / "system" / "thumbnails" / tfname,
            volume_root / "amazon-cover-bug" / tfname,
        ):
            try:
                _remove_file_or_tree(path)
            except OSError:
                pass
        try:
            _remove_file_or_tree(index)
        except OSError:
            pass

    _prune_empty_parents(target.parent, root)
