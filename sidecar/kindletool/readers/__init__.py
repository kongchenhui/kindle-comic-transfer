"""漫画源读取器：统一把各种输入格式变成「按阅读顺序排列的页面字节流」。

支持：图片文件夹、CBZ/ZIP、CBR/RAR、CB7/7z、PDF、EPUB、AZW3/MOBI、KFX。
"""

from __future__ import annotations

import io
import os
import posixpath
import re
import shutil
import subprocess
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from PIL import Image

from .. import tooling

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".avif", ".tiff", ".tif", ".jxl"}
ARCHIVE_EXTS = {".cbz", ".zip", ".cbr", ".rar", ".cb7", ".7z"}

_NATURAL_RE = re.compile(r"(\d+)")


def natural_key(name: str) -> list:
    """自然排序键：让 2.jpg 排在 10.jpg 之前。"""
    return [int(p) if p.isdigit() else p.lower() for p in _NATURAL_RE.split(name)]


@dataclass
class SourcePage:
    """源文件中的一页。"""

    name: str
    data: bytes
    index: int = 0

    @property
    def ext(self) -> str:
        return Path(self.name).suffix.lower()


@dataclass
class ComicSource:
    """一本漫画的源数据。"""

    path: str
    title: str
    author: str = ""
    pages: list[SourcePage] = field(default_factory=list)
    right_to_left: bool = True
    toc: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def page_count(self) -> int:
        return len(self.pages)


class SourceError(Exception):
    pass


def is_page_member(name: str) -> bool:
    """压缩包里的路径是不是漫画页。

    过滤隐藏文件、macOS 的 __MACOSX/._* 资源分叉，目录分隔符统一按 / 处理
    （Windows 上构造 ZIP 成员名时必须用 /，否则读不到）。
    """
    path = PurePosixPath(name.replace("\\", "/"))
    if path.suffix.lower() not in IMAGE_EXTS:
        return False
    if "__MACOSX" in path.parts:
        return False
    if any(part.startswith(".") for part in path.parts):
        return False
    return True


# --------------------------------------------------------------------------
# 压缩包
# --------------------------------------------------------------------------

def _read_zip(path: str) -> list[tuple[str, bytes]]:
    out = []
    with zipfile.ZipFile(path) as z:
        for info in z.infolist():
            if info.is_dir() or not is_page_member(info.filename):
                continue
            out.append((info.filename, z.read(info)))
    return out


def _run_extract(cmd: list[str]) -> bytes:
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            timeout=600,
            stdin=subprocess.DEVNULL,
            **tooling.hidden_window_kwargs(),
        )
    except FileNotFoundError:
        raise SourceError(f"缺少解压工具: {cmd[0]}") from None
    except subprocess.TimeoutExpired:
        raise SourceError(f"解压超时: {cmd[0]}") from None
    if proc.returncode != 0:
        raise SourceError(f"{cmd[0]} 解压失败: {proc.stderr.decode('utf-8', 'ignore')[:200]}")
    return proc.stdout


def _extract_with_7z(tool: str, path: str) -> list[tuple[str, bytes]]:
    """用 7-Zip 一次性解压到临时目录，再收集图片。

    RAR4/5 与 7z 都支持。不能逐页用 `7z e -so`：每页都重新打开一次压缩包，
    几百页时会非常慢。
    """
    with tempfile.TemporaryDirectory(prefix="kindle-extract-") as tmp:
        try:
            proc = subprocess.run(
                [tool, "x", "-y", "-bd", f"-o{tmp}", "--", path],
                capture_output=True,
                timeout=900,
                stdin=subprocess.DEVNULL,
                **tooling.hidden_window_kwargs(),
            )
        except FileNotFoundError:
            raise SourceError(f"缺少解压工具: {tool}") from None
        except subprocess.TimeoutExpired:
            raise SourceError(f"解压超时: {os.path.basename(tool)}") from None
        # 7-Zip 用 1 表示「有非致命警告」，文件通常已经解出来了
        if proc.returncode not in (0, 1):
            detail = (proc.stderr or proc.stdout).decode("utf-8", "replace").strip()
            raise SourceError(f"{os.path.basename(tool)} 解压失败: {detail[:200]}")
        out: list[tuple[str, bytes]] = []
        for file in sorted(Path(tmp).rglob("*")):
            if not file.is_file():
                continue
            name = file.relative_to(tmp).as_posix()
            if is_page_member(name):
                out.append((name, file.read_bytes()))
        if not out:
            raise SourceError(f"压缩包里没有图片: {path}")
        return out


