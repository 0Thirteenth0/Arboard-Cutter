"""Desktop work areas and Windows interaction preferences for the studio."""

import ctypes
import sys

from .settings import WINDOW_GEOMETRY_PATTERN


def window_placement(saved, areas, scale, *, minimum_size=(760, 520)):
    """Fit the client area and native window frame even if a monitor disappeared."""
    primary = areas[0]
    area = primary
    match = WINDOW_GEOMETRY_PATTERN.fullmatch(saved or "")
    width, height = map(int, match.groups()[:2]) if match else (1280, 840)
    x = y = None
    # Tk uses "+-N" for an absolute negative coordinate, and "-N" for
    # placement relative to the far edge of the primary display.
    frame_w, frame_h = round(18 * scale), round(44 * scale)
    if match and match[3]:
        x = int(match[3][1:]) if match[3].startswith("+") else primary[2] - width - frame_w + int(match[3])
        y = int(match[4][1:]) if match[4].startswith("+") else primary[3] - height - frame_h + int(match[4])

        def intersection(rect):
            left, top, right, bottom = rect
            return max(0, min(x + width, right) - max(x, left)) * max(0, min(y + height, bottom) - max(y, top))

        area = max(areas, key=intersection)
        if not intersection(area):
            x = y = None

    left, top, right, bottom = area
    max_w = max(1, right - left - frame_w)
    max_h = max(1, bottom - top - frame_h)
    minimum = min(max_w, round(minimum_size[0] * scale)), min(max_h, round(minimum_size[1] * scale))
    width = min(max_w, max(minimum[0], width))
    height = min(max_h, max(minimum[1], height))
    if x is None:
        x, y = left + (max_w - width) // 2, top + (max_h - height) // 2
    x = max(left, min(x, left + max_w - width))
    y = max(top, min(y, top + max_h - height))
    return minimum, f"{width}x{height}+{x}+{y}"


def client_animation_enabled():
    """Respect Windows' Animation effects switch. Fall back to direct scrolling."""
    if sys.platform != "win32":
        return False
    enabled = ctypes.c_int()
    # SPI_GETCLIENTAREAANIMATION
    return bool(ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(enabled), 0) and enabled.value)
