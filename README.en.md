# Kindle Comic Transfer

[简体中文](README.md) | English

A Kindle transfer tool built for comics: fit every page to the device resolution, crop scan margins and page numbers, centre the content, then send it straight to your Kindle.

![Conversion and preview](docs/screenshots/convert-en.png)

## Features

**Resolution presets** — built-in native resolutions for 10 Kindle models. Content is scaled proportionally and centred precisely:

| Model | Resolution | Interface |
|---|---|---|
| Paperwhite 6 (2026) / Colorsoft | 1272×1696 | MTP |
| Paperwhite 5 / Signature | 1236×1648 | USB storage |
| Scribe 1/2 | 1860×2480 | MTP |
| Scribe 3 / Scribe Colorsoft | 1986×2648 | MTP |
| Voyage / Paperwhite 3/4 | 1072×1448 | USB storage |
| Oasis 2/3 | 1264×1680 | USB storage |
| Kindle 11 (2026) | 1072×1448 | MTP |
| Entry-level Kindle 8/10 | 600×800 | USB storage |

Custom resolutions are supported as well.

**Layout and centring** — four fit modes:

- `auto`: crop to fill when the aspect ratio is within 1.5% of the device, otherwise fit and centre (default)
- `contain`: scale proportionally, fill the margins with the background colour, centre precisely
- `fill`: fill the canvas and crop the overflow around the centre
- `stretch`: stretch to the canvas (may distort)

Upscaling is enabled by default: after cropping scan borders, pages are often smaller than the screen.

**Comic optimisations**

- Automatically crop scanned white margins and remove page numbers (only numbers in the white margin below the artwork are removed; numbers inside the artwork are kept)
- Spread detection: split into two pages (right to left for Japanese manga), rotate 90°, or leave as is
- Image quality: grayscale, contrast, blacks, gamma, grayscale quantisation, sharpening
- Virtual panels (KFX): panel-by-panel zoom

**Input and output** — accepts CBZ / CBR / CB7 / PDF / EPUB / AZW3 / MOBI / KFX and image folders; outputs KFX / AZW3 / PDF, and every output format can be used as an input again.

**Transfer and device management** — converted books can be sent to Kindle automatically. USB storage models are copied directly; MTP models use the transfer component bundled with the app. Open **Device books** in the top bar to view books under `documents/`, search by name or location, filter and sort by format, and batch delete after confirmation. Deleting also removes Kindle-generated `.sdr` reading progress and indexes, other sidecar files and cover thumbnails, and prunes empty folders; a shared `.sdr` is kept when another book with the same name stem remains in the folder.

**Send raw files** — the **Transfer raw files** panel on the right side of **Device books** lets you pick or drop already-converted comics and novels (KFX / AZW3 / PDF / EPUB / MOBI or any other file). The original file is copied to Kindle's `documents/` without conversion, with batch transfer, progress and error feedback.

![Send raw files](docs/screenshots/raw-transfer-en.png)

**Batch queue** — queue multiple books; interrupted conversions resume and skip completed pages.

**Languages and themes** — Simplified Chinese / English interface, with dark, light and system themes. Language and theme are changed in a separate settings window and sync to all windows immediately.

**Reset conversion settings** — restore the target model, format, layout, crop, spread and quality options to defaults in **Conversion adjustments**. Theme, language, output folder, auto transfer, current files and queue are not affected.

## Why it exists

Starting in March 2024, Kindle firmware 5.19.2 changed sideloaded comics: MOBI / AZW3 books show white borders, blank pages and very slow loading, while KFX is unaffected. Therefore:

- **New models (2024+ / Scribe): use KFX** — full screen without borders and with virtual panels
- **Older models: use AZW3** — good compatibility
- **When using Send to Kindle email: use PDF** — only PDF reliably keeps the fixed layout

## Installation

