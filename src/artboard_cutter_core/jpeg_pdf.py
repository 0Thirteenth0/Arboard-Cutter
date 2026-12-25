"""Original JPEG streams and profiles for the preview and PDF writer."""

from __future__ import annotations

import hashlib
import math
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path

import pymupdf as fitz
from PIL import Image

from .crop import span
from .pdf_io import panel_placement, pdf_image_matrix
from .verification import JpegPdfSpec, validate_source_profile


def _check_jpeg_end(stream):
    """Reject incomplete scans before MuPDF silently substitutes gray rows."""
    # Pillow has read through the first start-of-scan header. Earlier markers
    # can belong to EXIF thumbnails. Most files end with EOI, but metadata
    # after the scan is legal. Check that case in bounded chunks.
    start = stream.tell()
    if stream.seek(-2, 2) >= start and stream.read(2) == b"\xff\xd9":
        return
    stream.seek(start)
    last_byte = b""
    while chunk := stream.read(256 * 1024):
        if b"\xff\xd9" in last_byte + chunk:
            return
        last_byte = chunk[-1:]
    raise ValueError("Incomplete JPEG image data. Repair the source before exporting.")


class JpegDocument:
    """Keep MuPDF's orientation and DCT stream, supplying complete JPEG ICC data."""

    is_pdf = False

    def __init__(self, doc, path: Path | None, image, *, own_source: bool):
        _check_jpeg_end(image.fp)
        self._doc = doc
        self._own_source = own_source
        self.name = str(path) if path else ""
        self.page_count = doc.page_count
        self.metadata = doc.metadata
        self._pdf = None
        self._digest = None if path else hashlib.sha256(doc.stream).hexdigest()
        self._size = image.size
        self._dpi = image.info.get("dpi") or (1, 1)
        self._components = len(image.getbands())
        self._profile = image.info.get("icc_profile")
        if "icc_profile" in image.info and not self._profile:
            raise ValueError("Incomplete embedded JPEG ICC profile. Repair the source before exporting.")
        validate_source_profile(self._profile, self._components)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.close()

    def close(self):
        if self._pdf is not None:
            self._pdf.close()
        if self._own_source:
            self._doc.close()

    def load_page(self, index):
        # Unprofiled images need no conversion for preview or raster export.
        return (self.as_pdf() if self._profile else self._doc).load_page(index)

    def as_pdf(self):
        if self._pdf is not None:
            return self._pdf
        pdf = fitz.open("pdf", self._doc.convert_to_pdf())
        try:
            page = pdf[0]
            image, = page.get_images()
            xref = image[0]
            if image[8] != "DCTDecode" or image[2:4] != self._size:
                raise ValueError("JPEG conversion did not preserve the original compressed image.")
            if self._profile:
                # Some readers import only the first two ICC APP2 fragments.
                # Pillow reassembles all the fragments in sequence order.
                icc = pdf.get_new_xref()
                pdf.update_object(icc, f"<< /N {self._components} >>")
                pdf.update_stream(icc, self._profile)
                pdf.xref_set_key(xref, "ColorSpace", f"[/ICCBased {icc} 0 R]")
            self._decode = pdf.xref_get_key(xref, "Decode")
            # The converted page includes EXIF rotation and mirroring. Retain
            # just its orthogonal unit transform, independent of the input DPI.
            info, = page.get_image_info()
            a, b, c, d = info["transform"][:4]
            u, v, s, t = ((x > 0) - (x < 0) for x in (a, -b, -c, d))
            self._orientation = f"{u} {v} {s} {t} {int(u + s < 0)} {int(v + t < 0)} cm"
            # Converted page coordinates are single precision. Recover the
            # exact aspect from the JPEG if it agrees with the viewed page.
            # This keeps the far edge of a fitted image on the source grid.
            self.aspect = page.rect.width / page.rect.height
            xdpi, ydpi = self._dpi
            if xdpi > 0 and ydpi > 0:
                ratio = (self._size[0] * ydpi) / (self._size[1] * xdpi)
                if v:
                    ratio = 1 / ratio
                if math.isclose(ratio, self.aspect, rel_tol=2e-7):
                    self.aspect = ratio
        except Exception:
            pdf.close()
            raise
        self._pdf = pdf
        return pdf

    def convert_to_pdf(self):
        return self.as_pdf().tobytes(garbage=1)

    def place(self, out, width, height, trim, *, left, artwork_width, sheet=None, artwork_height=None, crop=None):
        """Clip the original JPEG to a panel without a second scaled form."""
        out.insert_pdf(self.as_pdf())
        page = out[0]
        page.set_mediabox(fitz.Rect(0, 0, width, height))
        x, y, w, h, clip = panel_placement(page, width, height, trim, left, artwork_width, sheet, artwork_height)
        if crop:
            # Place the whole image. The page only shows the kept part of it.
            left_share, _, _, bottom_share = crop
            across, down = span(crop)
            w, h = w / across, h / down
            x, y = x - left_share * w, y - (1 - bottom_share) * h
        matrix = pdf_image_matrix(w, h, x, y_pt=y)
        name = page.get_images()[0][7]
        content = f"q\n{clip}{matrix}\n{self._orientation}\n/{name} Do\nQ\n"
        out.update_stream(page.get_contents()[0], content.encode("ascii"))
        return page

    def verification_spec(self, page, plan):
        if self._digest is None:
            if plan and plan.source:
                self._digest = plan.source[1].partition("|")[2]
            if not self._digest:
                with Path(self.name).open("rb") as handle:
                    self._digest = hashlib.file_digest(handle, "sha256").hexdigest()
        return JpegPdfSpec(
            self._digest, self._profile, self._size, self._components, self._decode, page.read_contents()
        )


def open_jpeg(doc, path, *, own_source=True):
    try:
        with Image.open(path or BytesIO(doc.stream)) as image:
            return JpegDocument(doc, path, image, own_source=own_source) if image.format == "JPEG" else doc
    except Exception:
        if own_source:
            doc.close()
        raise


@contextmanager
def jpeg_for_export(doc):
    """Also cover callers passing a file or stream already opened in MuPDF."""
    if isinstance(doc, JpegDocument):
        yield doc
        return
    if not getattr(doc, "is_pdf", True):
        name = getattr(doc, "name", None)
        stream = getattr(doc, "stream", None)
        path = Path(name) if name and not stream else None
        if (path and path.suffix.lower() in {".jpg", ".jpeg"}) or (stream and stream[:2] == b"\xff\xd8"):
            image = open_jpeg(doc, path, own_source=False)
            if isinstance(image, JpegDocument):
                with image:
                    yield image
                return
    yield None
