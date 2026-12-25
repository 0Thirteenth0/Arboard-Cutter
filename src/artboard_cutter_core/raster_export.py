from __future__ import annotations

import hashlib
import logging
import math
from bisect import bisect_left, bisect_right
from contextlib import contextmanager
from functools import partial
from itertools import pairwise
from pathlib import Path
from typing import NamedTuple

import pymupdf as fitz

from .color_management import normalize_icc_mode, prepare_color_management
from .crop import Crop, crop_pdf_page, crop_rect
from .cuts import Cuts, CutSheet, build_layout
from .errors import ExportCancelled
from .logging_config import log_event
from .output_io import OutputPlan, StagedOutputSet, build_output_paths
from .overlap_marks import (
    DEFAULT_MARK_OPACITY,
    draw_pdf_marks,
    mark_strokes,
    paint_raster_marks,
    panel_marks,
    raster_mark_boxes,
    raster_mark_ranges,
    unmarked_rows,
)
from .pdf_io import (
    _OrientedPngPage,
    _TiffPage,
    checked_png_page,
    finished_trim_box,
    inset_render_clip,
    pdf_image_matrix,
    set_precise_page_boxes,
)
from .raster_images import PIL_AVAILABLE, pixmap_to_pil, save_raster_pil
from .units import compute_scale_matrix, mm_to_pt, pt_to_mm
from .vector_export import print_display_list, print_pixmap, printable_page
from .verification import (
    RasterPdfSpec,
    image_varies,
    jpeg_artwork_color,
    pixmap_is_unicolor,
    verify_pdf_output,
    verify_raster_output,
)

MAX_MP = 150
MAX_RENDER_BYTES = 500_000_000
MIN_RASTER_DPI = 72
MAX_JPEG_DIMENSION = 65_500
TIFF_BAND_ROWS = 256
MAX_TIFF_BAND_BYTES = 64_000_000
_IMAGE_WINDOW = 128
BIGTIFF_THRESHOLD = 3_800_000_000
_COLORSPACES = {"CMYK": fitz.csCMYK, "RGB": fitz.csRGB, "L": fitz.csGRAY}


def render_dimensions(width_pt: float, height_pt: float, dpi: int) -> tuple[int, int]:
    """The integer grid used by preflight and the actual writer."""
    return max(1, round(width_pt / 72 * dpi)), max(1, round(height_pt / 72 * dpi))


class PanelPixelGrid(NamedTuple):
    left: int
    right: int
    height: int
    top: int = 0

    @property
    def width(self):
        return max(1, self.right - self.left)


def _pixel_edge(mm: float, dpi: int) -> int:
    # Round a coordinate once. Stabilize half pixels after adding many
    # fractional panel widths in floating point.
    position = mm * dpi / 25.4
    return math.floor(position + 0.5 + max(1e-9, 8 * math.ulp(position)))


def panel_pixel_grids(panel_sizes_pt, dpi, layout=None) -> list[PanelPixelGrid]:
    """TIFF/JPG share a horizontal pixel grid. PDF sheets carry exact physical sizes."""
    if not layout:
        return [PanelPixelGrid(0, *render_dimensions(w, h, dpi)) for w, h in panel_sizes_pt]
    if isinstance(layout[0], CutSheet):
        return [
            PanelPixelGrid(_pixel_edge(p.outer_left, dpi), _pixel_edge(p.outer_right, dpi),
                           max(1, _pixel_edge(p.outer_bottom, dpi) - _pixel_edge(p.outer_top, dpi)),
                           _pixel_edge(p.outer_top, dpi))
            for p in layout
        ]
    height = render_dimensions(*panel_sizes_pt[0], dpi)[1]
    return [
        PanelPixelGrid(_pixel_edge(p.outer_left, dpi), _pixel_edge(p.outer_right, dpi), height)
        for p in layout
    ]


