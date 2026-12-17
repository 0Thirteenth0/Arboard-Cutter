from __future__ import annotations

import logging
from contextlib import contextmanager
from pathlib import Path

try:
    import pymupdf as fitz
except ImportError:
    import fitz  # type: ignore

from .color_management import normalize_icc_mode, prepare_color_management
from .errors import ExportCancelled
from .layout import compute_panel_layout
from .logging_config import log_event
from .output_io import OutputPlan, StagedOutputSet, build_output_paths
from .pdf_io import _TiffPage, force_page_boxes
from .raster_images import PIL_AVAILABLE, pixmap_to_pil, save_raster_pil
from .units import compute_scale_matrix, mm_to_pt, pt_to_mm
from .vector_export import print_pixmap, printable_page
from .verification import RasterPdfSpec, verify_pdf_output, verify_raster_output

MAX_MP = 150
MAX_RENDER_BYTES = 500_000_000
MIN_RASTER_DPI = 72
MAX_JPEG_DIMENSION = 65_500
TIFF_BAND_ROWS = 256
MAX_TIFF_BAND_BYTES = 64_000_000
BIGTIFF_THRESHOLD = 3_800_000_000
_COLORSPACES = {"CMYK": fitz.csCMYK, "RGB": fitz.csRGB, "L": fitz.csGRAY}


def render_dimensions(width_pt: float, height_pt: float, dpi: int) -> tuple[int, int]:
    """The integer grid used by preflight and the actual writer."""
    return max(1, round(width_pt / 72 * dpi)), max(1, round(height_pt / 72 * dpi))


