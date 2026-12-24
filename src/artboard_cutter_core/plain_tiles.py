"""Plain colors that a PDF stores as a pattern.

Illustrator can save a flat color as one filled square that is repeated edge to edge. MuPDF draws the
squares one by one, and thin light lines show where they meet. Lossless PDF does not need this: the
pattern has no lines, so the file goes to the printer as the client made it.
"""

from __future__ import annotations

FAR = 20000  # points, wider than any page
SLACK = 0.01  # points that a square may miss of its cell
_COLORS = {"cs", "sc", "scn", "g", "rg", "k"}
_PLAIN = {"q", "Q", "ri", "i"}  # change nothing that a flat fill shows
_FILLS = {"f", "F", "f*"}


def join_plain_tiles(doc) -> int:
    """Draw each plain pattern of an open PDF as one piece, in memory only. Returns how many there were."""
    if not getattr(doc, "is_pdf", False):
        return 0
    joined = 0
    for xref in range(1, doc.xref_length()):
        if doc.xref_get_key(xref, "PatternType")[1] != "1":
            continue
        content = _one_piece(doc, xref)
        if content is None:
            continue
        doc.update_stream(xref, content)
        doc.xref_set_key(xref, "BBox", f"[{-FAR} {-FAR} {FAR} {FAR}]")
        doc.xref_set_key(xref, "XStep", str(2 * FAR))
        doc.xref_set_key(xref, "YStep", str(2 * FAR))
        joined += 1
    return joined


def _one_piece(doc, xref):
    """The pattern's own commands with a square larger than any page, or None when it is more than a plain color."""
    if doc.xref_get_key(xref, "PaintType")[1] != "1":
        return None
    try:
        x0, y0, x1, y1 = (float(v) for v in doc.xref_get_key(xref, "BBox")[1].strip("[]").split())
        steps = [abs(float(doc.xref_get_key(xref, key)[1])) for key in ("XStep", "YStep")]
    except ValueError:
        return None
    if steps[0] > x1 - x0 + SLACK or steps[1] > y1 - y0 + SLACK:
        return None  # there is space between the squares
    content = doc.xref_stream(xref) or b""
    if any(c in content for c in b"([<{%"):
        return None
    tokens = content.decode("latin-1").split()
    waiting, square, colored, filled = [], None, False, False
    for n, token in enumerate(tokens):
        if token.startswith("/") or _is_number(token):
            waiting.append(token)
            continue
        if filled and token != "Q":
            return None
        if token in _COLORS:
            if token != "cs":
                if waiting and waiting[-1].startswith("/"):
                    return None  # a pattern inside the pattern
                colored = True
        elif token == "re":
            if square is not None or len(waiting) != 4 or any(v.startswith("/") for v in waiting):
                return None
            x, y, w, h = map(float, waiting)
            if (min(x, x + w) > x0 + SLACK or min(y, y + h) > y0 + SLACK
                    or max(x, x + w) < x1 - SLACK or max(y, y + h) < y1 - SLACK):
                return None
            square = n
        elif token in _FILLS:
            filled = True
        elif token == "gs":
            if len(waiting) != 1 or not _is_opaque(doc, xref, waiting[0]):
                return None
        elif token not in _PLAIN:
            return None
        waiting = []
    if square is None or not colored or not filled:
        return None
    tokens[square - 4:square] = map(str, (-FAR, -FAR, 2 * FAR, 2 * FAR))
    return " ".join(tokens).encode("latin-1")


def _is_number(token):
    try:
        float(token)
    except ValueError:
        return False
    return True


def _is_opaque(doc, xref, name):
    state = f"Resources/ExtGState{name}"
    if doc.xref_get_key(xref, state)[0] == "null":
        return False
    alpha = doc.xref_get_key(xref, f"{state}/ca")
    return (
        (alpha[0] == "null" or float(alpha[1]) == 1)
        and doc.xref_get_key(xref, f"{state}/SMask")[1] in ("null", "/None")
        and doc.xref_get_key(xref, f"{state}/BM")[1] in ("null", "/Normal", "/Compatible")
    )
