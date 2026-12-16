# 第三方未修复问题

这里**只记录第三方组件的 bug，且截至记录时上游仍未修复**。本项目已经修掉的问题不记在这里。

> 记录时间：2026-12-15 · 环境：macOS arm64 · Kindle Paperwhite，固件 5.20.1 · Homebrew libmtp 1.1.23
> 第 1 条只影响 macOS/Linux 的 libmtp 路径；Windows 版助手调用系统 WPD，不经过 libmtp。

---

## 1. libmtp：关闭会话时强制复位 USB，Kindle 掉线

- **状态**：未修复。上游 [issue #436](https://github.com/libmtp/libmtp/issues/436)（2026-09-21 报告）已确认；修复 [PR #473](https://github.com/libmtp/libmtp/pull/473)「Don't reset Amazon Kindle 1949:9981 on close」于 2026-12-06 提交，**仍为 open，未合并**。Homebrew 当前的 1.1.23 含此问题。
- **原因**：`src/music-players.h` 把 VID 1949 / PID 9981 的 Kindle 登记为 `Kindle Scribe 32GB`（名字也是错的），并套用 `DEVICE_FLAGS_ANDROID_BUGS`，其中包含 `DEVICE_FLAG_FORCE_RESET_ON_CLOSE`（`src/device-flags.h:276`）。`src/libusb1-glue.c:2103` 的 `close_usb()` 看到该标志就在关闭会话后调 `libusb_reset_device()`。
- **影响**：macOS/Linux 上任何 libmtp 工具（`mtp-sendfile`、`mtp-files`、`mtp-detect`）退出时都会复位 USB——Kindle 当场退出连接页面并从总线上消失，必须重新插拔。设备名还被 libmtp 显示成「Amazon Kindle Scribe 32GB」（实际是 Paperwhite）。Windows 的 WPD 路径不受影响。
- **上游证据**：PR #473 描述的 macOS 内核日志：
  ```
  AppleUSBHostPort::terminateDevice: destroying 0x1949/9981/0223 (Kindle Paperwhite): reset API call
  ```
- **本项目的规避**：`sidecar/tools/kindlemtp.c` 在打开设备前清掉该标志：
  ```c
  raw[pick].device_entry.device_flags &= ~FLAG_FORCE_RESET_ON_CLOSE;
  LIBMTP_Open_Raw_Device(&raw[pick]);
  ```
  打包后的 macOS/Linux 版本使用随包的 `kindlemtp`（开发环境缺少自编助手时才回退到系统 `mtp-sendfile`，后者会掉线）；Windows 版本使用 `sidecar/tools/kindlemtp_win.cpp` 调用系统 WPD。
- **同 issue 内的另一个未修 bug（本机未复现）**：根目录两个无名文件夹会触发 `ptp_unpack_OI()` 的 64 位 ObjectSize 启发式误判，导致之后每次 `SendObjectInfo` 都返回 `a806`。报告称 calibre 和 Windows 都有同样问题（issue #436 正文）。本机 `kindlemtp send` 写入成功，未遇到。

---

## 2. Kindle 固件 5.19.2+：侧载 AZW3 漫画白屏 / 白边

- **状态**：未修复（Amazon 固件侧问题，非本项目可改）。
- **现象**：本机固件 `Kindle 5.20.1 (489390 050)` 上，侧载 AZW3 漫画能索引、能打开（设备生成了 `.sdr` 和 `.azw3f` 侧车），但页面白屏；同一设备上的 KFX 正常显示。同一份 AZW3 用 calibre 9.20.0 的 KF8 读取器能完整读出 161 个文本 part / 161 张图，说明文件结构本身没问题。
- **来源**：
  - 社区项目 [kindle-comic-workaround-5.19.x](https://github.com/HankunYu/kindle-comic-workaround-5.19.x) 的 README：「自 Kindle 固件 5.19.2 起，侧载的漫画出现显示问题……EPUB/MOBI 侧载：页面周围出现白边，图片无法铺满屏幕」，其方案就是转成 KFX。
  - 报道：[How to Fix Manga on Kindles After Latest Update Adds Extra Blank Space](https://blog.the-ebook-reader.com/2026/03/09/how-to-fix-manga-on-kindles-after-latest-update-adds-extra-blank-space/)（2026-03-09）。
  - MobileRead 5.19.5 讨论帖提到「the various AZW3 bugs like missing virtual panel in mangas, slightly broken %read tracker, and broken full refresh」。
- **本项目的规避**：默认输出 KFX；界面在 AZW3 的格式提示里写明「5.19.2+ 上可能白屏/白边，优先用 KFX」。老固件设备仍建议 AZW3。
