# Testing Notes

## Current Qt desktop

The application starts in PySide6. Install `requirements-dev.txt` and use a Windows desktop for the full suite. The [Qt workspace guide](qt-migration.md) includes reproduction commands, measured timings and the scope of the output checks.

- Run `python -m unittest discover -s tests -v`. The `test_qt_*.py` modules exercise the production window and the desktop export pipeline. The original Tk-specific tests still exercise the v1.4.0 comparison window in `tests/tk_reference.py`. Count them separately when assessing Qt coverage.
- Repeat the workspace tests with `$env:QT_SCALE_FACTOR='1.5'` and `'2'` in a fresh PowerShell session. Remove the override before benchmarking. Verify that the window fits the work area, including its title bar. On compact screens use **Queue** to switch between preview and list.
- Keep `pdftoppm` on PATH to compare both PDF readers. `python tools/compare_outputs.py --copies 10 --release-reference --require-poppler` requires the v1.4.0 commit in local Git history. Without `--release-reference` it uses the Tk test fixture with the working tree's engine.
- The source ZIP includes the fixture, regression tests and benchmark tools. The Windows executable omits Tk and the comparison code. Run its `--self-test` before release, then verify job-file launches, upgrades, reinstall and removal on a disposable Windows runner.
- The packaged check opens the Harbor sample and a large PNG through the GUI and checks both rendering paths. Run `python -m unittest tests.test_qt_renderer -v` to exercise child startup, cancellation and retry, source and destination approvals, profile capture and shutdown. Check that a second process appears only when needed and exits with the window.

GitHub's Windows machine has a 1024 x 768 screen, so windows come out smaller there, and the real pointer can't reach all of them. Send mouse events to the widget instead of moving the pointer, and don't read colors where a light may pass. Other programs there can keep a new file open for a moment. Delete such files with `delete` from `tests/file_holders.py`, which waits for them, names them in the log, and fails at once if the test itself has the file open.

### Shared canvas

Run `python -m unittest tests.test_qt_boards tests.test_qt_artboard_selection tests.test_qt_queue -v` for Ctrl+A, Ctrl-click, Shift-click, box selection, group moves, cancellation, job recovery, exported PDFs and file-list actions. Repeat with 150% and 200% scaling.

