# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/).

## [1.8.0]

### Fixed

- Starting no longer stops with "'Canvas' object has no attribute 'colors'". The preview was opened for a moment as a window of its own, and on some computers Windows drew it before it had its colors.

### New window

- The canvas fills the window, and the tools, the settings, the panel list and the map float over it. **?** shows all keys.
- Drag guides out of the rulers. Artboards snap to them. Each job keeps its own guides.
- Boxes for sizes take sums such as `1200*3+40`.
- Errors and refusals show in a window instead of the bottom line.
- The window is dark, in **Dark** or **High contrast**. The light themes are gone.
- Coming back to the window checks whether artwork was saved again in another program.
- Pictures with a stored resolution below 72 dpi come in at their real size.

### Ready from the start

- New users start with **Lossless PDF**, which keeps vectors, fonts and CMYK. Before, it was a 150 dpi RGB picture. Saved settings stay as they are.
- The settings window for several artboards shows all of its content while bleed and overlap are on.

### Fewer questions

- Exporting asks at most one question: whether to replace or delete files in the output folder. It covers the whole batch. Everything else goes to the canvas, the final message and the Activity log.
- An artboard with a warning glows yellow, and red when it is serious. The **Warnings** tab of its settings says what is wrong, and each warning has a **Dismiss** button that removes it. With several artboards selected, one click dismisses it for all of them. **Bring back** shows dismissed warnings again. Dismissed warnings are saved with the job, and come back if the problem gets worse.
- Artwork that is scaled more in one direction isn't pointed out any more. The scale is still in the tooltip of the artwork name at the bottom left.
- Overlap marks can stay on for artboards with a single panel or without overlap. They get no marks, and no warning.
- Missing files are skipped, and changed files print as they are now. The final message says how many.

### Keep proportions

- The chain between **Total width** and **Height** works as in Illustrator. While it is on, typing one side changes the other. It covers one artboard and several selected ones, and is remembered.

### Settings for all selected artboards

- While several artboards are selected, the floating settings change the width, height, bleed, overlap, overlap marks and mark opacity of all of them. **Varies** in a box means that they differ. One **Ctrl+Z** takes a change back everywhere.

### Blurry pictures

- The inspector shows the **Picture quality** of the open artboard: the lowest dpi of its pictures at the size they are printed. Below 72 dpi it is marked as blurry.
- Text, shapes, gradients and soft shadows never count, and neither does what a crop leaves out.

### Crop

- **Crop** prints only a part of the artwork, like a clipping mask in Illustrator. Right-click an artboard or a row of the file list, press **Shift+C**, or use the button above the canvas. The original file stays whole, and the crop can be changed or removed later.
- Lossless PDF exports keep vectors as vectors, and pictures keep their own pixels.
- **Cut white edges** sets the frame to where the artwork starts. The print scale stays the same, so the finished size gets smaller.
- Jobs with a crop need this version or a later one to open.

### Dragging on the canvas

- A drag from empty canvas selects every artboard the box touches. **Shift** adds them to the selection. Hold **Space** or press the wheel to move the view.
- Dragging the artwork of the open artboard moves it, as its name and the other artboards already did. Seams, LED openings and Manual pieces are edited as before. Print dimensions do not change.

### Batch size

- **Batch size** sets one finished size for the selected artboards, or for all of them when fewer than two are selected. With the chain between width and height on, each artwork keeps its shape.
- It names the artboards whose size differs from most others, sets the usual size with one button, and shows how much each one would stretch before anything changes.
- The same window sets bleed, overlap, overlap marks and their opacity. Off keeps the values of each artboard. **Varies** means that the artboards differ, and each keeps its own value until you set one.
- One **Ctrl+Z** takes back the whole batch. Artboards edited since then keep those edits.

### Delete key

- **Del** removes the selected artboards, the highlighted rows of the file list, or the chosen piece of a Manual layout. Source files stay on disk.
- **Ctrl+Z** brings removed artboards back with their settings and place. **Ctrl+Y** removes them again.

### Bleed and overlap switch

