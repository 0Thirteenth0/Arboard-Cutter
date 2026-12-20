from __future__ import annotations

import hashlib
import re
import zlib
from dataclasses import dataclass, replace
from itertools import pairwise
from math import isclose
from pathlib import Path
from typing import Literal

import pymupdf as fitz
from PIL import Image, ImageCms

from .color_management import open_icc_profile
from .errors import ExportCancelled
from .overlap_marks import mark_strokes
from .pdf_io import inset_render_clip


def validate_source_profile(profile: bytes | None, components: int) -> None:
    """Refuse an ICCBased color space that readers would have to discard."""
    if profile is None:
        return
    try:
        parsed = open_icc_profile(profile)
    except (TypeError, ValueError, OSError, ImageCms.PyCMSError) as exc:
        raise ValueError("Unreadable embedded ICC profile. Repair the source before exporting.") from exc
    required = {1: "GRAY", 3: "RGB", 4: "CMYK"}[components]
    actual = parsed.profile.xcolor_space.strip().upper()
    if actual != required:
        raise ValueError(f"Embedded ICC profile is {actual}, but the source samples are {required}.")
    # Parsing the header can succeed even if a tone curve or conversion
    # table is missing. Validate the input transform without altering samples.
    try:
        mode = "L" if required == "GRAY" else required
        ImageCms.buildTransformFromOpenProfiles(parsed, ImageCms.createProfile("sRGB"), mode, "RGB")
    except (TypeError, ValueError, OSError, ImageCms.PyCMSError) as exc:
        raise ValueError("Unusable embedded ICC profile. Repair the source before exporting.") from exc


@dataclass(frozen=True)
class VerificationResult:
    path: Path
    width: int | None
    height: int | None
    dpi: float | None
    color_mode: str
    uniform: bool
    warnings: tuple[str, ...] = ()
    uniform_rgb: tuple[int, int, int] | None = None

    @property
    def summary(self) -> str:
        dimensions = f"{self.width}x{self.height}" if self.width and self.height else "PDF"
        dpi = f" @ {self.dpi:.1f} DPI" if self.dpi else ""
        warning = f"; {'; '.join(self.warnings)}" if self.warnings else ""
        return f"Verified {self.path.name}: {dimensions}{dpi}, {self.color_mode}{warning}"


def pixmap_is_unicolor(pix) -> bool:
    """Check every native channel without calling into MuPDF for each sample."""
    samples = pix.samples_mv
    if not samples:
        return True
    # Keep comparisons in native bytes code, with at most 64 KiB per
    # RGB, grayscale or CMYK block. Most images stop at the first block.
    n = pix.n
    reference = bytes(samples[:n]) * min(16384, len(samples) // n)
    step = len(reference)
    for offset in range(0, len(samples), step):
        block = samples[offset:offset + step]
        if bytes(block) != reference[:len(block)]:
            return False
    return True


def image_varies(image, rows=None) -> bool:
    """Inspect native output channels, excluding any rows affected by ticks."""
    if rows is None:
        extrema = image.getextrema()
        return any(lo != hi for lo, hi in ([extrema] if image.mode == "L" else extrema))
    top, bottom = rows
    first = image.getpixel((0, top))
    # Cropping the entire body would duplicate almost a full-size JPEG.
    step = max(1, 1_000_000 // image.width)
    for y in range(top, bottom, step):
        band = image.crop((0, y, image.width, min(bottom, y + step)))
        if band.getpixel((0, 0)) != first or image_varies(band):
            return True
    return False


def _inspect_raster(path: Path, cancel_check, artwork_rows, sample_hash) -> bool:
    if Path(path).suffix.lower() in {".tif", ".tiff"}:
        try:
            import numpy as np
            import tifffile
        except ImportError as exc:
            # Use MuPDF only when the native decoder is unavailable. Read
            # failures during verification must block publication.
            if sample_hash is not None:
                raise RuntimeError(f"Output verification failed for {path.name}: cannot inspect TIFF samples.") from exc
            return _rendered_thumbnail_is_uniform(path)
        else:
            first_pixel = None
            uniform = True
            with tifffile.TiffFile(str(path)) as tif:
                # Decode every strip even after detecting variation. A single
                # decoder also bounds memory for very wide output strips.
                for segment, indices, _shape in tif.pages[0].segments(maxworkers=1):
                    if cancel_check and cancel_check():
                        raise ExportCancelled("Export cancelled.")
                    if segment is None:
                        raise RuntimeError(f"Output verification failed for {path.name}: missing TIFF data.")
                    if sample_hash is not None:
                        # Compare the decoded image including the marks, even
                        # after the unmarked artwork is known to be varied.
                        sample_hash.update(np.ascontiguousarray(segment))
                    if not uniform:
                        continue
                    if artwork_rows:
                        # Segments are [depth, rows, columns, samples].
                        top, bottom = artwork_rows
                        y = indices[2]
                        if y >= bottom or y + segment.shape[1] <= top:
                            continue
                        segment = segment[:, max(0, top - y):bottom - y]
                    pixels = np.asarray(segment).reshape(-1, segment.shape[-1])
                    if not pixels.size:
                        continue
                    if first_pixel is None:
                        first_pixel = pixels[0].copy()
                    if np.any(pixels != first_pixel):
                        uniform = False
            return uniform
    return _rendered_thumbnail_is_uniform(path)


def _rendered_thumbnail_is_uniform(path: Path) -> bool:
    doc = fitz.open(str(path))
    try:
        page = doc.load_page(0)
        scale = min(1.0, 128.0 / max(1.0, page.rect.width, page.rect.height))
        pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), colorspace=fitz.csRGB, alpha=False)
        return pixmap_is_unicolor(pix)
    finally:
        doc.close()


