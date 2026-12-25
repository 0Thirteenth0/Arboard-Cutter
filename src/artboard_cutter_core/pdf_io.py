from __future__ import annotations

import math
from collections import OrderedDict
from contextlib import contextmanager
from pathlib import Path

import numpy as np
import pymupdf as fitz

from .units import mm_to_pt

_TIFF_FALLBACK_REVISIONS: set[tuple[Path, int, int]] = set()
_DOCUMENT_ERRORS = (OSError, ValueError, RuntimeError, fitz.mupdf.FzErrorBase)
_TIFF_CHANNELS = {
    "SEPARATED": ("CMYK", 4), "RGB": ("RGB", 3), "MINISWHITE": ("L", 1), "MINISBLACK": ("L", 1),
}


def inset_render_clip(clip, width: int, height: int):
    """Keep a vector edge inside its last antialiasing sample despite float32 rounding."""
    dx = clip.width / (1024 * width)
    dy = clip.height / (1024 * height)
    return fitz.Rect(clip.x0 + dx, clip.y0 + dy, clip.x1 - dx, clip.y1 - dy)


def _sample_edges(lo, hi, count, source_length, origin=0):
    """Recover the common sheet grid for a panel or strip, when it exists."""
    sheet = round(count * source_length / (hi - lo))
    first = round(lo * sheet / source_length)
    if (
        sheet > 0 and 0 <= first <= sheet - count
        and abs(first * source_length / sheet - lo) < 1e-8
        and abs((first + count) * source_length / sheet - hi) < 1e-8
    ):
        common = math.gcd(source_length, sheet)
        step, scale = source_length // common, sheet // common
        if source_length * scale < 2**63:
            edges = np.arange(first, first + count + 1, dtype=np.int64) * step - origin * scale
            return edges, step, scale
    # A physical PDF crop may deliberately cut between sheet pixels.
    return np.linspace(lo - origin, hi - origin, count + 1), (hi - lo) / count, 1