- A switch beside **Bleed & overlap** turns both off for the artwork, along with the overlap marks. Panels then print at their finished size. Turning it on brings back the same values, also after saving, closing and undo.
- The canvas, the status line and the check before exporting say when it is off. Existing jobs and presets open with it on.
- A job with it off is saved as version 4. Earlier versions refuse to open it, because they would print the bleed.

### Artwork color

- The settings panel shows the color mode the artwork uses: CMYK, RGB, Gray or a mix, with spot colors such as cut lines named in the tooltip.

## [1.7.2]

### Save before closing

- Closing a new, recovered or edited job offers **Save**, **Don't Save** and **Cancel**. A cancelled or failed save keeps the job open. Unchanged jobs close without a prompt.

### Job folders

- Save and Save As remember each job’s output folder. Older jobs use the folder containing the job file when reopened. A deliberately cleared destination prompts for a folder before printing.

### Workspace

- Zoom around the pointer, pan with Space-drag, fit the selection with F and toggle focus mode with Tab. Pixel-scrolling touchpads can pan, zoom with Ctrl and optionally glide after a gesture.
- Arrange artboards with edge and center snapping, alignment guides, distances and keyboard nudging. Hold Alt to move freely.
- Added an optional navigator and dot grid, collapsible inspector sections and a count of selected artboards and panels in the export bar.
- Reuse bounded preview layers during motion and sharpen nearby artboards when the view settles. The print pipeline and saved job format are unchanged.

## [1.6.3]

### Added

- Preview multiple artboards together, move them as a group and save their arrangement. Click an artboard to open its floating inspector. Shift-click or Shift-drag to add to the selection.
- Export the blue-outlined artboards. Keep mixed formats or change the selection together. Preflight lists artboard counts by format.
- Save in place with Shift+S or Ctrl+S. Use Ctrl+Shift+S for Save As. First saves and Save As open in the output folder.

### Fixed

- Keep continuous artwork along the full overlap side of LED and Manual pieces, including edges beside openings.
- Restore the original layout when cancelling a drag. Finish pending imports before selecting all, and block export during an unfinished selection.
- Clear missing artwork from the preview and protect saved jobs against changes from another window.

## [1.5.0]

### Changed

- Give the desktop and Start menu shortcuts a dedicated Fold icon. Setup updates the icon when the artwork changes and keeps the chosen installation folder and shortcut preference.
- Move the Windows desktop to PySide6. The preview, collapsible queue, activity log, inspector and export bar share one workspace. The command-line workflow remains unchanged.
- Keep the displayed dimensions compact while retaining the original precision in saved jobs, the clipboard and exports. Add a proportional total-width field, per-row layout undo and redo, and an optional list editor.
- Read artwork, jobs and recovery files in the background. Keep one current preview, batch drawing of guides and marks, and record progress during long exports.
- Run large previews and print jobs in one separate renderer so native PDF drawing and verification can finish while the window remains responsive.
- Keep version 1 and 2 jobs, queue selection, recovery destinations, presets, themes, manual renaming and Illustrator name lookup. Restore the same window frame position and size after restarting.

### Added

- Add LED screen and Manual modes alongside Vertical. Create four pieces around an opening, split panels into rows and resize crops from nine reference points. Drag and snap pieces without scaling the original artwork.
- Apply overlap to shared edge segments and bleed to exposed edges, including around openings. Keep overlap marks in the full artwork's outside bleed, clear of openings and interior gaps. Save two-dimensional layouts in version 3 jobs.
- Add millimetre rulers and linked print-piece thumbnails with sheet dimensions. Separate Layout and Output settings, keep the format picker beside Export and use a dark canvas with both light and dark controls.
- Include an editable three-panel Harbor sample, tools for comparing the two desktop workflows, and regression tests for Qt interaction, export safety and output fidelity.

### Fixed

- Keep completed and unchecked jobs out of Retry after offline artwork reconnects. Preserve adjacent panel widths when deleting text and support Undo immediately after entering a crop measurement.
- Check the printable portion of stepped panels during PDF verification. Preserve clean raster seams at zero overlap and warn when the selected DPI cannot represent a join.
- Keep raster marks inside the physical bleed, including JPEG compression blocks. Avoid rejecting solid artwork when compression removes very faint marks.

