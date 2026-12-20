"""Decode PNG samples directly, without conversion through a display pixmap."""

from __future__ import annotations

import mmap
import struct
import zlib
from pathlib import Path

import imagecodecs
import numpy as np
from PIL import Image

from .errors import ExportCancelled
from .verification import PdfImageSpec, validate_source_profile

_MAX_PROFILE_BYTES = 16 * 1024 * 1024
_MAX_PNG_BYTES = 512 * 1024 * 1024
_CHUNK_LIMITS = {
    b"IHDR": 13, b"pHYs": 9, b"acTL": 8, b"fcTL": 26, b"tRNS": 256,
    b"eXIf": 16 * 1024 * 1024, b"PLTE": 768,
    b"iCCP": _MAX_PROFILE_BYTES + 65536,  # Room for zlib overhead and the profile name.
}


def _png_layout(chunks):
    header = chunks.get(b"IHDR", b"")
    if len(header) != 13:
        raise ValueError("Missing PNG header.")
    w, h, depth, color, compression, filtering, interlace = struct.unpack(">IIBBBBB", header)
    if not w or not h or compression or filtering or interlace not in (0, 1):
        raise ValueError("Invalid PNG header.")
    depths = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}
    if depth not in depths.get(color, ()):
        raise ValueError("Unsupported PNG color layout.")
    palette = len(chunks.get(b"PLTE", b""))
    if color == 3 and (not palette or palette % 3 or palette // 3 > 1 << depth):
        raise ValueError("Missing or invalid PNG palette.")
    if b"tRNS" in chunks:
        size = len(chunks[b"tRNS"])
        valid = 0 < size <= palette // 3 if color == 3 else size == {0: 2, 2: 6}.get(color)
        if not valid:
            raise ValueError("Invalid PNG transparency.")
    return w, h, depth, color, interlace


def _check_palette_indices(file, chunks, cancel_check=None):
    """Both pixel decoders substitute black for an undefined palette entry."""
    header = chunks[b"IHDR"]
    depth, color = header[8:10]
    entries = len(chunks.get(b"PLTE", b"")) // 3
    if color != 3 or entries == 1 << depth:
        return
    width, height = struct.unpack_from(">II", header)
    if width * height > _MAX_PNG_BYTES:
        raise ValueError("PNG palette check exceeds 512 MiB. Use a strip-based TIFF source.")
    # A partial palette needs a range check before palette expansion.
    # Indexed and grayscale rows have the same packing and PNG filters.
    # Decode just the compressed rows as gray, excluding ICC and tRNS.
    gray = b"IHDR" + header[:9] + b"\0" + header[10:]
    with mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as data:
        indices = bytearray(data[:12] + gray + zlib.crc32(gray).to_bytes(4, "big"))
        pos = 33
        while pos + 12 <= len(data):
            if cancel_check and cancel_check():
                raise ExportCancelled("Export cancelled.")
            size, kind = struct.unpack_from(">I4s", data, pos)
            end = pos + 12 + size
            if kind in (b"IDAT", b"IEND"):
                if end > len(data) or len(indices) + size + 12 > _MAX_PNG_BYTES:
                    raise ValueError("Invalid or oversized indexed PNG data.")
                indices.extend(memoryview(data)[pos:end])
                if kind == b"IEND":
                    break
            pos = end
    # The grayscale decoder expands n-bit codes to the full 8-bit range.
    if int(imagecodecs.png_decode(indices).max()) > (entries - 1) * (255 // ((1 << depth) - 1)):
        raise ValueError("PNG uses a color missing from its palette.")


class _RasterPixels:
    """Check compressed PNG rows before MuPDF can substitute empty pixels."""

    def __init__(self, chunks):
        w, h, depth, color, interlace = _png_layout(chunks)
        channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[color]
        # Each row of each nonempty Adam7 pass has one filter selector.
        passes = (
            (0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4),
            (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2),
        ) if interlace else ((0, 0, 1, 1),)
        self.ranges = []
        self.expected = self.position = 0
        for x, y, dx, dy in passes:
            cols, rows = len(range(x, w, dx)), len(range(y, h, dy))
            if cols and rows:
                stride = 1 + (cols * depth * channels + 7) // 8
                end = self.expected + rows * stride
                self.ranges.append((self.expected, end, stride))
                self.expected = end
        self.inflater = zlib.decompressobj()
        self.padding = None

    def read_chunk(self, file, size, cancel_check):
        if self.inflater.eof and size:
            raise ValueError("Unexpected PNG data after the last compressed row.")
        start_offset, length = file.tell(), size
        crc = zlib.crc32(b"IDAT")
        while size:
            if cancel_check and cancel_check():
                raise ExportCancelled("Export cancelled.")
            data = file.read(min(size, 256 * 1024))
            if not data:
                raise ValueError("Truncated PNG image data.")
            size -= len(data)
            crc = zlib.crc32(data, crc)
            # A final IDAT may contain unused padding after the zlib
            # checksum. Check its CRC but never feed it back to zlib.
            while data and not self.inflater.eof:
                try:
                    raw = self.inflater.decompress(data, 256 * 1024)
                except zlib.error as exc:
                    raise ValueError("Damaged PNG image data.") from exc
                data = self.inflater.unconsumed_tail
                if data and cancel_check and cancel_check():
                    raise ExportCancelled("Export cancelled.")
                if self.inflater.unused_data:
                    usable = length - size - len(self.inflater.unused_data)
                    self.padding = start_offset, length, usable
                start, stop = self.position, self.position + len(raw)
                if stop > self.expected:
                    raise ValueError("Excess PNG image data.")
                for first, last, stride in self.ranges:
                    if last <= start or first >= stop:
                        continue
                    offset = first - start if first >= start else (first - start) % stride
                    if max(raw[offset:last - start:stride], default=0) > 4:
                        raise ValueError("Invalid PNG row filter.")
                self.position = stop
        if file.read(4) != crc.to_bytes(4, "big"):
            raise ValueError("Damaged PNG image checksum.")

    def finish(self):
        if not self.inflater.eof or self.position != self.expected:
            raise ValueError("Incomplete PNG image data.")


def _metadata(file, wanted, *, check_pixels=False, cancel_check=None):
    """Read selected chunks. Only a raster export needs the extra pixel check."""
    if file.read(8) != b"\x89PNG\r\n\x1a\n":
        raise ValueError("Missing PNG header.")
    chunks = {}
    pixels = None
    while True:
        header = file.read(8)
        if len(header) != 8:
            raise ValueError("Truncated PNG file.")
        size, kind = struct.unpack(">I4s", header)
        if file.tell() == 16 and kind != b"IHDR":
            raise ValueError("Missing PNG header.")
        if kind == b"IEND":
            if size or file.read(4) != zlib.crc32(kind).to_bytes(4, "big"):
                raise ValueError("Damaged PNG end marker.")
            if check_pixels:
                if pixels is None:
                    raise ValueError("Missing PNG image data.")
                pixels.finish()
                return chunks, pixels.padding
            return chunks
        if kind == b"IDAT":
            # Orientation may follow the pixels. Only the first frame
            # control before IDAT describes the default image in an APNG.
            if check_pixels:
                if pixels is None:
                    pixels = _RasterPixels(chunks)
                pixels.read_chunk(file, size, cancel_check)
                continue
            if b"eXIf" not in wanted:
                return chunks
            wanted = {b"eXIf"}
        if kind not in wanted:
            if b"IHDR" in wanted and not kind[0] & 32:
                raise ValueError("Unknown critical PNG chunk.")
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


def inspect_raster_png(path: Path, cancel_check=None) -> tuple[bytes | None, bytearray | None]:
    """Validate the raster stream and return a MuPDF-compatible copy only if needed."""
    with path.open("rb") as file:
        chunks, padding = _metadata(
            file, {b"IHDR", b"PLTE", b"tRNS", b"iCCP"}, check_pixels=True, cancel_check=cancel_check,
        )
        profile = _profile(chunks)
        validate_source_profile(profile, 1 if chunks[b"IHDR"][9] in (0, 4) else 3)
        _check_palette_indices(file, chunks, cancel_check)
        if not padding:
            return profile, None
        # MuPDF can silently draw a white rectangle for an otherwise valid
        # image with padding in the last IDAT. Keep the compressed rows as-is.
        offset, length, usable = padding
        end = file.tell()
        if end - length + usable > _MAX_PNG_BYTES:
            raise ValueError("Padded PNG exceeds 512 MiB. Re-save the PNG or use Lossless PDF.")
        file.seek(0)
        data = bytearray(file.read(offset + usable))
        struct.pack_into(">I", data, offset - 8, usable)
        data.extend(zlib.crc32(memoryview(data)[offset - 4:]).to_bytes(4, "big"))
        file.seek(offset + length + 4)
        data.extend(file.read(end - file.tell()))
        return profile, data


def _header(file, page_index, allow_orientation=False):
    chunks = _metadata(file, _CHUNK_LIMITS)
    width, height, depth, color_type, _ = _png_layout(chunks)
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
    if width * height * (components + int(alpha)) * (bits // 8) > _MAX_PNG_BYTES:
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
    return layout, aspect, chunks


def inspect_lossless_png(path: Path, page_index: int = 0) -> PdfImageSpec:
    with path.open("rb") as file:
        return _header(file, page_index)[0]


def read_lossless_png(path: Path, page_index: int, *, allow_orientation=False, max_pixels=None):
    """Return the source layout, physical aspect and a row block iterator factory."""
    with path.open("rb") as file:
        layout, aspect, chunks = _header(file, page_index, allow_orientation)
        if max_pixels is not None and layout.width * layout.height > max_pixels:
            raise ValueError("Profiled PNG is too large for direct color handling. Use a TIFF source.")
        _check_palette_indices(file, chunks)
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
