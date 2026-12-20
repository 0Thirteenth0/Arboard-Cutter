# Artboard Cutter

Windows desktop tool for resizing large-format artwork and cutting it into numbered print panels, with outside bleed and repeated artwork at panel seams.

**Version 1.4.0 · Windows x64 · AGPLv3 · Unsigned distribution**

**[Latest published Windows release](https://github.com/0Thirteenth0/Arboard-Cutter/releases/latest)** · [What’s new in 1.4.0](docs/releases/v1.4.0.md)

For 1.4.0, choose `ArtboardCutter-1.4.0-Setup.exe` for installation or `ArtboardCutter.exe` for standalone use. Use executables, notices and checksums from the same release. The portable filename stays the same across versions.

Import PDF, PDF-compatible Adobe Illustrator files, JPG, PNG, or TIFF. Export vector-preserving PDF panels or raster PDF/JPG/TIFF panels. Artwork is processed locally; Illustrator is not required for ordinary import, preview, or export.

![Artboard Cutter preview with three 101.6 mm panels and Lossless PDF selected](docs/screenshots/studio-1.3.png)

## Contents

- [Install and run](#install-and-run)
- [Quick start](#quick-start)
- [Queue and live preview](#queue-and-live-preview)
- [Dimensions, bleed, and overlap](#dimensions-bleed-and-overlap)
- [Export modes and color](#export-modes-and-color)
- [Presets and saved jobs](#presets-and-saved-jobs)
- [Export safety and recovery](#export-safety-and-recovery)
- [Output examples](#output-examples)
- [Troubleshooting and limitations](#troubleshooting-and-limitations)
- [Development and builds](#development-and-builds)
- [Recent changes](#recent-changes)
- [License and source](#license-and-source)

## Install and run

### Windows installer

Run `ArtboardCutter-1.4.0-Setup.exe` or [build the installer from source](#build-the-installer). Setup requests administrator permission and installs the application, license notices, a Start menu shortcut, an optional desktop shortcut and the `.artboard-job` file association.

**Upgrading from 1.3.0.** Save your job and close Artboard Cutter. Run Setup over the existing installation. Keep a copy of your original job if you also work on computers running 1.3.0. See [job compatibility](#save-job--load-job) before sharing newer jobs.

### Standalone executable

Extract `ArtboardCutter-1.4.0-Licenses.zip` beside `ArtboardCutter.exe` and run the executable directly. Python, Tcl/Tk and the runtime dependencies are bundled. The portable app uses the same per-user settings folder as the installed app. It leaves Windows file associations unchanged, so use **Load job** to open a job with a specific portable version.

Both distribution formats are intentionally **unsigned**. Windows may display an unknown-publisher or SmartScreen warning. Only run a build from a source you trust, and follow any company security policy. Signing is not required for the application to work.

Before running a downloaded file, compare its SHA-256 value with the corresponding line in the release’s `SHA256SUMS.txt`. For example, run `Get-FileHash -Algorithm SHA256 .\ArtboardCutter.exe` in PowerShell from the download folder.

Built binaries are not checked into this Git repository. Local build outputs are:

```text
dist\ArtboardCutter.exe
release\ArtboardCutter-1.4.0-Setup.exe
```

## Quick start

1. Click **Add files** or drop artwork onto the preview or the queue.
2. Click an artwork row to edit it. Multi-page documents have a separate row for each page/artboard.
3. Enter **Widths (mm)** and **Height (mm)**. For three equal panels across 3000 mm, enter `1000 1000 1000`.
4. Set **Bleed**, **Overlap**, and **Shared** or **Left** overlap mode. For printed alignment guides, enable [Overlap marks](#overlap-marks) and choose the opacity.
5. Choose **Raster** for DPI-rendered PDF/JPG/TIFF output, or **Lossless PDF** to keep source pixels or PDF content without rerendering.
6. In Raster mode, set DPI, RGB/CMYK, and optional ICC handling.
7. Choose the **Output folder** and tick the rows to export. Highlighting a row alone leaves its checkbox unchanged.
8. Click **Start export**, review the preflight and replacement prompts, then confirm.

A queue item named `Lobby_Wall` produces files such as `Lobby_Wall_1.tif`, `Lobby_Wall_2.tif`, and `Lobby_Wall_3.tif`.

## Queue and live preview

The studio puts the artwork on the left and panel, export and preset controls on the right. **Queue** and **Activity log** share the area below the preview. Use **Hide** to give the canvas more room and **Show** to restore the last view. The output folder, status and export button stay at the bottom while you scroll the settings. During export the start button becomes **Cancel export**.

Use **Ctrl+O** to add files, **Ctrl+S** to save a job, **Ctrl+0** to fit the preview and **Ctrl+Enter** to open export preflight. In the queue, **Space** toggles the focused row or group. Narrow windows move extra commands into **More** and hide size columns to keep selection, status and actions accessible. **Current Size** shows the full finished content size. The inspector shows the individual panel widths.

When you drag a window edge, the studio groups small size changes and fits the controls to the final size. Large changes such as maximizing take effect immediately. On reopening, the app checks that its saved position fits an available desktop. This includes monitors to the left of or above the primary display.

Scrolling over a setting moves the inspector without changing the field value. Wheel notches ease briefly when Windows animation effects are enabled. Precision scrolling, High Contrast and reduced motion use direct scrolling. Keyboard focus brings an off-screen control into view.

### Queue actions

- **Add files** accepts `.pdf`, PDF-compatible `.ai`, `.jpg`, `.jpeg`, `.png`, `.tif`, and `.tiff`.
- Click a row to load its independent settings and preview; tick its checkbox to include it in an export.
- **Check all**, **None**, and **Check selected** control batch selection.
- Double-click an artwork name to change the output filename base. Names must be valid Windows filenames and unique across the planned outputs.
- **Remove** removes selected rows; **Clear** empties the queue, including pending imports.
- **Get Names** reads artboard names from a running Adobe Illustrator session. Names follow the original page numbers even after queue rows are removed or reordered. An already-open document stays open. If the app cannot identify a document safely, it keeps the current names or leaves the document open.

Import, preview rendering, and export use background workers. Preview images are resolution-limited for display; they do not represent the export DPI.

### Preview controls

- **Fit** shows the complete artwork.
- **+ / -** changes zoom around the center. The mouse wheel zooms around the pointer. Middle-mouse drag pans. A fast preview redraws at full preview quality when movement stops.
- Drag an internal seam or its triangular handle to change the neighboring widths while keeping their combined width unchanged. Wide panels show their finished widths above the artwork. On dense layouts, zoom in and hover over a join to highlight the exact seam before dragging.
- **+ Panel** adds one panel and redistributes the full current content width evenly.
- **Panels / Set** evenly divides the full current content width into the requested count. In the count field, Enter applies Set. Each row remembers an unapplied count when you switch rows, import another file or reopen a saved job. Start export, Ctrl+Enter and Retry / Resume check all affected rows and return you to any count that still needs attention. To keep unequal widths, restore the count to match them.

Changing the panel count replaces any unequal widths. The preview shows both scale percentages when they differ at the displayed precision. The app asks for confirmation before any such stretch, including differences below 1%. At very small scales it also warns when the relative difference exceeds 1% even if the percentages round to the same text.

## Dimensions, bleed, and overlap

All production dimensions use **millimetres**.

Enter one finished width per panel in **Widths (mm)**, separated by spaces or commas. Their sum is the full content width. **Height (mm)** sets the finished height for every panel. **Reset size** restores the original source width and height, returning to a single full-width panel.

For example, `600 400` totals 1000 mm. Setting **Panels** to `4` produces `250 250 250 250`. **+ Panel** also redistributes the full width.

The Widths field and Activity log show calculated widths to three decimal places and drop trailing zeros. Import, Reset size, preview, saved jobs and export keep the full precision. For example, splitting 1000 mm into thirds shows `333.333 333.333 333.333` and keeps the total at 1000 mm. Copying whole widths retains their exact values. Pasting replaces the selected measurements even when the rounded labels look the same. Use Ctrl+Z or Ctrl+Y to undo or redo text edits in the active width field.

TIFF and JPG round the positions of panel edges on one pixel grid across the artwork. Equal panels can differ by one pixel so that the length stays accurate across a long run. At 150 DPI, 100 panels of 50 mm with no bleed or overlap span 29,528 pixels, or 5,000.075 mm. Preflight reports the assembled width including outside bleed and counts repeated overlap only once. PDF page dimensions use the requested physical size.

### Outside bleed

Bleed extends the left edge of the first panel, the right edge of the last panel, and the top/bottom of every panel. It is not inserted repeatedly at internal seams.

The full source artwork is scaled to the target extent including outside bleed, then clipped into panels. The app does not invent missing edge artwork or generate mirrored bleed; check that the source is suitable for this sizing method.

### Internal overlap

- **Shared:** split the overlap equally around a seam. With 40 mm overlap, the left panel extends 20 mm right of the seam and the right panel extends 20 mm left of it.
- **Left:** place the complete overlap on the left edge of the right-hand panel. The preceding panel ends at its content edge.

Overlap must be smaller than the narrowest panel. A blank Overlap field defaults to twice the bleed; enter `0` explicitly when no overlap is wanted.

With widths `1000 1000 1000`, height `2000`, bleed `10`, and Shared overlap `40`, the full target is 3020 × 2020 mm. Exported panel widths are 1030, 1040, and 1030 mm. Their sum is larger than the assembled width because seam artwork repeats.

### Overlap marks

Turn on **Panel layout → Overlap marks** to show where the neighboring panel's cut edge should land. The top line starts at the top edge and runs down halfway through the bleed. The bottom line starts at the bottom edge and runs up the same distance. For example, 10 mm of bleed gives two 5 mm lines. The switch is off on first use.

- **Shared** marks both sides of each join. With 40 mm overlap, look 40 mm in from the right edge of panel 1 and 40 mm in from the left edge of panel 2.
- **Left** marks only the receiving panel on the left. With 40 mm overlap, place the left edge of panel 2 on the marks 40 mm in from the right edge of panel 1.

Type a whole number from **0 to 100** into **Opacity (%)** or use the arrows. The default is **20%**. A lower percentage makes the line fainter. At 0% both the line and its white backing disappear. The backing uses 70% of the selected opacity so the line also shows on dark images. The preview widens very thin lines for visibility. Print a small proof to judge visibility on your material.

PDF marks are separate 0.20 mm vector strokes. TIFF and JPG marks blend into the outer bleed pixels, with length rounded to the nearest available pixel row. Marks need at least two panels, positive bleed and positive overlap. JPG compression affects blocks of eight rows. If the top or bottom mark cannot fit safely, the preview and preflight warn that marks will be skipped. Increase the bleed or DPI, or use PDF.

**PDF page size and finished size.** The full PDF page includes the bleed and any visible marks. The TrimBox identifies the finished panel. It excludes the top and bottom bleed on every panel, the left bleed on the first panel and the right bleed on the last. It keeps all material needed at internal joins. This applies with marks on or off. If your print software uses the TrimBox, check that it does not remove the same bleed twice.

Jobs, recovery files and presets remember the switch and opacity. Existing jobs open with 20% opacity if the value is missing. Saving a job with marks enabled uses job format 2. Open it with a build that supports overlap marks. Artboard Cutter 1.3.0 cannot print these marks.

## Export modes and color

| Setting | Raster | Lossless PDF |
| --- | --- | --- |
| Output | PDF, JPG, TIFF/BigTIFF | PDF only |
| Vector text/shapes | Rendered to pixels | Retained when already present in the source PDF/AI |
| DPI | Controls raster resolution | Not applicable |
| RGB/CMYK and ICC controls | Available | Disabled. TIFF, PNG and JPEG retain their embedded profiles. |
| Raster source images | Resampled to the target | Original pixels are embedded without DPI rendering or resampling |

**Lossless PDF** scales the full artwork to the entered physical dimensions, then clips it into panels. PDF/AI panels retain source vectors, page orientation, default layer visibility, page transparency groups and output intents. If you need PDF/X compliance, validate the finished panels separately.

Each exported PDF page must measure at least one point (about 0.353 mm) in both directions, including bleed and overlap. Preflight flags smaller sheets because readers can silently change their size.

**Print visibility.** Preview, Raster and the legacy command apply PDF print visibility, including explicit Print actions that enable a layer hidden on screen. Lossless PDF retains the original layer settings. Its screen view can differ from its print preview. For unsupported print rules, flatten the intended print appearance in a separate copy.

**JPEG.** Lossless PDF keeps the original compressed JPEG, honors EXIF orientation and includes the complete embedded ICC profile, even when the profile spans multiple segments. Each panel clips the full image. Anyone with the PDF can extract the original JPEG, including its metadata and areas outside the visible panel. Use Raster if you need to share only the visible crop.

**PNG.** Lossless PDF reads single-frame, top-left PNGs directly. Grayscale and RGB samples at 8 or 16 bits, straight alpha, hidden colors and compatible ICC profiles are preserved. Palette entries and lower bit depths expand to their 8-bit equivalents. Width and height fit use the pixel aspect ratio even when the file has no absolute resolution. Preview and Raster honor PNG orientation. Normalize rotated or mirrored PNGs before Lossless export.

Preview and Raster check the compressed PNG rows, checksums, transparency and palette before rendering. If a file has unused padding after its compressed pixels, the app removes that padding in memory. Your original stays unchanged. Repair any reported image or profile errors in the source application. For unusually large indexed PNGs, the palette check has a 512 MiB limit on the compressed data and on the decoded index plane.

PNG limits are 512 MiB of decoded samples, 16 MiB for the decompressed ICC profile and 16 MiB for EXIF metadata, subject to image-library limits. Use a strip-based TIFF for larger artwork. Repair invalid or incompatible profiles before native lossless export. Python callers of the legacy Lossless document wrapper should open the original TIFF or PNG by path to retain its samples.

**Large-format printing.** Native TIFF panels use physical PDF points throughout, including pages over 5,080 mm. The writer uses PDF 2.0 for those oversized pages. If a printer has a smaller maximum page size, use **Panels / Set** to split wide artwork and check the final height, bleed and overlaps before printing.

**Printable annotations and forms.** Preview, Raster, Lossless PDF and the legacy command use the same print appearances. Print-only marks are included and screen-only comments are excluded. The resulting marks are static. If an appearance is missing, needs regeneration or cannot be placed safely, including a printable link border, flatten the printable appearances in a copy of the source before exporting.

**8-bit and 16-bit TIFF and BigTIFF** files retain their original channel depth in Lossless PDF. Each panel embeds the decoded grayscale, RGB or CMYK samples and a byte-for-byte copy of the selected page's ICC profile, if present. The DPI and color conversion settings do not affect these samples. Preview and Raster output use 8-bit pixels.

**Transparency** is preserved when the TIFF has one alpha channel tagged as straight (unassociated) or premultiplied (associated). Each panel stores the original alpha values in a PDF soft mask at the original bit depth. The embedded ICC profile applies only to the color channels.

Preview and Raster honor the TIFF orientation. Native TIFF reductions average the area covered by each output pixel, applying tagged opacity once over white. Opaque BigTIFF reductions now read all contributing rows, so a large preview can take longer. The default RGB display converts embedded grayscale, RGB and CMYK profiles to sRGB.

For straight alpha, the page image contains the original color samples, including colors hidden by a zero mask. For premultiplied alpha, each panel contains two representations so that Poppler and MuPDF display the same transparency.

- The default image for viewing and printing uses straight color. The exporter rounds to the nearest sample value when dividing out opacity and keeps hidden colors at zero opacity.
- The first entry in the image's `/Alternates` array references the original, byte-exact premultiplied color samples and a mask with `/Matte`. Both representations use the same ICC profile and identical alpha values. To extract the original samples, follow the alternate's `/Image` reference. A PDF tool that extracts only the painted image will return straight color.

**File size.** For premultiplied 16-bit TIFFs, the exporter compares plain Flate compression with lossless PNG row prediction on each color stream and the alpha mask. It keeps the smaller encoding, including the space required for its PDF settings. Tiny streams use plain Flate. Both images share one ICC profile, compressed when that saves space. Smooth gradients and solid areas usually shrink more than grainy artwork.

**Speed and temporary space.** The exporter writes display colors directly into the staged PDF. For premultiplied 16-bit panels it uses up to two background workers on blocks of 32 KiB or more. Compressed streams and small alternatives share a 32 MiB buffer budget across all panels of a page. This budget excludes TIFF decoding, compression workspace and the staged PDFs.

Only original colors and alpha can spill into separate temporary files in the output folder. When a plain stream is too large to cache and wins the size comparison, the exporter rereads the page once for all such streams and checks their compressed lengths and checksums. Preflight allows for staged output and possible spill files. Re-export from the source TIFF to get the smaller PDF and the Poppler rendering fix.

Use unsigned samples and top-left orientation. Both byte orders, strips, tiles, interleaved channels and separate planes are supported. Preflight rejects untagged extra channels, multiple alpha channels and unsupported high-depth layouts to prevent silent loss of precision.

**Raster** writes the selected format. JPG creates `.jpg`, TIFF creates `.tif`, and raster PDF creates `.pdf`. Large JPG/raster-PDF panels may use a lower common effective DPI to stay within the full-frame memory limit. JPEG also has a 65,500-pixel limit on each axis. TIFF streams width-adaptive strips to retain the requested DPI and uses BigTIFF for sufficiently large outputs.

### ICC handling in Raster mode

- **Off:** no selected output-profile conversion or embedding.
- **Embed only:** attach the selected profile without changing pixel values.
- **Convert:** transform pixels into the selected output profile, then embed it.

Choose an RGB profile for RGB output or a CMYK profile for CMYK output. Supported files use `.icc` or `.icm`. JPG/TIFF embed the profile. Raster PDF uses the selected profile for both the image and the document output intent.

With ICC handling enabled, the app can read profiled, single-frame PNG and JPEG samples directly. The direct path allows up to 125 million input pixels. PNG transparency keys are resolved at the original bit depth. Native TIFF uses grayscale, RGB or CMYK samples and the selected page's matching profile. Raster output uses 8-bit samples. Resizing, flattening transparency on white, changing color models and JPEG compression can change samples.

When switching RGB to CMYK, **Embed only** uses the same default ink separation as **Off**, then attaches the selected profile. To target a printer's actual separation, use **Convert** with the profile and rendering intent supplied by the printer. PDF/AI source profiles are not fully discoverable through this workflow. The GUI reads each selected destination profile once during preflight and uses those same bytes for the whole batch.

Rendering intents are Perceptual, Relative Colorimetric, Saturation, and Absolute Colorimetric. They affect conversion, not Embed only.

## Presets and saved jobs

### Export presets

Presets store bleed, overlap and its mode, overlap marks and their opacity, DPI, color mode, export mode and format, and ICC settings. Select a preset and click **Apply** to load it. **Save** stores the current export settings under a name, and **Delete** removes that preset.

Presets do **not** change panel widths, height, output name, or output folder. The former **Layout Template** feature has been removed; use Panels / Set, Add Panel, or direct width editing instead.

### Save Job / Load Job

**Save job** waits for pending imports, then writes the queue and each artwork's settings to a versioned `.artboard-job` file. **Load job** validates source paths and the 999-panel limit per artwork before replacing an existing queue.

Saving accepts only `.artboard-job` and legacy `.artboard-job.json` filenames. The app protects queued sources, imports in progress, links to those files and internal recovery snapshots.

Job files preserve source paths, page selection, output names, dimensions, panel widths, selection state, and export settings. They do **not** embed source artwork or save the application-level output folder. Keep source files available and check the destination before exporting a loaded job.

Artboard Cutter 1.4.0 opens jobs from 1.3.0. Jobs with overlap marks enabled or an unapplied panel count on any row use file format version 2. Artboard Cutter 1.3.0 will decline to open these jobs. To save a compatible version 1 copy, turn off overlap marks on every row, even if the opacity is 0%. For each pending count, use **Set** to redistribute widths or restore the current number of widths to keep them unchanged. Save under a different name.

- After installer registration, double-click an `.artboard-job` file to launch the app and load it.
- With the standalone executable, use **Open with** or pass a job path on the command line.
- Older `.artboard-job.json` files still load through Load Job or an explicit Open With. Re-save them as `.artboard-job` for the dedicated Windows association.
- Artboard Cutter does not associate itself with every `.json` file.
- Missing artwork paths are marked **Source missing**; a saved job is not a backup of the artwork.

```powershell
.\dist\ArtboardCutter.exe "C:\Artwork Jobs\Lobby.artboard-job"
```

## Export safety and recovery

Before exporting, preflight checks dimensions and formats, output names, folder write access, existing panel files, estimated disk usage, and large-raster memory requirements. The scale and stretch warning includes outside bleed. JPEG disk warnings use a conservative allowance for detailed images. The Activity Log also shows a typical size estimate.

Preflight reopens selected artwork and checks current page sizes, including for saved and recovered queues. The app checks source identity, size, timestamps and a SHA-256 content fingerprint. Import, preflight and the final check before publication read source data in the background. These checks can take time on large files or network drives. Target dimensions stay as entered. Review the refreshed artwork before approving a change. A further change during export blocks publication. Missing sources are marked **Error**. You can choose to continue with the available files and retry missing files after restoring them.

Editing a completed row's export settings returns it to **Ready**. Unknown saved export modes and color choices are rejected before the current queue is replaced. If an export worker cannot start, the affected pending rows become **Interrupted** for retry.

Preflight blocks changes to queued source artwork, including unchecked rows and pending imports. It lists each proposed replacement and deletion before export. Review numbered files carefully because unrelated files can match the same naming pattern. The affected job stops if a planned destination appears or an approved file changes. Newly discovered extra files are left alone.

Each artwork's full panel set is written to temporary staged files first. Verification checks applicable formats, dimensions, DPI, color modes, requested profiles and unexpected blank output. Raster PDF checks compare the decoded native image samples by checksum, the pixel grid and placement on the page. TIFF verification reads every strip back and compares a checksum of all pixels with the samples sent to the writer, including any alignment marks. Lossless PDF verification checks the original compressed JPEG and its profile, or the native image streams including the original premultiplied samples and both alpha masks. Distinct wide-gamut colors can look identical on a display. Review a visual proof before printing.

During export you can inspect rows. Queue edits and export settings stay locked. Imports already in progress appear after the batch ends.

**Cancel export** stops at a safe processing boundary, including while checking staged files. Once the app starts replacing files, it finishes publishing or rolling back that panel set. Previously completed jobs remain available. Incomplete sets are discarded and unstarted jobs become **Interrupted**. **Retry / Resume** regenerates failed and interrupted jobs from the start of each file. Export stops before the worker starts if the initial recovery snapshot cannot be saved. Check unchecked rows for invalid panel counts as well as the recovery folder's write permissions.

Each window's recovery file includes its own output folder. Recovery shows the destination and preflight confirms it again. For older snapshots without a destination, choose the folder before resuming. Selected jobs are saved as **Pending** before the worker starts. Later updates run in the background. Closing an idle window clears its own snapshot. If you cancel and close during export, the app keeps the interrupted queue for the next launch. If the recovery save fails, the window stays open. If you launch a saved job with an interrupted queue available, choose **Yes** to restore the interrupted queue or **No** to open the requested job and keep recovery available for later.

The legacy `artboard_cutter.py` command renders each panel directly at the same integer pixel dimensions used by the GUI. It keeps bleed on every side of each panel and reports any reduction in effective DPI needed for the raster memory budget. It refuses to replace existing panels unless you pass `--overwrite`. With that flag, review the destination first. All panels are staged before any replacement, and a conflict stops publication of the set.

The **Activity Log** shows preflight, crop, DPI, writer, ICC, verification, and error details. **Open Logs Folder** opens persistent logs. Settings and recovery data normally live alongside them:

```text
%LOCALAPPDATA%\ArtboardCutter\settings.json
%LOCALAPPDATA%\ArtboardCutter\session-recovery-<session-id>.artboard-job.json
%LOCALAPPDATA%\ArtboardCutter\logs\
```

## Output examples

The proof below uses a 16-bit premultiplied TIFF. Three panels are assembled over white at 144 DPI. The triangles mark the joins and the strip below the image spans all 65,536 alpha values. The three PDFs retain the original color samples, alpha and ICC bytes. The numbers describe differences after a reader renders the files to 8-bit RGB. Poppler also showed the same peak edge difference on an independent opaque control at this resolution.

![Expected artwork compared with the joined MuPDF and Poppler renders](docs/screenshots/print-1.3.png)

## Troubleshooting and limitations

| Symptom | Check |
| --- | --- |
| JPG/TIFF export makes PDF | Select **Raster** first. Lossless PDF always exports PDF. |
| Hidden Illustrator layer reappears | Use v1.2.1 or newer, save the AI file, and confirm the source's saved PDF-compatible layer state. |
| Double-clicking a job does not load it | Use the current executable or install the current setup package. Legacy JSON jobs need Load Job or explicit Open With. |
| A preset appears to do nothing | Click **Apply** and inspect export settings. Dimensions and output folder intentionally stay unchanged. |
| Files cannot be dropped | Drop onto the preview or queue. Run Artboard Cutter and Explorer at the same privilege level. |
| A TIFF panel is blank or verification fails | Check the source crop and Activity Log. Review disk space and try a small proof export. |
| A very large TIFF will not load, preview, or export | Try uncompressed strips or smaller strips or tiles. Each encoded segment, decoded tile, and assembled row of tiles or compressed strips must fit within 512 MiB. Remove extra channels other than a single tagged alpha. Preview and Raster composite transparency on white. |
| Raster DPI is lower than entered | Check preflight's effective DPI. Large JPG/raster-PDF panels share a reduced safe DPI; TIFF is streamed. |
| Illustrator names are unavailable | Illustrator must already be running and free of modal/missing-link dialogs. Numbered names remain usable. |
| Check for Updates is unavailable | No hosted update manifest is configured by default. Install a new supplied build or rebuild from source. |

Production acceptance still requires checks in the intended printer/RIP, particularly for spot colors, overprint, transparency, linked assets, Illustrator-only constructs, very large TIFF/BigTIFF files, and extreme dimensions. Lossless PDF preserves source pixels or PDF content but does not promise native Illustrator editability or remove hidden source content permanently; it retains default layer visibility in PDFs.

## Development and builds

### Run from source

Use 64-bit Python 3.12 or later with a working Tk runtime. CI is configured for Python 3.13. Dependencies are pinned in `requirements.txt` and `requirements-dev.txt`.

From the repository root:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe artboard_cutter_gui_advanced.py
```

### Test

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m compileall -q artboard_cutter_gui_advanced.py src tests tools packaging_hooks
.\.venv\Scripts\python.exe -m pip check
```

The suite covers geometry, rendered panel alignment, ICC sample values and profile references, TIFF data and memory limits, layer visibility, source protection, rollback, queue behavior, and packaging. The transparency tests always run with MuPDF and also run with Poppler when `pdftoppm` is on `PATH`. GUI tests can skip when the host cannot initialize Tk or capture a desktop. The hard-link test requires permission to create a temporary hard link. See [testing notes](docs/testing.md) for manual integration checks.

### Build the standalone executable

```powershell
.\build_exe.bat
```

The build validates Tk initialization, generates icon/version resources, and packages the app with PyInstaller. Custom hooks in `packaging_hooks/` collect Tcl/Tk for Windows. Test the packaged application after building:

```powershell
$process = Start-Process .\dist\ArtboardCutter.exe -ArgumentList '--self-test' -WindowStyle Hidden -PassThru
if (-not $process.WaitForExit(60000)) {
    Stop-Process -Id $process.Id
    throw 'Packaged self-test timed out.'
}
if ($process.ExitCode -ne 0) { throw 'Packaged self-test failed.' }
```

The self-test initializes Tk/TkDND and exercises TIFF output, lossless 8-bit and 16-bit TIFF samples, straight and premultiplied 16-bit alpha, lossless row prediction, embedded ICC profile fidelity, ICC conversion, session recovery, and a rotated PDF with a hidden layer and a printable annotation. It also exercises 19 compressed TIFF fixtures, PNG transparency, fine horizontal rules, scaled vector placement and a rotated CMYK JPEG with a multi-segment profile. The Windows CI workflow tests the portable app and the installer on an ephemeral runner. Publishing is a separate step.

### Build the installer

Install Inno Setup 6. The release script looks for `ISCC.exe` on `PATH` and in the standard per-user and system installation folders.

```powershell
.\tools\build_release.ps1 -CertificateThumbprint ''
```

This rebuilds the standalone executable and compiles `installer/ArtboardCutter.iss` into `release/ArtboardCutter-1.4.0-Setup.exe`. The empty certificate argument explicitly keeps the build unsigned. If the compiler is unavailable, the release build fails. For a portable-only build, use `build_exe.bat`.

To package a separately verified executable, pass `"/DAppExePath=$absoluteExePath"` and `"/O$separateOutputDirectory"` to ISCC before the installer script. Check the input hash against the tested binary before and after compilation.

`APP_VERSION` in `src/artboard_cutter_core/version.py` is the version source. `tools/generate_version_metadata.py` generates `version_info.txt` and `installer/version.iss`. `update-manifest.example.json` is only a template; automatic update checking requires a configured HTTPS manifest URL.

Build outputs (`build/`, `dist/`, `release/`), source artwork, runtime logs, and test exports stay out of Git. Share binaries separately as release assets when publishing a release.

### Project layout

```text
artboard_cutter_gui_advanced.py   Desktop entry point and UI
src/artboard_cutter_core/         Export engine, geometry, profiles, settings, jobs
tests/                            Unit, export, and Windows GUI regressions
docs/                             Testing guide and output screenshots
assets/                           Application icon and UI icons
installer/                        Inno Setup definition and generated version
packaging_hooks/                  Tcl/Tk PyInstaller collection/runtime hooks
tools/                            Build and metadata utilities
.github/workflows/                Windows test/build automation
```

## Recent changes

### 1.4.0

- Add optional [overlap marks](#overlap-marks) at the top and bottom of the bleed, with adjustable opacity.
- Keep calculated panel widths compact while preserving precise measurements during editing and export.
- Align repeated artwork across adjoining panels, preserve complete JPEG profiles and check every encoded TIFF strip against the exported pixels.
- Identify the finished panel in the PDF TrimBox while keeping all seam overlap. Check any automatic trimming in your print workflow.

Read the [1.4.0 release notes](docs/releases/v1.4.0.md) for upgrade guidance and job compatibility.

### 1.3.0

- A preview-first editing window, keyboard shortcuts and a compact queue make it easier to set up and check panels.
- Lossless PDF preserves 16-bit TIFF and PNG channels, transparency and compatible ICC profiles. Raster export applies PDF print-layer rules and checks native image placement and samples.
- Export checks the source and destination before publishing a panel set. Interrupted batches can resume after closing the app.

Read the [1.3.0 release notes](docs/releases/v1.3.0.md) for upgrade guidance and limits.

### 1.2.4

- Export oversized TIFFs as lossless raster PDFs without DPI rendering, resampling, or color conversion.
- Open previews faster after importing oversized TIFFs by reusing the file-revision-aware fallback decision.

### 1.2.3

- Restore oversized LZW TIFF artwork in the packaged application's live preview by bundling the required decoder.

### 1.2.2

- Load and preview oversized layered TIFF artwork that exceeds PyMuPDF's image-page limit.
- Stream the saved TIFF composite through bounded strips for raster PDF/JPG/TIFF export without materializing the full source image.
- Report unsupported oversized TIFF layouts and PDF Preserve mode clearly instead of leaving the queue in a failed-probe state.

### 1.2.1

- Preserve default-hidden Illustrator/PDF layers in PDF Preserve panels.
- Load saved jobs passed to the executable by Windows Explorer.
- Save new jobs as `.artboard-job`, retain legacy JSON-job compatibility, and add installer file association.
- Supply an unsigned standalone EXE and Inno Setup installer.

### Earlier reliability and usability updates included in this branch

- Correct JPG/TIFF output formats; stream large TIFF panels with blank-output verification.
- Evenly redistribute the full artwork width when adding/setting panels.
- Keep presets separate from dimensions/output folder; remove Layout Template.
- Improve panel-count field contrast across themes and queue drop targets.
- Harden cancellation, recovery, stale imports, numeric validation, output-name collisions, and output replacement.
- Bundle Tcl/Tk explicitly and test the packaged runtime before distribution.

See the [changelog](CHANGELOG.md) for the full release history.

## License and source

Artboard Cutter is free software under **GNU AGPLv3 (AGPL-3.0-only)**, with no
warranty. See [LICENSE](LICENSE), [NOTICE](NOTICE), and
[third-party notices and source locations](THIRD_PARTY_NOTICES.md).
This license covers the program, not your imported/exported artwork.

The 1.4.0 distribution includes the exact application source and build scripts, plus
the PyMuPDF/MuPDF source distribution, in `ArtboardCutter-1.4.0-Source.zip`.
The ordinary GitHub source-code ZIP contains only this repository.
License texts for bundled components are included with the installer and in
`ArtboardCutter-1.4.0-Licenses.zip`. **About** in the application also identifies
the license, warranty disclaimer, and source location.

See [release packaging notes](docs/releasing.md) for artifact contents and checks.
