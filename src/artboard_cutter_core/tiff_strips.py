"""Bounded reads for unsigned 8- and 16-bit TIFF composites."""

from __future__ import annotations

import numpy as np

_ROW_BLOCK_BYTES = 16 * 1024 * 1024
_RASTER_CACHE_BYTES = 32 * 1024 * 1024
MAX_STRIP_BYTES = 512 * 1024 * 1024


def _row_ranges(first, stop, sampled_rows):
    """Coalesce neighboring rows but skip gaps in a downsampled preview."""
    if sampled_rows is None:
        yield first, stop
        return
    lo, hi = sampled_rows.searchsorted([first, stop])
    rows = sampled_rows[lo:hi]
    start = previous = int(rows[0])
    for value in rows[1:]:
        row = int(value)
        if row > previous + 1:
            yield start, previous + 1
            start = row
        previous = row
    yield start, previous + 1


def _segment(page, index):
    try:
        offset, size = page.dataoffsets[index], page.databytecounts[index]
    except IndexError as exc:
        raise RuntimeError("Missing TIFF strip or tile data.") from exc
    if offset <= 0 or size <= 0:
        raise RuntimeError("Missing TIFF strip or tile data.")
    return offset, size


def _read_exact(file_handle, offset, size):
    file_handle.seek(offset)
    data = file_handle.read(size)
    if len(data) != size:
        raise RuntimeError("TIFF pixel data ended unexpectedly.")
    return data


def _raw_strip_blocks(file_handle, page, band, bands, first, stop, block_rows, sampled_rows, row_range):
    """Read only requested rows, even for a single uncompressed gigabyte strip."""
    planes, _, _, width, samples = page.shaped
    dtype = page.dtype.newbyteorder(page.parent.byteorder)
    row_bytes = width * samples * dtype.itemsize
    offsets = []
    for plane in range(planes):
        offset, size = _segment(page, plane * bands + band)
        if size < (stop - first) * row_bytes:
            raise RuntimeError("TIFF strip is shorter than its declared image dimensions.")
        offsets.append(offset)

    def read_plane(offset, count):
        data = _read_exact(file_handle, offset, count * row_bytes)
        return np.frombuffer(data, dtype=dtype).reshape(count, width, samples)

    for start, end in _row_ranges(max(first, row_range[0]), min(stop, row_range[1]), sampled_rows):
        for row in range(start, end, block_rows):
            count = min(block_rows, end - row)
            skip = (row - first) * row_bytes
            if planes == 1:
                # Keep the common native-endian contiguous path zero-copy.
                yield row, read_plane(offsets[0] + skip, count).astype(page.dtype, copy=False)
            else:
                yield row, np.concatenate([read_plane(offset + skip, count) for offset in offsets], axis=2)


def _decode_segment(file_handle, page, index, rows, width):
    offset, size = _segment(page, index)
    if size > MAX_STRIP_BYTES:
        kind = "tile" if page.is_tiled else "strip"
        raise RuntimeError(f"Encoded TIFF {kind} is too large. Save with smaller strips or tiles.")
    # TIFF JPEG strips can share quantization and Huffman tables through
    # tag 347. Individual strips are not necessarily standalone JPEGs.
    decoded, _, _ = page.decode(_read_exact(file_handle, offset, size), index, jpegtables=page.jpegtables)
    if decoded is None or decoded.dtype != page.dtype:
        raise RuntimeError("TIFF decoding did not preserve the source sample type.")
    pixels = decoded[0, :rows, :width]
    if pixels.shape != (rows, width, page.shaped[-1]):
        raise RuntimeError("Decoded TIFF data does not cover the declared image dimensions.")
    return pixels