## [1.4.0]

### Added

- Add optional alignment marks in the top and bottom bleed. Shared marks both sides of a join. Left marks only the receiving panel on the left. Set opacity from 0% to 100% and save it in jobs and presets.
- Support undo and redo in the panel width field. Keep pending panel counts when switching queue rows and reopening jobs.

### Changed

- Show calculated widths to three decimal places while retaining the underlying measurements for copy, paste, resizing and export.
- Set the PDF TrimBox to exclude outside bleed while retaining seam overlap. Keep the full artwork and any marks on the page.
- Use job format 2 when any row has marks enabled or an unapplied panel count. Other jobs remain readable in 1.3.0.

### Fixed

- Align TIFF and JPG panel edges to a shared pixel grid. Reduce drift on long runs, avoid lines at raster band boundaries and keep repeated TIFF overlap samples consistent.
- Preserve fine detail, solid backgrounds, rotated printable annotations and scaled vector placement in PDF panels. Guard against undersized PDF pages.
- Retain complete multi-segment JPEG ICC profiles and honor EXIF orientation. Reject incomplete scans, invalid profiles and damaged PNGs before replacing outputs.
- Check TIFF pixels and embedded PDF images against the expected samples. Detect source changes and changes to verified panels before publishing a set.

## [1.3.0] - 2026-12-17

### Added

- Give the preview more space with a collapsible queue and activity log, compact panel settings, canvas file drops, keyboard shortcuts and a fixed export bar.
- Export unsigned 16-bit grayscale, RGB and CMYK TIFF or BigTIFF artwork as native 16-bit PDF images with the original embedded ICC profile. Support strips, tiles and separate color planes.
- Preserve a tagged straight or premultiplied alpha channel in a 16-bit PDF soft mask, including the original color samples under transparent pixels.
- Check lossless TIFF panel dimensions, sample depth, transparency mask and ICC profile before replacing existing outputs.

### Changed

- Update Pillow to 13.0.0 for image decoding and TIFF metadata handling fixes.
- Refine the studio controls and improve contrast across themes. Keep the artwork steady as scrollbars or export actions change. Restore windows within available desktop space.
- Group repeated window and preview redraws, zoom around the pointer and process long export logs in batches. Respect Windows animation preferences when scrolling settings.
- Reduce premultiplied 16-bit PDF sizes by choosing lossless compression separately for display colors, original colors, alpha and ICC data.
- Speed up premultiplied 16-bit TIFF exports by compressing independent streams in parallel. Write straight colors directly to the staged PDF, share a 32 MiB buffer budget across panels and account for fewer temporary files in preflight.

### Fixed

- Retain recovery data when closing during an interrupted batch and prevent imports from being lost when another job opens.
- Include dynamically loaded TIFF codecs in the Windows build. Check the packaged app against 19 compressed TIFF fixtures.

- Preserve transparent color keys and grayscale alpha in profiled 16-bit PNGs, retain fine detail across TIFF strips and apply print-only PDF layers during rasterization.
- Keep ink separation consistent when assigning CMYK profiles, honor PNG orientation and avoid rejecting solid panels or colors that look identical in display RGB.
- Validate source profiles and native raster PDF placement and samples. Retain large compatible PNG profiles, pixel aspect and original TIFF depth through document exports.
- Detect changes to source bytes, keep destination profiles stable across the batch and accept cancellation up to publication. Allow extra disk space for detailed JPEGs.
- Make missing sources retryable, refresh source dimensions after export and keep queue actions accessible on small high-DPI displays.

- Protect same-size edits with preserved timestamps during replacement, deletion and rollback. Verify all TIFF strips and checksums for both copies of premultiplied PDF images and masks.
- Keep seam drags and asynchronous Illustrator results attached to the right edits. Prevent stale recovery at startup of a batch, keep polling after preview failures, and surface combined space warnings.
- Reject unsupported TIFF channels and color tags. Correct opaque reductions, grayscale ICC conversion, RGB profile assignment, post-conversion blank checks and JPEG axis limits.
- Use consistent printable appearances across preview and output, guard visible link borders, independently verify stretched panels and reject invalid legacy CLI dimensions.

