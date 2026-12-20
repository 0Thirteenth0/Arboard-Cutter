# <img src="assets/artboard_cutter_icon.png" width="36" height="36" alt=""> Artboard Cutter

Split a mural, wall graphic, or banner into numbered print panels. Set the finished size in millimetres, drag the seams into place, and preview the bleed and overlap before you print.

## Download for Windows

| Windows x64 · v1.4.0 | Getting started |
| --- | --- |
| **[Download installer (.exe)](https://github.com/0Thirteenth0/Artboard-Cutter/releases/download/v1.4.0/ArtboardCutter-1.4.0-Setup.exe)** | Install or upgrade with administrator approval. Setup adds a Start menu shortcut and lets you double-click saved jobs. |
| **[Download portable app (.exe)](https://github.com/0Thirteenth0/Artboard-Cutter/releases/download/v1.4.0/ArtboardCutter.exe)** | Extract the [license bundle (.zip)](https://github.com/0Thirteenth0/Artboard-Cutter/releases/download/v1.4.0/ArtboardCutter-1.4.0-Licenses.zip) beside `ArtboardCutter.exe`, then run it directly. No installation required. |

Artwork stays on your computer. Both builds include Python. They are **unsigned**, so Windows may display an unknown-publisher warning. [Verify your download](docs/guide.md#verify-your-download) against the [SHA-256 checksums](https://github.com/0Thirteenth0/Artboard-Cutter/releases/download/v1.4.0/SHA256SUMS.txt).

[Latest release](https://github.com/0Thirteenth0/Artboard-Cutter/releases/latest) · [Upgrade from 1.3.0](docs/releases/v1.4.0.md#upgrading-from-130) · [User guide](docs/guide.md) · [Build from source](#development-and-builds)

![Artboard Cutter 1.4.0 in Dark Pro with the Harbor mural split into three 1,000 mm panels, overlap marks enabled and Lossless PDF selected](docs/screenshots/studio-1.4.png)

## What’s new in 1.4.0

- **Overlap marks** help you line up printed sheets. Each mark starts at the top or bottom edge and extends halfway through the bleed. Marks are off by default. Set opacity from 0 to 100% or use the 20% default.
- **Panel widths** show up to three decimal places. Split 1,000 mm into thirds and each panel displays `333.333` mm. The total stays exactly 1,000 mm. Undo and redo width edits with **Ctrl+Z** and **Ctrl+Y**.
- **Seam alignment** is more consistent because TIFF and JPG exports now round all panel edges on the same pixel grid. PDF export also improves rotated artwork placement and preserves complete JPEG color profiles.
- The **PDF TrimBox** now excludes outside bleed while keeping the overlap at each join. The full page still includes bleed and marks. Check which page box your print software uses before trimming.

![The join between panels 2 and 3 at 240% zoom, with 10 mm bleed, 40 mm Shared overlap and 20% mark opacity](docs/screenshots/overlap-1.4.png)

**Shared** divides the overlap between the two panels and marks both sides of the join. **Left** puts all the extra artwork on the left edge of the right-hand panel and marks only the panel on the left. [See how to position the sheets](docs/guide.md#overlap-marks).

## Try a three-panel mural

Open the [Harbor sample PDF](https://github.com/0Thirteenth0/Artboard-Cutter/raw/refs/heads/main/docs/examples/Harbor.pdf) to reproduce the screenshots. The artwork measures 3,020 × 1,520 mm, including bleed.

1. Choose **Add files** and open `Harbor.pdf`. Select its row in the queue.
2. Enter `1000 1000 1000` in **Widths (mm)** and `1500` in **Height (mm)**.
3. Set **Bleed** to `10` and **Overlap** to `40`. Choose **Shared** and enable **Overlap marks** at **20%** for 5 mm marks.
4. Choose **Lossless PDF**, select an **Output folder**, and check the row for export. Click **Start export**, review the sizes, and confirm.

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

Use 64-bit Python 3.12 or later with Tk on Windows. Run these commands from the repository root in PowerShell.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe artboard_cutter_gui_advanced.py
```

[Tests and build instructions](docs/guide.md#development-and-builds) · [Manual checks](docs/testing.md) · [Release packaging](docs/releasing.md) · [Windows builds](https://github.com/0Thirteenth0/Artboard-Cutter/actions/workflows/windows-build.yml)

## License and source

Artboard Cutter is free software under the [GNU AGPLv3](LICENSE) (AGPL-3.0-only), provided without warranty. This license covers the program and leaves the rights to your artwork unchanged.

[Download the full v1.4.0 source bundle](https://github.com/0Thirteenth0/Artboard-Cutter/releases/download/v1.4.0/ArtboardCutter-1.4.0-Source.zip) for the application, build scripts, and corresponding PyMuPDF and MuPDF sources. See the [project notice](NOTICE) and [third-party notices](THIRD_PARTY_NOTICES.md).
