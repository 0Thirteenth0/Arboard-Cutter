"""Native desktop and packaged output checks."""
import tempfile
from pathlib import Path

import pymupdf as fitz

from src.artboard_cutter_core.jobs import (
    load_job,
    save_job,
)
from src.artboard_cutter_core.lossless_tiff_pdf import (
    export_lossless_tiff_pdf,
)
from src.artboard_cutter_core.profiles import (
    ArtworkProfile,
)
from src.artboard_cutter_core.raster_images import PIL_AVAILABLE, Image
from src.artboard_cutter_core.recovery import (
    SnapshotLock,
    new_snapshot_path,
)

from .compat import process_file, pt_to_mm


def _check_packaged_pdf_fidelity(root: Path) -> None:
    """Exercise the packaged JPEG decoder and full-precision PDF placement."""
    from PIL import ImageOps

    large = root / "large.pdf"
    with fitz.open() as doc:
        page = doc.new_page(width=72000, height=57000)
        page.draw_rect((36000, 28500, 54000, 42750), color=None, fill=(1, 0, 0))
        # Use the bundled multi-segment CMYK profile, independent of printers.
        page.insert_image((0, 0, 100, 100), pixmap=fitz.Pixmap(fitz.csCMYK, 1, 1, bytes(4), False))
        profile = next(
            doc.xref_stream(i) for i in range(1, doc.xref_length())
            if doc.xref_get_key(i, "N") == ("int", "4")
        )
        doc.save(large)
    proof = process_file(large, 0, [pt_to_mm(57.5)], pt_to_mm(100), 0, 72, root / "proof", preserve_vectors=True)
    with fitz.open(proof.output_paths[0]) as doc:
        bounds = doc[0].get_drawings()[0]["rect"]
        if any(abs(a - b) > .0001 for a, b in zip(bounds, (28.75, 50, 43.125, 75), strict=True)):
            raise RuntimeError("Packaged PDF self-test changed a vector's position.")

    photo = root / "inks.jpg"
    image = Image.new("CMYK", (144, 72), (13, 39, 91, 45))
    image.paste((76, 21, 0, 255), (0, 0, 72, 72))
    exif = Image.Exif()
    exif[274] = 6
    image.save(photo, icc_profile=profile, exif=exif, dpi=(72, 72))
    panel = process_file(photo, 0, [25.4], 50.8, 0, 72, root / "proof", preserve_vectors=True)
    with fitz.open(panel.output_paths[0]) as doc, Image.open(photo) as original:
        ref = doc[0].get_images()[0][0]
        icc = int(doc.xref_get_key(ref, "ColorSpace")[1].split()[1])
        if doc.xref_stream_raw(ref) != photo.read_bytes() or doc.xref_stream(icc) != profile:
            raise RuntimeError("Packaged PDF self-test changed JPEG data or its ICC profile.")
        if doc[0].get_pixmap(colorspace=fitz.csCMYK).samples != ImageOps.exif_transpose(original).tobytes():
            raise RuntimeError("Packaged PDF self-test changed JPEG inks or orientation.")