def _read_rar(path: str) -> list[tuple[str, bytes]]:
    """RAR 读取：优先用随应用分发的 7-Zip，开发环境退回系统工具。"""
    tool = tooling.find_seven_zip()
    if tool:
        return _extract_with_7z(tool, path)

    if shutil.which("unrar"):
        proc = subprocess.run(
            ["unrar", "lb", path], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=300,
            stdin=subprocess.DEVNULL, **tooling.hidden_window_kwargs(),
        )
        if proc.returncode == 0:
            names = [n for n in proc.stdout.splitlines() if n.strip()]
            out = []
            for n in names:
                if not is_page_member(n):
                    continue
                data = _run_extract(["unrar", "p", "-inul", path, n])
                out.append((n, data))
            return out
    for tool_name, args in (
        ("7z", ["7z", "l", "-slt", path]),
        ("bsdtar", ["bsdtar", "-tf", path]),
    ):
        if not shutil.which(tool_name):
            continue
        try:
            proc = subprocess.run(
                args, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=300,
                stdin=subprocess.DEVNULL, **tooling.hidden_window_kwargs(),
            )
        except subprocess.TimeoutExpired:
            continue
        if proc.returncode != 0:
            continue
        if tool_name == "7z":
            names = [
                line[5:].strip()
                for line in proc.stdout.splitlines()
                if line.startswith("Path = ")
            ]
        else:
            names = [n.strip() for n in proc.stdout.splitlines() if n.strip()]
        names = [n for n in names if is_page_member(n)]
        out = []
        for n in names:
            if tool_name == "7z":
                data = _run_extract(["7z", "e", "-so", path, n])
            else:
                data = _run_extract(["bsdtar", "-xOf", path, n])
            out.append((n, data))
        if out:
            return out
    raise SourceError("读取 RAR 需要 7-Zip、unrar 或 bsdtar（应用应自带 7-Zip）")


def _read_7z(path: str) -> list[tuple[str, bytes]]:
    """CB7/7z 读取：内置 py7zr 优先，必要时用自带 7-Zip。"""
    try:
        import py7zr

        with py7zr.SevenZipFile(path, "r") as z:
            extracted = z.readall()
        pages = [
            (name, bio.read())
            for name, bio in extracted.items()
            if is_page_member(name)
        ]
        if pages:
            return pages
    except ImportError:
        pass
    except Exception:  # noqa: BLE001 - 加密/损坏等交给 7-Zip 再试一次
        pass

    tool = tooling.find_seven_zip()
    if tool:
        return _extract_with_7z(tool, path)

    for tool_name in ("7z", "bsdtar"):
        if not shutil.which(tool_name):
            continue
        if tool_name == "7z":
            proc = subprocess.run(
                ["7z", "l", "-slt", path], capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=300,
                stdin=subprocess.DEVNULL, **tooling.hidden_window_kwargs(),
            )
            names = [
                line[5:].strip() for line in proc.stdout.splitlines() if line.startswith("Path = ")
            ]
            names = [n for n in names if is_page_member(n)]
            return [(n, _run_extract(["7z", "e", "-so", path, n])) for n in names]
        proc = subprocess.run(
            ["bsdtar", "-tf", path], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=300,
            stdin=subprocess.DEVNULL, **tooling.hidden_window_kwargs(),
        )
        names = [n.strip() for n in proc.stdout.splitlines() if n.strip()]
        names = [n for n in names if is_page_member(n)]
        return [(n, _run_extract(["bsdtar", "-xOf", path, n])) for n in names]
    raise SourceError("读取 7z 需要 7-Zip 或 py7zr")