Download the package for your platform from [Releases](https://github.com/kongchenhui/kindle-comic-transfer/releases):

| Platform | Package | Notes |
|---|---|---|
| Windows 10/11 x64 | NSIS installer | Transfer uses system WPD; unsigned, so SmartScreen warns about an unknown publisher |
| macOS 13+ (Ventura, Apple Silicon) | DMG | Ad-hoc signed; on first launch use right-click → Open or remove the quarantine attribute. Public distribution requires an Apple Developer ID signature and notarisation. No Intel (x64) build |
| Linux x64 | AppImage / deb | AppImage needs libfuse2; use deb otherwise. The desktop environment must provide Electron runtime libraries such as GTK and NSS |

**End users do not need to install anything else.** The package bundles the Python runtime, Pillow, PyMuPDF, py7zr, numpy, 7-Zip and the MTP transfer component. Calibre, Kindle Previewer and Amazon's USB File Manager are not required.

### Linux MTP permissions

On Linux, install the udev rules once before the first transfer to an MTP model (the app also shows the rule file path if transfer fails):

```bash
sudo cp "<app-resources>/sidecar/udev/69-kindle-comic-transfer.rules" /etc/udev/rules.d/
sudo udevadm control --reload-rules
sudo udevadm trigger
```

After installation, the file is under `resources/sidecar/udev/` or the unpacked `sidecar/udev/`. The rule grants access to the currently logged-in user by default (uaccess); on distributions without systemd-logind, enable the 0666 fallback line described in the rule file if permission is still denied, then reconnect the device.

## Usage

1. Drop comics into the source area on the left, or use **Add files / Add folder / Scan folder**
2. Choose the target model and output format
3. Preview the processed page in the centre; adjust layout, crop, spreads and quality on the right
4. Click **Start conversion**; when it finishes, the book is sent to Kindle automatically
5. Open **Device books** to view and batch delete books on the device; use the **Transfer raw files** panel on the right to send already-converted files directly
6. Change language and theme in **Settings** in the top bar
7. **Restore defaults** in **Conversion adjustments** resets the conversion options for this session

### Connecting a Kindle

- Connect the Kindle with a data-capable USB cable and unlock the screen; MTP models (2024+ and Scribe) also need the connection screen open on the device.
- When connected, the top bar shows Connected. After switching devices or reconnecting, click Refresh in **Device books**.
- Device writes are serialized: do not access the Kindle with other MTP tools during transfer, and avoid deleting books while a transfer is running.
- Older USB-storage models mount as a disk volume and do not need the MTP component.

### FAQ

- **Transfer interrupted / MTP session failed**: unplug and reconnect the cable, wait for the connection screen to appear, then try again; do not access the device with other MTP tools at the same time.
- **AZW3 shows a blank screen or white borders**: a known issue on firmware 5.19.2+; output KFX instead.
- **No Kindle detected**: check that the USB cable supports data, unlock the device and show the connection screen, then click Detect again in the top bar or Refresh in **Device books**.
- **Where is the output file?**: by default in the same folder as the source; you can choose another folder under Output.
- **I already have converted files**: use the **Transfer raw files** panel on the right side of **Device books**. The original file is copied to Kindle's `documents/` without conversion.
- **Does deleting device books remove reading progress?**: yes. Deleting also removes Kindle-generated `.sdr` progress and index files and cover thumbnails; this cannot be undone.
- **USB permission denied on Linux**: install the udev rules under Linux MTP permissions above, then reconnect.

## Privacy

- Conversion, transfer, device book listing and deletion all run locally; no book content or device data is uploaded
- **Transfer raw files** only copies the files you explicitly select; deleting device books removes the selected book files together with their Kindle sidecars and cover thumbnails, without touching other books in the same folder
- File operations only touch the files you choose or the currently connected Kindle

## Development

See the [development guide](docs/development.md) for dependency setup, development mode, packaging, tests and maintainer documentation (in Chinese).

## Notes

- Unfixed third-party issues are tracked in [BUGS.md](BUGS.md)
- More verification results and implementation details are in [docs/development.md](docs/development.md)