def choose_safe_raster_dpi(
    panel_sizes_pt, requested_dpi: int, color_mode: str, export_format: str = "pdf", *, layout=None,
) -> tuple[int, int]:
    """Choose one safe DPI for full-frame JPG/PDF renders."""
    requested = int(requested_dpi)
    components = 4 if str(color_mode).upper() == "CMYK" else 3
    allowed_pixels = min(MAX_MP * 1_000_000, MAX_RENDER_BYTES // components)
    jpeg = export_format.lower() in {"jpg", "jpeg"}
    sizes = tuple(panel_sizes_pt)

    def limits(dpi):
        grids = panel_pixel_grids(sizes, dpi, layout)
        return max(g.width * g.height for g in grids), max(max(g.width, g.height) for g in grids)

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
    # Check each candidate against the actual rounded spans, including
    # any extra column introduced by a fractional panel origin.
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
def _raster_page(doc, index, source_path, icc_mode, color_mode, cancel_check=None):
    """Avoid a lossy sRGB round trip for profiled JPEG and PNG sources."""
    page = doc.load_page(index)
    path = source_path or getattr(doc, "name", "")
    icc_mode = normalize_icc_mode(icc_mode)
    cmyk = str(color_mode).upper() == "CMYK"
    if (
        not path or getattr(doc, "is_pdf", False)
        or Path(path).suffix.lower() not in {".jpg", ".jpeg", ".png"}
    ):
        yield page
        return
    from PIL import Image, ImageOps

    if Path(path).suffix.lower() == ".png":
        with checked_png_page(page, path, cancel_check) as (page, profile):
            # Keep the renderer and ink separation of Off when assigning
            # a profile across color models.
            if not profile or icc_mode == "Off" or (cmyk and icc_mode == "Embed only"):
                yield page
                return
            image = _profiled_png(Path(path), index)
            orientation = getattr(page, "orientation", 1)
            if orientation != 1:
                image.getexif()[274] = orientation
                ImageOps.exif_transpose(image, in_place=True)
            yield _ProfiledBitmap(image, page.rect, profile)
        return
    if icc_mode == "Off":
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


def _shown(page):
    """The part of an image page that prints. A cropped PDF page already ends there."""
    return getattr(page, "shown_rect", page.rect)


def _draw_window_size(page, width, height, color_management, *, enlarged=False):
    """Keep the source sampling grid independent of output format and TIFF strips."""
    channels = max(_COLORSPACES[color_management.output_mode].n, _COLORSPACES[color_management.render_mode].n)
    limit = max(1, MAX_TIFF_BAND_BYTES // (width * channels))
    if enlarged:
        limit = min(limit, _IMAGE_WINDOW + 16)
    if 8 <= limit < height:
        # Align bounded draws to image blocks. An odd partial block can
        # restart the bitmap filter even on a one-to-one source grid.
        limit -= limit % 8
    # Guard MuPDF's filter at interior boundaries. Pillow already samples
    # the source image directly and its exact box defines its output grid.
    margin = 8 if 24 <= limit < height and not isinstance(page, _ProfiledBitmap) else 0
    rows = limit - 2 * margin
    pdf = getattr(getattr(page, "parent", None), "is_pdf", False)
    if rows < height and not isinstance(page, _ProfiledBitmap) and not pdf:
        # Limit accumulated fixed-point drift at vertical restarts for
        # interpolated images. Vector pages are costly to replay per band.
        rows = min(rows, 128)
    return rows, margin


def _needs_windows(samples, extent):
    """Enlargements with an exact binary step, such as 2x, do not drift."""
    pixels = round(extent)
    return pixels > max(samples, _IMAGE_WINDOW) and (samples * 16384) % pixels != 0


class _PrintCuts(fitz.mupdf.FzDevice2):
    """Inspect the printed image placements and vertical joins in paint order."""

    def __init__(self, rect, panels, grids, sheet_mm, sheet_pixels):
        super().__init__()
        self.rect = rect
        self.edges = [rect.x0, *(rect.x0 + rect.width * p.outer_right / sheet_mm for p in panels)]
        self.pixel = rect.width / max(1, sheet_pixels)
        self.row = rect.height / grids[0].height
        self.enlarged = False
        self.decode_budget = MAX_TIFF_BAND_BYTES
        self.has_images = False
        self.starts, self.ends = set(), set()
        self.use_virtual_fill_image()
        self.use_virtual_fill_image_mask()
        self.use_virtual_fill_path()

    def fill_image(self, ctx, image, ctm, *args):
        self.has_images = True
        # Very large or mixed image sets cannot be kept decoded for hundreds
        # of small draws. Retain full-width streaming bands for these pages.
        self.decode_budget -= image.w * image.h * max(4, image.n)
        # Compare the two image axes in output pixels, including rotation.
        across = math.hypot(ctm.a / self.pixel, ctm.b / self.row)
        down = math.hypot(ctm.c / self.pixel, ctm.d / self.row)
        if _needs_windows(image.w, across) or _needs_windows(image.h, down):
            self.enlarged = True
            # A JPEG decoder must read from the beginning to reach a region
            # near the bottom. Prime MuPDF's own cache once where affordable.
            # Release our reference immediately. The budget is per page.
            mu = fitz.mupdf
            if self.decode_budget >= 0 and mu.ll_fz_compressed_image_type(image) == mu.FZ_IMAGE_JPEG:
                mu.ll_fz_drop_pixmap(mu.ll_fz_get_unscaled_pixmap_from_image(image))
        box = fitz.mupdf.ll_fz_transform_rect(fitz.mupdf.fz_unit_rect, ctm)
        # A foreground photo takes precedence over the fills behind it.
        covered = range(bisect_left(self.edges, box.x0 - self.pixel), bisect_right(self.edges, box.x1 + self.pixel))
        self.starts.difference_update(covered)
        self.ends.difference_update(covered)

    fill_image_mask = fill_image

    def fill_path(self, ctx, path, even_odd, ctm, colorspace, color, alpha, params):
        # A triangle's bounding box or a transparent fill must never be
        # mistaken for an opaque, full-height rectangular panel.
        if alpha != 1 or not fitz.mupdf.ll_fz_path_is_rect(path, ctm):
            return
        box = fitz.mupdf.ll_fz_bound_path(path, None, ctm)
        tolerance = max(self.pixel / 1024, self.rect.height * 2e-7)
        if box.y0 > self.rect.y0 + tolerance or box.y1 < self.rect.y1 - tolerance:
            return
        # A photograph hidden by a later opaque background must not
        # force bitmap sampling. Clips, masks, groups and overprint can
        # leave it visible even when the path bounds cover the page.
        if (
            self.has_images and not self.m_internal.container_len and not params.op
            and box.x0 <= self.rect.x0 + tolerance and box.x1 >= self.rect.x1 - tolerance
        ):
            self.has_images = False
            self.enlarged = False
        epsilon = min(self.pixel / 16, max(self.pixel / 1024, self.rect.width * 2e-7))
        for x, matches in ((box.x0, self.starts), (box.x1, self.ends)):
            i = bisect_left(self.edges, x - epsilon)
            if i < len(self.edges) and abs(self.edges[i] - x) <= epsilon:
                matches.add(i)


def _inspect_artwork(page, panels, grids, sheet_mm, sheet_pixels):
    """Locate vector joins and retain the print commands for enlarged images."""
    if isinstance(page, _OrientedPngPage):
        w, h = page.pixel_size
        w, h = w * _shown(page).width / page.rect.width, h * _shown(page).height / page.rect.height
        enlarged = _needs_windows(w, sheet_pixels) or _needs_windows(h, grids[0].height)
        return {}, page if enlarged else None
    if not isinstance(page, fitz.Page):
        return {}, None
    # Standard page inspection only sees screen layers. Replay the same
    # print commands as the renderer, including the page rotation.
    commands = print_display_list(page) or page.get_displaylist()
    device = _PrintCuts(_shown(page), panels, grids, sheet_mm, sheet_pixels)
    mu = fitz.mupdf
    try:
        mu.fz_run_display_list(commands.this, device, mu.FzMatrix(), mu.FzRect(mu.fz_infinite_rect), mu.FzCookie())
    finally:
        mu.fz_close_device(device)
    if not device.has_images:
        return None, None
    # Outside the sheet there is no neighboring fill to match.
    device.ends.add(0)
    device.starts.add(len(grids))
    positions = [0, *(grid.right for grid in grids)]
    cuts = {positions[i]: device.edges[i] for i in device.starts & device.ends}
    return cuts, commands if device.enlarged and device.decode_budget >= 0 else None


def _render_crop(page, clip, width: int, height: int, color_management, *,
                 draw_window=None, cancel_check=None, sampling=None):
    draw = sampling or _render_section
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
                window = draw(page, clip, width, height, color_management, (start, stop), margin)
                result.samples_mv[start * result.stride:stop * result.stride] = window.samples_mv
                del window
            return result
    return draw(page, clip, width, height, color_management, None, 0)


class _SheetSampler:
    """Render each band from the sheet origin, retaining adjacent panels when possible."""

    def __init__(self, width, height, channels, cuts, draw):
        self.width = width
        self.cuts = cuts
        self.draw = draw
        # Reserve at most one band's worth of storage across successive panels.
        # The cache is populated as the first panel of a group streams out.
        self.capacity = MAX_TIFF_BAND_BYTES // (height * channels)
        self.cached = None
        self.left = self.right = 0
        self.complete = False
        self.band_y = None
        self.band = None

    def crop(self, grid, full_height, step, cancelled, page, clip, width, height, color_management, rows, margin):
        """Restart interpolation at the same full-sheet rows, even for offset subpanels."""
        import numpy as np

        start, stop = rows or (0, height)
        space = _COLORSPACES[color_management.render_mode]
        result = fitz.Pixmap(space, fitz.IRect(0, 0, width, stop-start), False)
        output = np.frombuffer(result.samples_mv, np.uint8).reshape(stop-start, width, space.n)
        first, last = grid.top+start, grid.top+stop
        step = min(step, TIFF_BAND_ROWS)
        for y in range(first//step*step, last, step):
            if cancelled and cancelled():
                raise ExportCancelled("Export cancelled.")
            end = min(y+step, full_height)
            if self.band_y != y:
                self.band = None
                self.band = self.draw(page, _shown(page), self.width, full_height, color_management, (y, end), margin)
                self.band_y = y
            samples = np.frombuffer(self.band.samples_mv, np.uint8).reshape(end-y, self.width, space.n)
            a, b = max(y, first), min(end, last)
            output[a-first:b-first] = samples[a-y:b-y, grid.left:grid.right]
        return result

    def window(self, left, page, _clip, width, height, color_management, rows, margin):
        result = self._sample(page, left, width, height, color_management, rows, margin)
        if self.cuts and width > 1:
            # Keep the interior (including logos) on the common sampling
            # grid. Only re-render the single pixel just inside a hard cut.
            import numpy as np

            shown = _shown(page)
            pixel = shown.width / self.width
            inset = pixel / 1024
            samples = np.frombuffer(result.samples_mv, np.uint8).reshape(result.height, width, result.n)
            for edge, column in ((left, 0), (left + width, -1)):
                if edge in self.cuts:
                    x = self.cuts[edge] - (pixel if column == -1 else 0)
                    clip = fitz.Rect(x + inset, shown.y0, x + pixel - inset, shown.y1)
                    strip = _render_section(page, clip, 1, height, color_management, rows, margin)
                    # A clip or mask can restrict a nominally full-height
                    # fill. Correct only rows matching the solid interior.
                    candidate = np.frombuffer(strip.samples_mv, np.uint8).reshape(strip.height, strip.n)
                    inner = 1 if column == 0 else -2
                    solid = (candidate == samples[:, inner]).all(axis=1)
                    samples[solid, column] = candidate[solid]
        return result

    def _sample(self, page, left, width, height, color_management, rows, margin):
        import numpy as np

        start, stop = rows or (0, height)
        right = left + width
        space = _COLORSPACES[color_management.render_mode]
        result = fitz.Pixmap(space, fitz.IRect(0, 0, width, stop - start), False)
        output = np.frombuffer(result.samples_mv, np.uint8).reshape(stop - start, width, space.n)
        if self.complete and self.left <= left and right <= self.right:
            output[:] = self.cached[start:stop, left - self.left:right - self.left]
            return result

        # MuPDF restarts fixed-point interpolation at the first column of
        # every draw, even with the same matrix and a generous filter margin.
        # Clipping just the right edge can also shift the last samples
        # when enlarging images. Keep both ends fixed across panels.
        if start == 0:
            self.cached = None
            self.left = self.right = left
            self.complete = False
            if width < self.capacity and right < self.width:
                self.right = min(self.width, left + self.capacity)
                self.cached = np.empty((height, self.right - left, space.n), np.uint8)
        band = self.draw(page, _shown(page), self.width, height, color_management, rows, margin)
        samples = np.frombuffer(band.samples_mv, np.uint8).reshape(stop - start, self.width, space.n)
        if self.cached is not None:
            self.cached[start:stop] = samples[:, self.left:self.right]
            self.complete = stop == height
        output[:] = samples[:, left:right]
        return result


def _render_enlarged(commands, cancel_check, page, clip, width, height, color_management, rows, margin):
    """Restart MuPDF's fixed-point filter on a regular grid in both axes.

    Use one full-sheet matrix, draw a small guard around each region and
    discard the guard. Restarting at panel boundaries would change overlaps.
    """
    import numpy as np

    start, stop = rows or (0, height)
    space = _COLORSPACES[color_management.render_mode]
    out = fitz.Pixmap(space, fitz.IRect(0, 0, width, stop - start), False)
    samples = np.frombuffer(out.samples_mv, np.uint8).reshape(stop - start, width, space.n)
    matrix = clip.torect(fitz.Rect(0, 0, width, height))
    for left in range(0, width, _IMAGE_WINDOW):
        if cancel_check and cancel_check():
            raise ExportCancelled("Export cancelled.")
        right = min(width, left + _IMAGE_WINDOW)
        window = fitz.Rect(
            clip.x0 + clip.width * max(0, left - 8) / width,
            clip.y0 + clip.height * max(0, start - margin) / height,
            clip.x0 + clip.width * min(width, right + 8) / width,
            clip.y0 + clip.height * min(height, stop + margin) / height,
        )
        pix = commands.get_pixmap(matrix=matrix, clip=window, colorspace=space, alpha=False)
        block = np.frombuffer(pix.samples_mv, np.uint8).reshape(pix.height, pix.width, space.n)
        x, y = left - pix.x, start - pix.y
        if x < 0 or y < 0 or x + right - left > pix.width or y + stop - start > pix.height:
            raise RuntimeError("The raster engine did not render the entire requested crop.")
        samples[:, left:right] = block[y:y + stop - start, x:x + right - left]
    return out


def _render_vector_section(page, clip, width, height, color_management, rows, margin):
    """Guard the perimeter without moving aligned shapes or text inside the page."""
    import numpy as np

    start, stop = rows or (0, height)
    guard = inset_render_clip(clip, width, height)
    if min(width, height) < 2:
        return _render_section(page, guard, width, height, color_management, rows, margin)
    result = _render_section(page, clip, width, height, color_management, rows, margin)
    samples = np.frombuffer(result.samples_mv, np.uint8).reshape(result.height, width, result.n)

    def correct(edge, neighbor, strip):
        # Only a sample matching the adjacent solid fill can replace an
        # antialiased fringe. This keeps intentional outlines intact.
        candidate = np.frombuffer(strip.samples_mv, np.uint8).reshape(edge.shape)
        matches = (candidate == neighbor).all(axis=1)
        edge[matches] = candidate[matches]

    for y, index in ((0, 0), (height - 1, -1)):
        if start <= y < stop:
            outside = samples[index]
            inside = samples[1 if index == 0 else -2] if result.height > 1 else None
            if inside is None or not np.array_equal(outside, inside):
                strip = _render_section(page, guard, width, height, color_management, (y, y + 1), 0)
                if inside is None:
                    outside[:] = np.frombuffer(strip.samples_mv, np.uint8).reshape(outside.shape)
                else:
                    correct(outside, inside, strip)
    pixel = guard.width / width
    for x, index in ((guard.x0, 0), (guard.x1 - pixel, -1)):
        outside = samples[:, index]
        inside = samples[:, 1 if index == 0 else -2]
        if not np.array_equal(outside, inside):
            rect = fitz.Rect(x, guard.y0, x + pixel, guard.y1)
            strip = _render_section(page, rect, 1, height, color_management, rows, margin)
            correct(outside, inside, strip)
    return result


def _render_section(page, clip, width, height, color_management, rows, margin):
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


def _source_disagrees_with_solid(page, clip_src, sx: float, sy: float, color_management, rendered_color) -> bool:
    # Keep the 12 DPI check bounded even for wall-size prints. A tiny
    # inward bias prevents an extra white sample on fractional PDF edges.
    w, h = clip_src.width * sx, clip_src.height * sy
    scale = min(12 / 72, 4096 / max(w, h))
    width, height = max(1, round(w * scale)), max(1, round(h * scale))
    is_pdf = getattr(getattr(page, "parent", None), "is_pdf", False)
    probe = inset_render_clip(clip_src, width, height) if is_pdf else clip_src
    diagnostic = _render_crop(page, probe, width, height, color_management)
    if pixmap_is_unicolor(diagnostic):
        return rendered_color is not None and diagnostic.pixel(0, 0) != rendered_color
    # A reduced bitmap can mix the neighboring panel into the outermost
    # column even at an exact seam. Only discount that column when the
    # whole interior agrees with the actual full-resolution solid color.
    left = int(clip_src.x0 > _shown(page).x0 + 1e-6)
    right = width - int(clip_src.x1 < _shown(page).x1 - 1e-6)
    if (left == 0 and right == width) or left >= right:
        return True
    interior = pixmap_to_pil(diagnostic).crop((left, 0, right, height))
    return image_varies(interior) or (rendered_color is not None and diagnostic.pixel(left, 0) != rendered_color)


def _raise_if_silent_blank_render(
    page, render_varies, clip_src, sx: float, sy: float, color_management, rendered_color=None,
) -> None:
    """Detect MuPDF's oversized-image failure mode where it returns blank pixels without raising."""
    # The native decoder validates every source block. A fine pattern
    # can genuinely average to one color on this grid but vary at 12 DPI.
    if isinstance(page, (_TiffPage, _ProfiledBitmap)) or render_varies:
        return
    if _source_disagrees_with_solid(page, clip_src, sx, sy, color_management, rendered_color):
        raise RuntimeError(
            "The raster engine returned a blank high-resolution panel even though the source crop contains artwork. "
            "Try a lower DPI or use Lossless PDF."
        )


def _pixmap_from_pil(image):
    return fitz.Pixmap(_COLORSPACES[image.mode], image.width, image.height, image.tobytes(), False)


def add_raster_pdf_page(doc, width_pt, height_pt, pixmap, trim):
    """Place a single panel using the dimensions actually written by MuPDF."""
    page = doc.new_page(width=width_pt, height=height_pt)
    size = set_precise_page_boxes(page, width_pt, height_pt, trim)
    image_xref = page.insert_image(page.rect, pixmap=pixmap, keep_proportion=False)
    resource = page.get_images()[0][7]
    matrix = pdf_image_matrix(*size)
    doc.update_stream(page.get_contents()[0], f"q\n{matrix}\n/{resource} Do\nQ\n".encode("ascii"))
    return page, image_xref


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
    sampling=None,
    cancel_check=None,
    log_cb=None,
    mark_boxes=(),
    shaped=False,
    artwork_rows=None,
    sample_hash=None,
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
    draw = sampling or _render_section
    render_varies = False
    source_varies = False
    first_render = None

    def windows():
        nonlocal render_varies, source_varies, first_render
        first_output = None
        for row0 in range(0, height_px, render_rows):
            if cancel_check and cancel_check():
                raise ExportCancelled("Export cancelled.")
            pix = draw(page, clip_src, width_px, height_px, color_management,
                       (row0, min(height_px, row0 + render_rows)), margin)
            if not render_varies:
                if first_render is None:
                    first_render = pix.pixel(0, 0)
                render_varies = not pixmap_is_unicolor(pix) or pix.pixel(0, 0) != first_render
            # Preserve the zero-copy path for all windows outside the two
            # bleed bands. Check the source for blank renders before marking.
            marked = any(box[1] < row0 + pix.height and box[3] > row0 for box, _, _ in mark_boxes)
            if color_management.transform is None and not marked:
                if not artwork_rows and not shaped:
                    source_varies = render_varies
                elif not source_varies:
                    if first_output is None:
                        first_output = pix.pixel(0, 0)
                    source_varies = not pixmap_is_unicolor(pix) or pix.pixel(0, 0) != first_output
                yield pix.samples_mv
            else:
                band = color_management.apply(pixmap_to_pil(pix))
                if shaped and marked:
                    paint_raster_marks(band, mark_boxes, row0=row0)
                # A profile can map different source colors to one output.
                # Include changes exactly between two uniform windows.
                top, bottom = 0, band.height
                if artwork_rows:
                    top = max(0, artwork_rows[0] - row0)
                    bottom = min(band.height, artwork_rows[1] - row0)
                if not source_varies and top < bottom:
                    if first_output is None:
                        first_output = band.getpixel((0, top))
                    rows = (top, bottom) if marked else None
                    source_varies = band.getpixel((0, top)) != first_output or image_varies(band, rows)
                if marked and not shaped:
                    paint_raster_marks(band, mark_boxes, row0=row0)
                yield memoryview(band.tobytes())
                del band
            del pix

    def strips():
        # Tifffile accepts one compressed strip per yield. Carry at most one
        # incomplete strip across windows and avoid copying complete strips.
        strip_bytes = width_px * components * band_rows
        tail = bytearray()
        for window in windows():
            if sample_hash is not None:
                sample_hash.update(window)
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


def check_cut_grid(panels, grids, dpi):
    for panel, grid in zip(panels, grids, strict=True):
        if grid.left == grid.right or grid.top == _pixel_edge(panel.outer_bottom, dpi):
            raise ValueError(f"Piece {panel.index} is smaller than a pixel. Increase the DPI or crop size.")


def lost_cut_joins(panel, dpi):
    """Yield the axis and pixel coordinate of each join whose overlap vanished."""
    for side, allowance in panel.sides.items():
        vertical = side in ("left", "right")
        edge = getattr(panel, "content_" + side)
        sign = -1 if side in ("left", "top") else 1
        if allowance.neighbor_extra is None or not (allowance.neighbor_extra or allowance.extra):
            continue
        at = _pixel_edge(edge - sign * allowance.neighbor_extra, dpi)
        if at == _pixel_edge(edge + sign * allowance.extra, dpi):
            yield vertical, at


def cut_mark_span(panel, grid, dpi, segment, *, jpeg):
    """Return a printable tick's pixel interval, or None if rounding could affect trim."""
    x, y, r, b = segment
    if x == r:
        start, end, origin, offset, length = y, b, panel.outer_top, grid.top, grid.height
    else:
        start, end, origin, offset, length = x, r, panel.outer_left, grid.left, grid.width

    def pixel(value):
        return min(length, max(0, _pixel_edge(origin + value, dpi) - offset))

    center = _pixel_edge(panel.outer_left + x if x == r else panel.outer_top + y, dpi)
    if (x == r, center) in lost_cut_joins(panel, dpi):
        return None
    edge = pixel(start)
    a, z = sorted((edge, pixel(end)))
    if a == z:
        return None
    # A fractional sheet origin can round the trim outward. Respect both the
    # common artwork grid and the physical allowance from the printed edge.
    room = math.floor(2 * abs(end - start) * dpi / 25.4 + 1e-9)
    inner = pixel(2 * end - start)
    first = a // 8 * 8 if jpeg else a
    last = min(length, (z + 7) // 8 * 8) if jpeg else z
    if edge == 0 and last > min(room, inner):
        return None
    if edge == length and first < max(length - room, inner):
        return None
    return a, z


def cut_boxes(panel, grid, dpi, marks, *, jpeg):
    """Paint ticks on the assembled artwork's pixel grid."""
    def px(x):
        return min(grid.width, max(0, _pixel_edge(panel.outer_left + x, dpi) - grid.left))

    def py(y):
        return min(grid.height, max(0, _pixel_edge(panel.outer_top + y, dpi) - grid.top))

    boxes = []
    if not marks:
        return boxes
    for thickness, gray, opacity in mark_strokes(marks.opacity_percent):
        pixels = max(2 if gray else 1, round(thickness*dpi/25.4))
        for segment in marks.segments:
            span = cut_mark_span(panel, grid, dpi, segment, jpeg=jpeg)
            if span is None:
                continue
            a, z = span
            x, y, r, _ = segment
            vertical = x == r
            center = px(x) if vertical else py(y)
            start = max(0, round(center - pixels/2))
            end = min(grid.width if vertical else grid.height, start + pixels)
            rect = (start, a, end, z) if vertical else (a, start, z, end)
            boxes.append((rect, gray, opacity))
    return boxes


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
    overlap_marks: bool = False,
    overlap_mark_opacity: int = DEFAULT_MARK_OPACITY,
    cuts: Cuts | None = None,
    crop: Crop | None = None,
):
    if crop and getattr(src_doc, "is_pdf", False):
        crop_pdf_page(src_doc, page_index, crop)
        crop = None
    with (
        printable_page(src_doc, page_index) as (print_doc, print_index),
        _raster_page(print_doc, print_index, source_path, icc_mode, color_mode, cancel_check) as page,
    ):
        if crop:
            page.shown_rect = crop_rect(page.rect, crop)
        src_rect = _shown(page)
        export_fmt_lc = (export_fmt or "pdf").lower()

        bleed_eff = max(0.0, float(bleed_mm))
        panel_layout, target_w_mm, overlap_mm = build_layout(widths_mm, height_mm, bleed_eff, overlap_mm, overlap_mode, cuts)
        target_h_mm = height_mm + 2 * bleed_eff
        target_w_pt = mm_to_pt(target_w_mm)
        target_h_pt = mm_to_pt(target_h_mm)
        sx, sy = compute_scale_matrix(src_rect, target_w_pt, target_h_pt)
        final_paths = list(output_plan.final_paths) if output_plan else build_output_paths(outdir, base_name, len(panel_layout), export_fmt)
        panel_sizes_pt = [(mm_to_pt(p.outer_width), mm_to_pt(p.outer_height) if cuts else target_h_pt)
                          for p in panel_layout]
        pixel_layout = panel_layout if export_fmt_lc != "pdf" else None
        # TIFF is rendered in bounded bands, so it can retain the requested DPI.
        eff_dpi = int(dpi)
        if export_fmt_lc not in ("tif", "tiff"):
            eff_dpi, largest_requested_pixels = choose_safe_raster_dpi(
                panel_sizes_pt, dpi, color_mode, export_fmt_lc, layout=pixel_layout,
            )
        grids = panel_pixel_grids(panel_sizes_pt, eff_dpi, pixel_layout)
        if cuts and pixel_layout:
            check_cut_grid(panel_layout, grids, eff_dpi)

        if log_cb and eff_dpi != int(dpi):
            limits = f"the {MAX_RENDER_BYTES / 1e6:.0f} MB render budget"
            if export_fmt_lc in {"jpg", "jpeg"}:
                limits += f" and JPEG's {MAX_JPEG_DIMENSION:,}-pixel axis limit"
            log_cb(
                f"[SAFE] Largest panel requested ~{largest_requested_pixels / 1e6:.1f} MP in {color_mode.upper()}; "
                f"using {eff_dpi} DPI for every panel to stay within {limits}."
            )

        mark_ranges = ()
        if (
            overlap_marks and overlap_mark_opacity and bleed_eff and overlap_mm
            and len(panel_layout) > 1 and export_fmt_lc != "pdf" and not cuts
        ):
            mark_ranges = raster_mark_ranges(bleed_eff, target_h_mm, grids[0].height, jpeg=export_fmt_lc in ("jpg", "jpeg"))
            if not mark_ranges and log_cb:
                log_cb("[WARN] Overlap marks skipped. Increase bleed or DPI to keep marks clear of the trim.")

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
        max_width = max(g.width for g in grids)
        sheet = None
        shared_columns = bool(pixel_layout) and any(a.right > b.left for a, b in pairwise(grids))
        sheet_pixels = grids[-1].right if pixel_layout else round(target_w_pt * eff_dpi / 72)
        sheet_height = grids[0].height
        if cuts:
            sheet_pixels = max(1, _pixel_edge(target_w_mm, eff_dpi))
            sheet_height = max(1, _pixel_edge(target_h_mm, eff_dpi))
            # Two-dimensional leaves need not be in x order. Inspect the entire
            # artwork, without inferring vertical joins from the output sequence.
            full_grid = PanelPixelGrid(0, sheet_pixels, sheet_height)
            edges, enlarged = _inspect_artwork(page, [], [full_grid], target_w_mm, sheet_pixels)
            # Pure vector cuts with no seam allowance can be drawn at exact
            # physical bounds, in either direction and regardless of file order.
            shared_columns = bool(overlap_mm)
            hard_edges = None if edges is None and not shared_columns else {}
        else:
            hard_edges, enlarged = _inspect_artwork(page, panel_layout, grids, target_w_mm, sheet_pixels)
            if shared_columns and hard_edges:
                hard_edges = {}
        draw = _render_vector_section if hard_edges is None else _render_section
        if enlarged is not None:
            draw = partial(_render_enlarged, enlarged, cancel_check)
        vector_edges = hard_edges is None and not shared_columns
        working_width = max_width
        if isinstance(page, _TiffPage):
            # Native area sampling derives exact coverage from the common
            # sheet grid, independent of the neighboring panels and strips.
            if shared_columns:
                draw_window = (tiff_band_rows(max_width, 4), 0)
        else:
            if pixel_layout and (len(grids) > 1 or cuts) and sheet_pixels and not vector_edges:
                working_width = sheet_pixels
                sheet = _SheetSampler(working_width, sheet_height, _COLORSPACES[color_management.render_mode].n,
                                      hard_edges, draw)
            draw_window = _draw_window_size(page, working_width, sheet_height, color_management,
                                            enlarged=enlarged is not None)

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
                top_mm = panel.outer_top if cuts else 0
                bottom_mm = panel.outer_bottom if cuts else target_h_mm
                clip_src = fitz.Rect(
                    src_rect.x0 + x0_t / sx,
                    src_rect.y0 + mm_to_pt(top_mm) / sy,
                    src_rect.x0 + x1_t / sx,
                    src_rect.y0 + mm_to_pt(bottom_mm) / sy,
                )
                grid = grids[idx]
                target_w_px, target_h_px = grid.width, grid.height
                sampling = draw
                if not vector_edges and pixel_layout and grid.right > grid.left:
                    # Use the same source coordinates for every duplicated
                    # column. This also avoids resampling an already aligned TIFF.
                    clip_src.x0 = src_rect.x0 + src_rect.width * grid.left / sheet_pixels
                    clip_src.x1 = src_rect.x0 + src_rect.width * grid.right / sheet_pixels
                    if cuts:
                        clip_src.y0 = src_rect.y0 + src_rect.height * grid.top / sheet_height
                        clip_src.y1 = src_rect.y0 + src_rect.height * (grid.top + grid.height) / sheet_height
                    if sheet:
                        sampling = (partial(sheet.crop, grid, sheet_height, draw_window[0], cancel_check) if cuts
                                    else partial(sheet.window, grid.left))
                marks = panel_marks(
                    panel_layout, idx, bleed_eff, enabled=overlap_marks, opacity_percent=overlap_mark_opacity,
                )
                artwork_rows = None
                mark_boxes = ()
                if cuts and pixel_layout:
                    mark_boxes = cut_boxes(panel, grid, eff_dpi, marks, jpeg=export_fmt_lc in ("jpg", "jpeg"))
                elif marks and mark_ranges:
                    artwork_rows = unmarked_rows(mark_ranges, jpeg=export_fmt_lc in ("jpg", "jpeg"))
                    positions = [_pixel_edge(left_mm + p, eff_dpi) - grid.left for p in marks.positions_mm]
                    mark_boxes = raster_mark_boxes(marks, target_w_px, mark_ranges, positions_px=positions)
                out_name = final_paths[idx].name
                out_path = outputs.stage_paths[idx]

                log_event(
                    structured_logger,
                    logging.INFO,
                    "raster_compute_crop",
                    panel=idx + 1,
                    crop_rect_mm=[left_mm, top_mm, right_mm, bottom_mm],
                    source_clip_pt=[clip_src.x0, clip_src.y0, clip_src.x1, clip_src.y1],
                    output_size_pt=[w_t, h_t],
                    dpi=eff_dpi,
                )

                if export_fmt_lc in ("tif", "tiff"):
                    sample_hash = hashlib.sha256() if verify_outputs else None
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
                        mark_boxes=mark_boxes,
                        shaped=bool(cuts),
                        artwork_rows=artwork_rows,
                        sample_hash=sample_hash,
                        draw_window=draw_window,
                        sampling=sampling,
                        cancel_check=cancel_check,
                        log_cb=log_cb,
                    )
                    if sample_hash is not None:
                        outputs.snapshot_for_verification(out_path, cancel_check=cancel_check)
                        result = verify_raster_output(
                            out_path,
                            expected_size=expected_size,
                            expected_sample_digest=sample_hash.digest(),
                            cancel_check=cancel_check,
                            expected_dpi=eff_dpi,
                            expected_mode=color_management.output_mode,
                            source_varies=source_varies,
                            artwork_rows=artwork_rows,
                            expected_icc_profile=color_management.profile_bytes,
                        )
                        if log_cb:
                            log_cb(f"[VERIFY] {result.summary}")
                else:
                    pix = _render_crop(
                        page, clip_src, target_w_px, target_h_px, color_management,
                        draw_window=draw_window, cancel_check=cancel_check, sampling=sampling,
                    )
                    source_varies = not pixmap_is_unicolor(pix)
                    _raise_if_silent_blank_render(page, source_varies, clip_src, sx, sy, color_management, pix.pixel(0, 0))
                    pil_im = pixmap_to_pil(pix) if PIL_AVAILABLE else None
                    if pil_im is not None:
                        pil_im = color_management.apply(pil_im)
                        if color_management.transform is not None or artwork_rows:
                            source_varies = image_varies(pil_im, artwork_rows)

                    if export_fmt_lc == "pdf":
                        output_pix = _pixmap_from_pil(pil_im) if pil_im is not None else pix
                        out = fitz.open()
                        try:
                            trim = panel.trim if cuts else finished_trim_box(
                                w_t, h_t, bleed_eff, first=idx == 0, last=idx == len(panel_layout) - 1,
                            )
                            out_page, image_xref = add_raster_pdf_page(
                                out, w_t, h_t, output_pix, trim,
                            )
                            _embed_pdf_profile(
                                out,
                                image_xref,
                                color_management.profile_bytes,
                                color_management.profile_name,
                                4 if color_management.output_mode == "CMYK" else 3,
                            )
                            mark_stream = draw_pdf_marks(out_page, marks)
                            if verify_outputs:
                                raster_spec = RasterPdfSpec.capture(output_pix, out_page)
                            # Drop the now-unreferenced default pixmap profile.
                            out.save(out_path, garbage=1 if color_management.profile_bytes else 0)
                        finally:
                            out.close()
                        del pix, pil_im, output_pix
                        if verify_outputs:
                            outputs.snapshot_for_verification(out_path, cancel_check=cancel_check)
                            result = verify_pdf_output(
                                out_path, expected_size_pt=(w_t, h_t), expected_icc_profile=color_management.profile_bytes,
                                expected_raster=raster_spec, source_varies=source_varies, check_cancelled=cancel_check,
                                expected_trim_pt=trim,
                                expected_mark_opacity=marks.opacity_percent if marks and mark_stream else None,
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
                        if mark_boxes:
                            paint_raster_marks(pil_im, mark_boxes)
                        marked_blocks = ()
                        if cuts and mark_boxes:
                            # Exclude only DCT blocks touched by alignment marks.
                            marked_blocks = tuple(
                                (l // 8 * 8, t // 8 * 8, min(target_w_px, (r + 7) // 8 * 8),
                                 min(target_h_px, (b + 7) // 8 * 8))
                                for (l, t, r, b), _, _ in mark_boxes
                            )
                            solid = jpeg_artwork_color(pil_im, marked_blocks)
                            source_varies = solid is None
                        else:
                            solid = None if source_varies else pil_im.getpixel((0, artwork_rows[0] if artwork_rows else 0))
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
                            outputs.snapshot_for_verification(out_path, cancel_check=cancel_check)
                            result = verify_raster_output(
                                out_path,
                                expected_size=(target_w_px, target_h_px),
                                expected_solid=solid,
                                marked_blocks=marked_blocks,
                                cancel_check=cancel_check,
                                expected_dpi=eff_dpi,
                                expected_mode=color_management.output_mode,
                                source_varies=source_varies,
                                artwork_rows=artwork_rows,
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