def jpeg_artwork_color(image, excluded):
    """Return the solid color, or None for varied artwork, outside marked JPEG blocks."""
    edges = {0, image.height}
    for _, top, _, bottom in excluded:
        edges.update((top, bottom))
    color = None
    for top, bottom in pairwise(sorted(edges)):
        ranges = sorted((l, r) for l, t, r, b in excluded if t <= top < b)
        start = 0
        for left, right in [*ranges, (image.width, image.width)]:
            if left > start:
                step = max(1, 1_000_000 // (left - start))
                for y in range(top, bottom, step):
                    band = image.crop((start, y, left, min(bottom, y + step)))
                    if color is None:
                        color = band.getpixel((0, 0))
                    if band.getpixel((0, 0)) != color or image_varies(band):
                        return None
            start = max(start, right)
    return color


def verify_raster_output(
    path: Path,
    *,
    expected_size: tuple[int, int],
    expected_dpi: int,
    expected_mode: str,
    source_varies: bool,
    cancel_check=None,
    expect_icc: bool = False,
    expected_icc_profile: bytes | None = None,
    artwork_rows: tuple[int, int] | None = None,
    expected_sample_digest: bytes | None = None,
    expected_solid: tuple[int, ...] | None = None,
    marked_blocks=(),
) -> VerificationResult:
    output_path = Path(path)
    uniform = None
    warnings = ()
    with Image.open(output_path) as image:
        if output_path.suffix.lower() in {".jpeg", ".jpg"} and image.format != "JPEG":
            raise RuntimeError(f"Output verification failed for {output_path.name}: expected a JPEG file.")
        if output_path.suffix.lower() in {".tiff", ".tif"} and image.format != "TIFF":
            raise RuntimeError(f"Output verification failed for {output_path.name}: expected a TIFF file.")
        actual_size = image.size
        actual_mode = image.mode
        dpi_info = image.info.get("dpi")
        dpi_pair = tuple(map(float, dpi_info)) if isinstance(dpi_info, tuple) else ()
        icc_profile = image.info.get("icc_profile")
        if image.format == "JPEG" and actual_size == expected_size and actual_mode == expected_mode:
            # JPEG verify() reads only headers. Require the complete entropy
            # stream, then inspect decoded samples without thumbnail averaging.
            if cancel_check and cancel_check():
                raise ExportCancelled("Export cancelled.")
            with output_path.open("rb") as encoded:
                encoded.seek(-2, 2)
                if encoded.read() != b"\xff\xd9":
                    raise RuntimeError(f"Output verification failed for {output_path.name}: truncated JPEG stream.")
            try:
                image.load()
            except OSError as exc:
                raise RuntimeError(f"Output verification failed for {output_path.name}: invalid JPEG data. {exc}") from exc
            if marked_blocks:
                color = jpeg_artwork_color(image, marked_blocks)
                uniform = color is not None
                if uniform and not image_varies(image):
                    warnings = ("JPEG compression removed the marks. Increase opacity or use TIFF or PDF.",)
            else:
                uniform = not image_varies(image, artwork_rows)
                color = image.getpixel((0, artwork_rows[0] if artwork_rows else 0))
            # The JPEG color transform can change a constant RGB triplet by a few levels.
            if expected_solid is not None and (
                not uniform or any(abs(a - b) > 3 for a, b in zip(color, expected_solid, strict=True))
            ):
                raise RuntimeError(f"Output verification failed for {output_path.name}: solid JPEG color changed.")
        else:
            image.verify()

    if actual_size != expected_size:
        raise RuntimeError(f"Output verification failed for {output_path.name}: expected {expected_size}, got {actual_size}.")
    if actual_mode != expected_mode:
        raise RuntimeError(
            f"Output verification failed for {output_path.name}: expected {expected_mode}, got {actual_mode}."
        )
    if len(dpi_pair) != 2 or not all(abs(axis - expected_dpi) <= 1.0 for axis in dpi_pair):
        raise RuntimeError(
            f"Output verification failed for {output_path.name}: expected {expected_dpi} DPI, got {dpi_info}."
        )
    if expect_icc or expected_icc_profile is not None:
        error = f"Output verification failed for {output_path.name}:"
        if not icc_profile:
            raise RuntimeError(f"{error} the requested ICC profile was not embedded.")
        if expected_icc_profile is not None and icc_profile != expected_icc_profile:
            raise RuntimeError(f"{error} ICC profile does not match the selected profile.")
        try:
            profile = open_icc_profile(icc_profile)
        except (TypeError, ValueError, OSError, ImageCms.PyCMSError) as exc:
            raise RuntimeError(f"{error} invalid ICC profile.") from exc
        if profile.profile.xcolor_space.strip().upper() != expected_mode:
            raise RuntimeError(f"{error} ICC profile does not match the output color mode.")
    sample_hash = hashlib.sha256() if expected_sample_digest is not None else None
    if uniform is None:
        uniform = _inspect_raster(output_path, cancel_check, artwork_rows, sample_hash)
    if source_varies and uniform:
        raise RuntimeError(
            f"Output verification failed for {output_path.name}: output is blank/uniform but the source crop contains artwork."
        )
    if sample_hash is not None and sample_hash.digest() != expected_sample_digest:
        raise RuntimeError(f"Output verification failed for {output_path.name}: decoded TIFF samples changed.")
    return VerificationResult(output_path, actual_size[0], actual_size[1], dpi_pair[0], actual_mode, uniform, warnings)


def _verify_raster_pdf_profile(doc, page, path: Path, expected: bytes) -> None:
    """Check the single-image, single-intent structure written by the raster exporter."""
    error = f"Output verification failed for {path.name}:"
    intents = doc.xref_get_key(doc.pdf_catalog(), "OutputIntents")[1]
    match = re.fullmatch(r"\[\s*(\d+)\s+0\s+R\s*\]", intents)
    if not match:
        raise RuntimeError(f"{error} missing ICC output intent.")
    kind, ref = doc.xref_get_key(int(match.group(1)), "DestOutputProfile")
    if kind != "xref" or doc.xref_stream(int(ref.split()[0])) != expected:
        raise RuntimeError(f"{error} ICC output profile does not match the selected profile.")
    images = page.get_images()
    if len(images) != 1 or doc.xref_get_key(images[0][0], "ColorSpace") != ("array", f"[/ICCBased {ref}]"):
        raise RuntimeError(f"{error} raster image does not use the output ICC profile.")


@dataclass(frozen=True)
class EncodedStream:
    """A byte range of the staged PDF and the encoder's independent checksum."""

    xref: int
    offset: int
    length: int
    crc32: int


@dataclass(frozen=True)
class PdfImageSpec:
    width: int
    height: int
    components: int
    bits: int
    icc_profile: bytes | None
    alpha: Literal["straight", "associated"] | None = None
    inverted: bool = False
    icc_size_bytes: int = 0
    predicted: bool = False
    mask_predicted: bool = False
    original_predicted: bool = False
    streams: tuple[EncodedStream, ...] = ()
    placement: bytes | None = None

    @property
    def device_space(self) -> str:
        return {1: "/DeviceGray", 3: "/DeviceRGB", 4: "/DeviceCMYK"}[self.components]

    @property
    def needs_straight_copy(self) -> bool:
        return self.alpha == "associated"

    @property
    def matte(self) -> str | None:
        if self.alpha != "associated":
            return None
        # Associated TIFF samples are premultiplied against zero. PDF
        # specifies the matte after Decode, so MINISWHITE zero means white.
        return "[1]" if self.inverted else "[" + " ".join(["0"] * self.components) + "]"


def _verify_compression(doc, xref: int, expected: PdfImageSpec, components: int, predicted: bool, error: str) -> None:
    """Reject bad row geometry even in the unpainted original image."""
    if doc.xref_get_key(xref, "Filter") != ("name", "/FlateDecode"):
        raise RuntimeError(f"{error} unexpected image compression filter.")
    has_params = doc.xref_get_key(xref, "DecodeParms")[0] != "null"
    if has_params != predicted:
        raise RuntimeError(f"{error} image predictor settings differ from the selected compression.")
    if not predicted:
        return
    params = {"Predictor": 15, "Columns": expected.width, "Colors": components, "BitsPerComponent": expected.bits}
    if any(doc.xref_get_key(xref, f"DecodeParms/{k}") != ("int", str(v)) for k, v in params.items()):
        raise RuntimeError(f"{error} image predictor settings do not match the stored samples.")


def _verify_soft_mask(doc, image: int, expected: PdfImageSpec, error: str) -> None:
    kind, ref = doc.xref_get_key(image, "SMask")
    if expected.alpha is None:
        if kind != "null":
            raise RuntimeError(f"{error} opaque image acquired a transparency mask.")
        return
    if kind != "xref":
        raise RuntimeError(f"{error} image alpha channel is missing.")
    mask = int(ref.split()[0])
    required = {
        "Subtype": ("name", "/Image"),
        "ColorSpace": ("name", "/DeviceGray"),
        "Width": ("int", str(expected.width)),
        "Height": ("int", str(expected.height)),
        "BitsPerComponent": ("int", str(expected.bits)),
        "Matte": ("array", expected.matte) if expected.matte else ("null", "null"),
    }
    if (
        not doc.xref_is_stream(mask)
        or doc.xref_get_key(mask, "Decode") not in (("null", "null"), ("array", "[0 1]"))
        or any(doc.xref_get_key(mask, k) != v for k, v in required.items())
    ):
        raise RuntimeError(f"{error} image alpha mask dimensions, depth or alpha interpretation changed.")
    _verify_compression(doc, mask, expected, 1, expected.mask_predicted, error)


def original_image_xref(doc, image: int) -> int:
    """Resolve the original TIFF image in a panel written by the lossless exporter."""
    kind, value = doc.xref_get_key(image, "Alternates")
    if kind == "null":
        return image
    match = re.fullmatch(
        r"\[\s*<<\s*/Image\s+(\d+)\s+0\s+R\s*/DefaultForPrinting\s+false\s*>>\s*\]", value
    )
    if kind != "array" or not match:
        raise RuntimeError("Unexpected TIFF alternate image or print selection.")
    return int(match.group(1))


def _verify_lossless_image(doc, page, path: Path, expected: PdfImageSpec) -> None:
    """Check the stored image and ICC stream without decoding a full-size bitmap."""
    error = f"Output verification failed for {path.name}:"
    images = page.get_images()
    if len(images) != 1 or images[0][2:5] != (expected.width, expected.height, expected.bits):
        raise RuntimeError(f"{error} image dimensions or sample depth changed.")
    image = images[0][0]
    # A complete resource dictionary and intact image bytes still render
    # blank when the paint operation is missing. These native PDFs have
    # one deterministic content stream with an optional fitted clip.
    if expected.placement is not None and (
        images[0][7] != "Im0"
        or (expected.streams and image != expected.streams[0].xref)
        or page.rotation != 0
        or page.read_contents() != expected.placement
    ):
        raise RuntimeError(f"{error} image placement or clipping changed.")
    _verify_compression(doc, image, expected, expected.components, expected.predicted, error)
    original = original_image_xref(doc, image)
    if expected.needs_straight_copy:
        if original == image or not doc.xref_is_stream(original):
            raise RuntimeError(f"{error} missing original premultiplied TIFF image.")
        for key in ("Subtype", "Width", "Height", "BitsPerComponent", "ColorSpace", "Decode"):
            if doc.xref_get_key(original, key) != doc.xref_get_key(image, key):
                raise RuntimeError(f"{error} original TIFF image differs in {key}.")
        _verify_compression(doc, original, expected, expected.components, expected.original_predicted, error)
        _verify_soft_mask(doc, image, replace(expected, alpha="straight"), error)
    elif original != image:
        raise RuntimeError(f"{error} unexpected alternate TIFF image.")
    _verify_soft_mask(doc, original, expected, error)
    if expected.inverted and doc.xref_get_key(image, "Decode") != ("array", "[1 0]"):
        raise RuntimeError(f"{error} TIFF grayscale polarity changed.")
    kind, space = doc.xref_get_key(image, "ColorSpace")
    if not expected.icc_profile:
        if (kind, space) != ("name", expected.device_space):
            raise RuntimeError(f"{error} image color space changed.")
        return
    match = re.fullmatch(r"\[\s*/ICCBased\s+(\d+)\s+0\s+R\s*\]", space)
    if kind != "array" or not match:
        raise RuntimeError(f"{error} image lost its ICC profile.")
    profile = int(match.group(1))
    if (
        doc.xref_get_key(profile, "N") != ("int", str(expected.components))
        or doc.xref_stream(profile) != expected.icc_profile
    ):
        raise RuntimeError(f"{error} embedded ICC profile changed.")


def _verify_stored_streams(doc, path: Path, streams: tuple[EncodedStream, ...], check_cancelled) -> None:
    # The rendered thumbnail never touches the unpainted original. Read the
    # encoded bytes in bounded chunks, without creating a second bitmap.
    with path.open("rb") as source:
        for stream in streams:
            kind, length = doc.xref_get_key(stream.xref, "Length")
            if kind == "xref":
                length = doc.xref_object(int(length.split()[0])).strip()
            if length != str(stream.length):
                raise RuntimeError(f"Output verification failed for {path.name}: TIFF stream length changed.")
            source.seek(stream.offset)
            remaining = stream.length
            checksum = 0
            while remaining:
                if check_cancelled:
                    check_cancelled()
                data = source.read(min(remaining, 1024 * 1024))
                if not data:
                    break
                remaining -= len(data)
                checksum = zlib.crc32(data, checksum)
            if remaining or checksum != stream.crc32:
                raise RuntimeError(f"Output verification failed for {path.name}: TIFF stream checksum mismatch.")


@dataclass(frozen=True)
class JpegPdfSpec:
    digest: str
    profile: bytes | None
    size: tuple[int, int]
    components: int
    decode: tuple[str, str]
    placement: bytes

    def verify(self, page, path: Path) -> None:
        error = f"Output verification failed for {path.name}:"
        doc = page.parent
        images = page.get_images()
        if len(images) != 1 or page.read_contents() != self.placement:
            raise RuntimeError(f"{error} missing JPEG or changed placement.")
        image = images[0]
        xref = image[0]
        if (
            image[2:4] != self.size or image[8] != "DCTDecode"
            or doc.xref_get_key(xref, "Decode") != self.decode
            or hashlib.sha256(doc.xref_stream_raw(xref)).hexdigest() != self.digest
        ):
            raise RuntimeError(f"{error} original JPEG stream or decoding changed.")
        if self.profile:
            kind, cs = doc.xref_get_key(xref, "ColorSpace")
            match = re.fullmatch(r"\[\s*/ICCBased\s+(\d+) 0 R\s*\]", cs)
            if (
                kind != "array" or not match
                or doc.xref_get_key(int(match[1]), "N") != ("int", str(self.components))
                or doc.xref_stream(int(match[1])) != self.profile
            ):
                raise RuntimeError(f"{error} original JPEG ICC profile is missing or changed.")


def vector_probe_color(page, clip, size_pt: tuple[float, float], *, blanks=()) -> tuple[int, int, int] | None:
    """Return a solid panel's RGB color, or None for a varied probe.

    Align the exact clip to an integer grid with its own origin. Scaling the
    whole page first would round a fractional seam out into the next panel.
    """
    scale = min(1.0, 128.0 / max(1.0, *size_pt))
    width, height = (max(1, round(dimension * scale)) for dimension in size_pt)
    clip = inset_render_clip(fitz.Rect(clip) & page.rect, width, height)
    matrix = clip.torect(fitz.Rect(0, 0, width, height))
    pix = page.get_pixmap(matrix=matrix, clip=clip, colorspace=fitz.csRGB, alpha=False)
    for blank in blanks:
        # Match the unprinted, stepped strips when comparing a solid PDF
        # with the original crop. The rectangles are in source coordinates.
        region = (blank * matrix).irect & pix.irect
        if not region.is_empty:
            pix.set_rect(region, (255, 255, 255))
    return pix.pixel(0, 0) if pixmap_is_unicolor(pix) else None


@dataclass(frozen=True)
class RasterPdfSpec:
    """Native samples and page commands before serializing a single-image PDF."""

    width: int
    height: int
    components: int
    digest: bytes
    placement: bytes
    uniform: bool

    @classmethod
    def capture(cls, pixmap, page):
        return cls(pixmap.width, pixmap.height, pixmap.n, pixmap.digest, page.read_contents(), pixmap_is_unicolor(pixmap))

    def verify(self, page, path: Path, check_cancelled) -> None:
        error = f"Output verification failed for {path.name}:"
        # The exact commands also protect against unexpected clipping or painting
        # over the image. The CLI can include a requested hairline after it.
        if page.read_contents() != self.placement:
            raise RuntimeError(f"{error} changed image placement or blank/uniform page.")
        if check_cancelled and check_cancelled():
            raise ExportCancelled("Export cancelled.")
        # Hash decoded native channels, not a display conversion that can clip
        # distinct wide-gamut or nearly black samples to the same visible RGB.
        images = page.get_image_info(hashes=True)
        if len(images) != 1:
            raise RuntimeError(f"{error} missing or unexpected raster artwork.")
        image = images[0]
        expected = (page.rect.width, 0, 0, page.rect.height, 0, 0)
        if any(
            not isclose(actual, wanted, rel_tol=1e-6, abs_tol=0.002)
            for actual, wanted in zip(image["transform"], expected, strict=True)
        ):
            raise RuntimeError(f"{error} raster image placement does not cover the panel.")
        if (
            (image["width"], image["height"], image["colorspace"]) != (self.width, self.height, self.components)
            or image["bpc"] != 8 or image.get("has-mask") or image["digest"] != self.digest
        ):
            raise RuntimeError(f"{error} stored raster samples differ from the rendered panel.")


def _raster_pdf_is_uniform(page, check_cancelled) -> bool:
    """Resolve ambiguous thumbnails on the single-image raster output grid."""
    images = page.get_images()
    if len(images) != 1:
        return True
    width, height = images[0][2:4]
    matrix = page.rect.torect(fitz.Rect(0, 0, width, height))
    to_page = ~matrix
    tile = 1024
    first = None
    for y in range(0, height, tile):
        for x in range(0, width, tile):
            if check_cancelled and check_cancelled():
                raise ExportCancelled("Export cancelled.")
            clip = fitz.Rect(x, y, min(x + tile, width), min(y + tile, height)) * to_page
            pix = page.get_pixmap(matrix=matrix, clip=clip, colorspace=fitz.csRGB, alpha=False)
            if not pixmap_is_unicolor(pix):
                return False
            if first is None:
                first = pix.pixel(0, 0)
            elif pix.pixel(0, 0) != first:
                return False
    return True


def verify_pdf_output(
    path: Path,
    *,
    expected_size_pt: tuple[float, float],
    expected_icc_profile: bytes | None = None,
    expected_image: PdfImageSpec | None = None,
    expected_raster: RasterPdfSpec | None = None,
    expected_jpeg: JpegPdfSpec | None = None,
    vector_probe: bool = False,
    source_varies: bool = True,
    check_cancelled=None,
    expected_mark_stream: bytes | None = None,
    expected_mark_opacity: int | None = None,
    expected_trim_pt: tuple[float, float, float, float] | None = None,
) -> VerificationResult:
    output_path = Path(path)
    doc = fitz.open(str(output_path))
    try:
        if doc.page_count != 1:
            raise RuntimeError(f"Output verification failed for {output_path.name}: expected one page.")
        page = doc.load_page(0)
        width, height = float(page.rect.width), float(page.rect.height)
        if abs(width - expected_size_pt[0]) > 0.1 or abs(height - expected_size_pt[1]) > 0.1:
            raise RuntimeError(
                f"Output verification failed for {output_path.name}: unexpected PDF page dimensions."
            )
        sheet = (0.0, 0.0, *expected_size_pt)
        # Read bottom-up PDF
        # coordinates to avoid cancellation in page.trimbox on long sheets.
        mupdf = fitz.mupdf
        raw_trim = mupdf.pdf_dict_gets(mupdf.pdf_page_from_fz_page(page.this).obj(), "TrimBox")
        trim = fitz.Rect(mupdf.pdf_to_rect(raw_trim)) if mupdf.pdf_is_array(raw_trim) else page.cropbox
        for name, box, expected in (
            ("MediaBox", page.mediabox, sheet), ("CropBox", page.cropbox, sheet),
            ("BleedBox", page.bleedbox, sheet), ("TrimBox", trim, expected_trim_pt or sheet),
        ):
            if any(not isclose(a, b, abs_tol=0.005, rel_tol=2e-7) for a, b in zip(box, expected, strict=True)):
                raise RuntimeError(f"Output verification failed for {output_path.name}: incorrect PDF {name}.")
        if expected_icc_profile is not None:
            _verify_raster_pdf_profile(doc, page, output_path, expected_icc_profile)
        if expected_mark_opacity is not None:
            for i, (_, _, expected) in enumerate(mark_strokes(expected_mark_opacity)):
                kind, value = doc.xref_get_key(page.xref, f"Resources/ExtGState/Mark{i}/CA")
                if kind not in {"int", "float"} or not isclose(float(value), expected, abs_tol=1e-6):
                    raise RuntimeError(f"Output verification failed for {output_path.name}: changed mark opacity.")
        if expected_jpeg is not None:
            expected_jpeg.verify(page, output_path)
        if expected_raster is not None:
            expected_raster.verify(page, output_path, check_cancelled)
            return VerificationResult(
                output_path, expected_raster.width, expected_raster.height, None, "PDF", expected_raster.uniform,
            )
        if expected_image is not None:
            _verify_lossless_image(doc, page, output_path, expected_image)
            if expected_image.streams:
                _verify_stored_streams(doc, output_path, expected_image.streams, check_cancelled)
        if vector_probe:
            if expected_mark_stream is not None:
                streams = page.get_contents()
                if len(streams) < 2 or doc.xref_stream(streams[-1]) != expected_mark_stream:
                    raise RuntimeError(f"Output verification failed for {output_path.name}: missing or changed overlap marks.")
                # Marks alone would make a blank page look varied. Hide only
                # their overlay in this in-memory probe, leaving the file intact.
                doc.update_stream(streams[-1], b"q Q")
            color = vector_probe_color(page, page.rect, expected_size_pt)
            return VerificationResult(output_path, None, None, None, "PDF", color is not None, uniform_rgb=color)
        scale = min(1.0, 128.0 / max(1.0, width, height))
        pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), colorspace=fitz.csRGB, alpha=False)
        uniform = pixmap_is_unicolor(pix)
        if uniform and source_varies and expected_image is None:
            uniform = _raster_pdf_is_uniform(page, check_cancelled)
    finally:
        doc.close()
    return VerificationResult(output_path, None, None, None, "PDF", uniform)
