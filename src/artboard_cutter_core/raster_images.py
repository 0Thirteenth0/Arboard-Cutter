from __future__ import annotations

try:
    from PIL import Image
except ImportError:
    Image = None
    PIL_AVAILABLE = False
else:
    PIL_AVAILABLE = True
    Image.MAX_IMAGE_PIXELS = None


def pixmap_to_pil(pix):
    if not PIL_AVAILABLE:
        raise RuntimeError("Pillow is required for this raster operation.")
    if pix.alpha:
        im = Image.frombytes("RGBA", (pix.width, pix.height), pix.samples)
        return im.convert("RGB")
    components = getattr(getattr(pix, "colorspace", None), "n", 3)
    mode = "CMYK" if components == 4 else ("L" if components == 1 else "RGB")
    return Image.frombytes(mode, (pix.width, pix.height), pix.samples)


def _save_tiff_with_retries(im, out_path, dpi_int: int, log_cb=None, icc_profile=None):
    if im.mode not in ("RGB", "CMYK", "L"):
        im = im.convert("RGB")

    compressions = [
        ("tiff_lzw", {"compression": "tiff_lzw"}),
        ("tiff_adobe_deflate", {"compression": "tiff_adobe_deflate"}),
        ("tiff_deflate", {"compression": "tiff_deflate"}),
        ("packbits", {"compression": "packbits"}),
        ("uncompressed", {}),
    ]

    for big in (True, False):
        for label, extra in compressions:
            kwargs = dict(extra)
            kwargs["dpi"] = (dpi_int, dpi_int)
            if icc_profile:
                kwargs["icc_profile"] = icc_profile
            if big:
                kwargs["bigtiff"] = True

            try:
                im.save(str(out_path), format="TIFF", **kwargs)
            except (TypeError, ValueError, RuntimeError, OverflowError, OSError) as exc:
                # An unavailable codec may work with another encoding. A
                # filesystem error cannot be repaired by changing compression.
                if isinstance(exc, OSError) and exc.errno:
                    raise
                if not big and not extra:
                    raise
                if log_cb:
                    log_cb(f"[TIFF] retry ({label}{' + BigTIFF' if big else ''}) failed: {exc}")
                if big and isinstance(exc, TypeError) and "bigtiff" in str(exc).lower():
                    break
            else:
                if log_cb:
                    log_cb(f"[TIFF] saved with {label}{' + BigTIFF' if big else ''}")
                return


def _save_jpg_with_dpi(im, out_path, dpi_int: int, icc_profile=None):
    if im.mode not in ("RGB", "CMYK"):
        im = im.convert("RGB")
    kwargs = {"quality": 95, "subsampling": 0, "dpi": (dpi_int, dpi_int), "optimize": True}
    if icc_profile:
        kwargs["icc_profile"] = icc_profile
    try:
        im.save(str(out_path), format="JPEG", **kwargs)
    except OSError as exc:
        # High-entropy 4:4:4 data can exceed the optimizer's output buffer.
        # Pillow reopens the stage in write mode, discarding a partial file.
        if exc.errno is not None or str(exc) != "broken data stream when writing image file":
            raise
        kwargs["optimize"] = False
        im.save(str(out_path), format="JPEG", **kwargs)


def save_raster_pil(im, out_path, fmt_lower: str, dpi_int: int, log_cb=None, icc_profile=None):
    fmt_lower = (fmt_lower or "pdf").lower()
    if fmt_lower in ("jpg", "jpeg"):
        _save_jpg_with_dpi(im, out_path, dpi_int, icc_profile)
        return
    if fmt_lower in ("tif", "tiff"):
        if not PIL_AVAILABLE:
            raise RuntimeError("TIFF export requires Pillow. Install with: pip install Pillow")
        _save_tiff_with_retries(im, out_path, dpi_int, log_cb, icc_profile)
        return
    try:
        im.save(str(out_path), dpi=(dpi_int, dpi_int))
    except TypeError as exc:
        if "dpi" not in str(exc).lower():
            raise
        im.save(str(out_path))
