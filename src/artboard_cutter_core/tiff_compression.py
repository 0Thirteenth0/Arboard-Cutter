"""Bounded lossless compression of TIFF color and opacity streams for PDF."""

from __future__ import annotations

import zlib
from collections.abc import Callable
from typing import BinaryIO

import numpy as np


def straight_colors(colors: np.ndarray, alpha: np.ndarray) -> np.ndarray:
    """Create a straight display copy at the source's native precision."""
    maximum = np.iinfo(colors.dtype).max
    # Round to nearest in uint32. Even 65535 * 65535 + 32767 fits.
    # Work one channel at a time to bound scratch space on large panels.
    opacity = alpha.astype(np.uint32)
    # Dividing by full opacity is the identity, including for hidden colors.
    # Only this divisor changes. The PDF masks use the untouched source alpha.
    opacity[opacity == 0] = maximum
    half = opacity // 2
    result = np.empty(colors.shape, dtype=colors.dtype)
    for channel in range(colors.shape[-1]):
        values = colors[:, :, channel].astype(np.uint32)
        values *= maximum
        values += half
        values //= opacity
        np.minimum(values, maximum, out=values)
        result[:, :, channel] = values
    return result


class _PngPrediction:
    """Try PNG None, Sub and Up on the exact big-endian PDF sample bytes."""

    def __init__(self, file: BinaryIO, width: int, components: int, bits: int):
        self.file = file
        self.params = (
            f" /DecodeParms << /Predictor 15 /Columns {width} /Colors {components} /BitsPerComponent {bits} >>"
        )
        self._pixel_bytes = (bits // 8) * components
        self._row_bytes = self._pixel_bytes * width
        self._previous = None
        self.checksum = 0
        self._compressor = zlib.compressobj(level=6)

    def _emit(self, data: bytes) -> None:
        self.checksum = zlib.crc32(data, self.checksum)
        self.file.write(data)

    @staticmethod
    def _cost(rows: np.ndarray) -> np.ndarray:
        # Sum absolute signed residuals, including the unsigned byte 128.
        return np.minimum(rows, -rows).sum(axis=1)

    def write(self, raw: bytes) -> None:
        rows = np.frombuffer(raw, dtype=np.uint8).reshape(-1, self._row_bytes)
        # Bound scratch space independently of the TIFF strip or tile size.
        step = max(1, (1024 * 1024) // self._row_bytes)
        for start in range(0, len(rows), step):
            block = rows[start : start + step]
            encoded = np.empty((len(block), self._row_bytes + 1), dtype=np.uint8)
            encoded[:, 0] = 0
            encoded[:, 1:] = block
            best = self._cost(block)

            # PNG Sub differences individual bytes at the same position
            # in consecutive pixels, never whole uint16 samples.
            delta = block.copy()
            stride = self._pixel_bytes
            delta[:, stride:] -= block[:, :-stride]
            cost = self._cost(delta)
            use = cost < best
            encoded[use, 0] = 1
            encoded[use, 1:] = delta[use]
            np.minimum(cost, best, out=best)

            # Up always refers to the unfiltered row, including at strip
            # boundaries. Keep just that row between calls.
            delta[0] = block[0] if self._previous is None else block[0] - self._previous
            np.subtract(block[1:], block[:-1], out=delta[1:])
            use = self._cost(delta) < best
            encoded[use, 0] = 2
            encoded[use, 1:] = delta[use]
            self._previous = block[-1].copy()
            self._emit(self._compressor.compress(encoded))

    def finish(self) -> None:
        self._emit(self._compressor.flush())
        self._previous = None


class FlateStream:
    """Write one candidate and measure the competing plain encoding.

    Retain small plain alternatives in RAM. If a larger plain stream actually
    wins, repeat just that compression during one shared pass over the TIFF.
    """

    def __init__(
        self, file: BinaryIO, width: int, height: int, components: int, bits: int, *,
        compare: bool, cache_bytes: int, begin: Callable[[str], None] | None = None,
    ):
        self.file = file
        self.params = ""
        self.length = 0
        self.needs_replay = False
        self._expected = width * height * components * (bits // 8)
        self._input = 0
        self._compressor = zlib.compressobj(level=1)
        self._prediction = _PngPrediction(file, width, components, bits) if compare and self._expected >= 1024 else None
        self._begin = begin if self._prediction else None
        self._offset = file.tell()
        if begin:
            begin(self._prediction.params if self._prediction else "")
        self._data_start = file.tell()
        self._limit = cache_bytes
        self._cached = bytearray() if self._prediction else None
        self.checksum = 0

    def _plain(self, chunk: bytes) -> None:
        self.length += len(chunk)
        if not self._prediction:
            self.file.write(chunk)
        elif self._cached is not None:
            if self.length <= self._limit:
                self._cached.extend(chunk)
            else:
                self._cached = None
        self.checksum = zlib.crc32(chunk, self.checksum)

    def write(self, pixels: np.ndarray) -> None:
        self._input += pixels.nbytes
        raw = pixels.tobytes()
        self._plain(self._compressor.compress(raw))
        if self._prediction:
            self._prediction.write(raw)

    def finish(self) -> None:
        if self._input != self._expected:
            raise RuntimeError(f"Lossless PDF received {self._input} image bytes; expected {self._expected}.")
        self._plain(self._compressor.flush())
        if self.needs_replay:
            if (self.length, self.checksum) != self._first_pass:
                raise RuntimeError("TIFF data changed while preparing the lossless PDF.")
            self.needs_replay = False
        if self._prediction is None:
            return
        prediction = self._prediction
        self._prediction = None
        prediction.finish()
        size = self.file.tell() - self._data_start
        if size + len(prediction.params) < self.length:
            self.length = size
            self.params = prediction.params
            self.checksum = prediction.checksum
        else:
            self.file.seek(self._offset)
            self.file.truncate()
            if self._begin:
                self._begin("")
            if self._cached is not None:
                self.file.write(self._cached)
            else:
                self._first_pass = (self.length, self.checksum)
                self._input = self.length = self.checksum = 0
                self._compressor = zlib.compressobj(level=1)
                self.needs_replay = True
        self._cached = None
        self._begin = None

    def copy_to(self, out: BinaryIO, check_cancelled) -> None:
        self.file.seek(0)
        remaining = self.length
        while remaining:
            check_cancelled()
            block = self.file.read(min(remaining, 1024 * 1024))
            if not block:
                raise RuntimeError("The temporary TIFF image stream ended unexpectedly.")
            out.write(block)
            remaining -= len(block)


