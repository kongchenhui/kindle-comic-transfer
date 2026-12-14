"""转换管线：读入 → 逐页处理 → 写出，支持断点续传。

断点续传靠工作目录里的状态文件：每处理完一页就把结果落到磁盘并记录进度，
中断后重新启动会跳过已完成的页。页面图片先落盘再交给写入器，避免大文件
占用内存。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .crop import CropOptions
from .devices import get_device
from .imaging import PageResult, ProcessOptions, process_page
from .layout import LayoutOptions
from .readers import ComicSource, SourceError, open_source

SUPPORTED_INPUTS = (
    ".cbz", ".zip", ".cbr", ".rar", ".cb7", ".7z", ".pdf", ".epub",
    ".mobi", ".azw", ".azw3", ".prc", ".kfx",
)


class ConvertError(Exception):
    pass


@dataclass
class ConvertJob:
    """一个转换任务。"""

    input_path: str
    output_path: str
    output_format: str = "kfx"          # kfx | azw3 | pdf
    device: str = "kpw6"
    custom_width: int = 0
    custom_height: int = 0
    title: str = ""
    author: str = ""
    language: str = "zh-CN"
    right_to_left: bool = True

    # 版面
    fit_mode: str = "auto"              # auto | contain | fill | stretch
    upscale: bool = True
    margin_px: int = 0
    max_long_edge: int = 0

    # 跨页
    spread_mode: str = "split"          # split | rotate | none
    spread_threshold: float = 1.2
    rotate_right: bool = False

    # 裁切
    crop_margins: bool = True
    crop_page_numbers: bool = True
    crop_power: float = 1.0
    crop_preserve: float = 0.0
    crop_max_ratio: float = 0.5

    # 画质
    grayscale: bool = True
    keep_color: bool = False
    autocontrast: bool = True
    autolevel: bool = False
    gamma: float = 1.0
    quantize: int = 0
    sharpen: bool = False
    jpeg_quality: int = 85
    output_image_format: str = "JPEG"   # JPEG | PNG

    # KFX 专有
    virtual_panels: str = "off"         # off | horizontal | vertical
    facing_pages: bool = False
    facing_start: str = "single"

    # 队列控制
    resume: bool = True
    keep_color_source: bool = False     # 彩色屏机型自动保留彩色

    def device_profile(self):
        return get_device(self.device, self.custom_width, self.custom_height)

    def process_options(self) -> ProcessOptions:
        dev = self.device_profile()
        layout = LayoutOptions(
            mode=self.fit_mode,
            upscale=self.upscale,
            margin_px=self.margin_px,
            spread_mode=self.spread_mode,
            spread_threshold=self.spread_threshold,
            rotate_right=self.rotate_right,
            max_long_edge=self.max_long_edge,
        )
        crop = CropOptions(
            crop_margins=self.crop_margins,
            crop_page_numbers=self.crop_page_numbers,
            power=self.crop_power,
            preserve=self.crop_preserve,
            max_crop_ratio=self.crop_max_ratio,
        )
        keep_color = self.keep_color or (dev.color and not self.grayscale)
        return ProcessOptions(
            device_w=dev.width,
            device_h=dev.height,
            layout=layout,
            crop=crop,
            grayscale=self.grayscale,
            quantize=self.quantize,
            autocontrast=self.autocontrast,
            autolevel=self.autolevel,
            gamma=self.gamma,
            sharpen=self.sharpen,
            jpeg_quality=self.jpeg_quality,
            keep_color=keep_color,
            output_format=self.output_image_format,
        )

    def fingerprint(self) -> str:
        """任务参数指纹：变了就不能续传。"""
        d = asdict(self)
        for key in ("input_path", "output_path", "resume"):
            d.pop(key, None)
        raw = json.dumps(d, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


@dataclass
class ConvertProgress:
    """转换进度。"""

    stage: str = "init"          # init | read | process | write | done | error | cancelled
    pages_total: int = 0
    pages_done: int = 0
    pages_resumed: int = 0
    message: str = ""
    started_at: float = field(default_factory=time.time)

    def as_dict(self) -> dict:
        elapsed = time.time() - self.started_at
        rate = self.pages_done / elapsed if elapsed > 0 and self.pages_done else 0
        eta = (self.pages_total - self.pages_done) / rate if rate > 0 else 0
        return {
            "stage": self.stage,
            "pages_total": self.pages_total,
            "pages_done": self.pages_done,
            "pages_resumed": self.pages_resumed,
            "message": self.message,
            "elapsed": round(elapsed, 1),
            "eta": round(eta, 1),
        }


class Converter:
    """执行一个转换任务。"""

    def __init__(self, job: ConvertJob, work_dir: str, on_progress=None) -> None:
        self.job = job
        self.work_dir = Path(work_dir)
        self.pages_dir = self.work_dir / "pages"
        self.state_file = self.work_dir / "state.json"
        self.on_progress = on_progress or (lambda p: None)
        self.cancelled = False
        self.progress = ConvertProgress()

    # ------------------------------------------------------------------
    # 状态
    # ------------------------------------------------------------------

    def _load_state(self) -> dict:
        if not self.state_file.exists():
            return {}
        try:
            return json.loads(self.state_file.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {}

    def _save_state(self, state: dict) -> None:
        self.work_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.state_file)

    def _emit(self, stage: str | None = None, message: str = "") -> None:
        if stage:
            self.progress.stage = stage
        if message:
            self.progress.message = message
        self.on_progress(self.progress.as_dict())

    # ------------------------------------------------------------------
    # 主流程
    # ------------------------------------------------------------------

    def run(self) -> dict:
        job = self.job
        fingerprint = job.fingerprint()

        # 检查能不能续传
        state = self._load_state()
        resumable = (
            job.resume
            and state.get("fingerprint") == fingerprint
            and state.get("completed") is not None
        )
        if not resumable:
            if self.work_dir.exists():
                shutil.rmtree(self.work_dir, ignore_errors=True)
            self.work_dir.mkdir(parents=True, exist_ok=True)
            state = {
                "fingerprint": fingerprint,
                "input": job.input_path,
                "completed": {},      # 源页序号 -> 输出页文件名列表
                "meta": [],
            }
            self._save_state(state)

        self.pages_dir.mkdir(parents=True, exist_ok=True)

        # 1. 读入
        self._emit("read", "正在读取源文件")
        try:
            source = open_source(job.input_path)
        except SourceError as e:
            self._emit("error", str(e))
            raise ConvertError(str(e)) from e

        self.progress.pages_total = source.page_count
        self._emit("process", f"共 {source.page_count} 页")

        # 2. 逐页处理
        opts = job.process_options()
        completed: dict[str, list[str]] = state.get("completed", {})
        meta: list[dict] = state.get("meta", [])

        for page in source.pages:
            if self.cancelled:
                self._emit("cancelled", "已取消")
                return {"ok": False, "cancelled": True, "progress": self.progress.as_dict()}

            key = str(page.index)
            if key in completed:
                self.progress.pages_resumed += 1
                self.progress.pages_done += 1
                continue

            try:
                results = process_page(
                    page.name, page.data, page.index, opts, job.right_to_left
                )
            except Exception as e:  # noqa: BLE001
                self._emit("error", f"第 {page.index + 1} 页处理失败: {e}")
                raise ConvertError(f"第 {page.index + 1} 页处理失败: {e}") from e

            names = []
            for j, r in enumerate(results):
                ext = "jpg" if r.format == "JPEG" else "png"
                name = f"{page.index:05d}_{j}.{ext}"
                (self.pages_dir / name).write_bytes(r.data)
                names.append(name)
                meta.append(
                    {
                        "name": name,
                        "source": r.source,
                        "index": r.index,
                        "width": r.width,
                        "height": r.height,
                        "format": r.format,
                        "spread": r.spread,
                        "part": r.part,
                        "parts_total": r.parts_total,
                        "rotated": r.rotated,
                        "crop": r.crop_reason,
                        "layout": r.layout.as_dict(),
                    }
                )

            completed[key] = names
            state["completed"] = completed
            state["meta"] = meta
            self._save_state(state)

            self.progress.pages_done += 1
            if self.progress.pages_done % 5 == 0 or self.progress.pages_done == self.progress.pages_total:
                self._emit(message=f"已处理 {self.progress.pages_done}/{self.progress.pages_total} 页")

        # 3. 写出
        self._emit("write", "正在写出文件")
        ordered = [m["name"] for m in meta]
        if not ordered:
            self._emit("error", "没有可写出的页面")
            raise ConvertError("没有可写出的页面")

        Path(job.output_path).parent.mkdir(parents=True, exist_ok=True)
        try:
            self._write(ordered)
        except Exception as e:  # noqa: BLE001
            self._emit("error", f"写出失败: {e}")
            raise ConvertError(f"写出失败: {e}") from e

        self._emit("done", "完成")
        return {
            "ok": True,
            "output": job.output_path,
            "pages": len(ordered),
            "resumed": self.progress.pages_resumed,
            "size": os.path.getsize(job.output_path),
            "meta": meta,
            "progress": self.progress.as_dict(),
        }

    def _write(self, ordered: list[str]) -> None:
        job = self.job
        dev = job.device_profile()
        title = job.title or Path(job.input_path).stem

        if job.output_format == "kfx":
            from .kfx import generate_kfx

            generate_kfx(
                [str(self.pages_dir / n) for n in ordered],
                job.output_path,
                reading_direction="rtl" if job.right_to_left else "ltr",
                language=job.language,
                virtual_panels=job.virtual_panels,
                facing_pages=job.facing_pages,
                facing_start=job.facing_start,
            )
        elif job.output_format == "azw3":
            from .writers.azw3 import Azw3Options, write_azw3

            pages = []
            for name in ordered:
                data = (self.pages_dir / name).read_bytes()
                pages.append(("jpg" if name.endswith(".jpg") else "png", data))
            write_azw3(
                pages,
                job.output_path,
                Azw3Options(
                    title=title,
                    author=job.author,
                    language=job.language,
                    device_w=dev.width,
                    device_h=dev.height,
                    right_to_left=job.right_to_left,
                    panel_view=job.virtual_panels != "off",
                ),
            )
        elif job.output_format == "pdf":
            from .writers.pdf import PdfOptions, write_pdf

            pages = []
            for name in ordered:
                data = (self.pages_dir / name).read_bytes()
                pages.append(("jpg" if name.endswith(".jpg") else "png", data))
            write_pdf(
                pages,
                job.output_path,
                PdfOptions(
                    title=title,
                    author=job.author,
                    language=job.language,
                    ppi=dev.ppi,
                    device_w=dev.width,
                    device_h=dev.height,
                ),
            )
        else:
            raise ConvertError(f"不支持的输出格式: {job.output_format}")

    def cancel(self) -> None:
        self.cancelled = True


def work_dir_for(output_path: str) -> str:
    """任务的默认工作目录。"""
    out = Path(output_path)
    return str(out.parent / f".{out.stem}.work")


def convert(job: ConvertJob, on_progress=None) -> dict:
    """跑一个转换任务。"""
    converter = Converter(job, work_dir_for(job.output_path), on_progress)
    return converter.run()
