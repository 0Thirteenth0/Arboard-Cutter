# Artboard Cutter · Qt workspace

Artboard Cutter uses PySide6 for the desktop. It opens version 1 and 2 jobs and saves LED and Manual layouts in version 3. See [Windows downloads](../README.md#download-for-windows) and the [print settings and color guide](guide.md#export-modes-and-color).

![Artboard Cutter with the Harbor sample open in Soft Blue, three equal panels, 10 mm bleed, 40 mm Shared overlap and 20% marks](screenshots/studio-qt.png)

## Find your way around

Click the canvas and press **F** to frame the selection or **Tab** to hide the tools. Hold **Space** and drag to pan. Use the navigator to find other artboards, or double-click blank space to see the whole job. See the [workspace guide](guide.md) for snapping, nudging and touchpad controls.

- **Layout** holds the three cutting modes, dimensions, bleed, overlap and marks. The rulers measure from the top left of the finished artwork. **Guides** hides the rulers and editing overlays without changing the export. The dark workspace stays the same when you switch between light and dark controls in **Appearance**.
- **Print pieces** shows crops from the current artwork, in export order. The dimensions include bleed and overlap. Click a thumbnail to highlight its location. In Manual, selecting a piece also selects its row in the panel list. Scroll across the strip for more pieces or use the arrow keys, Home and End. Thumbnails show placement and size. Check the exported file for color and fine marks.
- **File list** controls which jobs will print. **Activity log** records progress and verification. Click the active tab to collapse the strip.
- **Export selected** prints all blue-outlined artboards. Click one to select it alone, Shift-click or Shift-drag to add more, or Ctrl-click to toggle one. The file-list checkboxes show the same selection.
- **Output** contains the current artwork’s format, resolution, color choices and saved presets. The picker beside **Export selected** changes every selected artboard. **Mixed formats** keeps the individual settings until you choose a new format.

![Dark Pro with the Output tab, TIFF settings and the selected upper middle piece](screenshots/output-qt.png)

## Try a print job

1. Choose **Open sample** on the empty canvas or **Open Harbor sample** in the settings menu. The supplied PDF is ready to export. To work with your own artwork, use **Add files** or drop PDF, PDF-compatible Illustrator, TIFF, PNG or JPEG files onto the window.
2. Click an artboard to edit it. Use **Ctrl+J** to see all files and check the rows to print. Checking a parent includes its pages. Double-click a name or press **F2** to rename the output. **More** includes selection commands, queue expansion and Illustrator name lookup. Name lookup needs an open Illustrator session.
3. Edit individual widths or choose **Edit list**. Use spaces or commas in the list. **Set** or **Enter** in the panel count field splits the current total evenly. A typed count stays pending until applied. **Total width** scales the existing proportions. Dragging a seam changes just its two neighbors. The reset arrow restores the original size.
4. Enter bleed and overlap in millimetres. **Shared** marks both sides of a join. **Left** marks only the panel on the left. The top and bottom marks start at the outside edges and extend halfway through the bleed. Set opacity from 0% to 100%. **Guides** affects the preview only.
5. Choose **Lossless PDF** to retain supported vector and image data. **Raster PDF**, **TIFF** and **JPG** expose DPI, RGB or CMYK output, ICC handling, profile selection and rendering intent. Presets store reusable print settings. A saved job also stores dimensions, output names and checked rows. Keep the source files with the job.
6. Click the folder icon at the bottom left or paste a path beside it. Review the destination, panel count, stretch warnings and any file replacements before confirming. Existing files and extra numbered panels require approval. Review **Activity log** for the verification details.

The sample produces `Harbor_1.pdf`, `Harbor_2.pdf` and `Harbor_3.pdf`. They measure 1,030 × 1,520 mm, 1,040 × 1,520 mm and 1,030 × 1,520 mm respectively. The assembled mural is 3,000 × 1,500 mm after trimming. See the [three published panel proofs](../README.md#try-a-three-panel-mural).

**Cancel export** stops safely. **Retry / Resume** selects unfinished jobs and leaves completed jobs alone. Closing during export offers cancellation and recovery on the next launch. Each saved job remembers its own output folder. Older jobs open in the folder containing the job file. Restoring an interrupted queue restores its recorded destination, or asks for one if the old recovery has none.

Large jobs can start a second Artboard Cutter process. It handles expensive PDF drawing, previews and print verification. It closes when you empty the queue, exit the app or leave the background worker idle for a minute. The next large job starts it again. If the renderer stops unexpectedly, check the destination before retrying. The app will ask for approval before replacing any existing panels.

On Windows the installed and portable applications share settings in `%LOCALAPPDATA%\ArtboardCutter`. The portable app copies the sample to a versioned `Examples` subfolder when first opened, so its source path survives a restart.

## LED screens and manual panels

Set the finished width and height in **Vertical** first. The artwork stays at that size in the other two modes. A piece's width and height crop the image at its existing scale. All X and Y values measure from the top left of the finished artwork, inside the outside bleed.

### LED screen

Choose **LED screen** to start with a centered opening. Enter the screen width and height, then set X and Y or choose **Center**. You can also move the shaded box, drag its edges or corners, or draw a new rectangle starting outside the opening. Leave space for a printable piece on each side.

![Harbor in LED mode with the screen area omitted and four printed surround pieces](screenshots/led-qt.png)

The Harbor example has a 1,500 × 750 mm opening at X 750 and Y 375. With 10 mm bleed and 40 mm Shared overlap, it exports these four sheets in order.

| Output | Piece | Finished size | Sheet with allowances |
| --- | --- | --- | --- |
| Harbor_1.pdf | 1 · Left | 750 × 1,500 mm | 780 × 1,520 mm |
| Harbor_2.pdf | 2-1 · Top | 1,500 × 375 mm | 1,540 × 395 mm |
| Harbor_3.pdf | 2-2 · Bottom | 1,500 × 375 mm | 1,540 × 395 mm |
| Harbor_4.pdf | 3 · Right | 750 × 1,500 mm | 780 × 1,520 mm |

There is no center sheet. The left and right pieces each have a continuous 20 mm overlap strip along their entire inside edge. The upper and lower pieces have 10 mm bleed along their edges facing the screen. Every rectangular sheet includes the original artwork through its full margins. The PDF TrimBox encloses the finished piece and seam allowances.

### Manual

Start from the current vertical panels or convert the LED surround by choosing **Manual**. Select a piece in the preview or the scrollable **Panels** list. Expand a parent to see its rows. Only the individual pieces export. The file numbers follow list order, including when you move a piece.

![Manual mode with the middle panel expanded into its upper and lower pieces](screenshots/manual-qt.png)

- **+ Panel** splits an undivided panel into two columns. **Split into rows** divides the selected piece horizontally. Choose or type the number of rows. You can split a row again, up to 999 printable pieces per artwork.
- **Remove** leaves a gap. Draw in an empty region to add another piece. Drag inside a piece to move it or drag its edges to resize. Near edges snap into alignment. Dragging a full shared divider resizes the matching neighbor. Hold **Ctrl** (or **Alt**) to bypass snapping and move just one edge. Pieces can touch or leave gaps, but their finished areas cannot intersect.
- To keep a corner or midpoint fixed when entering dimensions, select one of the nine **Reference point** squares. For example, select bottom right and change height from 3,800 to 2,400 mm. The top moves down by 1,400 mm while the bottom and artwork size stay fixed.
- Middle-drag to pan and use the wheel to zoom. Turn **Guides** on to edit on the canvas. **Ctrl+Z** reverses a mode change, resize, split, removal or completed drag.

### Bleed, overlap and saving

In LED and Manual modes, any length of contact makes the entire side use **Overlap**. Touching at just a corner does not count. Only a side with no joints uses **Bleed**. **Shared** adds half the overlap to each neighbor. **Left** extends the right piece to the left at a vertical seam and the lower piece upward at a horizontal seam. The opposite side ends at the seam along its full length. The activity log maps panel labels to output numbers.

**Overlap marks use only the outside bleed of the full artwork.** Vertical joins can receive marks at the top or bottom perimeter, horizontal joins at the left or right perimeter. A join that reaches just one outside edge gets a mark only at that end. A fully inset join gets none. Extending artwork past an opening or a gap adds no marks.

With Harbor's 10 mm bleed, each mark runs 5 mm inward from the outside edge. In Shared mode the two side pieces get marks at the top and bottom. The upper middle piece gets two marks at the top, and the lower middle piece gets two at the bottom. Converting this layout to Manual keeps the same placement. For TIFF and JPG, the preview and exporter skip any mark that cannot fit safely on the pixel grid. If the status bar reports skipped marks, increase bleed or DPI, or use PDF. In Left mode only the receiving piece gets marks, on the left of a vertical join or above a horizontal join.

Save the job before sharing or switching layouts. Jobs containing an LED or Manual layout use version 3 and require this desktop build. Vertical-only jobs retain version 1 or 2 compatibility. Any job with bleed and overlap switched off uses version 4. Export presets contain print settings, while saved jobs retain the opening, crop positions and reference points.

## Controls

| Action | Shortcut |
| --- | --- |
| Add artwork, load a job | Ctrl+O, Ctrl+L |
| Save the current job or name a new one | Shift+S or Ctrl+S |
| Save As in the output folder | Ctrl+Shift+S |
| Check the focused queue item or group | Space |
| Select all artboards in the shared canvas | Ctrl+A |
| Clear the canvas selection or cancel a drag | Esc |
| Fit, zoom or pan | Ctrl+0, wheel, middle-drag on artwork |
| Toggle guides, inspector, file queue | Ctrl+G, Ctrl+I, Ctrl+J |
| Remove the selected artboards or piece | Del |
| Undo or redo a layout change or removal | Ctrl+Z, Ctrl+Y |
| Set size, bleed and overlap for many artboards | Select them and use the floating settings, or **Batch size** above the canvas |
| Edit the output path | Alt+D |
| Start preflight for selected artboards | Ctrl+Enter or Ctrl+E |
| Open shortcuts | F1 |

On short screens, open **File list** (labelled **Queue** in compact windows) to use the list in place of the canvas. Close it to return to the preview. The inspector scrolls independently, and the export bar stays visible.

## Windows measurements

These historical migration benchmarks predate the print-piece strip and ruler update. They cover conventional vertical panel jobs.

Measured on 20 December 2026 with Python 3.14.6, Tk 8.6.15 and Qt 6.12.1 on the same Windows 11 computer. The baseline uses the original [v1.4.0 source and engine](https://github.com/0Thirteenth0/Artboard-Cutter/commit/92397d343c31265800a18f22df665187a1e260c9). The Qt candidate uses the same image and PDF library versions. Each desktop ran in a separate process with isolated preferences.

### Loaded queues

Each row below gives **median / 95th percentile in milliseconds** with a 1,300 × 865 window. Lower is faster. All jobs were checked, with the queue open and a three-panel preview visible.

| Interaction | 100 jobs · v1.4.0 | 100 jobs · Qt | 1,000 jobs · v1.4.0 | 1,000 jobs · Qt |
| --- | ---: | ---: | ---: | ---: |
| Resize | 328.18 / 341.84 | 11.63 / 16.23 | 327.08 / 365.83 | 10.45 / 15.32 |
| Zoom | 3.82 / 8.81 | 0.79 / 1.49 | 4.11 / 8.60 | 0.82 / 1.55 |
| Edit height | 14.08 / 16.43 | 1.74 / 3.67 | 12.37 / 19.52 | 1.75 / 3.36 |
| Drag a seam | 6.14 / 10.55 | 1.23 / 2.16 | 5.11 / 10.07 | 1.17 / 1.97 |
| Switch between first and last jobs | 56.59 / 62.46 | 20.27 / 22.56 | 56.60 / 60.25 | 20.24 / 22.44 |
| Check or uncheck the entire queue | 4.29 / 10.21 | 0.83 / 2.21 | 15.89 / 21.09 | 1.69 / 4.32 |

A half-second resize sweep requested 30 successive sizes. Across both window sizes and both queue lengths, Qt displayed all 30 sizes and v1.4.0 displayed 2–3. An earlier stress run displayed 28–29 in Qt. The 1,000-job queue took 269 ms to load and paint its first preview in Qt and 480 ms in v1.4.0.

Each queue used distinct local copies of `Harbor.pdf` with identical settings. The tool checked the source preview pixel hash, dimensions, checked count and layout. It used four warm-ups and 30 measurements per action per size. Input timings run through the first completed artwork redraw and event-loop return. Checking rows includes a queue update and a selection count check. These measurements exclude process startup, monitor latency and optional idle refinement. Complex or remote source files can take longer to decode.

The raw [100-job results](benchmarks/queue-100.json) and [1,000-job results](benchmarks/queue-1000.json) include both window sizes, canvas dimensions and individual samples.

### Exporting a mixed queue

The [100-job export comparison](benchmarks/export-100.json) alternated which application ran first across six pairs. Each run included source checks, automated approval of the expected stretch and preflight dialogs, a recovery checkpoint, 300 verified panels and completion reporting. Output folders were empty. Reader comparisons ran outside the timed interval.

| Measurement | v1.4.0 | Qt |
| --- | ---: | ---: |
| Median total export time | 3.340 s | 3.093 s |
| Observed range | 3.304–3.610 s | 3.050–3.203 s |
| Longest interval between event-loop returns | 495.72 ms | 14.83 ms |

The driver paused 2 ms between event-loop checks. One earlier single pass was slower in Qt. The alternating runs showed a modest improvement in median export time. The larger change was how quickly the window could respond during preflight. These results describe a local fixture, and do not predict the throughput of a particular printer or a multi-gigabyte job.

Each queue used ten sets of ten jobs. The inputs covered rotated and layered PDFs, JPEG, transparent PNG, straight and premultiplied 16-bit TIFF, fractional panel widths, both overlap methods, marks at 37%, RGB and CMYK, and ICC embedding and conversion.

- All 60 TIFF and 60 JPG panels matched byte for byte.
- Of 180 PDF panels, 90 matched byte for byte. The remaining 90 differed only in generated trailer IDs. The comparison checked PDF objects, stream contents, page geometry and rotation.
- All 180 pairs rendered identically within MuPDF and within Poppler at 120 DPI. Each reader compared the two versions independently.
- Every repeat matched the reference after excluding the generated PDF IDs. The automated tests also check original 16-bit samples, transparency and embedded ICC data directly.

### Exporting all 1,000 jobs

The [full export results](benchmarks/export-1000.json) use 100 sets of the same ten job types, with the two versions taking turns going first. Each run exported 3,000 panels into an empty directory. Timing includes verification by the app. Independent reader comparisons ran afterward.

| Measurement | v1.4.0 | Qt |
| --- | ---: | ---: |
| First run | 43.949 s | 34.844 s |
| Second run | 43.281 s | 34.213 s |
| Mean time | 43.62 s | 34.53 s |
| Longest event-loop interval in either run | 3,743.32 ms | 27.06 ms |
| Intervals longer than 50 ms across both runs | 4 | 0 |

Qt used about 21% less elapsed time on these two runs. The preflight stage alone took 3.73–3.82 s in Qt and 3.51–3.60 s in v1.4.0. The time saving came after approval. The previous Qt timing, before batching the preflight log, was 42.74 s with a peak interval of 95.56 ms. File system caching and background work can affect total time.

All 600 TIFF files, all 600 JPG files and 900 PDF files matched byte for byte. The remaining 900 PDFs differed only in generated IDs. All 1,800 PDF pairs matched when rendered within MuPDF and within Poppler. The second run in each application matched the same normalized file hashes for all 3,000 panels.

### Large artwork

An additional local check used copies of a 334 MB PDF and a six-page, 30 MB Illustrator file, plus a 4,096 × 2,048 premultiplied 16-bit RGBA TIFF with an embedded ICC profile. The eight jobs produced 18 PDF panels totalling 390 MB per version. All 18 pairs matched in each reader at 1,600 pixels on the long edge. Three files matched byte for byte. Fifteen differed only in generated PDF trailer IDs. Direct stream comparisons verified all 8,519,680 stored 16-bit pixels including duplicated seam material, their alpha samples and the complete ICC profile. The original input files retained their hashes.

This single run took 6.789 s in v1.4.0 and 6.723 s in Qt. The longest observed gap between event-loop returns fell from 316.36 ms to 10.47 ms. An earlier Qt build using only background threads had a 301.93 ms gap on the same job. The renderer had already started for the first preview.

The tradeoff is startup time and extra memory on large jobs. In a separate source run the first PDF import and preview took 780 ms. Switching between pages took 79–387 ms. The longest event-loop interval during those steps was 7.77 ms. After the page switches, Windows reported working sets of 159 MiB for the main window and 369 MiB for the renderer. Clearing the queue retired the renderer and left the main process at 155 MiB. These figures depend on the files and available memory.

Live Illustrator automation and physical printer output require a hands-on check. See [testing notes](testing.md) for those checks and [release packaging](releasing.md) for the disposable Windows installer test.

## Reproduce the checks

Use the [development setup](../README.md#development-and-builds) with a visible Windows desktop and `pdftoppm` on PATH. Leave the windows unobstructed during timing runs. The release comparison needs the pinned v1.4.0 commit in local Git history. Without `--release-reference` the tools use the bundled Tk test window and the current engine.

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe tools\benchmark_ui.py --release-reference --jobs 100 --samples 30 --json output\queue-100.json
.\.venv\Scripts\python.exe tools\benchmark_ui.py --release-reference --jobs 1000 --samples 30 --json output\queue-1000.json
.\.venv\Scripts\python.exe tools\compare_outputs.py --release-reference --copies 10 --repeats 6 --require-poppler --json output\export-100.json
.\.venv\Scripts\python.exe tools\compare_outputs.py --release-reference --copies 100 --repeats 2 --require-poppler --json output\export-1000.json
```
