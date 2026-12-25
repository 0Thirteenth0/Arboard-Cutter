# Artboard Cutter user guide

[Downloads and sample mural](../README.md) · [Release notes](releases/v1.8.0.md) · [Troubleshooting](#troubleshooting-and-limitations)

Artboard Cutter 1.8.0 runs on Windows x64. See the [workspace guide](qt-migration.md) for illustrated instructions for Vertical, LED screen and Manual layouts. All layout measurements are in millimetres.

| Task | Reference |
| --- | --- |
| Get started | [Install or upgrade](#install-and-run) · [Quick start](#quick-start) · [Queue and preview controls](#queue-and-live-preview) |
| Plan the sheets | [Panel dimensions](#dimensions-bleed-and-overlap) · [Bleed](#outside-bleed) · [Overlap](#internal-overlap) · [Alignment marks](#overlap-marks) |
| Prepare files | [Export modes](#export-modes-and-color) · [ICC profiles](#icc-handling-in-raster-mode) · [Output examples](#output-examples) |
| Reuse your work | [Presets](#export-presets) · [Saved jobs](#save-job--load-job) · [Export safety and recovery](#export-safety-and-recovery) |
| Build the app | [Run from source](#run-from-source) · [Tests](#test) · [Portable executable](#build-the-standalone-executable) · [Installer](#build-the-installer) |

## Install and run

Choose the [installer or portable download](../README.md#download-for-windows) for your computer. Use the app, license notices and checksums from the same release. The portable filename stays the same across versions.

### Windows installer

Save any open job and close Artboard Cutter. Run `ArtboardCutter-1.8.0-Setup.exe` to install the app or upgrade an existing copy. Windows asks for administrator permission. Setup installs the program, license notices, a Start menu shortcut, an optional desktop shortcut and the `.artboard-job` file association.

Setup remembers the installation folder and desktop shortcut preference. Before sharing a new layout with someone using an earlier release, check [job compatibility](#save-job--load-job).

### Standalone executable

Extract `ArtboardCutter-1.8.0-Licenses.zip` beside `ArtboardCutter.exe` and run the executable directly. The package includes Python, Qt and the runtime dependencies. The portable app uses the same per-user settings folder as the installed app. It leaves Windows file associations unchanged. Use **Load job** to open a job with a specific portable version.

### Verify your download

Both executables are **unsigned**. Windows may display an unknown-publisher or SmartScreen warning. Follow your organization's security policy. To check that your download matches the [published release](https://github.com/0Thirteenth0/Artboard-Cutter/releases/tag/v1.8.0), open PowerShell in the download folder and run the command for the file you chose.

```powershell
Get-FileHash -Algorithm SHA256 .\ArtboardCutter-1.8.0-Setup.exe
Get-FileHash -Algorithm SHA256 .\ArtboardCutter.exe
```

Compare the result with the matching filename in [SHA256SUMS.txt](https://github.com/0Thirteenth0/Artboard-Cutter/releases/download/v1.8.0/SHA256SUMS.txt). If the values differ, discard that download and get a fresh copy from the same release.

## Quick start

1. Click **Add files** or drop artwork onto the preview or the queue.
2. Click an artboard to open **Layout** and **Output**. Each page in a multi-page document has its own artboard.
3. In **Layout**, choose **Vertical**. Set the total width and height. Use **Panels** and **Set** to divide the width evenly, or choose **Edit list** for individual widths.
4. Set **Bleed**, **Overlap**, and **Shared** or **Left** overlap mode. For printed alignment guides, enable [Overlap marks](#overlap-marks) and choose the opacity.
5. Choose **Raster PDF**, **JPG** or **TIFF** for DPI-rendered output. **Lossless PDF** keeps supported source pixels or PDF content without rerendering.
6. In Raster mode, set DPI, RGB/CMYK, and optional ICC handling.
7. Choose the **Output folder**. Select artboards on the canvas or tick their rows in the file list. Check the selected count.
8. Look for artboards with a yellow or red glow, see [Warnings](#warnings). A blue glow means still to be exported, a green one exported. Click **Export selected**. It only asks before replacing or deleting files, once for the whole batch.

A queue item named `Lobby_Wall` produces files such as `Lobby_Wall_1.tif`, `Lobby_Wall_2.tif`, and `Lobby_Wall_3.tif`.

## Queue and live preview

![Three Harbor artboards with the navigator visible and 11 panels ready to export](screenshots/shared-canvas.png)

The shared canvas displays your files together at a common physical scale. **Export selected** prints all pieces of each blue-outlined artboard. Clicking one artboard replaces the selection and opens its floating settings, the inspector, with **Layout**, **Output** and **Pieces**. An LED opening or a gap between Manual pieces still belongs to the artwork. Drag the inspector header to move it. Double-click its header to restore automatic placement. Closing the inspector keeps the export selection.

- Drag from empty canvas to select every artboard the blue box touches. **Shift-click** adds one artboard. Hold **Shift** while dragging a box to add to the selection. With **Shift** you can also start over artwork, including a seam or an LED opening. Release the mouse to confirm or press **Esc** to cancel the drag.
- **Ctrl+A** selects all artboards, including those outside the visible area. During an import it waits for the remaining files before enabling export. Press **Esc** to cancel. In a text field, **Ctrl+A** selects the text. **Ctrl-click** toggles one artboard without changing the rest.
- With several artboards selected, the settings change all of them, see [below](#settings-for-several-artboards). Drag a selected artboard to move the group. Click empty canvas or press **Esc** to clear the selection and disable export.
- Drag an artboard’s name or its artwork to move it, also while editing its layout. Seams, LED openings and Manual pieces keep their own drags, so take the name when they are in the way. With a single artboard there is nothing to arrange, and dragging the artwork moves the view. **Esc** cancels a move in progress. Moving artboards changes only their position in the workspace. Save the job to keep the arrangement.
- Double-click an artboard to bring it into view. **Ctrl+1** focuses the current one. **Ctrl+0** or a double-click on blank canvas fits all artboards. **Ctrl+Shift+A** resets manual positions and arranges the queue automatically.
- With the canvas active, press **F** to fit the selected group, or fit all if the selection is empty. **Tab** hides the tools, inspector and file strip for a larger preview. **Tab** or **Esc** returns to the workspace. **Ctrl+Enter** still exports.
- In a multi-artboard job, use the **arrow keys** on the canvas to move the selection by 1 mm, or hold **Shift** for 10 mm. A magnet button toggles edge and center snapping. Hold **Ctrl** (or **Alt**) while dragging to bypass snapping. Pink guides and the gap readout help arrange the workspace. They have no effect on print dimensions, overlap or bleed.
- The dot grid and navigator are optional. Click or drag inside the navigator to pan across a large job. Blue rectangles show the export selection. The white outline tracks your view.
- The **File list** count shows selected artboards out of the total. Press **Ctrl+J** to see the matching checkboxes. Changing a checkbox updates the canvas. Highlighting a row to preview it keeps the selection.

### The floating windows

The menu, the format, the output folder and **Export selected** are at the top. The files and the print pieces open as windows over the canvas, with the buttons at the bottom left. **Ctrl+J** also opens the files, and the **Activity log** is under **View** in the menu. Drag a window by its title to move it. **View → Put the windows back** restores their places. Press **?** for a list of all keys.

### Rulers and guides

Drag from a ruler to make a guide, and drag it back onto the ruler to remove it. Artboards snap to guides while snapping is on. **Ctrl+R** hides the rulers and **Ctrl+;** the guides. Each saved job keeps its guides on this computer. They never print.

### Sums

Boxes for sizes take sums, such as `1200*3+40`.

**Crop** prints only a part of the artwork. Right-click an artboard or its row in the file list, press **Shift+C**, or use the button at the bottom of the canvas. Drag the sides and corners of the frame, drag inside it to move it, or drag outside it to draw a new one. You can also type what to keep or cut off, in finished millimetres. **Cut white edges** sets the frame to where the artwork starts, and leaves artwork that fades to white alone. The wheel zooms, **Space** with a drag moves the view, and the arrow keys move the frame by 1 mm, or 10 mm with **Shift**. The print scale stays the same, so the finished size becomes smaller and panels keep their share of the width. The source file is never changed, vectors stay vectors in Lossless PDF, and **Change crop** and **Remove crop** in the right-click menu work on the whole artwork again. LED screen and Manual layouts have fixed pieces, so crop before switching to them.

### Settings for several artboards

While several artboards are selected, a floating settings window changes all of them at once: total width, height, bleed, overlap, where the overlap goes, overlap marks and their opacity. A box says **Varies** when the artboards differ, and they stay so until you type a value and press **Enter** or leave the box. Changing only the width leaves the height as it is, and the other way around, unless the chain between them is on, see [Keep proportions](#keep-proportions). Warnings of the selected artboards are listed at the bottom, and a switch there works for all of them. The **Bleed & overlap** switch works on all of them, and in the middle it means that some are on and some are off. The **Overlap marks** switch does the same. The opacity slider changes the artboards when you let go of it. One **Ctrl+Z** takes a change back on every artboard. Click a single artboard for its own settings.

**Batch size**, at the bottom of the canvas, sets one finished size, bleed, overlap and overlap marks for the selected artboards, or for all of them when fewer than two are selected. The width and height exclude bleed. A box says **Varies** when the artboards differ, and each keeps its own value until you set one. Changing one side leaves the other as it is, unless the chain between them is on. The **Bleed & overlap** switch turns both on or off for every ticked artboard. Their boxes show while it is on, and each artboard remembers its values while it is off. An empty overlap is twice the bleed. A switch in the middle means that some are on and some are off. They stay so until you click it. If most artboards share a size, the window names the ones that differ, and a button beside them sets that size. The list shows the new size, bleed, overlap and marks, and how much each artwork would stretch. Untick what should stay as it is. Panels keep their share of the width. LED screen and Manual layouts keep their size but take the bleed and overlap. One **Ctrl+Z** takes back the batch, except on artboards you edited since.

The format picker at the top applies your choice to every selected artboard. **Mixed formats** preserves the existing settings until you choose a format. For example, you can export a PDF and a TIFF together. Use the inspector’s **Output** tab to edit just the named artwork.

Use **Ctrl+O** to add files, **Ctrl+S** to save a job, **Ctrl+0** to fit the preview and **Ctrl+Enter** to export. **Ctrl+I** hides or shows the inspector. In the queue, **Space** toggles the focused row or group. The **More** menu contains batch actions.

When you drag a window edge, the studio groups small size changes and fits the controls to the final size. Large changes such as maximizing take effect immediately. On reopening, the app checks that its saved position fits an available desktop. This includes monitors to the left of or above the primary display.

Use the inspector scroll bar to reach settings on smaller screens.

### Queue actions

- **Add files** accepts `.pdf`, PDF-compatible `.ai`, `.jpg`, `.jpeg`, `.png`, `.tif`, and `.tiff`.
- Click a row to load its independent settings and preview. Tick its checkbox to include it in an export.
- **Select all** and **None** control the whole batch. In **More**, add or exclude highlighted rows to adjust the selection.
- Double-click an artwork name to change the output filename base. Names must be valid Windows filenames and unique across the planned outputs.
- **Remove** or **Del** removes selected rows. On the canvas, **Del** removes the artboards with a blue outline. In Manual, click a piece of the open artboard first to remove just that piece. Your files stay on disk, and **Ctrl+Z** brings back what you removed. **Clear** empties the queue, including pending imports.
- **Get Names** reads artboard names from a running Adobe Illustrator session. Names follow the original page numbers even after queue rows are removed or reordered. An already-open document stays open. If the app cannot identify a document safely, it keeps the current names or leaves the document open.

Import, preview rendering, and export use background workers. Preview images are resolution-limited for display. They do not represent the export DPI.

### Preview controls

![Full layout with three panels, the print queue and overlap mark controls](screenshots/studio-qt.png)

- **Fit** shows a single artwork. **Fit all** shows the full queue.
- **+ / -** changes zoom around the center. The mouse wheel zooms around the pointer. Middle-drag or hold **Space** on the canvas and drag to pan, even over a seam. On touchpads that send pixel scrolling, two fingers pan and **Ctrl** with scrolling zooms. **Trackpad momentum** under **View** in the menu adds a short glide on devices that report the end of a scroll.
- Previews sharpen when movement stops. Collapse **Bleed & overlap** or **Export format** to shorten the inspector without changing the settings.
- Drag an internal seam to adjust the two neighboring widths while keeping their total unchanged.
- In Vertical, use **+** and **−** beside the count to change the number of equal panels.
- **Panels / Set** evenly divides the full current content width into the requested count. In the count field, Enter applies Set. Each row remembers an unapplied count when you switch rows, import another file or reopen a saved job. Export, Ctrl+Enter and Retry / Resume check all affected rows and return you to any count that still needs attention. To keep unequal widths, restore the count to match them.

Changing the panel count replaces any unequal widths. The tooltip of the artwork name at the bottom left shows both scale percentages when they differ. A typed size is meant, so nothing warns about it.

### Keep proportions

The chain between **Total width** and **Height** works as in Illustrator. Off, each side has its own size. On, typing one side changes the other so that the artwork isn't stretched any further. The artwork covers the bleed too, so with bleed on, the finished size may not double exactly when you double one side. The chain covers one artboard and several selected ones, which each keep their own shape. LED screen and Manual layouts keep their size. **Batch size** has its own way: leave one side empty.

### Warnings

Every artboard has a glow. Blue is still to be exported. Green was exported, and turns blue again when you change it. A warning is yellow, or red when it is serious, also after an export, until it is fixed or dismissed.

Yellow and red glows slowly breathe, a brighter stretch of the glow travels around the blue and green artboards at an even speed, and slower and dimmer around those that aren't selected, and an artboard that you move leaves a trail in its color. All of this stands still during an export, behind other programs and when Windows' **Animation effects** are off. With very many artboards those that aren't selected take turns or stand still, so that the program stays fast. Turn it off with **Glow effects** in the menu.

An artboard with a warning has a yellow glow, and a red one when it is serious. Click it and open the **Warnings** tab to see what is wrong. **Dismiss** removes a warning that doesn't matter, and its glow. **Bring back** below the list shows the dismissed ones again. Dismissed warnings are saved with the job. They come back when it gets worse, such as a blurry picture that is made much larger, or when the file changes or an export fails again. **Fix first** marks what keeps the artboard from being exported, so it can't be dismissed.

- Yellow: a picture below 72 dpi at the printed size, a file that was saved again after it was added, overlap marks that don't fit in the bleed, a PDF page over 5,080 mm, and a DPI that will be reduced.
- Red: a picture below 36 dpi, panels that lose their overlap to pixel rounding, a failed export, a missing or unreadable file, and settings that can't be exported.

Pictures are checked when an artboard is first drawn on the canvas, and again when it is exported.

## Dimensions, bleed, and overlap

All production dimensions use **millimetres**.

In **Vertical**, enter a finished width for each panel or paste a list separated by spaces or commas into **Edit list**. **Total width** scales existing widths proportionally. **Height** sets the finished height. The reset arrow restores the original dimensions.

For example, `600 400` totals 1000 mm. Setting **Panels** to `4` produces `250 250 250 250`. The **+** and **−** buttons also redistribute the full width.

The Widths field and Activity log show calculated widths to three decimal places and drop trailing zeros. Import, Reset size, preview, saved jobs and export keep the full precision. For example, splitting 1000 mm into thirds shows `333.333 333.333 333.333` and keeps the total at 1000 mm. Copying whole widths retains their exact values. Pasting replaces the selected measurements even when the rounded labels look the same. Use Ctrl+Z or Ctrl+Y to undo or redo text edits in the active width field.

TIFF and JPG round the positions of panel edges on one pixel grid across the artwork. Equal panels can differ by one pixel so that the length stays accurate across a long run. At 150 DPI, 100 panels of 50 mm with no bleed or overlap span 29,528 pixels, or 5,000.075 mm. Preflight reports the assembled width including outside bleed and counts repeated overlap only once. PDF page dimensions use the requested physical size.

### Turning bleed and overlap off

The switch beside **Bleed & overlap** turns bleed, overlap and overlap marks off together for the current artwork. Its panels print at their finished size, and the full source artwork is scaled to that size. The values you typed stay with the artwork, so switching it on again brings them back, also in a saved job, a preset or after a restart. New artwork starts with the switch as it is on the current artwork, like the other settings.

While it is off, **Bleed and overlap off** shows on the canvas, and the check before exporting lists the artboards it applies to. A job that contains one is saved in version 4, which needs Artboard Cutter 1.8.0 or later.

### Outside bleed

In Vertical mode, bleed extends the left edge of the first panel, the right edge of the last panel, and the top and bottom of every panel.

For LED and Manual layouts, a join anywhere along a side makes the entire side use the overlap setting. Only sides with no joins get bleed. For example, 40 mm Shared overlap and 10 mm bleed give each side panel 20 mm of continuous artwork past the opening. This rule also applies when the overlap is smaller than the bleed or set to zero. The opening itself produces no sheet. Alignment marks stay in the outside bleed.

The full source artwork is scaled to the target extent including outside bleed, then clipped into panels. The app does not invent missing edge artwork or generate mirrored bleed. Check that the source is suitable for this sizing method.

### Internal overlap

- **Shared** splits the overlap equally around a seam. With 40 mm overlap, the left panel extends 20 mm right of the seam and the right panel extends 20 mm left of it.
- **Left** places the complete overlap on the left edge of the right-hand panel. The preceding panel ends at its content edge.

Overlap must be smaller than the narrowest panel. A blank Overlap field defaults to twice the bleed. Enter `0` explicitly when no overlap is wanted.

With widths `1000 1000 1000`, height `2000`, bleed `10`, and Shared overlap `40`, the full target is 3020 × 2020 mm. Exported panel widths are 1030, 1040, and 1030 mm. Their sum is larger than the assembled width because seam artwork repeats.

### Overlap marks

![Shared overlap at the second seam in the Harbor sample](screenshots/overlap-1.4.png)

Enable **Layout → Overlap marks** to show where a neighboring panel's cut edge should land. A mark runs inward from the edge through half of the outside bleed. For example, 10 mm of bleed gives a 5 mm mark. Marks never go in the bleed facing an LED opening or an internal gap. See the [rules for horizontal and partial joins](qt-migration.md#led-screens-and-manual-panels).

- **Shared** marks both sides of each join. With 40 mm overlap, look 40 mm in from the right edge of panel 1 and 40 mm in from the left edge of panel 2.
- **Left** marks only the receiving panel on the left. With 40 mm overlap, place the left edge of panel 2 on the marks 40 mm in from the right edge of panel 1.

Type a whole number from **0 to 100** into **Opacity (%)** or use the arrows. The default is **20%**. A lower percentage makes the line fainter. At 0% both the line and its white backing disappear. The backing uses 70% of the selected opacity so the line also shows on dark images. The preview widens very thin lines for visibility. Print a small proof to judge visibility on your material.

PDF marks are separate 0.20 mm vector strokes. TIFF and JPG marks blend into the outer bleed pixels, with length rounded to the nearest available pixel row. Marks need at least two panels, positive bleed and positive overlap. JPG compression affects blocks of eight rows. If the top or bottom mark cannot fit safely, the preview and the Warnings tab say that marks will be skipped. Increase the bleed or DPI, or use PDF.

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

### Color mode of the artwork

**Artwork color**, at the top of the settings panel, shows what the current page is made of: CMYK, RGB, Gray, or a mix such as **CMYK + RGB**. Black text beside another mode doesn't count as a mix. **spot** means the page uses named colors, such as cut lines. Point at it to read their names. Swatches that nothing uses and hidden layers are left out. This is the source file, not the **Color** chosen for raster export.

## Presets and saved jobs

### Export presets

Presets store bleed, overlap and its mode, whether both are switched on, overlap marks and their opacity, DPI, color mode, export mode and format, and ICC settings. Select a preset and click **Apply** to load it. **Save** stores the current export settings under a name, and **Delete** removes that preset.

Presets do **not** change panel widths, height, output name, or output folder. Use **Panels / Set**, **+ Panel**, or direct width editing to change the layout.

### Save Job / Load Job

**Save job** waits for pending imports, then writes the queue and each artwork's settings to a versioned `.artboard-job` file. **Load job** validates source paths and the 999-panel limit per artwork before replacing an existing queue.

- In the shared-canvas build, **Shift+S**, **Ctrl+S** and **Save job** update the file named in the title bar. A new or recovered job prompts for a filename in the output folder. While editing text, **Shift+S** types a capital S.
- **Ctrl+Shift+S** or **Save As** in the menu opens the output folder and lets you choose another name or location. The new file becomes the active job only after the save succeeds.
- Closing a new, recovered or edited job prompts you to save. **Save** updates the open job or asks for a filename for a new or recovered job. **Don't Save** closes without writing to the job file. **Cancel** or **Esc** keeps the window open. If a save fails or you cancel the filename dialog, you can keep working.
- Artboard selection, position, layout, output settings and the output folder count as job changes. Zooming, panning and viewing guides do not. If you stop an export to close the app, the separate recovery copy remains available on the next launch.
- If another window changes the job file, use **Save As** to keep your edits separately. Cancelling leaves the original save destination in place.

Saving accepts only `.artboard-job` and legacy `.artboard-job.json` filenames. The app protects queued sources, imports in progress, links to those files and internal recovery snapshots.

**Save job** and **Save As** remember the output folder shown at the top. You can keep the job file in one folder and print to another. To change a job’s destination, choose the folder and save the job again. If you clear the folder before saving, the app asks you to choose one before exporting.

Older jobs without a saved destination open with the folder containing the job file. For example, opening `Print/Artwork.artboard-job` selects `Print`. Opening a job creates no output files or folders. Check the output folder at the top before exporting, especially after copying a job to another computer. Older app versions ignore the new folder setting.

Job files preserve source paths, page selection, output names, dimensions, panel widths, selection state and export settings. Keep the original artwork available because the job only links to it.

Artboard Cutter 1.8.0 opens older jobs. LED screen and Manual layouts use format 3 and require 1.5.0. Keep an older copy before saving these layouts. Jobs with a crop, or with bleed and overlap switched off, use format 4 and require 1.8.0. Vertical jobs with overlap marks or an unapplied panel count use format 2 and open in 1.4.0. For a 1.3.0-compatible format 1 copy, use Vertical on every row, disable marks and clear pending counts. Save under another name.

- After installer registration, double-click an `.artboard-job` file to launch the app and load it.
- With the standalone executable, use **Open with** or pass a job path on the command line.
- Older `.artboard-job.json` files still load through Load Job or an explicit Open With. Re-save them as `.artboard-job` for the dedicated Windows association.
- Artboard Cutter does not associate itself with every `.json` file.
- Missing artwork paths are marked **Source missing**. A saved job is not a backup of the artwork.

```powershell
.\dist\ArtboardCutter.exe "C:\Artwork Jobs\Lobby.artboard-job"
```

## Export safety and recovery

Before exporting, preflight checks dimensions and formats, output names, folder write access, existing panel files, estimated disk usage, and large-raster memory requirements. JPEG disk warnings use a conservative allowance for detailed images. The Activity Log also shows a typical size estimate.

Preflight reopens selected artwork and checks current page sizes, including for saved and recovered queues. The app checks source identity, size, timestamps and a SHA-256 content fingerprint. Import, preflight and the final check before publication read source data in the background. These checks can take time on large files or network drives. Target dimensions stay as entered. Changed artwork is exported as it is now, and the final message says so. A further change during export blocks publication. Missing sources are marked **Error**. The other files are exported, and **Retry / Resume** exports the missing ones once they are back.

Editing a completed row's export settings returns it to **Ready**. Unknown saved export modes and color choices are rejected before the current queue is replaced. If an export worker cannot start, the affected pending rows become **Interrupted** for retry.

Preflight blocks changes to queued source artwork, including unchecked rows and pending imports. It asks once about all files that would be replaced or deleted. The Activity log has the full list. Review numbered files carefully because unrelated files can match the same naming pattern. The affected job stops if a planned destination appears or an approved file changes. Newly discovered extra files are left alone.

Each artwork's full panel set is written to temporary staged files first. Verification checks applicable formats, dimensions, DPI, color modes, requested profiles and unexpected blank output. Raster PDF checks compare the decoded native image samples by checksum, the pixel grid and placement on the page. TIFF verification reads every strip back and compares a checksum of all pixels with the samples sent to the writer, including any alignment marks. Lossless PDF verification checks the original compressed JPEG and its profile, or the native image streams including the original premultiplied samples and both alpha masks. Distinct wide-gamut colors can look identical on a display. Review a visual proof before printing.

During export you can inspect rows. Queue edits and export settings stay locked. Imports already in progress appear after the batch ends.

**Cancel export** stops at a safe processing boundary, including while checking staged files. Once the app starts replacing files, it finishes publishing or rolling back that panel set. Previously completed jobs remain available. Incomplete sets are discarded and unstarted jobs become **Interrupted**. **Retry / Resume** regenerates failed and interrupted jobs from the start of each file. Export stops before the worker starts if the initial recovery snapshot cannot be saved. Check unchecked rows for invalid panel counts as well as the recovery folder's write permissions.

Each window's recovery file includes its own output folder. Recovery shows the destination, and it is shown at the top of the window. For older snapshots without a destination, choose the folder before resuming. Selected jobs are saved as **Pending** before the worker starts. Later updates run in the background. Closing an idle window clears its own snapshot. If you cancel and close during export, the app keeps the interrupted queue for the next launch. If the recovery save fails, the window stays open. If you launch a saved job with an interrupted queue available, choose **Yes** to restore the interrupted queue or **No** to open the requested job and keep recovery available for later.

The legacy `artboard_cutter.py` command renders each panel directly at the same integer pixel dimensions used by the GUI. It keeps bleed on every side of each panel and reports any reduction in effective DPI needed for the raster memory budget. It refuses to replace existing panels unless you pass `--overwrite`. With that flag, review the destination first. All panels are staged before any replacement, and a conflict stops publication of the set.

The **Activity Log** shows preflight, crop, DPI, writer, ICC, verification, and error details. **Open Logs Folder** opens persistent logs. Settings and recovery data normally live alongside them.

```text
%LOCALAPPDATA%\ArtboardCutter\settings.json
%LOCALAPPDATA%\ArtboardCutter\session-recovery-<session-id>.artboard-job.json
%LOCALAPPDATA%\ArtboardCutter\logs\
```

## Output examples

This reference proof from the 1.3.0 release uses a 16-bit premultiplied TIFF. Three panels are assembled over white at 144 DPI. The triangles mark the joins and the strip below the image spans all 65,536 alpha values. The three PDFs retain the original color samples, alpha and ICC bytes. The numbers describe differences after a reader renders the files to 8-bit RGB. Poppler also showed the same peak edge difference on an independent opaque control at this resolution.

![Expected artwork compared with the joined MuPDF and Poppler renders](screenshots/print-1.3.png)

## Troubleshooting and limitations

| Symptom | Check |
| --- | --- |
| JPG/TIFF export makes PDF | Choose JPG or TIFF in the format menu beside Export. |
| Hidden Illustrator layer reappears | Use v1.2.1 or newer, save the AI file, and confirm the source's saved PDF-compatible layer state. |
| Double-clicking a job does not load it | Use the current executable or install the current setup package. Legacy JSON jobs need Load Job or explicit Open With. |
| A preset appears to do nothing | Click **Apply** and inspect export settings. Dimensions and output folder intentionally stay unchanged. |
| Files cannot be dropped | Drop onto the preview or queue. Run Artboard Cutter and Explorer at the same privilege level. |
| A TIFF panel is blank or verification fails | Check the source crop and Activity Log. Review disk space and try a small proof export. |
| A very large TIFF will not load, preview, or export | Try uncompressed strips or smaller strips or tiles. Each encoded segment, decoded tile, and assembled row of tiles or compressed strips must fit within 512 MiB. Remove extra channels other than a single tagged alpha. Preview and Raster composite transparency on white. |
| Raster DPI is lower than entered | Check preflight's effective DPI. Large JPG/raster-PDF panels share a reduced safe DPI. TIFF is streamed. |
| Illustrator names are unavailable | Illustrator must already be running and free of modal/missing-link dialogs. Numbered names remain usable. |
| Check for Updates is unavailable | No hosted update manifest is configured by default. Install a new supplied build or rebuild from source. |

Production acceptance still requires checks in the intended printer/RIP, particularly for spot colors, overprint, transparency, linked assets, Illustrator-only constructs, very large TIFF/BigTIFF files, and extreme dimensions. Lossless PDF preserves source pixels or PDF content but does not promise native Illustrator editability or remove hidden source content permanently. It retains default layer visibility in PDFs.

## Development and builds

### Run from source

The development desktop uses PySide6. CI uses 64-bit Python 3.13. Install `requirements.txt` for the app or `requirements-dev.txt` for the full test and build tools. Only the v1.4.0 comparison window requires Python's optional Tcl/Tk components.

Open PowerShell in the repository root.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe artboard_cutter_gui_advanced.py
```

### Test

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m compileall -q artboard_cutter.py artboard_cutter_gui_advanced.py src tests tools
.\.venv\Scripts\python.exe -m pip check
```

The suite covers geometry, rendered panel alignment, ICC sample values and profile references, TIFF data and memory limits, layer visibility, source protection, rollback, queue behavior, and packaging. The transparency tests always run with MuPDF and also run with Poppler when `pdftoppm` is on `PATH`. GUI tests can skip when the host cannot initialize Tk or capture a desktop. The hard-link test requires permission to create a temporary hard link. See [testing notes](testing.md) for manual integration checks.

### Build the standalone executable

```powershell
.\build_exe.bat
```

The build checks Qt initialization, generates icons, version resources and license notices, then packages the app with PyInstaller. Test the portable executable after building.

```powershell
$process = Start-Process .\dist\ArtboardCutter.exe -ArgumentList '--self-test' -WindowStyle Hidden -PassThru
if (-not $process.WaitForExit(60000)) {
    Stop-Process -Id $process.Id
    throw 'Packaged self-test timed out.'
}
if ($process.ExitCode -ne 0) { throw 'Packaged self-test failed.' }
```

The self-test opens the Qt workspace in temporary settings, exports the three-panel Harbor sample through the normal worker pipeline and checks the resulting page sizes. It also checks session recovery, 19 compressed TIFF fixtures, 8-bit and 16-bit image samples, straight and premultiplied transparency, row prediction, ICC preservation and conversion, PNG transparency, rotated layers and annotations, fine rules, scaled vectors and a rotated CMYK JPEG with a multi-segment profile. The Windows CI workflow tests the portable app and the installer on an ephemeral runner. Publishing is a separate step.

### Build the installer

Install Inno Setup 6. The release script looks for `ISCC.exe` on `PATH` and in the standard per-user and system installation folders.

```powershell
.\tools\build_release.ps1 -CertificateThumbprint ''
```

This rebuilds the standalone executable and compiles `installer/ArtboardCutter.iss` into `release/ArtboardCutter-<version>-Setup.exe`. The empty certificate argument keeps the build unsigned. For a portable-only build, use `build_exe.bat`.

To package a separately verified executable, pass `"/DAppExePath=$absoluteExePath"` and `"/O$separateOutputDirectory"` to ISCC before the installer script. Check the input hash against the tested binary before and after compilation.

`tools/generate_version_metadata.py` reads `APP_VERSION` from `src/artboard_cutter_core/version.py` and writes `installer/version_info.txt` for PyInstaller and `installer/version.iss` for Inno Setup.

Automatic update checking requires a configured HTTPS manifest URL. Use [`docs/update-manifest.example.json`](update-manifest.example.json) as a template.

Build outputs (`build/`, `dist/`, `release/`), source artwork, runtime logs, and test exports stay out of Git. Share binaries separately as release assets when publishing a release.

### Project layout

```text
artboard_cutter_gui_advanced.py   Desktop entry point
src/artboard_cutter_desk/         The window: big canvas, floating settings, look and icons
src/artboard_cutter_ui/           Shared PySide6 workspace and background tasks
src/artboard_cutter_core/         Export engine, geometry, profiles, settings, jobs
tests/                            Unit, export, and Windows GUI regressions
docs/                             Testing guide and output screenshots
assets/                           Application icon and UI icons
installer/                        Inno Setup definition and generated version
tools/                            Build and metadata utilities
.github/workflows/                Windows test/build automation
```