# --------------------------------------------------------------------------
# 目录 / PDF / EPUB / MOBI
# --------------------------------------------------------------------------

def _read_folder(path: str) -> list[tuple[str, bytes]]:
    root = Path(path)
    files = [p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in IMAGE_EXTS]
    files.sort(key=lambda p: natural_key(str(p.relative_to(root))))
    return [(str(p.relative_to(root)), p.read_bytes()) for p in files]


def _read_pdf(path: str) -> tuple[list[tuple[str, bytes]], list[str]]:
    import pymupdf

    out: list[tuple[str, bytes]] = []
    warnings: list[str] = []
    with pymupdf.open(path) as doc:
        for i, page in enumerate(doc):
            # 优先直接抽内嵌图片（无损、快）
            images = page.get_images(full=True)
            best = None
            best_ext = "jpg"
            for xref, *_ in images:
                try:
                    info = doc.extract_image(xref)
                except Exception:
                    continue
                w, h = info.get("width", 0), info.get("height", 0)
                if best is None or w * h > best[1] * best[2]:
                    best = (info["image"], w, h)
                    best_ext = info.get("ext", "jpg")
            # 页面本身的像素尺寸
            rect = page.rect
            page_area = rect.width * rect.height
            if best and best[1] * best[2] >= page_area * 0.25:
                out.append((f"{i + 1:04d}.{best_ext}", best[0]))
                continue
            # 矢量页或图片太小：按高分辨率渲染整页
            warnings.append(f"第 {i + 1} 页为矢量内容，按 2 倍分辨率渲染")
            pix = page.get_pixmap(matrix=pymupdf.Matrix(2.0, 2.0))
            out.append((f"{i + 1:04d}.png", pix.tobytes("png")))
    return out, warnings


def _read_epub(path: str) -> list[tuple[str, bytes]]:
    """从 EPUB 按 spine 顺序抽图。"""
    import xml.etree.ElementTree as ET

    ns = {
        "container": "urn:oasis:names:tc:opendocument:xmlns:container",
        "opf": "http://www.idpf.org/2007/opf",
        "xhtml": "http://www.w3.org/1999/xhtml",
    }
    out: list[tuple[str, bytes]] = []
    with zipfile.ZipFile(path) as z:
        container = ET.fromstring(z.read("META-INF/container.xml"))
        rootfile = container.find(".//container:rootfile", ns)
        if rootfile is None:
            raise SourceError("EPUB 缺少 container.xml 的 rootfile")
        opf_path = rootfile.get("full-path")
        opf_dir = posixpath.dirname(opf_path)

        opf = ET.fromstring(z.read(opf_path))
        manifest = {}
        for item in opf.findall(".//opf:manifest/opf:item", ns):
            manifest[item.get("id")] = (item.get("href"), item.get("media-type", ""))

        for ref in opf.findall(".//opf:spine/opf:itemref", ns):
            idref = ref.get("idref")
            if idref not in manifest:
                continue
            href, _ = manifest[idref]
            doc_path = posixpath.join(opf_dir, href) if opf_dir else href
            try:
                html = z.read(doc_path)
            except KeyError:
                continue
            try:
                root = ET.fromstring(html)
            except ET.ParseError:
                continue
            base = posixpath.dirname(doc_path)
            for img in root.iter():
                tag = img.tag.split("}")[-1].lower()
                if tag != "img":
                    continue
                src = img.get("src")
                if not src:
                    continue
                if src.startswith("kindle:embed:"):
                    continue  # MOBI 内部引用，不是 EPUB
                img_path = posixpath.normpath(posixpath.join(base, src))
                try:
                    data = z.read(img_path)
                except KeyError:
                    continue
                if Path(img_path).suffix.lower() in IMAGE_EXTS:
                    out.append((img_path, data))
    return out


