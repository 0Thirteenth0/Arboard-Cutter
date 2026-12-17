"""Decode PNG samples directly, without conversion through a display pixmap."""

from __future__ import annotations

import mmap
import struct
import zlib
from pathlib import Path

import imagecodecs
import numpy as np
from PIL import Image

from .verification import PdfImageSpec, validate_source_profile

_MAX_PROFILE_BYTES = 16 * 1024 * 1024
_CHUNK_LIMITS = {
    b"IHDR": 13, b"pHYs": 9, b"acTL": 8, b"fcTL": 26, b"tRNS": 256,
    b"eXIf": 16 * 1024 * 1024,
    b"iCCP": _MAX_PROFILE_BYTES + 65536,  # Room for zlib overhead and the profile name.
}


def _metadata(file, wanted):
    """Read just the requested chunks. Skip pixel data and unrelated text."""
    if file.read(8) != b"\x89PNG\r\n\x1a\n":
        raise ValueError("Missing PNG header.")
    chunks = {}
    while True:
        header = file.read(8)
        if len(header) != 8:
            raise ValueError("Truncated PNG file.")
        size, kind = struct.unpack(">I4s", header)
        if kind == b"IEND":
            return chunks
        if kind == b"IDAT":
            # Orientation may follow the pixels. Only the first frame
            # control before IDAT describes the default image in an APNG.
            if b"eXIf" not in wanted or b"eXIf" in chunks:
                return chunks
            wanted = {b"eXIf"}
        if kind not in wanted:
            file.seek(size + 4, 1)
            continue
        label = "ICC profile" if kind == b"iCCP" else kind.decode("ascii")
        if kind in chunks or size > _CHUNK_LIMITS[kind]:
            raise ValueError(f"Duplicate or oversized PNG {label} chunk.")
        data, crc = file.read(size), file.read(4)
        if len(data) != size or crc != zlib.crc32(data, zlib.crc32(kind)).to_bytes(4, "big"):
            raise ValueError(f"Damaged PNG {label} chunk.")
        chunks[kind] = data


def _orientation(chunks):
    if b"eXIf" not in chunks:
        return 1
    exif = Image.Exif()
    exif.load(chunks[b"eXIf"])
    orientation = exif.get(274, 1)
    if orientation not in range(1, 9):
        raise ValueError("Invalid PNG orientation. Expected a value from 1 to 8.")
    return orientation


def _profile(chunks):
    # Pillow applies a text limit to large iCCP chunks, and can return None
    # for damaged profiles. Keep a separate bound and reject incomplete data.
    if b"iCCP" not in chunks:
        return None
    data = chunks[b"iCCP"]
    separator = data.find(b"\0")
    error = "Damaged PNG ICC profile. Repair the source before exporting."
    if not 1 <= separator <= 79 or data[separator + 1:separator + 2] != b"\0":
        raise ValueError(error)
    inflater = zlib.decompressobj()
    try:
        profile = inflater.decompress(memoryview(data)[separator + 2:], _MAX_PROFILE_BYTES + 1)
    except zlib.error as exc:
        raise ValueError(error) from exc
    if len(profile) > _MAX_PROFILE_BYTES:
        raise ValueError("PNG ICC profile exceeds 16 MiB. Use a smaller compatible profile or a TIFF source.")
    if not profile or not inflater.eof or inflater.unused_data:
        raise ValueError(error)
    return profile


def png_orientation(path: Path) -> int:
    with path.open("rb") as file:
        return _orientation(_metadata(file, {b"eXIf"}))


def png_profile(path: Path) -> bytes | None:
    with path.open("rb") as file:
        return _profile(_metadata(file, {b"iCCP"}))


def _header(file, page_index, allow_orientation=False):
    chunks = _metadata(file, _CHUNK_LIMITS)
    header = chunks.get(b"IHDR", b"")
    if len(header) != 13:
        raise ValueError("Missing PNG header.")
    width, height, depth, color_type = struct.unpack(">IIBB", header[:10])
    if not width or not height:
        raise ValueError("Invalid PNG dimensions.")
    animation = chunks.get(b"acTL")
    if page_index != 0 or (animation is not None and (
        len(animation) != 8 or int.from_bytes(animation[:4], "big") != 1 or b"fcTL" not in chunks
    )):
        raise ValueError("Lossless PDF requires a single-frame PNG.")
    if not allow_orientation and _orientation(chunks) != 1:
        raise ValueError("Normalize PNG orientation before using Lossless PDF.")
    profile = _profile(chunks)
    alpha = color_type in (4, 6) or b"tRNS" in chunks
    # Palette and 1/2/4-bit images expand to equivalent 8-bit colors.
    bits = max(depth, 8)
    components = 1 if color_type in (0, 4) else 3
    if bits not in (8, 16) or color_type not in (0, 2, 3, 4, 6):
        raise ValueError("Unsupported PNG color layout.")
    if width * height * (components + int(alpha)) * (bits // 8) > 512 * 1024 * 1024:
        raise ValueError("Decoded PNG exceeds 512 MiB. Use a lossless, strip-based TIFF source.")
    validate_source_profile(profile, components)
    layout = PdfImageSpec(width, height, components, bits, profile, "straight" if alpha else None)
    aspect = width / height
    if b"pHYs" in chunks:
        if len(chunks[b"pHYs"]) != 9:
            raise ValueError("Invalid PNG pixel density.")
        x, y, unit = struct.unpack(">IIB", chunks[b"pHYs"])
        if unit in (0, 1) and x and y:
            # The ratio is meaningful even with no absolute resolution unit.
            aspect *= y / x
    return layout, aspect


def inspect_lossless_png(path: Path, page_index: int = 0) -> PdfImageSpec:
    with path.open("rb") as file:
        return _header(file, page_index)[0]


def read_lossless_png(path: Path, page_index: int, *, allow_orientation=False, max_pixels=None):
    """Return the source layout, physical aspect and a row block iterator factory."""
    with path.open("rb") as file:
        layout, aspect = _header(file, page_index, allow_orientation)
        if max_pixels is not None and layout.width * layout.height > max_pixels:
            raise ValueError("Profiled PNG is too large for direct color handling. Use a TIFF source.")
        # libpng expands palette and tRNS keys and leaves straight RGB and
        # alpha untouched, including hidden colors under zero opacity.
        with mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as data:
            pixels = imagecodecs.png_decode(data)
    if pixels.ndim == 2:
        pixels = pixels[:, :, None]
    expected = (layout.height, layout.width, layout.components + int(layout.alpha is not None))
    if pixels.shape != expected or pixels.dtype != np.dtype(f"uint{layout.bits}"):
        raise ValueError("PNG decoder changed dimensions, channels or bit depth.")

    def blocks():
        step = max(1, (4 * 1024 * 1024) // pixels.strides[0])
        for start in range(0, layout.height, step):
            yield start, pixels[start:start + step]

    return layout, aspect, blocks