def _decode_band(file_handle, page, band, bands, rows):
    """Decode a compressed strip or assemble one row of tiles across all planes."""
    planes, _, _, width, samples = page.shaped
    components = planes * samples
    if rows * width * components * page.dtype.itemsize > MAX_STRIP_BYTES:
        raise RuntimeError("TIFF tile row or compressed strip is too large. Save with smaller strips or tiles.")
    if not page.is_tiled and planes == 1:
        return _decode_segment(file_handle, page, band, rows, width)

    tile_width = page.tilewidth if page.is_tiled else width
    # Edge tiles may decode with padding beyond both image dimensions.
    if page.is_tiled and page.tilelength * tile_width * samples * page.dtype.itemsize > MAX_STRIP_BYTES:
        raise RuntimeError("TIFF tile is too large. Save with smaller tiles.")
    across = (width + tile_width - 1) // tile_width
    pixels = np.empty((rows, width, components), dtype=page.dtype)
    for plane in range(planes):
        channels = slice(plane * samples, (plane + 1) * samples)
        for column in range(across):
            index = (plane * bands + band) * across + column
            x = column * tile_width
            pixels[:, x : x + tile_width, channels] = _decode_segment(
                file_handle, page, index, rows, min(tile_width, width - x)
            )
    return pixels


def iter_tiff_blocks(file_handle, page, *, sampled_rows=None, row_range=None, decoded_bands=None):
    """Yield native blocks for a page, sorted sample positions or a half-open row interval."""
    if page.dtype not in (np.uint8, np.uint16) or page.bitspersample != page.dtype.itemsize * 8:
        raise RuntimeError("TIFF blocks require unsigned 8-bit or 16-bit samples.")
    # tifffile normalizes both interleaved and planar storage to five dimensions.
    planes, depth, height, width, samples = page.shaped
    if min(page.shaped) < 1 or depth != 1 or page.tiledepth != 1 or page.planarconfig not in (1, 2):
        raise RuntimeError("Unsupported TIFF page layout.")
    if page.is_tiled and min(page.tilewidth, page.tilelength) < 1:
        raise RuntimeError("Invalid TIFF tile dimensions.")
    row_bytes = width * planes * samples * page.dtype.itemsize
    if row_bytes > MAX_STRIP_BYTES:
        raise RuntimeError("TIFF row is too large.")
    block_rows = max(1, _ROW_BLOCK_BYTES // row_bytes)
    raw = int(page.compression) == 1 and not page.is_tiled
    if raw and (int(page.predictor) != 1 or int(page.fillorder) != 1):
        raise RuntimeError("This uncompressed TIFF uses an unsupported pixel encoding. Flatten it first.")

    band_height = page.tilelength if page.is_tiled else (page.rowsperstrip or height)
    bands = (height + band_height - 1) // band_height
    # A streaming raster writer requests successive output bands separately.
    # Reuse an overlapping input strip and keep small rotated pages hot.
    # Evict before decoding so a single large strip never needs two slots.
    cache_capacity = max(1, min(512, _RASTER_CACHE_BYTES // (band_height * row_bytes)))
    if row_range is not None and sampled_rows is not None:
        raise ValueError("Choose either sample positions or a TIFF row interval.")
    start, end = row_range if row_range is not None else (0, height)
    if not 0 <= start < end <= height:
        raise ValueError("Invalid TIFF row interval.")
    indices = (
        range(start // band_height, (end - 1) // band_height + 1)
        if sampled_rows is None else np.unique(sampled_rows // band_height)
    )
    for index in indices:
        band = int(index)
        first = band * band_height
        stop = min(first + band_height, height)
        if raw:
            yield from _raw_strip_blocks(
                file_handle, page, band, bands, first, stop, block_rows, sampled_rows, (start, end)
            )
            continue
        pixels = decoded_bands.pop(band, None) if decoded_bands is not None else None
        if pixels is None:
            if decoded_bands is not None and len(decoded_bands) >= cache_capacity:
                decoded_bands.popitem(last=False)
            pixels = _decode_band(file_handle, page, band, bands, stop - first)
        if decoded_bands is not None:
            decoded_bands[band] = pixels
        for row in range(max(first, start), min(stop, end), block_rows):
            yield row, pixels[row - first : min(end, row + block_rows) - first]
        del pixels
