# <img src="assets/artboard_cutter_icon.png" width="36" height="36" alt=""> Artboard Cutter

Split murals, wall graphics and banners into numbered print panels. Lay out vertical strips, fit graphics around an LED screen or arrange individual pieces by hand. Preview the bleed, overlap and final sheet sizes before printing.

## Download for Windows

| Windows x64 · v1.5.0 | Getting started |
| --- | --- |
| **[Download installer (.exe)](https://github.com/0Thirteenth0/Artboard-Cutter/releases/download/v1.5.0/ArtboardCutter-1.5.0-Setup.exe)** | Install or upgrade with administrator approval. Setup adds a Start menu shortcut and lets you double-click saved jobs. |
| **[Download portable app (.exe)](https://github.com/0Thirteenth0/Artboard-Cutter/releases/download/v1.5.0/ArtboardCutter.exe)** | Extract the [license bundle (.zip)](https://github.com/0Thirteenth0/Artboard-Cutter/releases/download/v1.5.0/ArtboardCutter-1.5.0-Licenses.zip) beside `ArtboardCutter.exe`, then run it directly. No installation required. |

Artwork stays on your computer. Both builds include Python and Qt. They are **unsigned**, so Windows may display an unknown-publisher warning. [Verify your download](docs/guide.md#verify-your-download) against the [SHA-256 checksums](https://github.com/0Thirteenth0/Artboard-Cutter/releases/download/v1.5.0/SHA256SUMS.txt).

[Latest release](https://github.com/0Thirteenth0/Artboard-Cutter/releases/latest) · [Upgrade from 1.4.0](docs/releases/v1.5.0.md#upgrading-from-140) · [Workspace guide](docs/qt-migration.md) · [Build from source](#development-and-builds)

![Artboard Cutter with the Harbor mural split into three panels and the print pieces below the canvas](docs/screenshots/studio-qt.png)

## What’s new in 1.5.0

- **LED screen** turns one graphic into four sheets around a screen opening. Drag the opening or enter its measurements.
- **Manual** lets you move, snap and split individual pieces. Resize from a fixed corner, edge or center without resizing the artwork.
- **Print pieces** shows each sheet in export order. Select a piece to locate it on the artwork. Switch to **File queue** for batch work.
- **Overlap marks** stay in the outside bleed, clear of the screen opening and internal gaps. Adjust opacity and check the marks in the preview before exporting.

![LED screen layout with the opening excluded from four surrounding print pieces](docs/screenshots/led-qt.png)

Older jobs still open. Save LED and Manual layouts under a new name if you need to keep a copy for version 1.4.0. [See the layout and overlap rules](docs/qt-migration.md#led-screens-and-manual-panels).

## Try a three-panel mural

Open the [Harbor sample PDF](https://github.com/0Thirteenth0/Artboard-Cutter/raw/refs/heads/main/docs/examples/Harbor.pdf) to reproduce the screenshots. The artwork measures 3,020 × 1,520 mm, including bleed.

1. Choose **Open sample** on the empty canvas or add `Harbor.pdf` with **Add files**.
2. In **Vertical**, check that the three panels are each `1000` mm wide and the finished height is `1500` mm.
3. Set **Bleed** to `10` and **Overlap** to `40`. Choose **Shared** and enable **Overlap marks** at **20%** for 5 mm marks.
4. Choose **Lossless PDF**, select an output folder and check the row for export. Click **Export**, review the sizes and confirm.

| Harbor_1.pdf | Harbor_2.pdf | Harbor_3.pdf |
| :---: | :---: | :---: |
| ![Left panel with forest and cliffs](docs/screenshots/harbor-1.png) | ![Middle panel with a sailboat at sunset](docs/screenshots/harbor-2.png) | ![Right panel with a lighthouse](docs/screenshots/harbor-3.png) |
| 1,030 × 1,520 mm | 1,040 × 1,520 mm | 1,030 × 1,520 mm |

These are the exported sheets. After joining the repeated artwork and trimming the outside bleed, the finished mural measures **3,000 × 1,500 mm**.

## Choose an export mode

Import PDF, PDF-compatible Adobe Illustrator files, JPG, PNG, TIFF, or BigTIFF. You only need Illustrator for **Get Names**, which reads artboard names from a running session. Each page gets its own queue row, so you can give it independent dimensions and export settings.

| Choose | When you need |
| --- | --- |
| **Lossless PDF** | Keep vector text and shapes from PDF or AI files. Preserve original image samples, including supported 16-bit TIFF and PNG color, transparency, and embedded ICC profiles. |
| **Raster** | Produce PDF, JPG, or TIFF panels at a chosen DPI. Select RGB or CMYK, control ICC conversion, and use BigTIFF for large output. |

Save recurring print settings as **presets** and the whole queue as an `.artboard-job` file. Keep the source artwork with your job. The app checks for conflicts before export and can resume interrupted batches.

[File formats and color](docs/guide.md#export-modes-and-color) · [Jobs and compatibility](docs/guide.md#save-job--load-job) · [Recovery](docs/guide.md#export-safety-and-recovery) · [Troubleshooting](docs/guide.md#troubleshooting-and-limitations) · [Changelog](CHANGELOG.md)

## Development and builds

The desktop runs on **PySide6**. The [Qt workspace guide](docs/qt-migration.md) covers the controls, saved jobs and measurements against v1.4.0.

Use 64-bit Python 3.13 or 3.14 on Windows for the tested build setup. Run these commands from the repository root in PowerShell. For the application alone, install `requirements.txt`. The development requirements also include the Tk comparison tools and PyInstaller.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe artboard_cutter_gui_advanced.py
```

[Tests and build instructions](docs/guide.md#development-and-builds) · [Manual checks](docs/testing.md) · [Release packaging](docs/releasing.md) · [Windows builds](https://github.com/0Thirteenth0/Artboard-Cutter/actions/workflows/windows-build.yml)

## License and source

Artboard Cutter is free software under the [GNU AGPLv3](LICENSE) (AGPL-3.0-only), provided without warranty. This license covers the program and leaves the rights to your artwork unchanged.

[Download the full v1.5.0 source bundle](https://github.com/0Thirteenth0/Artboard-Cutter/releases/download/v1.5.0/ArtboardCutter-1.5.0-Source.zip) for the application, build scripts, and corresponding PyMuPDF and MuPDF sources. See the [project notice](NOTICE) and [third-party notices](THIRD_PARTY_NOTICES.md).