Run `python -m unittest tests.test_qt_close tests.test_qt_job_folders tests.test_qt_job_save tests.test_qt_selection_safety -v` for Save, Save As, closing with unsaved changes, per-job output folders, external edits, mixed formats, interrupted gestures, missing artwork and selection during import. On a [disposable Windows runner](releasing.md#test-the-windows-installer), test both default and custom upgrades from v1.7.2. Verify the two-artboard job opens through the installed association and directly in the portable app after removal.

Use `python tools/benchmark_canvas.py --count 1000` to measure a queue of distinct Harbor PDFs or add `--import-files` to include probing with Add files. Use `--count 100 --import-files --large 3` for three 8,000 × 5,000 RGBA 16-bit TIFFs and 97 PDFs. Allow at least 1 GB of temporary space. Results include preview cache bytes, selection box updates and the time to select all boards on release. The benchmark checks that file highlights, export checkboxes and saved profile flags match the canvas. Offscreen results exclude monitor presentation and input-device delay.

### Two-dimensional layouts

Run `python -m unittest tests.test_cuts tests.test_qt_cuts tests.test_qt_print_workspace -v` for the LED and Manual checks. Install Poppler on PATH to include its rendering comparison. These tests cover a 3,800 mm artwork with a 2,400 mm anchored crop, off-center openings, horizontal splits, manual movement and snapping, numeric edits, undo, queue changes, job compatibility and preflight. They compare source coordinates with the rendered sheets and check the stored 16-bit TIFF samples, alpha and ICC data.

For a visual check, open Harbor, switch to **LED screen**, then switch to **Manual**. Compare with the [example dimensions](qt-migration.md#led-screen). The middle has two printed pieces. In **Print pieces**, verify the sheet sizes and select a thumbnail. In Manual, the matching tree row and crop should be selected. With Shared marks on, compare marked and unmarked exports. All differences must lie in the full artwork's outer bleed. Inspect all four edges facing the opening. The entire rectangular crop should contain the corresponding source artwork, with no added white strips or marks. Check a Manual layout with joints along just part of a horizontal edge as well. Make a small physical proof before using new overlap settings on a production run.

## Historical Tk comparison runtime

GUI smoke tests are guarded so restricted environments without access to the
local Tcl library report a skip. On the Windows host, the current Python 3.14
Tk 8.6.15 runtime was verified successfully and all GUI smoke tests passed.

Observed command:

```powershell
python -m unittest tests.test_gui_smoke -v
```

Observed skip reason:

```text
Tk unavailable for interactive GUI smoke tests: Can't find a usable init.tcl in the following directories:
    {%LOCALAPPDATA%\Programs\Python\Python313\tcl\tcl8.6}

This probably means that Tcl wasn't installed properly.
```

The sandbox-only skip is an environment access limitation, not an application
failure. Run the suite from a normal Windows terminal for the complete result.

Local setup checks:

```powershell
.\.venv\Scripts\python.exe -c "import tkinter as tk; root=tk.Tk(); print(root.tk.call('info','patchlevel')); root.destroy()"
.\.venv\Scripts\python.exe -m unittest tests.test_gui_smoke -v
```

If the first command fails before application code runs, repair or reinstall the
local Python Tcl/Tk runtime. On Windows, also check that `TCL_LIBRARY` and
`TK_LIBRARY` are not pointing at stale Tcl/Tk folders from another Python
installation. The guarded GUI tests are designed to report the exact exception
instead of failing unrelated CI jobs.

## Test Coverage Added

- Streaming RGB/CMYK TIFF, ICC embedding, and raster-PDF output-intent checks.
- Automatic output verification and blank/uniform-output rejection.
- BigTIFF and large-job preflight decisions.
- PDF Preserve size estimation and combined-batch disk-space warnings.
- Direct panel-count redistribution across the unchanged overall artwork width.
- Recovery-job serialization, clean-close cleanup, grouped queue removal, and retry/resume state coverage.
- Finite numeric validation, strict ICC verification, and PDF Preserve blank-output rejection.

- Theme WCAG contrast checks for all built-in theme foreground/background pairs.
- Theme token presence checks for centralized design tokens such as background,
  card, canvas, text, accent, input, button, table, scrollbar, selection,
  warning, error, and success.
- Preview overlay contrast checks for all built-in themes.
- Interactive GUI launch smoke test, skipped when Tk is unavailable.
- Preview snapshots for every theme. With Tk available, check the canvas and its PostScript output. On Windows, also capture the canvas directly and check the background and seam pixels.
- Windows high-DPI scaling smoke test, skipped outside Windows or when Tk is unavailable.
- Raster/PDF Preserve rendered pixel alignment test.
- Raster image input through PDF Preserve mode.
- Rotated PDF fixture export test.
- Unusual page box fixture export test.
- GUI wrapper compatibility test that verifies legacy public wrappers still
  delegate into the extracted export engine.
- Illustrator integration fallback tests that do not require Illustrator.

## Manual GUI Validation

Start the development desktop with `python artboard_cutter_gui_advanced.py`.

- Set the panel count directly and confirm every panel is redistributed across the unchanged total artwork width.
- Export ICC-managed JPG, TIFF, and raster PDF and inspect the embedded profile/output intent in the production color tool.
- Cancel a multi-job run, simulate an abnormal shutdown, restore the recovery queue, and use `Retry / Resume`.
- Review the preflight panel count, effective DPI, estimated size, BigTIFF status, and free-space warning before continuing.

- Open the Harbor sample and confirm all three panels appear.
- Add one single-page file and one multi-page/AI-compatible file.
- Confirm selecting different queue rows restores each row's independent width,
  height, bleed, overlap, overlap mode, DPI, export format, and export mode.
- Confirm checking a parent row toggles all child rows and checking a child
  updates the parent `n/n selected` status. Highlighting a row alone leaves checks unchanged.
- Use the reset arrow on one child row and confirm no other child row changes.
- Switch every built-in theme and confirm labels, radio selections, buttons,
  queue rows, queue headings, and preview overlays remain readable.
- Confirm field labels blend into their card surface and do not appear as
  selected/highlighted blocks.
- Check toolbar buttons, the preview controls and the fixed export bar in both
  Soft Blue and Professional Dark.
- Confirm the empty preview workspace and empty artwork queue message remain
  readable in every theme.
- Export both Raster and Lossless PDF with `Shared` and `Left` overlap modes. Compare
  panel dimensions and visible overlap zones against the live preview.
- Test two panels with 5 mm bleed and 10 mm overlap. Enable **Overlap marks**.
  Change **Opacity (%)** with the keyboard and arrows. Check 0%, 1%, 20%, 37%
  and 100% on both light and dark artwork. At 0% both strokes disappear.
  Check that each visible mark starts at the outer edge and extends 2.5 mm
  inward. Shared uses both receiving edges, Left only the left panel.
- Open a marked and an unmarked PDF in Poppler and MuPDF. The full page,
  CropBox and BleedBox retain the outside bleed. Clip both files to the
  TrimBox and compare the finished artwork. Every join keeps its overlap.
- Reopen a job containing `25.44224 25.44242 30` and delete the first width.
  The first surviving value should save as `25.44242` and produce 301 pixels
  at 300 DPI with no bleed or overlap. Repeat with a separator change,
  copy, paste, undo and redo. Confirm Activity uses compact width labels.
- Enter `100 -50` and press Set. The invalid list should stay intact. For
  widths `35 65`, type a count of 3 without applying it. Start export,
  Ctrl+Enter and Retry / Resume should preserve the layout and write no files.
- Export 100 widths of 50 mm at 150 DPI to TIFF and JPG with no bleed or
  overlap. Check 29,528 total columns. For fractional overlap, compare the
  duplicated TIFF columns before applying marks. Include a join that crosses
  a render tile in a wide image and check the top and bottom rows.
- Fit 999 panels, zoom and pan to a middle seam and move it. Confirm the
  highlighted join follows the pointer and only its two widths change.
- Save and reopen the job and a preset. Verify the percentage on each row.
  At 150 DPI with 1 mm bleed, JPG should warn and suppress the marks.
  Switch to PDF and verify that the preview and export show the marks.
- In Lossless PDF mode, test both PDF/AI-compatible PDF content and raster image
  inputs. Raster images should stay embedded raster content inside PDF panels,
  not become traced vector paths.
- Test interactive preview editing: mouse wheel zoom, middle mouse pan, Add
  Panel evenly dividing total artwork width across all panels, internal seam dragging, and seam-limit reset near neighboring seams or
  outside bleed edges.
- Export one JPG and one TIFF and confirm no PDF is produced for those jobs.
- Check both RGB and CMYK output in the target prepress software. When ICC
  handling is enabled, confirm conversion or embedding matches the selected profile.
- Cancel a multi-panel export and confirm no partial replacement set remains.
- Save/apply/delete a preset, then save and reload a complete queue job.
- Shrink the window in both dimensions. Check the first queue checkbox and
  Remove action after the size columns disappear. Scroll the settings on the
  right and confirm the export controls stay visible.
- Switch between Queue and Activity log below the preview. Use Ctrl+J twice,
  then check that the same view, artwork and selection return.

## Preview/Export Equivalence

The preview and export paths share `compute_panel_layout()`, so geometry should
match for panel boundaries, outside-only bleed, and overlap zones. The Qt
tests check image pixels, fractional dimensions, bleed ticks and panel exports.

Manual visual checks should include:

- Equal-width and custom-width panels.
- Outside bleed visible only on the full artwork's outside edges.
- `Shared` overlap split between neighbors.
- `Left` overlap where only the right/later panel extends left.
- Raster and PDF Preserve output rendered back to pixels for visible alignment.
- Theme changes without preview overlay loss.

## Runtime Logs

JSON runtime logs are written under:

```text
%LOCALAPPDATA%\ArtboardCutter\logs\
```

Select **Open logs folder** in the settings menu or Activity log. The action
creates the folder if needed and opens it with the platform file browser. If the
platform opener fails, the GUI shows a readable error dialog.

## Queue controls

The Qt tree keeps a separate checked set and current row. Check group and leaf
counts after removing pages, toggling a group, retrying failed work and
reloading a job. Verify that **More** still exposes queue commands when the
window is too narrow for all columns and toolbar buttons.

## Illustrator-Dependent Behavior

Default import does not require Illustrator. PyMuPDF reads the PDF-compatible
content and the app falls back to deterministic numbered names such as
`Poster1`, `Poster2`, `Poster3`.

Real `.ai` artboard names require all of the following:

- Windows
- Adobe Illustrator installed and already running
- `pywin32`

The `Get Names` queue action uses an already-running Illustrator session. The
Python source launch runs a helper with a timeout. The executable uses COM
on a worker thread and may wait for an Illustrator dialog. A timeout can
leave a document open. Verify a modified, already-open document is never
closed and that a separate Illustrator session stays open after a timeout.

## Second review follow-up

On 16 December 2026 the full Windows suite ran **228 tests with zero failures or skips**. The standalone build at `dist/verified-review-fixes/ArtboardCutter.exe` passed `--self-test`, including the rotated printable annotation, hidden layer, pending recovery job and full-depth TIFF checks. Compilation, dependency checks, selected Ruff checks and Git whitespace checks passed.

| Finding from the second review | Verified behavior | Regression coverage |
| --- | --- | --- |
| 1. Job save safety | Restricted job extensions. Queued and importing files, aliases, hard links and another window's recovery file were protected. Legacy and current job files remained writable. | [Jobs](../tests/test_jobs.py), [queue](../tests/test_queue_safety.py) |
| 2. Illustrator ownership | Reused open documents. Simulated edits, ambiguous identity, concurrent activity and timeouts left user documents and processes alone. | [Illustrator](../tests/test_illustrator_integration.py) |
| 3. Printable PDF marks | Printable rectangles retained color and placement across four rotations. Checked text fields, checkboxes, print-only marks, screen-only comments and hidden layers. Unsupported appearances stopped publication. | [Printable appearances](../tests/test_printable_appearances.py) |
| 4. Premultiplied TIFFs | Half-red over white matched across TIFF and BigTIFF at 8 and 16 bits. Preview and Raster gave (255, 127, 127). Lossless PDF gave (254, 126, 126) in MuPDF. | [TIFF rendering](../tests/test_tiff_raster_fidelity.py), [transparency](../tests/test_transparency_rendering.py) |
| 5. CMYK BigTIFF conversion | Independent source-profile transforms matched output. For full cyan, Coated FOGRA39 produced (0, 159, 227) and US Web Coated SWOP produced (0, 174, 239) in sRGB. Mismatched profiles were rejected. | [TIFF profiles](../tests/test_tiff_raster_fidelity.py) |
| 6. Solid panels | Crop-aligned diagnostic sampling accepted solid panels at 100 and 127 mm seams in PDF, TIFF and JPG. Simulated blank rendering still stopped publication. | [Blank detection](../tests/test_raster_blank_detection.py) |
| 7. Resume | A paused batch saved Done, Processing and Pending states. Recovery retried the active and unstarted rows only. Checked legacy snapshots with selected Ready rows. | [Queue](../tests/test_queue_safety.py) |
| 8. Multiple windows | Tested closure in both orders and startup from an explicit job. Separate Windows processes also confirmed a live owner's lock prevented recovery until abrupt exit. | [Queue](../tests/test_queue_safety.py), [session locking](../src/artboard_cutter_core/recovery.py) |
| 9. Edits during export | Settings stayed disabled when changing selection. Queue actions and late name results left worker inputs unchanged. Completed imports appeared after the batch. | [Queue](../tests/test_queue_safety.py) |
| 10. Page names | Removing the first and third pages and reordering the remaining rows retained the correct source names. | [Queue](../tests/test_queue_safety.py) |

An independent strict PDF readback also confirmed original 16-bit samples, alpha masks and ICC bytes in eight RGB and CMYK panels. Poppler and MuPDF both passed the transparency tests. In separate Poppler checks, printable rectangles and a text field matched the source at four rotations. A rotated note icon showed small edge smoothing differences at 90° and 180° with unchanged placement.

The tests used synthetic artwork. Illustrator ownership checks used simulated COM sessions. Live Illustrator and physical printer or RIP acceptance remain manual checks. Context7 reached its quota, so file locking was checked directly against the Python 3.14 [Windows locking documentation](https://docs.python.org/3.14/library/msvcrt.html#msvcrt.locking) and [Unix file locking documentation](https://docs.python.org/3.14/library/fcntl.html#fcntl.flock). The two-process test ran on Windows.

## Third review follow-up

The 16 December 2026 Windows run passed **278 tests with no skips**, including both PDF readers and the hard-link and Tk checks. The build in `dist/verified-third-review/ArtboardCutter.exe` passed `--self-test`. The previous builds remain in their original locations.

| ID | What the regression test verifies | Test file |
| --- | --- | --- |
| H1 | Both 8-bit and 16-bit checkerboards reduce to gray across preview, PDF, TIFF and JPG. Partial opacity is averaged once across strips. | [Raster](../tests/test_raster_review.py) |
| H2 | Default RGB uses the source ICC profile. Switching the alpha tag at full opacity preserves appearance. Convert and Embed only each follow the selected behavior. | [Raster](../tests/test_raster_review.py) |
| H3 | MuPDF and Poppler agree on page dimensions at 5,080, 6,000 and 10,400 mm, including a portrait case. Preflight checks both dimensions. | [Page sizes](../tests/test_native_pdf_fidelity.py) |
| H4 | Ordinary TIFF and BigTIFF preserve original colors at alpha 0, 1, 10, 128 and 255. | [8-bit samples](../tests/test_native_pdf_fidelity.py) |
| H5 | 8-bit CMYK straight and associated images render identically within each reader. Original color, mask and ICC bytes survive. | [CMYK alpha](../tests/test_native_pdf_fidelity.py) |
| H6 | PDF page transparency groups and ICC blending spaces survive placement and splitting. | [PDF color](../tests/test_vector_color_context.py) |
| H7 | Output intents preserve the ICC stream and the rendered device colors. | [PDF color](../tests/test_vector_color_context.py) |
| H8 | A recovered queue writes to its original folder regardless of window close order. Legacy sessions require a folder choice. Portable jobs cannot redirect output. | [Recovery](../tests/test_session_fidelity.py) |
| H9 | The legacy command protects existing outputs, accepts explicit replacement and retains the complete previous set on conflict. | [Command](../tests/test_command_output.py) |
| M1 | Seams remain clean at 254 and 300 DPI. A fractional 16-bit crop matches between the streamed and full-frame paths. | [Raster](../tests/test_raster_review.py) |
| M2 | Aligned probes accept tall solid panels in each fit mode and reject simulated missing artwork. | [Vector verification](../tests/test_vector_blank_detection.py) |
| M3 | All eight TIFF orientations are checked against known corner colors and dimensions in preview and Raster. Lossless PDF rejects unsupported orientations at preflight. | [Raster](../tests/test_raster_review.py), [Lossless](../tests/test_native_pdf_fidelity.py) |
| M4 | Compressed gradients trigger a disk warning based on decoded pixels. The estimate covers output and possible temporary files. | [Preflight](../tests/test_native_pdf_fidelity.py), [spill budget](../tests/test_export_improvements.py) |
| M5 | A wrong vertical DPI, invalid ICC data or a different valid profile blocks TIFF and JPG publication. | [Raster](../tests/test_raster_review.py) |
| M6 | Removing the predictor dictionary from the original alternate or either mask prevents publication. Legitimate plain Flate still works. | [TIFF streams](../tests/test_tiff_streaming.py) |
| M7 | A stalled save allows cancellation. Progress writes coalesce in order, and closing waits for the writer before removing the snapshot. | [Recovery](../tests/test_session_fidelity.py) |
| M8 | Saving during a delayed import produces a job containing both files. | [Jobs](../tests/test_session_fidelity.py) |
| M9 | An unchanged window no longer erases presets. Conflicting edits and unreadable settings preserve the previously saved data. | [Presets](../tests/test_session_fidelity.py) |
| M10 | Reset Size and destination changes update the recovery file after the debounce interval. | [Recovery](../tests/test_session_fidelity.py) |
| M11 | At 8× zoom, the preview allocates only the viewport plus a small margin. A one-pixel pan reuses the image. Offscreen artwork allocates no new image. | [Preview](../tests/test_panel_limits.py) |
| M12 | Text input, Set, Add Panel, loaded jobs and output planning enforce the 999-panel limit. | [Limits](../tests/test_panel_limits.py) |
| M13 | Parent counts agree with the checked pages after load, recovery and retry. An empty retry preserves selections. | [Queue](../tests/test_session_fidelity.py) |
| L1 | Repeated redistribution and Add Panel preserve the width passed to export, including 5,000 mm split 303 ways. | [Width precision](../tests/test_panel_limits.py) |
| L2 | Invalid paths on unchecked rows are reported before the existing queue is replaced. | [Job validation](../tests/test_session_fidelity.py) |

### Additional checks

- Independent readback of eight RGB and CMYK panels covered every 16-bit opacity. All 917,504 original color values, 262,144 alpha values and 760,240 ICC bytes matched. The straight display copy and both masks were checked separately.
- The Coated FOGRA39 transparency patch gave (54, 168, 173) in MuPDF 1.28.2 and (47, 169, 174) in Poppler 26.11.0 for all four combinations of depth and alpha type. Each reader used its own color engine. Both rendered a 6,000 × 254 mm panel at 1,701 × 72 pixels at 7.2 DPI.
- The Adobe RGB test patch converted to (0, 191, 40) in sRGB for both alpha tags. The old MuPDF TIFF path produced (9, 191, 38). The new result matches the direct profile transform. The FOGRA39 cyan patch retained (0, 159, 227).
- With 500 distinct local sources, six runs measured a median 2.67 ms for the UI progress update and enqueue. A complete background save still took about 229 ms. The initial synchronous checkpoint took about 237 ms. These are local measurements.
- Native TIFF regression tests also cover [physical fit modes](../tests/test_native_tiff_fit.py) and [JPEG tables](../tests/test_raster_review.py). The packaged self-test includes the JPEG decoder.
- The test fixtures were synthetic. Confirm printer limits for oversized PDF 2.0 pages and proof real production colors on the target device. Live Illustrator, the installer and a physical printer or RIP were outside this run.

## Code-quality follow-up

The follow-up Windows run on 16 December 2026 passed **295 tests with no skips** in 57.154 seconds. Ruff 0.16.2 reported **zero diagnostics**, down from 132. The repository-wide scan also passed with caching and inline suppression disabled. Compilation, dependency checks, Git whitespace checks and the self-test in `dist/verified-code-quality/ArtboardCutter.exe` passed.

The 17 additional tests cover these failure paths.

- [Export failures](../tests/test_export_failures.py) cover required PDF boxes, CLI borders, TIFF decoding, document retries, unavailable disk-space information and raster write failures.
- [GUI failures](../tests/test_gui_failures.py) cover imports and exports with empty error messages, interrupted row deletion, locked recovery files, invalid dimensions, failed redraws, queued callbacks and Tk error reporting.
- [State and logs](../tests/test_state_boundaries.py) cover recovery after a failed notification, malformed job rows and timestamps across daylight-saving changes.

The independent TIFF diagnostic produced the same measurements as the third-review build in Poppler and MuPDF. A fresh readback matched all 917,504 original 16-bit color values, 262,144 alpha values and 760,240 ICC bytes across the eight panels.

```powershell
.\.venv\Scripts\python.exe -m ruff check --no-cache --ignore-noqa .
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

## Fourth review and studio layout

The full Windows run passed **336 tests with no skips** in 91.048 seconds.
The 41 additional tests cover the 20 findings and studio layout, including
approval and rollback after edits, TIFF filtering and color, print visibility,
damaged streams, queue events, recovery and compact window sizes.

Poppler and MuPDF passed the 16-bit transparency checks. An independent
eight-panel check using the application modules from the verified executable
and locally installed dependencies matched all 917,504 original color values,
262,144 alpha values and 760,240 ICC bytes. These fixtures cover straight
and premultiplied RGB and CMYK TIFFs.

The standalone executable in `dist/verified-studio` passed `--self-test`.
Inno Setup compiled the same executable into a local installer. Installing
it and checking the Windows file association remain manual release checks.

## Studio finish and responsiveness

The Windows suite passed **352 tests with no skips** in 55.751 seconds.
The 16 additional cases cover [studio navigation and window placement](../tests/test_studio_finish.py),
[preview gestures](../tests/test_preview_performance.py) and
[event dispatch and log batching](../tests/test_event_responsiveness.py).
The packaged application passed its self-test. A separate copy launched with
temporary settings, restored an off-screen position, completed three window
resizes and saved the final geometry on close without a callback traceback.

Check the compact window at 100%, 125%, 150%, 175% and 200% Tk scaling. Verify
the artwork stays still when the inspector gains a scrollbar and when Start
export changes to Cancel export. Confirm the panel labels clear the artwork
and Tab navigation reveals controls near both ends of the inspector.

A local comparison used the previous studio build and the finished studio
application modules with the same installed dependencies and a synthetic
1600 × 960 image. Across three trials, the median elapsed time for 20 small
window changes fell from 2.92 to 1.73 seconds, including a fixed 210 ms
settling interval in each trial. The median of the three wheel-zoom medians
fell from 7.97 to 4.19 ms. These measurements include Tk event dispatch.
They do not measure display refresh rate or physical input latency.

## Export regression checks

For the focused checks, run these commands with Poppler's `pdftoppm` on PATH.

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_pdf_pixel_grid tests.test_raster_panel_grid tests.test_area_sampling tests.test_raster_sampling
.\.venv\Scripts\python.exe -m unittest tests.test_solid_fidelity tests.test_jpeg_fidelity tests.test_lossless_metadata tests.test_icc_fidelity tests.test_publication_fidelity
.\.venv\Scripts\python.exe -m unittest tests.test_overlap_marks tests.test_overlap_native tests.test_overlap_opacity tests.test_marked_raster_verification tests.test_overlap_gui tests.test_width_edits
```

- Render the fine checkerboard fixtures at their native DPI in MuPDF and Poppler.
  Check the pixel dimensions and interior detail in addition to the page size.
  Repeat with a nonzero CropBox origin, rotation and UserUnit.
- Assemble adjacent TIFF strips on the same full-sheet grid. Compare the
  duplicated pixels to a single-panel export and calculate the expected
  half-bleed marks separately. Include the first and last rows of each strip.
- Test a solid crop and a varied crop. Damaging one encoded TIFF pixel,
  the staged profile or the JPEG data must leave the previous panel set intact.
  Try a truncated JPEG with a valid EXIF thumbnail and a PNG with a corrupt
  image checksum, missing palette color or incomplete end marker.
- In a saved queue, change a panel count without applying it. Check that
  reopening the job retains the pending edit and blocks export until resolved.
- Run the portable executable with `--self-test` in an isolated writable
  folder and check the process exit code. This includes a scaled long vector
  and a rotated JPEG whose CMYK profile spans multiple APP2 segments.
  The external reader comparisons still require the Python test suite.

When checking a premultiplied TIFF, compare the alternate image stream, both
soft masks and the complete ICC profile to the original data. Compare the
painted image in each reader to an independently unpremultiplied control in
that same reader. Exclude only the expected mark footprints from the artwork
comparison. Separately compare the marks with an unmarked control.

## Diff Artifacts

Raster/PDF Preserve alignment failures write a PPM diff image under:

```text
test_outputs/failures/
```

`test_outputs/` is intentionally ignored by Git.

Other local artifacts intentionally ignored by Git:

- `TEST.pdf`
- generated files under `logs/`
- generated PDF/image exports

## Comprehensive Diagnostic Pass

The 2026-08-11 baseline runs the complete suite on a real Windows desktop so Tk, screenshot, threaded queue, and GUI-driven TIFF export checks do not skip:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests
.\.venv\Scripts\python.exe -m compileall -q artboard_cutter_gui_advanced.py src tests tools
.\.venv\Scripts\python.exe -m pip check
git diff --check
```

Compare the test count with the latest review above. Check any skipped tests individually. The full Windows run needs working Tk, permission to create temporary hard links and Poppler's `pdftoppm` on PATH.

For release acceptance, install the generated setup package and verify that double-clicking a `.artboard-job` file with spaces in its path launches Artboard Cutter and loads the saved queue. Legacy `.artboard-job.json` files should remain loadable from **Load Job...** but are intentionally not registered as the system-wide `.json` handler.

Automated tests cannot prove the absence of every possible defect. Production acceptance still includes representative printer/RIP output, real Illustrator COM behavior, extreme BigTIFF jobs, linked assets, spot colors, overprint, and signed-installer checks.
