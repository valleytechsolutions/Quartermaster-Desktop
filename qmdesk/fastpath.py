"""Big QPainterPaths and rectangle lists made from numpy arrays in one go.

Adding points to a QPainterPath one Python call at a time costs about a microsecond each, and a map layer can have
hundreds of thousands of them. Qt can also read a whole path from bytes (QDataStream, the way Qt saves one), so the
points are laid out in that form with numpy and handed over in a single call: tens of times faster, and Python's
lock is held only for the numpy work, so the window stays smooth while a background thread draws.

The byte layout is Qt's own (QDataStream << QPainterPath, unchanged since Qt 4): the element count, then for each
element its type (0 move to, 1 line to) and x, y as big-endian doubles, then the index of the last subpath's start
and the fill rule. Qt throws a whole path away if one coordinate is not finite, so those points are dropped first.
"""

import numpy as np
from PySide6.QtCore import QByteArray, QDataStream, QRectF, Qt
from PySide6.QtGui import QPainterPath

_ELEMENT = np.dtype([("c", ">i4"), ("x", ">f8"), ("y", ">f8")])
_LIMIT = 1e9            # Qt also refuses coordinates past about 1e128; nothing drawn on a screen is near this
MOVE, LINE = 0, 1


def path(xs, ys, starts, closed=False, fill_rule=Qt.FillRule.OddEvenFill):
    """A QPainterPath through the points xs, ys (sequences or arrays of the same length).

    starts: where each part (a street, a building's outline) begins, as indices into xs, or a boolean array as long
    as xs. closed: each part ends back at its first point, as a polygon outline stroked with a pen needs (a filled
    shape closes itself). A part left with fewer than two points after unusable points are dropped is left out."""
    xs = np.asarray(xs, dtype=np.float64).ravel()
    ys = np.asarray(ys, dtype=np.float64).ravel()
    n = min(len(xs), len(ys))
    if n == 0:
        return QPainterPath()
    xs, ys = xs[:n], ys[:n]
    first = np.zeros(n, dtype=bool)
    starts = np.asarray(starts)
    if starts.dtype == bool:
        first[:len(starts)] = starts[:n]
    elif starts.size:
        idx = starts.astype(np.int64).ravel()
        first[idx[(idx >= 0) & (idx < n)]] = True
    first[0] = True
    part = np.cumsum(first) - 1                       # which part each point belongs to
    good = np.isfinite(xs) & np.isfinite(ys) & (np.abs(xs) < _LIMIT) & (np.abs(ys) < _LIMIT)
    if not good.all():
        # A part keeps its points in order without the bad ones; its first good point starts it.
        xs, ys, part = xs[good], ys[good], part[good]
        if not len(xs):
            return QPainterPath()
        first = np.ones(len(xs), dtype=bool)
        first[1:] = part[1:] != part[:-1]
    # Parts of one point draw nothing and only cost time: left out.
    begins = np.flatnonzero(first)
    sizes = np.diff(np.append(begins, len(xs)))
    if (sizes < 2).any():
        keep = np.repeat(sizes >= 2, sizes)
        xs, ys, first = xs[keep], ys[keep], first[keep]
        if not len(xs):
            return QPainterPath()
        begins = np.flatnonzero(first)
    if closed:
        # Each part ends where it began: one more point per part, inserted before the next part starts.
        ends = np.append(begins[1:], len(xs))
        xs = np.insert(xs, ends, xs[begins])
        ys = np.insert(ys, ends, ys[begins])
        first = np.insert(first, ends, False)
        begins = np.flatnonzero(first)
    elements = np.empty(len(xs), dtype=_ELEMENT)
    elements["c"] = LINE
    elements["c"][first] = MOVE
    elements["x"] = xs
    elements["y"] = ys
    rule = 1 if fill_rule == Qt.FillRule.WindingFill else 0
    data = (np.array([len(xs)], dtype=">i4").tobytes() + elements.tobytes()
            + np.array([int(begins[-1]), rule], dtype=">i4").tobytes())
    out = QPainterPath()
    stream = QDataStream(QByteArray(data))
    stream >> out
    return out


def rects(x0, y0, x1, y1):
    """[QRectF] from the corners of many rectangles (arrays of the same length): for QPainter.drawRects, which
    fills a list of rectangles far faster than one path holding them all."""
    x0 = np.asarray(x0, dtype=np.float64)
    y0 = np.asarray(y0, dtype=np.float64)
    w = np.asarray(x1, dtype=np.float64) - x0
    h = np.asarray(y1, dtype=np.float64) - y0
    return [QRectF(a, b, c, d) for a, b, c, d in zip(x0.tolist(), y0.tolist(), w.tolist(), h.tolist())]


__all__ = ["path", "rects"]