def _read_mobi(path: str) -> list[tuple[str, bytes]]:
    """从 MOBI/AZW3 的 PalmDB 记录里直接读图片。"""
    from ..mobi import parse_mobi_records

    parsed = parse_mobi_records(path)
    return [(f"{i:04d}.{ext}", data) for i, (ext, data) in enumerate(parsed.images)]


def _read_kfx(path: str) -> list[tuple[str, bytes]]:
    """解析本软件生成的 KFX（固定版式漫画）。"""
    from ..kfx import parse_kfx

    parsed = parse_kfx(path)
    return [(f"{i:04d}.{ext}", data) for i, (ext, data) in enumerate(parsed.images)]


# --------------------------------------------------------------------------
# ComicInfo.xml 元数据
# --------------------------------------------------------------------------

def _read_comicinfo(path: str) -> dict:
    """从压缩包内的 ComicInfo.xml 读取标题/作者。"""
    try:
        with zipfile.ZipFile(path) as z:
            for name in z.namelist():
                if Path(name).name.lower() == "comicinfo.xml":
                    import xml.etree.ElementTree as ET

                    root = ET.fromstring(z.read(name))
                    return {
                        "title": (root.findtext("Title") or "").strip(),
                        "author": (root.findtext("Writer") or "").strip(),
                        "rtl": (root.findtext("Manga") or "").strip().lower() in ("yes", "true", "1"),
                    }
    except (zipfile.BadZipFile, KeyError, Exception):
        pass
    return {}


# --------------------------------------------------------------------------
# 入口
# --------------------------------------------------------------------------

def open_source(path: str) -> ComicSource:
    """打开任意支持的输入，返回按阅读顺序排列的页面。"""
    p = Path(path)
    if not p.exists():
        raise SourceError(f"路径不存在: {path}")

    ext = p.suffix.lower()
    warnings: list[str] = []

    if p.is_dir():
        raw = _read_folder(path)
        title = p.name
        info = {}
    elif ext in (".cbz", ".zip"):
        raw = _read_zip(path)
        title = p.stem
        info = _read_comicinfo(path)
    elif ext in (".cbr", ".rar"):
        raw = _read_rar(path)
        title = p.stem
        info = {}
    elif ext in (".cb7", ".7z"):
        raw = _read_7z(path)
        title = p.stem
        info = {}
    elif ext == ".pdf":
        raw, pdf_warnings = _read_pdf(path)
        warnings.extend(pdf_warnings)
        title = p.stem
        info = {}
    elif ext == ".epub":
        raw = _read_epub(path)
        title = p.stem
        info = {}
    elif ext in (".mobi", ".azw", ".azw3", ".prc"):
        raw = _read_mobi(path)
        title = p.stem
        info = {}
    elif ext == ".kfx":
        raw = _read_kfx(path)
        title = p.stem
        info = {}
    else:
        raise SourceError(f"不支持的输入格式: {ext or path}")

    if not raw:
        raise SourceError(f"没有读到任何页面: {path}")

    # 压缩包内按文件名自然排序；EPUB/MOBI/KFX 已按阅读顺序
    if ext in ARCHIVE_EXTS or p.is_dir():
        raw.sort(key=lambda item: natural_key(item[0]))

    pages = [
        SourcePage(name=name, data=data, index=i) for i, (name, data) in enumerate(raw)
    ]

    return ComicSource(
        path=path,
        title=info.get("title") or title,
        author=info.get("author", ""),
        pages=pages,
        right_to_left=info.get("rtl", True),
        warnings=warnings,
    )


def probe(path: str) -> dict:
    """快速探测输入信息（不解码全部图片）。"""
    try:
        src = open_source(path)
        return {
            "ok": True,
            "path": path,
            "title": src.title,
            "author": src.author,
            "pages": src.page_count,
            "right_to_left": src.right_to_left,
            "warnings": src.warnings,
        }
    except SourceError as e:
        return {"ok": False, "path": path, "error": str(e)}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "path": path, "error": f"{type(e).__name__}: {e}"}


def image_size(data: bytes) -> tuple[int, int]:
    with Image.open(io.BytesIO(data)) as im:
        return im.size