- Report import, preview, recovery and export failures in the GUI, including exceptions with empty messages. Keep queue rows and their source protections until removal succeeds.
- Stop staged publication when required PDF boxes, requested borders or TIFF verification fail. Preserve the original error during cleanup and warn if free space cannot be checked.
- Keep recovery writes running after a failed notification. Include local UTC offsets in log timestamps and distinguish malformed job fields from invalid values.
- Preserve fine details, embedded source colors and TIFF orientation in preview and Raster. Align crops and streamed bands to the final pixel grid.
- Preserve hidden 8-bit TIFF colors and use straight display images for premultiplied 8-bit samples. Keep large TIFF panels at their physical size in Poppler and MuPDF.
- Copy PDF transparency groups and output intents, and prevent adjacent artwork from affecting the blank-panel check.
- Verify both raster resolution axes, exact output ICC bytes and each selected TIFF predictor. Estimate disk space from decoded samples, masks, profiles and temporary files.
- Recover the correct output folder per window. Save progress in the background, wait for pending imports, merge preset changes and keep Reset Size and queue selection in sync.
- Bound zoomed previews to the visible area, enforce the 999-panel limit, preserve editable width precision and reject malformed source paths before loading jobs.
- Require explicit replacement and stage the full set in the legacy Python command.
- Restrict Save Job to job filenames and protect queued and pending artwork, file aliases and recovery snapshots.
- Reuse open Illustrator documents, avoid closing documents of uncertain ownership and leave Illustrator processes running after lookup timeouts. Assign names by original artboard index even after queue edits.
- Place printable PDF annotations and form appearances in Lossless PDF panels. Stop safely when the stored appearance cannot be used.
- Apply premultiplied TIFF transparency once in preview, Raster and 8-bit Lossless PDF. Use the embedded CMYK source profile for native TIFF raster conversion.
- Align the blank-output check to panel edges so a neighboring color cannot invalidate a solid panel.
- Save pending batch members before export, keep recovery files separate across windows and allow recovery when launching a saved job.
- Lock queue changes and settings during export, defer pending imports and discard stale Illustrator name lookups.
- Fix partly opaque rendering in Poppler for premultiplied 16-bit TIFFs. Use straight color for display and printing, preserve the original image as a PDF alternate, and include additional disk space in preflight.
- Protect queued and pending source files against panel replacement and cleanup. List each change at preflight and stop the affected job if an approved file changes.
- Preserve PDF page rotation and layer visibility, including default-off configurations and duplicate layer names.
- Apply RGB source profiles once. Use the selected ICC profile for both the raster PDF image and output intent, and verify both before publishing.
- Limit oversized TIFF reads, composite tagged transparency on white, and honor cancellation during lossless PDF verification.
- Keep pixel-aligned TIFF panel boundaries exact when rounding physical dimensions to pixel coordinates.
- Include outside bleed in scale and stretch warnings, respect explicit Raster PDF presets, and budget for uncompressed raster PDF images.

## [1.2.4] - 2026-09-10

### Added

- Export oversized 8-bit strip-based TIFF artwork as lossless raster PDFs without DPI rendering, resampling, or color conversion.

### Fixed

- Reuse oversized-TIFF compatibility detection so the preview does not repeat a multi-second failed MuPDF probe after queue import.

## [1.2.3] - 2026-09-08

### Fixed

- Bundle the Imagecodecs LZW decoder so oversized LZW TIFF artwork renders in the packaged application's live preview.

## [1.2.2] - 2026-09-08

### Fixed

- Load, preview, and raster-export oversized 8-bit strip-based TIFF composites that exceed PyMuPDF's image-page limit. (`a7eb2dd`)
- Preserve tagged physical dimensions and CMYK data while decoding the source in bounded strips. (`a7eb2dd`)

## [1.2.1] - 2026-08-31

### Added

- First public Windows installer, standalone executable, license bundle, and corresponding-source package.

### Fixed

- Preserve default-hidden Illustrator/PDF layers in PDF Preserve output.
- Load `.artboard-job` files opened from Windows Explorer.