def _box_integrals(rows, edges, scale):
    """Integrate a piecewise-constant scanline between each pair of pixel edges."""
    positions = np.minimum((edges // scale).astype(np.intp), len(rows) - 1)
    sums = np.cumsum(rows, axis=0)
    # Difference before scaling so a wide sheet does not require storing
    # the scaled cumulative sum of the entire original scanline.
    values = np.diff(sums[positions], axis=0)
    values *= scale
    unused = (positions + 1) * scale - edges
    values -= np.diff(rows[positions] * unused[:, None, None], axis=0)
    return values


def _area_sample(file_handle, page, bounds, width, height, channels, decoded_bands):
    """Average visible color over each footprint, retaining only one unfinished row."""
    from .tiff_strips import iter_tiff_blocks

    # A physical size -> point -> pixel round trip may place an integral
    # boundary a few ulps beyond its row, changing ties at half intensity.
    x0, y0, x1, y1 = (
        round(value) if abs(value - round(value)) < 1e-8 else value for value in bounds
    )
    left, right = math.floor(x0), math.ceil(x1)
    if x1 <= x0 or y1 <= y0:
        raise ValueError("TIFF render area is empty.")
    aligned = x0 == left and y0 == int(y0) and x1 - x0 == width and y1 - y0 == height
    full = 2**page.bitspersample - 1
    associated = page.extrasamples == (1,)
    dtype = np.float64
    if not aligned:
        x_edges, dx, x_scale = _sample_edges(x0, x1, width, page.imagewidth, left)
        y_edges, dy, y_scale = _sample_edges(y0, y1, height, page.imagelength)
        # Accumulate straight alpha as an integer product. Divide only
        # once, after the exact horizontal and vertical coverage is known.
        multiplier = full if page.extrasamples and not associated else 1
        divisor = (full // 255) * multiplier * dx * dy
        if isinstance(divisor, int) and divisor * 256 < 2**63:
            dtype = np.int64
    white_is_max = page.photometric.name in {"RGB", "MINISBLACK"}
    result = np.empty((height, width, channels), dtype=np.uint8)

    # Keep each floating-point work array near 8 MiB, or one scanline.
    chunk_rows = max(1, 1024 * 1024 // (max(right - left, width) * (channels + 1)))
    carry = 0
    for first, block in iter_tiff_blocks(
        file_handle, page, row_range=(math.floor(y0), math.ceil(y1)), decoded_bands=decoded_bands
    ):
        if aligned and not page.extrasamples:
            start = first - int(y0)
            result[start : start + len(block)] = (
                block[:, left:right] >> 8 if page.bitspersample == 16 else block[:, left:right]
            )
            del block
            continue
        for offset in range(0, len(block), chunk_rows):
            raw = block[offset : offset + chunk_rows, left:right].astype(dtype)
            colors = raw[:, :, :channels]
            if page.extrasamples:
                opacity = raw[:, :, -1:]
                if associated:
                    # Associated colors already include opacity. Clip invalid
                    # hidden ink at zero opacity without multiplying again.
                    np.minimum(colors, opacity, out=colors)
                elif aligned:
                    colors *= opacity / full
                else:
                    colors *= opacity
                if white_is_max:
                    colors += (full - opacity) * (1 if aligned else multiplier)

            if aligned:
                # Like an opaque 1:1 copy, use the high byte of 16-bit
                # samples, including after compositing fully opaque alpha.
                start = first + offset - int(y0)
                result[start : start + len(colors)] = colors / 256 if page.bitspersample == 16 else colors + 0.5
                continue
            rows = _box_integrals(colors.swapaxes(0, 1), x_edges, x_scale).swapaxes(0, 1)
            start = (first + offset) * y_scale
            stop = start + len(rows) * y_scale
            lo = max(0, y_edges.searchsorted(start, side="right") - 1)
            hi = min(height, y_edges.searchsorted(stop))
            for dest in range(lo, hi, chunk_rows):
                end = min(hi, dest + chunk_rows)
                edges = np.clip(y_edges[dest : end + 1] - start, 0, stop - start)
                values = _box_integrals(rows, edges, y_scale)
                values[0] += carry
                carry = 0
                if y_edges[end] > stop:
                    carry = values[-1].copy()
                    end -= 1
                    values = values[:-1]
                # Quantize only after compositing and averaging in source precision.
                if dtype is np.int64:
                    result[dest:end] = (values + divisor // 2) // divisor
                else:
                    result[dest:end] = np.clip(values / divisor + 0.5, 0, 255)
        del block
    return result


class _TiffDocument:
    """Read native color planes consistently across classic TIFF and BigTIFF."""

    is_pdf = False

    def __init__(self, path: Path):
        try:
            import tifffile
        except ImportError as exc:
            raise RuntimeError("Large TIFF support requires tifffile.") from exc
        self._path = Path(path)
        self.name = str(self._path)
        self._tiff = tifffile.TiffFile(str(self._path))
        if not self._tiff.pages:
            self._tiff.close()
            raise RuntimeError("TIFF contains no image pages.")
        self.page_count = len(self._tiff.pages)
        self.metadata = {"format": "TIFF"}
        self.mupdf = None

    @property
    def supports_pdf_preserve(self):
        return self.mupdf is not None

    @property
    def supports_lossless_raster_pdf(self):
        return self.mupdf is None

    def requires_native(self, index: int) -> bool:
        """Do not send ambiguous channels or ink sets through a generic viewer."""
        page = self._tiff.pages[index]
        orientation = page.tags.get("Orientation")
        if orientation is not None and int(orientation.value) != 1:
            return True
        photo = getattr(page.photometric, "name", "")
        if page.extrasamples:
            return True
        if photo not in _TIFF_CHANNELS:
            return False
        if photo == "SEPARATED" and ("InkSet" in page.tags or "NumberOfInks" in page.tags):
            return True
        return int(page.samplesperpixel) != _TIFF_CHANNELS[photo][1] or (
            34675 in page.tags and page.bitspersample in (8, 16)
        )

    def load_page(self, index: int):
        if index < 0 or index >= self.page_count:
            raise IndexError("TIFF page index out of range")
        if self.mupdf is not None and not self.requires_native(index):
            page = self._tiff.pages[index]
            # Use the same resampling and untagged color policy whether a
            # standard page is opaque, has full alpha, or uses BigTIFF offsets.
            if (
                getattr(page.photometric, "name", "") not in _TIFF_CHANNELS
                or page.bitspersample not in (8, 16) or page.dtype not in (np.uint8, np.uint16)
            ):
                return self.mupdf.load_page(index)
        return _TiffPage(self, index)

    def convert_to_pdf(self):
        if self.mupdf is not None:
            return self.mupdf.convert_to_pdf()
        raise RuntimeError("PDF Preserve is unavailable for oversized TIFF files; use Raster mode.")

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.close()

    def close(self):
        try:
            self._tiff.close()
        finally:
            if self.mupdf is not None:
                self.mupdf.close()


def _tiff_density(page, tag_name: str) -> float:
    tag = page.tags.get(tag_name)
    value = tag.value if tag is not None else 0.0
    if isinstance(value, tuple):
        value = value[0] / value[1] if value[1] else 0.0
    return float(value)


def tiff_page_dpi(page, tag_name: str) -> float:
    """Read physical resolution consistently for preview and PDF fitting."""
    value = _tiff_density(page, tag_name)
    unit_tag = page.tags.get("ResolutionUnit")
    unit = int(unit_tag.value) if unit_tag is not None else 2
    if unit == 1:
        # Only the ratio is meaningful. Anchor the less dense axis to the
        # usual 96 DPI fallback without enlarging either preview dimension.
        other = _tiff_density(page, "YResolution" if tag_name == "XResolution" else "XResolution")
        base = min(value, other)
        return 96.0 * (value / base) if base > 0 else 96.0
    value = value or 96.0
    return value * 2.54 if unit == 3 else value


def validate_cmyk_inks(page, mode: str) -> None:
    """Both TIFF paths require a four-ink CMYK separation."""
    ink_set = page.tags.get("InkSet")
    inks = page.tags.get("NumberOfInks")
    if (ink_set is not None and int(ink_set.value) != 1) or (inks is not None and int(inks.value) != 4):
        raise ValueError(f"{mode} requires CMYK inks for separated TIFFs.")


class _TiffPage:
    def __init__(self, document: _TiffDocument, index: int):
        self._document = document
        self._page = document._tiff.pages[index]
        self._height = int(self._page.imagelength)
        self._width = int(self._page.imagewidth)
        self._display_transform = None
        self._decoded_bands = OrderedDict()
        x_dpi = tiff_page_dpi(self._page, "XResolution")
        y_dpi = tiff_page_dpi(self._page, "YResolution")
        orientation = self._page.tags.get("Orientation")
        self._orientation = int(orientation.value) if orientation is not None else 1
        if self._orientation not in range(1, 9):
            raise ValueError("Invalid TIFF orientation. Expected a value from 1 to 8.")
        self._check_layout()
        width, height = self._width * 72.0 / x_dpi, self._height * 72.0 / y_dpi
        if self._orientation >= 5:
            width, height = height, width
        self.rect = fitz.Rect(0, 0, width, height)

    def _check_layout(self):
        bits = self._page.bitspersample
        if bits not in (8, 16) or self._page.dtype != np.dtype(f"uint{bits}"):
            raise ValueError(
                f"Cannot render {bits}-bit TIFF with orientation {self._orientation}. "
                "Normalize the orientation and convert to unsigned 8-bit or 16-bit samples."
            )
        photo = getattr(self._page.photometric, "name", str(self._page.photometric))
        if photo == "SEPARATED":
            validate_cmyk_inks(self._page, "Raster export")
        mode, channels = _TIFF_CHANNELS.get(photo, (None, 0))
        samples = int(self._page.samplesperpixel or 1)
        extras = tuple(int(extra) for extra in self._page.extrasamples)
        if not mode or samples != channels + len(extras) or extras not in ((), (1,), (2,)):
            raise ValueError(
                f"Unsupported TIFF color layout: {photo}, {samples} samples. "
                "Use grayscale, RGB or CMYK and remove extra channels other than one tagged alpha."
            )

    @property
    def pixel_size(self):
        size = self._width, self._height
        return size[::-1] if self._orientation >= 5 else size

    @property
    def raw_rgb_icc(self) -> bytes | None:
        return self._raw_icc("RGB")

    @property
    def raw_cmyk_icc(self) -> bytes | None:
        return self._raw_icc("SEPARATED")

    @property
    def raw_gray_icc(self) -> bytes | None:
        return self._raw_icc("MINISBLACK", "MINISWHITE")

    def _raw_icc(self, *photometrics: str) -> bytes | None:
        """Return the selected page's profile only for matching source samples."""
        if self._page.photometric.name not in photometrics:
            return None
        profile = self._page.tags.get(34675)
        return bytes(profile.value) if profile is not None else None

    def get_pixmap(self, matrix=None, clip=None, colorspace=None, alpha=False, raw_samples=False, **kwargs):
        try:
            from PIL import Image

            from .color_management import prepare_display_transform
        except ImportError as exc:
            raise RuntimeError("Large TIFF rendering requires NumPy and Pillow.") from exc

        photometric = self._page.photometric.name
        source_mode, channels = _TIFF_CHANNELS[photometric]
        if alpha:
            raise ValueError("TIFF rendering only supports an opaque print background.")

        # MuPDF's rectangle intersection rounds to single precision.
        # Keep the exact panel grid through all band boundaries.
        requested = fitz.Rect(clip) if clip is not None else self.rect
        source_rect = fitz.Rect(
            max(0, requested.x0), max(0, requested.y0),
            min(self.rect.x1, requested.x1), min(self.rect.y1, requested.y1),
        )
        if source_rect.is_empty:
            raise ValueError("TIFF render area is empty.")
        if kwargs.get("dpi"):
            scale_x = scale_y = float(kwargs["dpi"]) / 72.0
        else:
            matrix = matrix or fitz.Identity
            scale_x = abs(float(matrix.a))
            scale_y = abs(float(matrix.d))
        output_width = max(1, round(source_rect.width * scale_x))
        output_height = max(1, round(source_rect.height * scale_y))

        # Undo orientation on the requested crop before reading its strips.
        # Rotate or mirror only the resulting (possibly band-sized) pixels.
        flip_x = self._orientation in (2, 3, 6, 7)
        flip_y = self._orientation in (3, 4, 7, 8)
        transpose = self._orientation >= 5
        x0 = max(0, source_rect.x0 / self.rect.width)
        x1 = min(1, source_rect.x1 / self.rect.width)
        y0 = max(0, source_rect.y0 / self.rect.height)
        y1 = min(1, source_rect.y1 / self.rect.height)
        if flip_x:
            x0, x1 = 1 - x1, 1 - x0
        if flip_y:
            y0, y1 = 1 - y1, 1 - y0
        if transpose:
            x0, x1, y0, y1 = y0, y1, x0, x1
        x0, x1 = x0 * self._width, x1 * self._width
        y0, y1 = y0 * self._height, y1 * self._height
        file_handle = self._document._tiff.filehandle
        size = (output_height, output_width) if transpose else (output_width, output_height)
        pixels = _area_sample(
            file_handle, self._page, (x0, y0, x1, y1), *size, channels, self._decoded_bands
        )
        if transpose:
            pixels = pixels.swapaxes(0, 1)
        if flip_x:
            pixels = pixels[:, ::-1]
        if flip_y:
            pixels = pixels[::-1]
        if source_mode == "L":
            pixels = pixels[:, :, 0]
            if photometric == "MINISWHITE":
                pixels = 255 - pixels

        target_space = colorspace or fitz.csRGB
        target_mode = {1: "L", 3: "RGB", 4: "CMYK"}.get(getattr(target_space, "n", 3), "RGB")
        if 34675 in self._page.tags and (
            (target_mode == "RGB" and not raw_samples) or target_mode != source_mode
        ):
            if self._display_transform is None:
                self._display_transform = prepare_display_transform(
                    self.raw_rgb_icc, self.raw_cmyk_icc, self.raw_gray_icc
                )
            pixels = np.asarray(self._display_transform.apply(Image.fromarray(pixels, source_mode)))
            source_mode = "RGB"
        if {source_mode, target_mode} == {"RGB", "CMYK"}:
            # Match the default working-space conversion for every source,
            # including tagged inputs and profile assignment. Pillow's
            # RGB -> CMYK conversion instead sets black ink to zero.
            source_space = fitz.csRGB if source_mode == "RGB" else fitz.csCMYK
            pix = fitz.Pixmap(source_space, output_width, output_height, pixels.tobytes(), False)
            return fitz.Pixmap(target_space, pix)
        elif source_mode != target_mode:
            pixels = np.asarray(Image.fromarray(pixels, source_mode).convert(target_mode))
        return fitz.Pixmap(target_space, output_width, output_height, pixels.tobytes(), False)


class _OrientedPngPage:
    """Map visible PNG coordinates back to MuPDF's unrotated image."""

    def __init__(self, page, orientation):
        self._page = page
        self.orientation = orientation
        width, height = page.rect.width, page.rect.height
        self._matrix = {
            2: fitz.Matrix(-1, 0, 0, 1, width, 0),
            3: fitz.Matrix(-1, 0, 0, -1, width, height),
            4: fitz.Matrix(1, 0, 0, -1, 0, height),
            5: fitz.Matrix(0, 1, 1, 0, 0, 0),
            6: fitz.Matrix(0, 1, -1, 0, height, 0),
            7: fitz.Matrix(0, -1, -1, 0, height, width),
            8: fitz.Matrix(0, -1, 1, 0, 0, width),
        }[orientation]
        self.rect = page.rect * self._matrix

    @property
    def pixel_size(self):
        info, = self._page.get_image_info()
        size = info["width"], info["height"]
        return size[::-1] if self.orientation >= 5 else size

    def get_pixmap(self, matrix=None, clip=None, dpi=None, **kwargs):
        if dpi:
            matrix = fitz.Matrix(dpi / 72, dpi / 72)
        if clip is not None:
            clip = fitz.Rect(clip) * ~self._matrix
        pix = self._page.get_pixmap(matrix=self._matrix * (matrix or fitz.Identity), clip=clip, **kwargs)
        if dpi:
            pix.set_dpi(dpi, dpi)
        return pix


@contextmanager
def checked_png_page(page, path, cancel_check=None):
    """Validate PNG pixels for preview and raster export while keeping metadata reads cheap."""
    if Path(path).suffix.lower() != ".png":
        yield page, None
        return
    from .lossless_png import inspect_raster_png

    profile, corrected = inspect_raster_png(Path(path), cancel_check)
    if corrected is None:
        yield page, profile
        return
    with fitz.open(stream=corrected, filetype="png") as doc:
        fresh = doc.load_page(0)
        if isinstance(page, _OrientedPngPage):
            fresh = _OrientedPngPage(fresh, page.orientation)
        yield fresh, profile


class _OrientedPngDocument:
    is_pdf = False

    def __init__(self, doc, path, orientation):
        self._doc = doc
        self._orientation = orientation
        self.name = str(path)
        self.page_count = doc.page_count
        self.metadata = doc.metadata

    def load_page(self, index):
        return _OrientedPngPage(self._doc.load_page(index), self._orientation)

    def close(self):
        self._doc.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.close()


def check_pdf_sheet_size(width_pt: float, height_pt: float) -> None:
    """MuPDF can substitute a 1 x 1 page when either axis is below one point."""
    if not all(math.isfinite(v) and round(v, 8) >= 1 for v in (width_pt, height_pt)):
        raise ValueError(
            "Each PDF page must be at least one point (0.353 mm) wide and high including bleed and overlap."
        )


def finished_trim_box(
    width_pt: float, height_pt: float, bleed_mm: float, *, first: bool = True, last: bool = True,
) -> tuple[float, float, float, float] | None:
    """Inset only actual outside bleed. Internal seams keep their full overlap."""
    check_pdf_sheet_size(width_pt, height_pt)
    bleed = mm_to_pt(bleed_mm)
    if bleed <= 0 or height_pt <= 2 * bleed:
        # An unmarked legacy width-fit can produce a sheet shorter than the
        # requested bleed. It has no positive trim area, so retain its sheet.
        return None
    left = bleed if first else 0.0
    right = width_pt - bleed if last else width_pt
    if right <= left:
        raise ValueError("Panel width must leave a finished area after bleed.")
    # Top and bottom bleed are equal, so PDF and top-down coordinates agree.
    return left, bleed, right, height_pt - bleed


def pdf_image_matrix(width_pt: float, height_pt: float, x_pt: float = 0, *, y_pt: float = 0, guard: float = 1e-8) -> str:
    """Map a full-resolution bitmap strictly inside its last device pixel.

    At an exact integer endpoint Poppler can allocate one extra sample and
    interpolate the whole row or column. Keep both endpoints on the inside,
    including the PDF bottom edge which maps to the last output row.
    """
    return f"{width_pt - 2 * guard:.8f} 0 0 {height_pt - 2 * guard:.8f} {x_pt + guard:.8f} {y_pt + guard:.8f} cm"


def set_precise_page_boxes(page, width_pt, height_pt, trim):
    """Align placed artwork with the serialized dimensions of a new page."""
    doc = page.parent

    def stored_size():
        # MuPDF serializes float32 coordinates using a short decimal, which
        # can lie on the other side of a pixel boundary from page.rect.
        box = doc.xref_get_key(page.xref, "MediaBox")[1]
        return tuple(map(float, box.strip("[]").split()[-2:]))

    def inward(stored, requested):
        # Even an exact decimal such as 107.04 pt can become 223.00000000000003
        # pixels at 150 DPI. Keep whole points exact, and leave a rounding
        # margin on fractional axes without changing the requested pixel grid.
        if (stored.is_integer() and abs(stored - requested) < 1e-8) or stored < requested - 1e-8:
            return stored
        return float(np.nextafter(np.float32(requested), np.float32(0)))

    w, h = stored_size()
    size = inward(w, width_pt), inward(h, height_pt)
    if size != (w, h):
        page.set_mediabox(fitz.Rect(0, 0, *size))
    force_page_boxes(page, trim)
    return stored_size()


def panel_placement(page, width, height, trim, left, artwork_width, sheet=None, artwork_height=None):
    """Return the fitted artwork coordinates and any partial-panel clip."""
    if left >= artwork_width:
        raise ValueError("Panel lies outside the fitted artwork.")
    w, h = set_precise_page_boxes(page, width, height, trim)
    scale = w / width
    margin = max(0.0, left + width - artwork_width) / 2
    clip = ""
    if margin > 1e-8:
        clip = f"{margin * scale:.8f} 0 {(width - 2 * margin) * scale:.8f} {h:.8f} re W n\n"
    y = 0
    if sheet is not None:
        sy = h / height
        y = (mm_to_pt(sheet.outer_bottom) - artwork_height) * sy
        h = artwork_height * sy
    return (margin - left) * scale, y, artwork_width * scale, h, clip


def force_page_boxes(page: fitz.Page, trim=None) -> None:
    """Set every output box before a staged PDF can be published."""
    r = page.rect
    page.set_mediabox(r)
    page.set_cropbox(r)
    page.set_bleedbox(r)
    # Write the insets directly in bottom-up PDF coordinates
    # so set_trimbox does not subtract two large floats to recover a tiny
    # inset on tall sheets. Align internal seams with the rounded page edge.
    box = fitz.Rect(trim) & r if trim is not None else r
    if box.is_empty:
        raise ValueError("TrimBox must have a positive area inside the sheet.")
    page.parent.xref_set_key(page.xref, "TrimBox", "[" + " ".join(f"{v:.8f}" for v in box) + "]")
    page.set_artbox(r)


def open_pdf_robust(p: Path):
    p = Path(p)
    if p.suffix.lower() in {".jpg", ".jpeg"}:
        from .jpeg_pdf import open_jpeg

        return open_jpeg(_open_mupdf(p), p)
    is_tiff = p.suffix.lower() in {".tif", ".tiff"}
    revision = None
    if is_tiff:
        try:
            stat = p.stat()
            revision = (p.resolve(), stat.st_size, stat.st_mtime_ns)
        except OSError:
            pass
        # A generic viewer cannot tell us whether it discarded an extra
        # channel. Always inspect TIFF metadata before allowing that path.
        native = _TiffDocument(p)
        # Keep TIFFs out of the whole-file stream retry below, including when
        # MuPDF rejects a large image during open rather than page loading.
        doc = None
        try:
            if revision in _TIFF_FALLBACK_REVISIONS or (native.page_count == 1 and native.requires_native(0)):
                return native
            doc = fitz.open(str(p))
            doc.load_page(0)
        except Exception as exc:
            if doc is not None:
                doc.close()
            if not isinstance(exc, _DOCUMENT_ERRORS):
                native.close()
                raise
            if revision is not None:
                _TIFF_FALLBACK_REVISIONS.add(revision)
            return native
        # Keep the generic reader available for unusual layouts, such
        # as bilevel and palette pages, and for PDF conversion of those.
        native.mupdf = doc
        return native
    if p.suffix.lower() == ".png":
        from .lossless_png import png_orientation

        orientation = png_orientation(p)
        if orientation != 1:
            return _OrientedPngDocument(_open_mupdf(p), p, orientation)
    return _open_mupdf(p)


def _open_mupdf(p):
    # Retry alternate path spellings before the more expensive stream read.
    for filename in dict.fromkeys((str(p), p.as_posix())):
        try:
            return fitz.open(filename)
        except _DOCUMENT_ERRORS:
            continue
    data = p.read_bytes()
    filetype = p.suffix.lstrip(".").lower() or "pdf"
    try:
        return fitz.open(stream=data, filetype=filetype)
    except _DOCUMENT_ERRORS as exc:
        raise RuntimeError(f"Failed to open {p.name} as {filetype}: {exc}") from exc


def page_box_snapshot(page: fitz.Page) -> dict[str, list[float] | int]:
    def rect_values(rect):
        return [float(rect.x0), float(rect.y0), float(rect.x1), float(rect.y1)]

    data: dict[str, list[float] | int] = {
        "rotation": int(page.rotation),
        "rect": rect_values(page.rect),
    }
    for name in ("mediabox", "cropbox", "bleedbox", "trimbox", "artbox"):
        try:
            data[name] = rect_values(getattr(page, name))
        except (AttributeError, ValueError, RuntimeError, fitz.mupdf.FzErrorBase):
            # The diagnostic snapshot can omit an unavailable optional box.
            continue
    return data