def check_engine() -> None:
    """Exercise TIFF codecs, ICC conversion and layered PDF placement."""
    if not PIL_AVAILABLE:
        raise RuntimeError("Pillow is unavailable in the packaged application.")
    with tempfile.TemporaryDirectory(prefix="artboard-cutter-self-test-") as td:
        root = Path(td)
        _check_packaged_pdf_fidelity(root)
        source = root / "source.png"
        image = Image.new("RGB", (48, 32))
        for x in range(image.width):
            for y in range(image.height):
                image.putpixel((x, y), (x * 5 % 256, y * 7 % 256, (x + y) * 3 % 256))
        image.save(source)
        result = process_file(
            source,
            bleed_mm=0,
            widths_mm=[48],
            height_mm=32,
            overlap_mm=0,
            dpi=72,
            output_root=root / "out",
            export_fmt="tiff",
            output_name="self-test",
        )
        output = result.output_paths[0]
        with Image.open(output) as checked:
            checked.load()
            if checked.format != "TIFF" or checked.mode != "RGB":
                raise RuntimeError("Packaged TIFF self-test produced an invalid output.")

        marked = process_file(
            source, 4, [20, 20], 24, 6, 72, root / "marks", overlap_mode="Left",
            preserve_vectors=True, overlap_marks=True, overlap_mark_opacity=37,
        )
        for i, path in enumerate(marked.output_paths):
            with fitz.open(path) as pdf:
                page = pdf[0]
                trim = tuple(round(pt_to_mm(x), 3) for x in page.trimbox)
                if trim != ((4, 4, 24, 28) if i == 0 else (0, 4, 26, 28)):
                    raise RuntimeError("Packaged PDF lost the finished panel size or the join material.")
                strokes = page.get_drawings()
                if len(strokes) != (2 if i == 0 else 0):
                    raise RuntimeError("Packaged overlap marks appeared on the wrong panel.")
                if strokes:
                    ink = strokes[-1]
                    limits = sorted(
                        sorted(round(pt_to_mm(p.y), 3) for p in (a, b)) for _, a, b in ink["items"]
                    )
                    if limits != [[0, 2], [30, 32]] or abs(ink["stroke_opacity"] - 0.37) > 1e-6:
                        raise RuntimeError("Packaged overlap mark length, alignment or opacity changed.")

        import numpy as np
        import tifffile

        from src.artboard_cutter_core.verification import original_image_xref

        split = process_file(
            source, 0, [10.033] * 3, 2.54, 2, 300, root / "split", export_fmt="tiff", overlap_mode="Shared",
        )
        a, b, c = (tifffile.imread(path) for path in split.output_paths)
        if [im.shape[1] for im in (a, b, c)] != [130, 142, 131]:
            raise RuntimeError("Packaged TIFF panels used the wrong horizontal pixel grid.")
        if not np.array_equal(a[:, -23:], b[:, :23]) or not np.array_equal(b[:, -24:], c[:, :24]):
            raise RuntimeError("Packaged TIFF output lost registration across a join.")

        png = root / "transparent.png"
        rgba = np.array([[[97, 173, 81, 0], [97, 173, 81, 64], [19, 23, 67, 255]]], dtype=np.uint8)
        Image.fromarray(rgba).save(png)
        png_pdf = process_file(png, 0, [3], 1, 0, 72, root / "png", preserve_vectors=True)
        with fitz.open(png_pdf.output_paths[0]) as pdf:
            image_ref, mask = pdf[0].get_images()[0][:2]
            if pdf.xref_stream(image_ref) != rgba[..., :3].tobytes() or pdf.xref_stream(mask) != rgba[..., 3].tobytes():
                raise RuntimeError("Packaged Lossless PDF self-test changed PNG color or alpha samples.")

        jpeg_tiff = root / "jpeg-tables.tif"
        image.save(jpeg_tiff, compression="jpeg")
        jpeg_pdf = process_file(jpeg_tiff, 0, [48], 32, 0, 72, root / "jpeg", preserve_vectors=True)
        with fitz.open(jpeg_pdf.output_paths[0]) as pdf:
            ref = pdf[0].get_images()[0][0]
            if pdf.xref_stream(ref) != tifffile.imread(jpeg_tiff).tobytes():
                raise RuntimeError("Packaged Lossless PDF self-test changed JPEG-compressed TIFF pixels.")

        # These extensions load on demand. Test the frozen program's real
        # codec imports and exported samples, including the low byte.
        rng = np.random.default_rng(17)
        for codec in ("jpeg2000", "jpegxl", "jpegxr", "lerc", "lzma", "zstd", "deflate", "packbits", "lzw", "webp"):
            for depth in ((8,) if codec == "webp" else (8, 16)):
                samples = rng.integers(0, 1 << depth, size=(32, 32, 3), dtype=f"uint{depth}")
                fixture = root / f"{codec}-{depth}.tif"
                tifffile.imwrite(fixture, samples, photometric="rgb", compression=codec)
                panel = process_file(fixture, 0, [32], 32, 0, 72, root / "codecs", preserve_vectors=True)
                with fitz.open(panel.output_paths[0]) as pdf:
                    info = pdf[0].get_images()[0]
                    if info[4] != depth or pdf.xref_stream(info[0]) != samples.astype(f">u{depth // 8}").tobytes():
                        raise RuntimeError(f"Packaged {codec} TIFF changed {depth}-bit samples.")

        lossless_source = root / "lossless-source.tif"
        pixels = np.array([[[10, 20, 30], [40, 50, 60]]], dtype=np.uint8)
        tifffile.imwrite(lossless_source, pixels, photometric="rgb", compression="lzw", rowsperstrip=1)
        lossless_outputs = export_lossless_tiff_pdf(
            lossless_source,
            page_index=0,
            widths_mm=[2],
            height_mm=1,
            bleed_mm=0,
            overlap_mm=0,
            overlap_mode="shared",
            base_name="lossless-self-test",
            outdir=root / "lossless-out",
        )
        pdf = fitz.open(lossless_outputs[0])
        try:
            page = pdf.load_page(0)
            embedded = fitz.Pixmap(pdf, page.get_images(full=True)[0][0])
            if bytes(embedded.samples) != pixels.tobytes():
                raise RuntimeError("Packaged Lossless PDF self-test changed TIFF pixels.")
        finally:
            pdf.close()

        from PIL import ImageCms

        profile = root / "sRGB.icc"
        profile.write_bytes(ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes())
        process_file(
            source, 0, [48], 32, 0, 72, root / "color", icc_mode="Convert", icc_profile_path=str(profile)
        )

        # A transparent key and its opaque neighbor share their high byte.
        # Exercise the bundled full-depth PNG decoder on the Raster path too.
        import struct
        import zlib

        import imagecodecs

        def chunk(tag, data):
            return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

        key = (18500, 8000, 41234)
        stripes = np.full((32, 96, 3), key, np.uint16)
        stripes[:, 32:64, 0] += 1
        stripes[:, 64:] = [65535, 0, 0]
        raw = imagecodecs.png_encode(stripes)
        metadata = chunk(b"iCCP", b"sRGB\0\0" + zlib.compress(profile.read_bytes()))
        metadata += chunk(b"tRNS", struct.pack(">3H", *key))
        keyed = root / "keyed.png"
        keyed.write_bytes(raw[:33] + metadata + raw[33:])
        result = process_file(
            keyed, 0, [96 * 25.4 / 72], 32 * 25.4 / 72, 0, 72, root / "color",
            icc_mode="Embed only", icc_profile_path=str(profile),
        )
        with fitz.open(result.output_paths[0]) as pdf:
            data = pdf.xref_stream(pdf[0].get_images()[0][0])
            colors = np.frombuffer(data, np.uint8).reshape(32, 96, 3)[16, [16, 48, 80]]
            if colors.tolist() != [[255, 255, 255], [72, 31, 161], [255, 0, 0]]:
                raise RuntimeError("Packaged Raster self-test changed PNG transparency.")

        lines = root / "lines.png"
        pattern = np.full((800, 300, 3), 255, np.uint8)
        pattern[[341, 685]] = 0
        Image.fromarray(pattern).save(lines)
        result = process_file(lines, 0, [25.4], 50.8, 0, 300, root / "lines", export_fmt="tiff")
        if np.flatnonzero(tifffile.imread(result.output_paths[0])[:, 150, 0] < 128).tolist() != [256, 514]:
            raise RuntimeError("Packaged TIFF self-test changed fine horizontal lines.")

        pixels16 = np.array([[[0, 1, 255], [256, 257, 258], [32768, 65534, 65535]]], dtype=np.uint16)
        for codec, order, tag in (("lzw", ">", None), ("deflate", "<", "unassalpha"), ("lzw", ">", "assocalpha")):
            source16 = root / f"lossless-16-{codec}-{tag}.tif"
            samples = pixels16
            if tag == "assocalpha":
                # The first strip uses workers. The short final strip is serial.
                opacity = np.arange(64 * 128, dtype=np.uint16).reshape(64, 128) * 8
                samples = np.stack((opacity, opacity // 2, opacity // 4, opacity), axis=2)
            elif tag:
                alpha = np.array([[[0], [32769], [65535]]], dtype=np.uint16)
                samples = np.concatenate([pixels16, alpha], axis=2)
            tifffile.imwrite(
                source16, samples, photometric="rgb", compression=codec, predictor=True,
                byteorder=order, extrasamples=tag, rowsperstrip=37, iccprofile=profile.read_bytes(),
            )
            result = process_file(source16, 0, [3], 1, 0, 72, root / "lossless-out", preserve_vectors=True)
            with fitz.open(result.output_paths[0]) as pdf:
                image, mask = pdf[0].get_images()[0][:2]
                original = original_image_xref(pdf, image)
                # The export verifier compares the embedded ICC profile. Decode
                # the tiny image stream too, since a pixmap discards the low byte.
                if (
                    pdf.xref_get_key(image, "BitsPerComponent") != ("int", "16")
                    or pdf.xref_stream(original) != samples[:, :, :3].astype(">u2").tobytes()
                ):
                    raise RuntimeError(f"Packaged Lossless PDF self-test changed 16-bit {codec} TIFF pixels.")
                if tag and (not mask or pdf.xref_stream(mask) != samples[:, :, 3].astype(">u2").tobytes()):
                    raise RuntimeError(f"Packaged Lossless PDF self-test changed 16-bit {tag} TIFF alpha.")
                if tag == "assocalpha":
                    original_mask = int(pdf.xref_get_key(original, "SMask")[1].split()[0])
                    display = np.empty_like(samples[:, :, :3])
                    display[:] = [65535, 32768, 16384]
                    display[0, 0] = 0
                    if (
                        pdf.xref_get_key(original, "DecodeParms/Predictor") != ("int", "15")
                        or pdf.xref_stream(original_mask) != pdf.xref_stream(mask)
                        or pdf.xref_stream(image) != display.astype(">u2").tobytes()
                    ):
                        raise RuntimeError("Packaged Lossless PDF self-test changed the transparency display copy.")

        layered = root / "layered.pdf"
        with fitz.open() as doc:
            page = doc.new_page(width=144, height=72)
            guide = doc.add_ocg("Guide", on=False)
            doc.xref_set_key(guide, "Usage/Print/PrintState", "/ON")
            doc.xref_set_key(
                doc.pdf_catalog(), "OCProperties/D/AS",
                f"[<< /Event /Print /Category [/Print] /OCGs [{guide} 0 R] >>]",
            )
            page.draw_rect((0, 0, 72, 72), color=None, fill=(1, 0, 0))
            page.draw_rect((72, 0, 144, 72), color=None, fill=(0, 0, 1), oc=guide)
            mark = page.add_rect_annot((12, 12, 24, 24))
            mark.set_colors(fill=(0, 1, 0))
            mark.set_flags(fitz.PDF_ANNOT_IS_PRINT)
            mark.update()
            page.set_rotation(90)
            doc.save(layered)
        result = process_file(layered, 0, [25.4], 50.8, 0, 72, root / "vector", preserve_vectors=True)
        with fitz.open(result.output_paths[0]) as pdf:
            pix = pdf[0].get_pixmap(alpha=False)
            if pix.pixel(36, 36) != (255, 0, 0) or pix.pixel(36, 108) != (255, 255, 255):
                raise RuntimeError("Packaged PDF self-test changed rotation or layer visibility.")
            if pix.pixel(54, 18) != (0, 255, 0):
                raise RuntimeError("Packaged PDF self-test lost a printable annotation.")
        result = process_file(layered, 0, [25.4], 50.8, 0, 72, root / "printed")
        with fitz.open(result.output_paths[0]) as pdf:
            if pdf[0].get_pixmap(alpha=False).pixel(36, 108) != (0, 0, 255):
                raise RuntimeError("Packaged Raster self-test omitted a print-only layer.")

        snapshot = new_snapshot_path(root / "session-recovery.artboard-job.json")
        lock = SnapshotLock(snapshot)
        try:
            save_job(snapshot, [ArtworkProfile(str(layered), output_status="Pending")])
            if load_job(snapshot)[0].output_status != "Pending":
                raise RuntimeError("Packaged recovery lost a pending job.")
            snapshot.unlink()
        finally:
            lock.close()


def check_desktop(app):
    """Run an actual three-panel export through the window's worker pipeline."""
    from dataclasses import replace
    from time import monotonic, sleep

    from PySide6.QtCore import QEvent, QPointF, Qt, QTimer
    from PySide6.QtGui import QFontDatabase, QMouseEvent, QPixmap
    from PySide6.QtWidgets import QMessageBox

    from src.artboard_cutter_desk import look
    from src.artboard_cutter_desk.window import Desk

    from .backend import SAMPLE_PATH

    with tempfile.TemporaryDirectory(prefix="artboard-qt-check-") as directory:
        root = Path(directory)
        window = Desk()
        look.font()
        if "Barlow" not in QFontDatabase.families() or look.icon("crop").isNull():
            raise RuntimeError("The fonts or icons are missing from this build.")
        for name in ("tick", "down", "down-off"):
            if QPixmap(str(look.FOLDER.parent / f"{name}.svg")).isNull():
                raise RuntimeError(f"The {name} mark is missing from this build, or can't be drawn.")
        warnings = []
        window.message = lambda title, text, **kwargs: warnings.append(f"{title}: {text}")
        window.confirm = lambda title, text: warnings.append(f"Asked: {title}")
        window.set_directory(root)
        window.add_files([SAMPLE_PATH], sample=True)

        def wait(*, closing=False):
            deadline = monotonic() + 35
            while not window._closed and (closing or window.workers.pending or window.busy):
                app.processEvents()
                if monotonic() >= deadline:
                    raise TimeoutError("The desktop self-test did not finish.")
                sleep(.003)
            app.processEvents()
            if warnings:
                raise RuntimeError("\n".join(warnings))

        wait()
        if (window.windowIcon().isNull() or window.grab().isNull() or
                window.canvas.image.isNull() or not window.run.isEnabled()):
            raise RuntimeError("The Qt workspace failed to load the sample.")
        job = root / "Jobs" / "Harbor.artboard-job"
        window.save_job_path(job)
        wait()
        window.replace_queue([])
        window.set_directory(root / "Other prints")
        window.load_job_path(job)
        wait()
        if window.directory != root or window.folder.text() != str(root):
            raise RuntimeError("The saved sample job did not restore its print folder.")
        window.run.click()
        wait()
        if window.profile.output_status != "Done":
            raise RuntimeError("The test queue failed to export.")
        for number, width in enumerate((1030, 1040, 1030), 1):
            with fitz.open(root / f"Harbor_{number}.pdf") as panel:
                rect = panel[0].rect
                if abs(pt_to_mm(rect.width) - width) > .01 or abs(pt_to_mm(rect.height) - 1520) > .01:
                    raise RuntimeError("Wrong dimensions in the sample panel.")
        window.set_directory(root / "screen")
        window.piece_editor.modes.button(1).click()
        window.run.click()
        wait()
        if window.profile.output_status != "Done":
            raise RuntimeError("The LED layout failed to export.")
        for number, (width, height) in enumerate(((780, 1520), (1540, 395), (1540, 395), (780, 1520)), 1):
            with fitz.open(root / "screen" / f"Harbor_{number}.pdf") as panel:
                rect = panel[0].rect
                if abs(pt_to_mm(rect.width) - width) > .01 or abs(pt_to_mm(rect.height) - height) > .01:
                    raise RuntimeError("The packaged screen opening changed the printed dimensions.")
                if number in (1, 4):
                    # The former stepped clip left the last 10 mm white
                    # beside the opening. Probe halfway into that strip.
                    pix = panel[0].get_pixmap(matrix=fitz.Matrix(25.4 / 72, 25.4 / 72))
                    if pix.pixel(775 if number == 1 else 5, 760) == (255, 255, 255):
                        raise RuntimeError("The side overlap lost artwork beside the opening.")
                ink = [d for d in panel[0].get_drawings() if abs((d.get("stroke_opacity") or 0) - .20) < 1e-6]
                if len(ink) != 1:
                    raise RuntimeError("The screen surround lost its 20% marks.")
                spans = sorted(sorted(round(pt_to_mm(p.y), 2) for p in (a, b)) for _, a, b in ink[0]["items"])
                expected = {2: [[0, 5], [0, 5]], 3: [[390, 395], [390, 395]]}
                if spans != expected.get(number, [[0, 5], [1515, 1520]]):
                    raise RuntimeError("The screen surround has a missing or misplaced outside mark.")
        window.piece_editor.modes.button(2).click()
        if len(window.profile.cuts.pieces) != 4:
            raise RuntimeError("Conversion to manual panels lost the LED opening.")
        window.overlap.setText("12")
        if window.canvas.panels[0].outer_width != 766:
            raise RuntimeError("Bleed overrode the smaller full-side overlap.")
        other = root / "Second.pdf"
        other.write_bytes(SAMPLE_PATH.read_bytes())
        window.add_files([other])
        wait()
        canvas = window.canvas
        if len(canvas.scene.rects) != 2 or window.grab().isNull():
            raise RuntimeError("The shared canvas failed to display both artboards.")
        window.pick_board(next(reversed(window.profiles)))
        wait()
        if window.inspector.parentWidget() is not canvas or window.inspector.isHidden():
            raise RuntimeError("Selecting a second artboard failed to open its floating inspector.")
        window.select_artboard(False)
        if window.tree.checked or window.run.isEnabled():
            raise RuntimeError("Clearing selection left jobs ready for export.")
        left = Qt.MouseButton.LeftButton
        for kind, pos, buttons in (
            (QEvent.Type.MouseButtonPress, QPointF(30, 30), left),  # clear of the rulers
            (QEvent.Type.MouseButtonRelease, QPointF(canvas.width()-2, canvas.height()-2), Qt.MouseButton.NoButton),
        ):
            app.sendEvent(canvas, QMouseEvent(kind, pos, canvas.mapToGlobal(pos), left, buttons,
                                              Qt.KeyboardModifier.ShiftModifier))
        if (canvas.selected_boards != set(window.profiles) or window.tree.checked != canvas.selected_boards
                or set(window.tree.selected_keys()) != canvas.selected_boards or window.inspector.isVisible()
                or not window.run.isEnabled() or window.run.text().strip() != "Export selected"):
            raise RuntimeError("Shift-drag failed to select both artboards for export.")
        window.set_directory(root)
        # Exercise the spawned interpreter in the actual one-file build.
        large = root / "Large.png"
        Image.new("RGB", (1100, 700), (20, 50, 80)).save(large, compress_level=0)
        window.replace_queue([])
        window.add_files([large])
        wait()
        if window.workers.renderer.process is None or window.canvas.image.isNull():
            raise RuntimeError("The packaged renderer did not start or display a large preview.")
        row = replace(window.profile, selected=True, panel_widths="110", height_mm="70", bleed_mm="0",
                      overlap_mm="0", export_mode="PDF Preserve")
        row.apply_export_mode_rules()
        window.replace_queue([row])
        wait()
        window.run.click()
        wait()
        if window.profile.output_status != "Done":
            raise RuntimeError("The packaged renderer failed to export.")
        with fitz.open(root / "Large_1.pdf") as panel:
            pixels = panel[0].get_pixmap()
            if pixels.pixel(30, 30) != (20, 50, 80):
                raise RuntimeError("The packaged renderer changed the PNG colors.")
        closing_job = root / "Closing.artboard-job"
        window.save_job_path(closing_job)
        wait()
        window.height_edit.setText("72")

        def choose_save():
            dialog = app.activeModalWidget()
            if isinstance(dialog, QMessageBox):
                dialog.button(QMessageBox.StandardButton.Save).click()

        QTimer.singleShot(0, choose_save)
        window.close()
        wait(closing=True)
        if load_job(closing_job)[0].height_mm != "72":
            raise RuntimeError("Closing did not save the latest artwork edit.")
        if not window._closed or window.session.path.exists() or window.workers.renderer.process is not None:
            raise RuntimeError("The test window did not release recovery on exit.")


def run_packaged_self_test(app):
    """Keep test jobs, preferences and file logging out of the operator's session."""
    import logging
    import os

    previous = os.environ.get("LOCALAPPDATA")
    with tempfile.TemporaryDirectory(prefix="artboard-self-test-") as folder:
        os.environ["LOCALAPPDATA"] = folder
        try:
            check_desktop(app)
            check_engine()
        finally:
            for name in ("export", "vector_export", "gui"):
                logger = logging.getLogger("artboard_cutter." + name)
                for handler in logger.handlers.copy():
                    if hasattr(handler, "baseFilename") and Path(handler.baseFilename).is_relative_to(folder):
                        handler.close()
                        logger.removeHandler(handler)
            if previous is None:
                os.environ.pop("LOCALAPPDATA", None)
            else:
                os.environ["LOCALAPPDATA"] = previous