def choose_safe_raster_dpi(
    panel_sizes_pt, requested_dpi: int, color_mode: str, export_format: str = "pdf",
) -> tuple[int, int]:
    """Choose one safe DPI for full-frame JPG/PDF renders."""
    requested = int(requested_dpi)
    components = 4 if str(color_mode).upper() == "CMYK" else 3
    allowed_pixels = min(MAX_MP * 1_000_000, MAX_RENDER_BYTES // components)
    jpeg = export_format.lower() in {"jpg", "jpeg"}
    sizes = tuple(panel_sizes_pt)

    def limits(dpi):
        dimensions = [render_dimensions(w, h, dpi) for w, h in sizes]
        return max(w * h for w, h in dimensions), max(max(size) for size in dimensions)

    max_pixels, longest = limits(requested)
    if max_pixels <= allowed_pixels and (not jpeg or longest <= MAX_JPEG_DIMENSION):
        return requested, max_pixels
    smallest_pixels, longest_at_min_dpi = limits(MIN_RASTER_DPI)
    if jpeg and longest_at_min_dpi > MAX_JPEG_DIMENSION:
        raise ValueError(
            f"JPEG dimensions cannot exceed {MAX_JPEG_DIMENSION:,} pixels per axis. "
            f"The panel is too long at {MIN_RASTER_DPI} DPI. Split it or use TIFF."
        )
    if smallest_pixels > allowed_pixels:
        raise ValueError(
            f"The largest panel is too large to render safely even at {MIN_RASTER_DPI} DPI. "
            "Reduce its dimensions or use Lossless PDF."
        )
    # Rounding and clamping a very narrow panel to one pixel make a
    # continuous area estimate unsafe. The actual pixel grid is monotonic.
    low, high = MIN_RASTER_DPI, requested
    while high - low > 1:
        middle = (low + high) // 2
        pixels, longest = limits(middle)
        if pixels <= allowed_pixels and (not jpeg or longest <= MAX_JPEG_DIMENSION):
            low = middle
        else:
            high = middle
    return low, max_pixels


def should_use_bigtiff(width: int, height: int, components: int) -> bool:
    return int(width) * int(height) * int(components) >= BIGTIFF_THRESHOLD


def tiff_band_rows(width: int, components: int) -> int:
    """Choose a strip height that keeps uncompressed TIFF bands near 64 MB or less."""
    row_bytes = max(1, int(width)) * max(1, int(components))
    return max(1, min(TIFF_BAND_ROWS, MAX_TIFF_BAND_BYTES // row_bytes))


def _pixmap_is_unicolor(pix) -> bool:
    value = getattr(pix, "is_unicolor", False)
    return bool(value() if callable(value) else value)


def _image_varies(image) -> bool:
    """Check the RGB or CMYK samples sent to the encoder after ICC conversion."""
    return any(low != high for low, high in image.getextrema())


def _profiled_png(path, index):
    """Resolve PNG transparency at the original precision before reducing to eight bits."""
    import numpy as np
    from PIL import Image

    from .lossless_png import read_lossless_png

    layout, _, blocks = read_lossless_png(path, index, allow_orientation=True, max_pixels=MAX_RENDER_BYTES // 4)
    # libpng expands tRNS keys before dropping the low byte, and keeps
    # grayscale + alpha as two planes even when the depth is 16 bits.
    samples = np.empty((layout.height, layout.width, layout.components), dtype=np.uint8)
    full = (1 << layout.bits) - 1
    for row, pixels in blocks():
        color = pixels[:, :, :layout.components]
        if layout.bits == 16:
            color = color >> 8
        if layout.alpha:
            opacity = pixels[:, :, -1:].astype(np.uint32)
            # Use the original opacity when flattening the 8-bit raster
            # channels over paper. Round once after the composite.
            color = (color * opacity + 255 * (full - opacity) + full // 2) // full
        samples[row:row + len(pixels)] = color
    return Image.fromarray(samples[:, :, 0] if layout.components == 1 else samples)


class _ProfiledBitmap:
    """Resize the source samples before assigning or transforming their profile."""

    def __init__(self, image, rect, profile):
        self.rect = rect
        if image.mode not in ("L", "RGB", "CMYK"):
            raise ValueError(f"Cannot preserve profiled {image.mode} samples. Use a grayscale, RGB or CMYK image.")
        self.image = image
        self.raw_rgb_icc = profile if image.mode == "RGB" else None
        self.raw_gray_icc = profile if image.mode == "L" else None
        self.raw_cmyk_icc = profile if image.mode == "CMYK" else None

    def crop(self, clip, width, height, mode):
        from PIL import Image

        sx, sy = self.image.width / self.rect.width, self.image.height / self.rect.height
        box = (
            max(0, (clip.x0 - self.rect.x0) * sx),
            max(0, (clip.y0 - self.rect.y0) * sy),
            min(self.image.width, (clip.x1 - self.rect.x0) * sx),
            min(self.image.height, (clip.y1 - self.rect.y0) * sy),
        )
        cropped = self.image.resize((width, height), resample=Image.Resampling.BOX, box=box)
        return cropped if cropped.mode == mode else cropped.convert(mode)


@contextmanager
def _raster_page(doc, index, source_path, icc_mode, color_mode):
    """Avoid a lossy sRGB round trip for profiled JPEG and PNG sources."""
    page = doc.load_page(index)
    path = source_path or getattr(doc, "name", "")
    icc_mode = normalize_icc_mode(icc_mode)
    cmyk = str(color_mode).upper() == "CMYK"
    if (
        not path or getattr(doc, "is_pdf", False) or icc_mode == "Off"
        or Path(path).suffix.lower() not in {".jpg", ".jpeg", ".png"}
    ):
        yield page
        return
    from PIL import Image, ImageOps

    if Path(path).suffix.lower() == ".png":
        from .lossless_png import png_profile

        # PNG has no CMYK samples. Keep the same renderer and ink separation
        # as Off when assigning an output profile across color models.
        if cmyk and icc_mode == "Embed only":
            yield page
            return
        profile = png_profile(Path(path))
        if profile:
            image = _profiled_png(Path(path), index)
            orientation = getattr(page, "orientation", 1)
            if orientation != 1:
                image.getexif()[274] = orientation
                ImageOps.exif_transpose(image, in_place=True)
            yield _ProfiledBitmap(image, page.rect, profile)
        else:
            yield page
        return
    with Image.open(path) as image:
        profile = image.info.get("icc_profile")
        if not profile or (icc_mode == "Embed only" and (image.mode == "CMYK") != cmyk):
            yield page
            return
        if image.width * image.height * 4 > MAX_RENDER_BYTES:
            raise ValueError("Profiled JPEG is too large for direct color handling. Use a TIFF source.")
        if image.format == "JPEG":
            ImageOps.exif_transpose(image, in_place=True)
        yield _ProfiledBitmap(image, page.rect, profile)


def _draw_window_size(page, width, height, color_management):
    """Keep the source sampling grid independent of output format and TIFF strips."""
    channels = max(_COLORSPACES[color_management.output_mode].n, _COLORSPACES[color_management.render_mode].n)
    limit = max(1, MAX_TIFF_BAND_BYTES // (width * channels))
    # Guard MuPDF's filter at interior boundaries. Pillow already samples
    # the source image directly and its exact box defines its output grid.
    margin = 0 if height <= limit or isinstance(page, _ProfiledBitmap) else min(8, limit // 4)
    return limit - 2 * margin, margin


def _render_crop(page, clip, width: int, height: int, color_management, *, draw_window=None, cancel_check=None):
    if draw_window:
        rows, margin = draw_window
        if height > rows:
            # MuPDF restarts fixed-point sampling at each draw. Use the same
            # windows as the TIFF writer and fill the final pixmap in place.
            colorspace = _COLORSPACES[color_management.render_mode]
            result = fitz.Pixmap(colorspace, fitz.IRect(0, 0, width, height), False)
            for start in range(0, height, rows):
                if cancel_check and cancel_check():
                    raise ExportCancelled("Export cancelled.")
                stop = min(start + rows, height)
                window = _render_window(page, clip, width, height, color_management, (start, stop), margin)
                result.samples_mv[start * result.stride:stop * result.stride] = window.samples_mv
                del window
            return result
    return _render_window(page, clip, width, height, color_management)


def _render_window(page, clip, width, height, color_management, rows=None, margin=0):
    start, stop = rows or (0, height)
    native = isinstance(page, (_TiffPage, _ProfiledBitmap))
    # Use the full panel's transform even when MuPDF is only drawing a
    # window. A fresh transform for each strip changes nearest-pixel ties.
    matrix = clip.torect(fitz.Rect(0, 0, width, height))
    if rows:
        clip = fitz.Rect(
            clip.x0, clip.y0 + clip.height * max(0, start - margin) / height,
            clip.x1, clip.y0 + clip.height * min(height, stop + margin) / height,
        )
    height = stop - start
    if isinstance(page, _ProfiledBitmap):
        return _pixmap_from_pil(page.crop(clip, width, height, color_management.render_mode))
    colorspace = _COLORSPACES[color_management.render_mode]
    # Convert consumes the original profiled samples, and Embed only leaves
    # them unchanged. Default RGB, like preview, uses the display transform.
    kwargs = {"raw_samples": True} if isinstance(page, _TiffPage) and color_management.mode != "Off" else {}
    pix = print_pixmap(page, matrix=matrix, clip=clip, colorspace=colorspace, alpha=False, **kwargs)
    left, top = -pix.x, (0 if native else start) - pix.y
    if not left and not top and (pix.width, pix.height) == (width, height):
        return pix
    # MuPDF can still round one edge outwards due to floating point error
    # on very large pages. Discard the outside pixels without rescaling.
    if left < 0 or top < 0 or left + width > pix.width or top + height > pix.height:
        raise RuntimeError("The raster engine did not render the entire requested crop.")
    if pix.width == width:
        samples = pix.samples_mv[top * pix.stride:(top + height) * pix.stride]
        return fitz.Pixmap(colorspace, width, height, bytes(samples), False)
    return _pixmap_from_pil(pixmap_to_pil(pix).crop((left, top, left + width, top + height)))


def _source_crop_varies(page, clip_src, sx: float, sy: float, color_management, rendered_color) -> bool:
    diagnostic_dpi = 12
    width = max(1, round(clip_src.width * sx * diagnostic_dpi / 72.0))
    height = max(1, round(clip_src.height * sy * diagnostic_dpi / 72.0))
    diagnostic = _render_crop(page, clip_src, width, height, color_management)
    if _pixmap_is_unicolor(diagnostic):
        return False
    # A reduced bitmap can mix the neighboring panel into the outermost
    # column even at an exact seam. Only discount that column when the
    # whole interior agrees with the actual full-resolution solid color.
    left = int(clip_src.x0 > page.rect.x0 + 1e-6)
    right = width - int(clip_src.x1 < page.rect.x1 - 1e-6)
    if (left == 0 and right == width) or left >= right:
        return True
    interior = pixmap_to_pil(diagnostic).crop((left, 0, right, height))
    return _image_varies(interior) or (rendered_color is not None and diagnostic.pixel(left, 0) != rendered_color)


def _raise_if_silent_blank_render(
    page, render_varies, clip_src, sx: float, sy: float, color_management, rendered_color=None,
) -> None:
    """Detect MuPDF's oversized-image failure mode where it returns blank pixels without raising."""
    # The native decoder validates every source block. A fine pattern
    # can genuinely average to one color on this grid but vary at 12 DPI.
    if isinstance(page, (_TiffPage, _ProfiledBitmap)) or render_varies:
        return
    if _source_crop_varies(page, clip_src, sx, sy, color_management, rendered_color):
        raise RuntimeError(
            "The raster engine returned a blank high-resolution panel even though the source crop contains artwork. "
            "Try a lower DPI or use Lossless PDF."
        )


def _pixmap_from_pil(image):
    return fitz.Pixmap(_COLORSPACES[image.mode], image.width, image.height, image.tobytes(), False)


def _embed_pdf_profile(doc, image_xref: int, profile_bytes: bytes | None, profile_name: str, components: int) -> None:
    if not profile_bytes:
        return
    profile_xref = doc.get_new_xref()
    alternate = "/DeviceCMYK" if components == 4 else "/DeviceRGB"
    doc.update_object(profile_xref, f"<< /N {components} /Alternate {alternate} >>")
    doc.update_stream(profile_xref, profile_bytes)
    # The image's own color space takes precedence when interpreting samples.
    # Replace the default profile inserted with the pixmap, using the same
    # profile stream for the image and the document output intent.
    doc.xref_set_key(image_xref, "ColorSpace", f"[/ICCBased {profile_xref} 0 R]")
    intent_xref = doc.get_new_xref()
    identifier = (profile_name or "Output ICC profile").encode("utf-8").hex().upper()
    doc.update_object(
        intent_xref,
        f"<< /Type /OutputIntent /S /GTS_PDFX /OutputConditionIdentifier <{identifier}> "
        f"/DestOutputProfile {profile_xref} 0 R >>",
    )
    doc.xref_set_key(doc.pdf_catalog(), "OutputIntents", f"[{intent_xref} 0 R]")


def _write_streaming_tiff(
    *,
    path: Path,
    page,
    clip_src,
    width_px: int,
    height_px: int,
    sx: float,
    sy: float,
    dpi: int,
    color_management,
    draw_window=None,
    cancel_check=None,
    log_cb=None,
) -> tuple[tuple[int, int], bool]:
    if not PIL_AVAILABLE:
        raise RuntimeError("TIFF export requires Pillow.")
    try:
        import numpy as np
        import tifffile

        # Import the extension directly. imagecodecs' package-level lazy
        # loader cannot reliably resolve optional codecs in one-file builds.
        from imagecodecs._zlib import zlib_encode
    except ImportError as exc:
        raise RuntimeError("Streaming TIFF export requires numpy, tifffile, and imagecodecs.") from exc

    output_mode = color_management.output_mode
    components = 4 if output_mode == "CMYK" else 3
    band_rows = tiff_band_rows(width_px, components)
    render_rows, margin = draw_window or (band_rows, 0)
    render_varies = False
    source_varies = False
    first_render = None

    def windows():
        nonlocal render_varies, source_varies, first_render
        first_output = None
        for row0 in range(0, height_px, render_rows):
            if cancel_check and cancel_check():
                raise ExportCancelled("Export cancelled.")
            pix = _render_window(
                page, clip_src, width_px, height_px, color_management,
                rows=(row0, min(height_px, row0 + render_rows)), margin=margin,
            )
            if not render_varies:
                if first_render is None:
                    first_render = pix.pixel(0, 0)
                render_varies = not _pixmap_is_unicolor(pix) or pix.pixel(0, 0) != first_render
            if color_management.transform is None:
                source_varies = render_varies
                yield pix.samples_mv
            else:
                band = color_management.apply(pixmap_to_pil(pix))
                # A profile can map different source colors to one output.
                # Include changes exactly between two uniform windows.
                if not source_varies:
                    if first_output is None:
                        first_output = band.getpixel((0, 0))
                    source_varies = _image_varies(band) or band.getpixel((0, 0)) != first_output
                yield memoryview(band.tobytes())
                del band
            del pix

    def strips():
        # Tifffile accepts one compressed strip per yield. Carry at most one
        # incomplete strip across windows and avoid copying complete strips.
        strip_bytes = width_px * components * band_rows
        tail = bytearray()
        for window in windows():
            while window:
                if cancel_check and cancel_check():
                    raise ExportCancelled("Export cancelled.")
                count = strip_bytes - len(tail)
                if not tail and len(window) >= strip_bytes:
                    yield zlib_encode(window[:strip_bytes])
                else:
                    tail.extend(window[:count])
                    if len(tail) == strip_bytes:
                        yield zlib_encode(tail)
                        tail.clear()
                window = window[count:]
        if tail:
            yield zlib_encode(tail)

    bigtiff = should_use_bigtiff(width_px, height_px, components)
    with tifffile.TiffWriter(str(path), bigtiff=bigtiff) as writer:
        writer.write(
            strips(),
            shape=(height_px, width_px, components),
            dtype=np.uint8,
            photometric="separated" if output_mode == "CMYK" else "rgb",
            planarconfig="contig",
            compression="deflate",
            predictor=False,
            rowsperstrip=band_rows,
            resolution=(dpi, dpi),
            resolutionunit="inch",
            iccprofile=color_management.profile_bytes,
            metadata=None,
            software="Artboard Cutter",
        )
    _raise_if_silent_blank_render(page, render_varies, clip_src, sx, sy, color_management, first_render)
    if log_cb:
        kind = "BigTIFF" if bigtiff else "TIFF"
        log_cb(f"[TIFF] streamed in {band_rows}-row bands ({kind}, Deflate)")
    return (width_px, height_px), source_varies


def export_artboards_streaming_from_src(
    src_doc,
    widths_mm,
    height_mm,
    bleed_mm,
    overlap_mm,
    overlap_mode,
    base_name,
    outdir: Path,
    dpi: int,
    export_fmt: str = "pdf",
    log_cb=None,
    page_index: int = 0,
    structured_logger: logging.Logger | None = None,
    overwrite: bool = False,
    cleanup_stale: bool = False,
    cancel_check=None,
    color_mode: str = "RGB",
    source_path: Path | None = None,
    icc_mode: str = "Off",
    icc_profile_path: str = "",
    rendering_intent: str = "Perceptual",
    verify_outputs: bool = True,
    output_plan: OutputPlan | None = None,
):
    with (
        printable_page(src_doc, page_index) as (print_doc, print_index),
        _raster_page(print_doc, print_index, source_path, icc_mode, color_mode) as page,
    ):
        src_rect = page.rect
        export_fmt_lc = (export_fmt or "pdf").lower()

        bleed_eff = max(0.0, float(bleed_mm))
        panel_layout, target_w_mm, overlap_mm = compute_panel_layout(widths_mm, bleed_eff, overlap_mm, overlap_mode)
        target_h_mm = height_mm + 2 * bleed_eff
        target_w_pt = mm_to_pt(target_w_mm)
        target_h_pt = mm_to_pt(target_h_mm)
        sx, sy = compute_scale_matrix(src_rect, target_w_pt, target_h_pt)
        final_paths = build_output_paths(outdir, base_name, len(panel_layout), export_fmt)
        panel_sizes_pt = [(mm_to_pt(p.outer_width), target_h_pt) for p in panel_layout]
        # TIFF is rendered in bounded bands, so it can retain the requested DPI.
        eff_dpi = int(dpi)
        if export_fmt_lc not in ("tif", "tiff"):
            eff_dpi, largest_requested_pixels = choose_safe_raster_dpi(panel_sizes_pt, dpi, color_mode, export_fmt_lc)

        if log_cb and eff_dpi != int(dpi):
            limits = f"the {MAX_RENDER_BYTES / 1e6:.0f} MB render budget"
            if export_fmt_lc in {"jpg", "jpeg"}:
                limits += f" and JPEG's {MAX_JPEG_DIMENSION:,}-pixel axis limit"
            log_cb(
                f"[SAFE] Largest panel requested ~{largest_requested_pixels / 1e6:.1f} MP in {color_mode.upper()}; "
                f"using {eff_dpi} DPI for every panel to stay within {limits}."
            )

        color_management = prepare_color_management(
            raw_rgb_icc=getattr(page, "raw_rgb_icc", None),
            raw_cmyk_icc=getattr(page, "raw_cmyk_icc", None),
            raw_gray_icc=getattr(page, "raw_gray_icc", None),
            color_mode=color_mode,
            icc_mode=icc_mode,
            output_profile_path=icc_profile_path,
            icc_profile_bytes=output_plan.icc_profile_bytes if output_plan else None,
            rendering_intent=rendering_intent,
        )
        if log_cb and color_management.mode != "Off":
            action = "converted to" if color_management.mode == "Convert" else "embedded"
            log_cb(f"[ICC] {action} {color_management.profile_name}")

        # Differently sized panels must restart their sampling at the same
        # source rows so that shared overlap stays registered. Native TIFF
        # uses area integration directly and can consume encoder-sized strips.
        draw_window = None
        if not isinstance(page, _TiffPage):
            max_width, height = render_dimensions(max(w for w, _ in panel_sizes_pt), target_h_pt, eff_dpi)
            draw_window = _draw_window_size(page, max_width, height, color_management)

        log_event(
            structured_logger,
            logging.INFO,
            "raster_export_start",
            base_name=base_name,
            target_size_mm=[target_w_mm, target_h_mm],
            overlap_mode=overlap_mode,
            scale=[sx, sy],
            requested_dpi=dpi,
            effective_dpi=eff_dpi,
            color_mode=color_mode,
            icc_mode=color_management.mode,
        )

        with StagedOutputSet(final_paths, overwrite=overwrite, cleanup_stale=cleanup_stale, plan=output_plan) as outputs:
            for idx, panel in enumerate(panel_layout):
                if cancel_check and cancel_check():
                    raise ExportCancelled("Export cancelled.")
                left_mm, right_mm = panel.outer_left, panel.outer_right
                x0_t, x1_t = mm_to_pt(left_mm), mm_to_pt(right_mm)
                w_t, h_t = panel_sizes_pt[idx]
                clip_src = fitz.Rect(
                    src_rect.x0 + x0_t / sx,
                    src_rect.y0,
                    src_rect.x0 + x1_t / sx,
                    src_rect.y0 + h_t / sy,
                )
                target_w_px, target_h_px = render_dimensions(w_t, h_t, eff_dpi)
                out_name = final_paths[idx].name
                out_path = outputs.stage_paths[idx]

                log_event(
                    structured_logger,
                    logging.INFO,
                    "raster_compute_crop",
                    panel=idx + 1,
                    crop_rect_mm=[left_mm, 0.0, right_mm, target_h_mm],
                    source_clip_pt=[clip_src.x0, clip_src.y0, clip_src.x1, clip_src.y1],
                    output_size_pt=[w_t, h_t],
                    dpi=eff_dpi,
                )

                if export_fmt_lc in ("tif", "tiff"):
                    expected_size, source_varies = _write_streaming_tiff(
                        path=out_path,
                        page=page,
                        clip_src=clip_src,
                        width_px=target_w_px,
                        height_px=target_h_px,
                        sx=sx,
                        sy=sy,
                        dpi=eff_dpi,
                        color_management=color_management,
                        draw_window=draw_window,
                        cancel_check=cancel_check,
                        log_cb=log_cb,
                    )
                    if verify_outputs:
                        result = verify_raster_output(
                            out_path,
                            expected_size=expected_size,
                            cancel_check=cancel_check,
                            expected_dpi=eff_dpi,
                            expected_mode=color_management.output_mode,
                            source_varies=source_varies,
                            expected_icc_profile=color_management.profile_bytes,
                        )
                        if log_cb:
                            log_cb(f"[VERIFY] {result.summary}")
                else:
                    pix = _render_crop(
                        page, clip_src, target_w_px, target_h_px, color_management,
                        draw_window=draw_window, cancel_check=cancel_check,
                    )
                    source_varies = not _pixmap_is_unicolor(pix)
                    _raise_if_silent_blank_render(page, source_varies, clip_src, sx, sy, color_management, pix.pixel(0, 0))
                    pil_im = pixmap_to_pil(pix) if PIL_AVAILABLE else None
                    if pil_im is not None:
                        pil_im = color_management.apply(pil_im)
                        if color_management.transform is not None:
                            source_varies = _image_varies(pil_im)

                    if export_fmt_lc == "pdf":
                        output_pix = _pixmap_from_pil(pil_im) if pil_im is not None else pix
                        out = fitz.open()
                        try:
                            out_page = out.new_page(width=w_t, height=h_t)
                            force_page_boxes(out_page)
                            image_xref = out_page.insert_image(out_page.rect, pixmap=output_pix, keep_proportion=False)
                            _embed_pdf_profile(
                                out,
                                image_xref,
                                color_management.profile_bytes,
                                color_management.profile_name,
                                4 if color_management.output_mode == "CMYK" else 3,
                            )
                            if verify_outputs:
                                raster_spec = RasterPdfSpec.capture(output_pix, out_page)
                            # Drop the now-unreferenced default pixmap profile.
                            out.save(out_path, garbage=1 if color_management.profile_bytes else 0)
                        finally:
                            out.close()
                        del pix, pil_im, output_pix
                        if verify_outputs:
                            result = verify_pdf_output(
                                out_path, expected_size_pt=(w_t, h_t), expected_icc_profile=color_management.profile_bytes,
                                expected_raster=raster_spec, source_varies=source_varies, check_cancelled=cancel_check,
                            )
                            if source_varies and result.uniform:
                                raise RuntimeError(
                                    f"Output verification failed for {out_name}: output is blank/uniform but source contains artwork."
                                )
                            if log_cb:
                                log_cb(f"[VERIFY] {result.summary}")
                    else:
                        if pil_im is None:
                            raise RuntimeError("JPG export requires Pillow.")
                        save_raster_pil(
                            pil_im,
                            out_path,
                            export_fmt_lc,
                            eff_dpi,
                            log_cb,
                            icc_profile=color_management.profile_bytes,
                        )
                        del pix, pil_im
                        if verify_outputs:
                            result = verify_raster_output(
                                out_path,
                                expected_size=(target_w_px, target_h_px),
                                cancel_check=cancel_check,
                                expected_dpi=eff_dpi,
                                expected_mode=color_management.output_mode,
                                source_varies=source_varies,
                                expected_icc_profile=color_management.profile_bytes,
                            )
                            if log_cb:
                                log_cb(f"[VERIFY] {result.summary}")

                if log_cb:
                    log_cb(
                        f"[CROP] {out_name}: x=[{pt_to_mm(x0_t):.3f},{pt_to_mm(x1_t):.3f}] mm  "
                        f"w={pt_to_mm(w_t):.3f} mm  h={pt_to_mm(h_t):.3f} mm  dpi={eff_dpi}"
                    )
            if cancel_check and cancel_check():
                raise ExportCancelled("Export cancelled.")
            outputs.commit(cancel_check=cancel_check)
        return final_paths
