# <img src="assets/artboard_cutter_icon.png" width="36" height="36" alt=""> Artboard Cutter

Turn murals, trade show graphics and banners into numbered, print-ready panels. Preview several artworks at the same scale, check the seams and export only the artboards you select.

## Download for Windows

| Windows x64 · v1.7.2 | Getting started |
| --- | --- |
| **[Download installer (.exe)](https://github.com/0Thirteenth0/Artboard-Cutter/releases/download/v1.7.2/ArtboardCutter-1.7.2-Setup.exe)** | Recommended for most users. Install or upgrade with administrator approval. Setup adds a Start menu shortcut and lets you double-click saved jobs. |
| **[Download portable app (.exe)](https://github.com/0Thirteenth0/Artboard-Cutter/releases/download/v1.7.2/ArtboardCutter.exe)** | Extract the [license bundle (.zip)](https://github.com/0Thirteenth0/Artboard-Cutter/releases/download/v1.7.2/ArtboardCutter-1.7.2-Licenses.zip) beside `ArtboardCutter.exe`, then run it directly. No installation required. |

Artwork stays on your computer. Both builds include Python and Qt. They are **unsigned**, so Windows may display an unknown-publisher warning. [Verify your download](docs/guide.md#verify-your-download) against the [SHA-256 checksums](https://github.com/0Thirteenth0/Artboard-Cutter/releases/download/v1.7.2/SHA256SUMS.txt).

[Release notes](https://github.com/0Thirteenth0/Artboard-Cutter/releases/tag/v1.7.2) · [Upgrade from 1.6.3](docs/releases/v1.7.2.md#upgrading-from-163) · [User guide](docs/guide.md) · [Build from source](#development-and-builds)

![Harbor artwork in Vertical, LED screen and Manual layouts on one canvas, with the navigator and 11 panels selected for export](docs/screenshots/shared-canvas.png)

## What’s new in 1.7.2

- **Navigate large jobs.** Zoom around the pointer, hold **Space** and drag to pan, or jump across the canvas with the navigator. Press **F** to fit the selection and **Tab** for a full-canvas view.
- **Line up artboards.** Snap edges and centers together, check distances or nudge with the arrow keys. Hold **Alt** to move freely. Arranging the canvas leaves print coordinates unchanged.
- **Remember each job’s print folder.** Save the job once with the desired output folder. Older jobs without a saved destination open in the folder containing the job file.
- **Save before closing.** New and edited jobs offer **Save**, **Don’t Save** and **Cancel**. A failed or cancelled save keeps your work open. Zooming or panning alone won’t trigger a prompt.

## Choose a layout

| Mode | Best for | How it works |
| --- | --- | --- |
| **Vertical** | Murals and long walls | Divide the artwork into equal strips or enter individual panel widths. |
| **LED screen** | Booth walls with a screen opening | Position the opening to create left, right, top and bottom pieces. The center stays out of the finished print. |
| **Manual** | Custom panels and gaps | Split panels into rows, resize pieces from a fixed reference point and snap adjacent edges together. |

Click an artboard to open its inspector. Drag from empty canvas to select with a box, **Shift-click** or **Shift-drag** to add more, **Ctrl-click** to toggle one, or **Ctrl+A** to select all. **Export selected** prints the blue-outlined artboards. The bottom bar shows how many artboards and panels will print. **Mixed formats** keeps each artboard’s format until you choose one for the whole selection.

[Canvas controls](docs/guide.md#queue-and-live-preview) · [LED and Manual examples](docs/qt-migration.md#led-screens-and-manual-panels) · [Bleed and overlap](docs/guide.md#dimensions-bleed-and-overlap)

## Try a three-panel mural

Open the [Harbor sample PDF](https://github.com/0Thirteenth0/Artboard-Cutter/raw/refs/heads/main/docs/examples/Harbor.pdf) to reproduce the screenshots. The artwork measures 3,020 × 1,520 mm, including bleed.

1. Choose **Open sample** on the empty canvas or add `Harbor.pdf` with **Add files**.
2. In **Layout**, choose **Vertical**. Check that the three panels are each `1000` mm wide and the finished height is `1500` mm.
3. Set **Bleed** to `10` and **Overlap** to `40`. Choose **Shared** and enable **Overlap marks** at **20%** for 5 mm marks.
4. Choose **Lossless PDF**, select an output folder and select the artboard. Click **Export selected**, review the sizes and confirm.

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

[Download the full v1.7.2 source bundle](https://github.com/0Thirteenth0/Artboard-Cutter/releases/download/v1.7.2/ArtboardCutter-1.7.2-Source.zip) for the application, build scripts, and corresponding PyMuPDF and MuPDF sources. See the [project notice](NOTICE) and [third-party notices](THIRD_PARTY_NOTICES.md).
