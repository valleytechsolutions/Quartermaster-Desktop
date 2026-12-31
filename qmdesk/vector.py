"""Draws offline map tiles: Mapbox Vector Tiles from a region file in the colours of the app's theme, or raster
tiles as they are. Tiles are drawn in a background thread and kept in memory, so panning stays smooth on small CPUs.

Both common vector schemas are understood: Protomaps (what the region download makes) and OpenMapTiles.

A source tile is read once into a prepared form, numpy arrays of every shape sorted by how it is drawn, and each view
tile drawn from it reuses that. Past a file's last zoom level one source tile makes 4, 16 or 64 view tiles, and each
draws only the shapes that reach into it, built into Qt paths with numpy (fastpath).

Qt keeps Python's lock while it paints (PySide6 does not let go of it in QPainter calls), so the window cannot run
until the call a drawing thread is in returns. A view tile is therefore drawn in many short calls, block by block or
strip by strip, rather than a few long ones: the window is kept waiting for milliseconds, not tenths of a second.
"""

import math
import struct
import threading

import numpy as np
from PySide6.QtCore import QObject, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPen

from . import fastpath, theme
from .tilecache import TileCache

TILE = 256
CACHE_TILES = 240
CACHE_BYTES = 0                      # handheld mode also limits decoded image memory
RENDER_THREADS = 2
PREPARED_TILES = 32                   # source tiles kept ready to draw from
PREPARED_BYTES = 96 * 1024 * 1024     # and at most this much memory for them
GREEN = {"park", "forest", "wood", "nature_reserve", "grass", "grassland", "meadow", "garden", "golf_course",
         "cemetery", "playground", "recreation_ground", "pitch", "scrub", "village_green", "national_park",
         "protected_area", "farmland", "allotments", "orchard", "vineyard", "wetland"}
STYLE = theme.MAP   # the map colours of the theme that is on (the same dictionary, kept up to date)
ROAD_BASE = {"highway": 3.2, "major": 2.4, "minor": 1.4, "path": 0.8, "rail": 1.0}
ROAD_FROM = {"highway": 5, "major": 8, "minor": 12, "path": 14, "rail": 11}
OMT_ROADS = {"motorway": "highway", "trunk": "highway", "primary": "major", "secondary": "major",
             "tertiary": "major", "minor": "minor", "service": "minor", "residential": "minor",
             "unclassified": "minor", "track": "path", "path": "path", "footway": "path", "cycleway": "path",
             "rail": "rail", "transit": "rail"}
PM_ROADS = {"highway": "highway", "major_road": "major", "medium_road": "major", "minor_road": "minor",
            "path": "path", "other": "path", "rail": "rail"}
PLACE_SIZE = {"country": 11, "region": 10, "city": 12, "locality": 11, "town": 10.5, "village": 9.5,
              "suburb": 9, "neighbourhood": 8.5, "macrohood": 9, "hamlet": 8.5}
# The layers that are drawn, in both schemas: the ones classify() gives a style to, and the road names layer that
# only gives labels. The rest (house numbers, points of interest, peaks, water names) are passed over unread.
DRAWN = frozenset({"water", "ocean", "waterway", "landuse", "landcover", "park", "natural", "buildings", "building",
                   "roads", "transportation", "boundaries", "boundary", "places", "place", "transportation_name"})
# Layers whose style depends only on the shape's type, so their features' properties are not read for drawing.
PLAIN = frozenset({"water", "ocean", "waterway", "buildings", "building"})
FILLS = ("green", "water", "building")
LINES = (("waterline", None), ("boundary", Qt.PenStyle.DashLine), ("path", Qt.PenStyle.DotLine),
         ("rail", Qt.PenStyle.DashLine), ("minor", None), ("major", None), ("highway", None))
ROAD_LABEL = {"highway": 0, "major": 1, "minor": 2}     # roads that carry their name; lower is written first
LABEL_FROM = 15                                         # road names from this zoom level on
PAD = 2.0           # pixels past a view tile's edge where a shape still counts as in it (antialiasing)
BLOCK = 64          # device pixels: a style with many points is drawn in blocks about this size, or strips (_Canvas)
BLOCK_POINTS = 300  # points in view from which a style is drawn block by block (or strip by strip)
BLOCK_REPEAT = 2    # a fill is drawn strip by strip when block by block would draw more than this many times its points


# Protocol buffers, just enough for vector tiles.
def _varint(buf, pos):
    out, shift = 0, 0
    while True:
        b = buf[pos]
        pos += 1
        out |= (b & 0x7F) << shift
        if b < 0x80:
            return out, pos
        shift += 7


def _fields(buf):
    pos, end = 0, len(buf)
    while pos < end:
        key, pos = _varint(buf, pos)
        field, wire = key >> 3, key & 7
        if wire == 0:
            value, pos = _varint(buf, pos)
        elif wire == 2:
            n, pos = _varint(buf, pos)
            value = buf[pos:pos + n]
            pos += n
        elif wire == 1:
            value = buf[pos:pos + 8]
            pos += 8
        elif wire == 5:
            value = buf[pos:pos + 4]
            pos += 4
        else:
            raise ValueError("bad vector tile")
        yield field, wire, value


def _spans(buf, pos, end):
    """The fields of a message lying in buf[pos:end], as _fields gives them, but a length-delimited value is given
    as where it lies in buf, (start, end): no copies, and its place is kept for reading many of them at once."""
    while pos < end:
        key, pos = _varint(buf, pos)
        wire = key & 7
        if wire == 0:
            value, pos = _varint(buf, pos)
        elif wire == 2:
            n, pos = _varint(buf, pos)
            value = (pos, min(pos + n, end))
            pos += n
        elif wire == 1:
            value = (pos, min(pos + 8, end))
            pos += 8
        elif wire == 5:
            value = (pos, min(pos + 4, end))
            pos += 4
        else:
            raise ValueError("bad vector tile")
        yield key >> 3, wire, value


def _packed(buf):
    b = bytes(buf)
    if b.isascii():         # every number below 128 is one byte: the usual case for tags
        return list(b)
    out, pos = [], 0
    while pos < len(b):
        v, pos = _varint(b, pos)
        out.append(v)
    return out


def _zigzag(n):
    return (n >> 1) ^ -(n & 1)


def _value(buf):
    for field, wire, v in _fields(buf):
        if field == 1:
            return bytes(v).decode("utf-8", "replace")
        if field == 2:
            return struct.unpack("<f", v)[0]
        if field == 3:
            return struct.unpack("<d", v)[0]
        if field in (4, 6):
            return v
        if field == 5:
            return _zigzag(v)
        if field == 7:
            return bool(v)
    return None


def geometry(cmds):
    """Rings or lines (lists of (x, y)) from the drawing commands of one feature."""
    parts, cur = [], None
    x = y = 0
    i = 0
    while i < len(cmds):
        c = cmds[i]
        op, count = c & 7, c >> 3
        i += 1
        if op == 1:
            for _ in range(count):
                x += _zigzag(cmds[i])
                y += _zigzag(cmds[i + 1])
                i += 2
                cur = [(x, y)]
                parts.append(cur)
        elif op == 2:
            for _ in range(count):
                x += _zigzag(cmds[i])
                y += _zigzag(cmds[i + 1])
                i += 2
                if cur is not None:
                    cur.append((x, y))
        elif op == 7:
            if cur:
                cur.append(cur[0])
        else:
            break
    return parts


def _layer(buf, only=None):
    """(name, extent, keys, values, features) of one layer, its values and features not yet decoded; None when only
    is given and the layer's name is not in it. The name comes first in a layer, so a layer passed over costs next
    to nothing."""
    name, extent, keys, values, feats = "", 4096, [], [], []
    for f, _, v in _fields(buf):
        if f == 1:
            name = bytes(v).decode("utf-8", "replace")
            if only is not None and name not in only:
                return None
        elif f == 2:
            feats.append(v)
        elif f == 3:
            keys.append(bytes(v).decode("utf-8", "replace"))
        elif f == 4:
            values.append(v)
        elif f == 5:
            extent = v
    if only is not None and name not in only:
        return None
    return name, extent, keys, values, feats


def decode(data, only=None):
    """{layer name: (extent, [(type, properties, parts)])}. only: a set of layer names to read; the other layers are
    passed over without reading their features. None reads every layer."""
    layers = {}
    for field, _, layer in _fields(memoryview(data)):
        if field != 3:
            continue
        found = _layer(layer, only)
        if found is None:
            continue
        name, extent, keys, values, feats = found
        values = [_value(v) for v in values]
        out = []
        for feat in feats:
            kind, tags, geom = 0, [], []
            for f, _, v in _fields(feat):
                if f == 2:
                    tags = _packed(v)
                elif f == 3:
                    kind = v
                elif f == 4:
                    geom = _packed(v)
            props = {}
            for k, val in zip(tags[::2], tags[1::2]):
                if k < len(keys) and val < len(values):
                    props[keys[k]] = values[val]
            out.append((kind, props, geometry(geom)))
        layers[name] = (extent, out)
    return layers


def classify(layer, props, kind):
    """The style a feature is drawn with, or None to leave it out. (The layers in PLAIN must stay styled by the
    feature's type alone, and DRAWN must name every layer styled here.)"""
    k = props.get("kind") or props.get("class") or props.get("subclass") or ""
    if layer in ("water", "ocean"):
        return "water" if kind == 3 else "waterline"
    if layer == "waterway":
        return "waterline"
    if layer in ("landuse", "landcover", "park", "natural"):
        return "green" if (layer == "park" or k in GREEN) and kind == 3 else None
    if layer in ("buildings", "building"):
        return "building" if kind == 3 else None
    if layer == "roads":
        return PM_ROADS.get(k) if kind == 2 else None
    if layer == "transportation":
        return OMT_ROADS.get(k) if kind == 2 else None
    if layer in ("boundaries", "boundary"):
        level = props.get("kind_detail") or props.get("admin_level") or 4
        try:
            return "boundary" if int(level) <= 4 and kind == 2 else None
        except (TypeError, ValueError):
            return None
    if layer in ("places", "place"):
        return "place" if kind == 1 and props.get("name") else None
    return None


def width(style, zoom):
    return max(0.5, min(20.0, ROAD_BASE[style] * 2 ** ((zoom - 14) * 0.6)))


# Prepared source tiles
def _readonly(*arrays):
    for a in arrays:
        a.setflags(write=False)


def _compact(a):
    """Whole-number coordinates as 32-bit numbers when they fit: half the memory, and still exact."""
    if a.dtype.kind in "iu" and a.dtype.itemsize > 4 and len(a) and a.min() >= -2 ** 31 and a.max() < 2 ** 31:
        return a.astype(np.int32)
    return a


def _tidy(xs, ys, sizes, least):
    """Leaves out each point that repeats the one before it in its part (QPainterPath.lineTo skips those too), then
    the parts left with fewer than least points. Returns xs, ys, sizes and which of the parts given were kept."""
    n = len(xs)
    if n > 1:
        same = np.zeros(n, dtype=bool)
        same[1:] = (xs[1:] == xs[:-1]) & (ys[1:] == ys[:-1])
        starts = np.cumsum(sizes) - sizes
        same[starts[sizes > 0]] = False          # a part's first point never repeats the part before
        if same.any():
            part = np.repeat(np.arange(len(sizes)), sizes)[~same]
            xs, ys = xs[~same], ys[~same]
            sizes = np.bincount(part, minlength=len(sizes))
    kept = sizes >= least
    if not kept.all():
        points = np.repeat(kept, sizes)
        xs, ys, sizes = xs[points], ys[points], sizes[kept]
    return xs, ys, sizes, kept


def _pick(xs, ys, sizes, keep):
    """The parts for which keep is true: (xs, ys, sizes)."""
    if keep.all():
        return xs, ys, sizes
    points = np.repeat(keep, sizes)
    return xs[points], ys[points], sizes[keep]


def _join(pieces):
    """One (xs, ys, sizes) from many, in order."""
    if len(pieces) == 1:
        return pieces[0]
    return tuple(np.concatenate([p[i] for p in pieces]) for i in range(3))


class _Parts:
    """Every part (ring or line) of one style from the layers of one extent: the points in tile units, how many
    points each part has, where it starts, and its bounding box."""

    __slots__ = ("extent", "xs", "ys", "sizes", "starts", "x0", "y0", "x1", "y1", "nbytes")

    def __init__(self, extent, xs, ys, sizes):
        self.extent = extent
        self.xs, self.ys = _compact(xs), _compact(ys)
        self.sizes = sizes.astype(np.int64)
        self.starts = np.cumsum(self.sizes) - self.sizes
        self.x0 = np.minimum.reduceat(self.xs, self.starts)
        self.x1 = np.maximum.reduceat(self.xs, self.starts)
        self.y0 = np.minimum.reduceat(self.ys, self.starts)
        self.y1 = np.maximum.reduceat(self.ys, self.starts)
        arrays = (self.xs, self.ys, self.sizes, self.starts, self.x0, self.x1, self.y0, self.y1)
        _readonly(*arrays)
        self.nbytes = sum(a.nbytes for a in arrays)

    def view(self, f, ox, oy, size, margin):
        """(xs, ys, sizes) in view pixels of the parts whose box, grown by margin pixels, meets the view tile; None
        when none does. f is view pixels per tile unit, (ox, oy) the view tile's corner in the scaled source tile."""
        m = margin / f
        keep = ((self.x1 >= ox / f - m) & (self.x0 <= (ox + size) / f + m)
                & (self.y1 >= oy / f - m) & (self.y0 <= (oy + size) / f + m))
        if keep.all():
            xs, ys, sizes = self.xs, self.ys, self.sizes
        elif keep.any():
            points = np.repeat(keep, self.sizes)
            xs, ys, sizes = self.xs[points], self.ys[points], self.sizes[keep]
        else:
            return None
        # The same sum as x * f - dx * size one point at a time, so the pixels come out the same.
        return xs * f - ox, ys * f - oy, sizes


class _Segments:
    """The straight pieces of every road that may carry its name: their ends in tile units and whose name they are
    (an index into Prepared.names), in the order the names are tried."""

    __slots__ = ("x0", "y0", "x1", "y1", "cand", "ext", "nbytes")

    def __init__(self, xs, ys, sizes, cand, extents):
        starts = np.cumsum(sizes) - sizes
        last = np.zeros(len(xs), dtype=bool)
        last[starts + sizes - 1] = True
        a = np.flatnonzero(~last)                     # each point but a part's last begins a piece
        self.x0, self.y0 = _compact(xs[a]), _compact(ys[a])
        self.x1, self.y1 = _compact(xs[a + 1]), _compact(ys[a + 1])
        self.cand = np.repeat(cand, sizes)[a]
        ext = extents[self.cand] if len(self.cand) else extents[:0]
        # Nearly always one extent for the whole tile: then a plain number, else one per piece.
        self.ext = float(ext[0]) if len(ext) and (ext == ext[0]).all() else ext
        arrays = [self.x0, self.y0, self.x1, self.y1, self.cand]
        if isinstance(self.ext, np.ndarray):
            arrays.append(self.ext)
        _readonly(*arrays)
        self.nbytes = sum(a.nbytes for a in arrays)


class Prepared:
    """One source tile made ready to draw view tiles from, once (prepare_tile, or prepare from decoded layers):
    for each style its parts as numpy arrays (_Parts, one per layer extent), the road pieces that may carry a name
    and the names, and the places. Nothing in it changes once made, so the render threads share it freely."""

    __slots__ = ("styles", "segments", "names", "least", "places", "nbytes")

    def __init__(self, styles, segments, names, places):
        self.styles = styles                  # {style: [_Parts]}
        self.segments = segments              # _Segments or None
        self.names = names                    # [(priority, name, from zoom)], indexed by _Segments.cand
        self.least = 0                        # the zoom from which every name may show (_Builder sets it)
        self.places = places                  # [(x, y, extent, properties)] in tile units
        self.nbytes = (sum(c.nbytes for chunks in styles.values() for c in chunks)
                       + (segments.nbytes if segments is not None else 0) + 120 * len(names) + 400 * len(places))

    def parts(self, style, span, ox, oy, size, margin):
        """(xs, ys, sizes) in view pixels of the parts of a style that reach into the view tile, grown by margin
        pixels; None when none do. span: the width of the whole source tile in view pixels (size * k)."""
        got = [chunk.view(span / chunk.extent, ox, oy, size, margin) for chunk in self.styles.get(style, ())]
        got = [g for g in got if g is not None]
        if not got:
            return None
        return _join(got)

    def road_labels(self, zoom, span, ox, oy, size):
        """[(priority, name, lines)] for _road_labels, in the order the whole roads would be tried, each road given
        only the pieces that may be the longest inside the view tile, each as a line of its own. _road_labels writes a
        name along its road's longest piece inside (the first of equals), so the names chosen and where they go are
        the same as when it is given the whole roads; it just has far less to look through."""
        seg = self.segments
        if seg is None or zoom < LABEL_FROM:
            return []
        f = span / seg.ext
        ax, ay = seg.x0 * f - ox, seg.y0 * f - oy
        bx, by = seg.x1 * f - ox, seg.y1 * f - oy
        lo, hi = 5.0, size - 5.0                   # _clip looks 6 pixels inside the edges: a pixel more is kept
        keep = ((np.maximum(ax, bx) >= lo) & (np.minimum(ax, bx) <= hi)
                & (np.maximum(ay, by) >= lo) & (np.minimum(ay, by) <= hi))
        if zoom < self.least:
            keep &= np.array([n[2] <= zoom for n in self.names])[seg.cand]
        idx = np.flatnonzero(keep)
        if not len(idx):
            return []
        ax, ay, bx, by, cand = ax[idx], ay[idx], bx[idx], by[idx], seg.cand[idx]
        d = _inside(ax, ay, bx, by, size)
        # Each road's longest piece; numpy's hypot may differ from math.hypot in the last bit, so every piece within
        # a hair of the longest goes on to _road_labels, which picks among them exactly as before.
        first = np.ones(len(cand), dtype=bool)
        first[1:] = cand[1:] != cand[:-1]
        runs = np.flatnonzero(first)
        longest = np.repeat(np.maximum.reduceat(d, runs), np.diff(np.append(runs, len(cand))))
        idx = np.flatnonzero((d >= 0) & (d >= longest * (1 - 1e-9) - 1e-9))
        labels, last = [], -1
        for c, a_x, a_y, b_x, b_y in zip(cand[idx].tolist(), ax[idx].tolist(), ay[idx].tolist(),
                                         bx[idx].tolist(), by[idx].tolist()):
            if c != last:
                last = c
                lines = []
                labels.append((self.names[c][0], self.names[c][1], lines))
            lines.append([QPointF(a_x, a_y), QPointF(b_x, b_y)])
        return labels

    def place_labels(self, span, ox, oy, size):
        """[(point, properties)] for _place_labels: the places inside the view tile (others cannot be written)."""
        out = []
        for x, y, extent, props in self.places:
            f = span / extent
            px, py = x * f - ox, y * f - oy
            if -1.0 <= px <= size + 1.0 and -1.0 <= py <= size + 1.0:
                out.append((QPointF(px, py), props))
        return out


class _Builder:
    """Collects a source tile's shapes, layer by layer, into a Prepared."""

    def __init__(self):
        self.shapes = {}       # (style, extent) -> [(xs, ys, sizes)]
        self.labels = []       # (xs, ys, sizes, name index of each part)
        self.names = []        # (priority, name, from zoom)
        self.extents = []      # the extent of each name's layer
        self.places = []

    def add(self, style, extent, xs, ys, sizes):
        if len(sizes):
            self.shapes.setdefault((style, extent), []).append((xs, ys, sizes))

    def name(self, priority, name, zoom, extent):
        self.names.append((priority, str(name), zoom))
        self.extents.append(extent)
        return len(self.names) - 1

    def add_labels(self, xs, ys, sizes, cand):
        if len(sizes):
            self.labels.append((xs, ys, sizes, cand))

    def done(self):
        styles = {}
        for (style, extent), pieces in self.shapes.items():
            xs, ys, sizes = _join(pieces)
            xs, ys, sizes, _ = _tidy(xs, ys, sizes, 3 if style in FILLS else 2)
            if len(sizes):
                styles.setdefault(style, []).append(_Parts(extent, xs, ys, sizes))
        segments = None
        if self.labels:
            xs, ys, sizes = _join([piece[:3] for piece in self.labels])
            cand = np.concatenate([piece[3] for piece in self.labels])
            xs, ys, sizes, kept = _tidy(xs, ys, sizes, 2)
            if len(sizes):
                segments = _Segments(xs, ys, sizes, cand[kept], np.array(self.extents, dtype=np.float64))
        tile = Prepared(styles, segments, self.names, self.places)
        tile.least = max([z for _, _, z in self.names], default=0)
        return tile


def _label_of(layer, style, kind, props):
    """(priority, from zoom) when this feature's name may be written along it, else None."""
    if style in ROAD_LABEL and props.get("name"):
        return ROAD_LABEL[style], max(LABEL_FROM, ROAD_FROM[style])
    if layer == "transportation_name" and kind == 2 and props.get("name"):
        return 1, LABEL_FROM
    return None


def _arrays(points, sizes):
    """xs, ys, sizes as numpy arrays from a list of (x, y) and the size of each part. Whole numbers stay whole."""
    a = np.array(points).reshape(-1, 2)
    if a.dtype.kind not in "iuf":
        a = a.astype(np.float64)
    return a[:, 0].copy(), a[:, 1].copy(), np.array(sizes, dtype=np.int64)


def prepare(layers):
    """The prepared form (Prepared) of decoded layers (decode()). prepare_tile makes the same from a tile's bytes,
    faster."""
    build = _Builder()
    for name, (extent, feats) in layers.items():
        shapes = {}                           # style -> ([points], [sizes])
        lab_points, lab_sizes, lab_cand = [], [], []
        for kind, props, parts in feats:
            style = classify(name, props, kind)
            if style == "place":
                if parts and parts[0]:
                    build.places.append((parts[0][0][0], parts[0][0][1], extent, props))
                continue
            if style is not None:
                points, sizes = shapes.setdefault(style, ([], []))
                for part in parts:
                    points.extend(part)
                    sizes.append(len(part))
            label = _label_of(name, style, kind, props)
            if label is not None:
                c = build.name(label[0], props["name"], label[1], extent)
                for part in parts:
                    lab_points.extend(part)
                    lab_sizes.append(len(part))
                    lab_cand.append(c)
        for style, (points, sizes) in shapes.items():
            build.add(style, extent, *_arrays(points, sizes))
        if lab_sizes:
            build.add_labels(*_arrays(lab_points, lab_sizes), np.array(lab_cand, dtype=np.int64))
    return build.done()


def _feature(b, pos, end):
    """(type, tags, geometry) of the feature lying in b[pos:end]; tags and geometry as where they lie, or None."""
    kind, tags, geom = 0, None, None
    while pos < end:
        key = b[pos]
        if key == 0x22 or key == 0x12:        # geometry (field 4) or tags (field 2), length-delimited
            n, pos = _varint(b, pos + 1)
            span = (pos, min(pos + n, end))
            pos += n
            if key == 0x22:
                geom = span
            else:
                tags = span
        elif key == 0x18:                     # the type (field 3), a number
            kind, pos = _varint(b, pos + 1)
        else:
            key, pos = _varint(b, pos)
            wire = key & 7
            if wire == 0:
                _, pos = _varint(b, pos)
            elif wire == 2:
                n, pos = _varint(b, pos)
                pos += n
            elif wire == 1:
                pos += 8
            elif wire == 5:
                pos += 4
            else:
                raise ValueError("bad vector tile")
    return kind, tags, geom


_NONE = np.zeros(0, dtype=np.int64)


def _shapes(mv, spans):
    """The parts of many features, decoded all at once with numpy the way geometry() decodes one feature.

    spans: where each feature's drawing commands lie in the tile. Returns xs, ys (every point of every part, in
    order), the size of each part and the feature (index into spans) each part is from."""
    raw = np.frombuffer(b"".join([mv[s:e] for s, e in spans]), dtype=np.uint8)
    if not len(raw):
        return _NONE, _NONE, _NONE, _NONE
    at = np.zeros(len(spans) + 1, dtype=np.int64)
    np.cumsum([e - s for s, e in spans], out=at[1:])       # where each feature's bytes begin
    last = raw < 0x80                                      # the last byte of each number
    filled = at[1:] > at[:-1]
    if not last[at[1:][filled] - 1].all():
        raise ValueError("bad vector tile")                # a number runs past the end of its feature
    ends = np.flatnonzero(last)
    if len(ends) == len(raw):                              # every number one byte
        vals = raw.astype(np.int64)
    else:
        begins = np.zeros(len(ends), dtype=np.int64)
        begins[1:] = ends[:-1] + 1
        shift = ((np.arange(len(raw)) - np.repeat(begins, ends - begins + 1)) * 7).astype(np.uint64)
        vals = np.add.reduceat((raw & 0x7F).astype(np.uint64) << shift, begins)
        if vals.max() >= 1 << 32:
            raise ValueError("bad vector tile")            # drawing commands are 32-bit numbers
        vals = vals.astype(np.int64)
    count = np.zeros(len(raw) + 1, dtype=np.int64)
    np.cumsum(last, out=count[1:])
    vstart, vend = count[at[:-1]], count[at[1:]]           # each feature's numbers
    # Walk from command to command. Only the commands are visited in Python (a few per part): where the next one
    # would be is worked out for every number at once. Past the end of the feature, or on a command not known,
    # the feature ends, as in geometry().
    op, cnt = vals & 7, vals >> 3
    here = np.arange(len(vals))
    stop = np.repeat(vend, vend - vstart)
    nxt = np.where((op == 1) | (op == 2), here + 1 + 2 * cnt, np.where(op == 7, here + 1, stop))
    nxt = np.minimum(nxt, stop).tolist()
    cmds = []
    add = cmds.append
    for i, e in zip(vstart.tolist(), vend.tolist()):
        while i < e:
            add(i)
            i = nxt[i]
    if not cmds:
        return _NONE, _NONE, _NONE, _NONE
    c = np.array(cmds, dtype=np.int64)
    cop = op[c]
    cf = np.searchsorted(vend, c, side="right")            # the feature of each command
    pairs = np.where((cop == 1) | (cop == 2), np.minimum(cnt[c], (vend[cf] - c - 1) // 2), 0)
    nev = pairs + (cop == 7)                               # events: one per point a command gives
    total = int(nev.sum())
    if not total:
        return _NONE, _NONE, _NONE, _NONE
    ev_cmd = np.repeat(np.arange(len(c)), nev)
    ev_j = np.arange(total) - (np.cumsum(nev) - nev)[ev_cmd]
    ev_op = cop[ev_cmd]
    ev_f = cf[ev_cmd]
    xy = ev_op != 7
    px = (c[ev_cmd] + 1 + 2 * ev_j)[xy]                    # where each point's x lies among the numbers
    ddx, ddy = vals[px], vals[px + 1]
    ddx = (ddx >> 1) ^ -(ddx & 1)
    ddy = (ddy >> 1) ^ -(ddy & 1)
    gx, gy = np.cumsum(ddx), np.cumsum(ddy)
    # The pen starts at 0, 0 in each feature: take off what the features before had added up to.
    pf = ev_f[xy]
    if len(pf):
        new = np.ones(len(pf), dtype=bool)
        new[1:] = pf[1:] != pf[:-1]
        run = np.flatnonzero(new)
        length = np.diff(np.append(run, len(pf)))
        gx -= np.repeat(gx[run] - ddx[run], length)
        gy -= np.repeat(gy[run] - ddy[run], length)
    # A point counts once a MoveTo has begun a part in its feature (a LineTo before that only moves the pen), and
    # ClosePath repeats the point that began the part.
    idx = np.arange(total)
    move = ev_op == 1
    begun = np.maximum.accumulate(np.where(move, idx, -1))
    first = np.ones(total, dtype=bool)
    first[1:] = ev_f[1:] != ev_f[:-1]
    feature_first = np.maximum.accumulate(np.where(first, idx, 0))
    keep = np.flatnonzero(begun >= feature_first)
    rank = np.cumsum(xy) - 1
    src = rank[np.where(xy, idx, begun)[keep]]
    xs, ys = gx[src], gy[src]
    starts = np.flatnonzero(move[keep])
    sizes = np.diff(np.append(starts, len(keep)))
    return xs, ys, sizes, ev_f[keep][starts]


def _read_layer(b, mv, pos, end, build):
    name, extent, keys, values, feats = "", 4096, [], [], []
    for f, wire, v in _spans(b, pos, end):
        if f == 1 and wire == 2:
            name = bytes(mv[v[0]:v[1]]).decode("utf-8", "replace")
            if name not in DRAWN:
                return
        elif f == 2 and wire == 2:
            feats.append(v)
        elif f == 3 and wire == 2:
            keys.append(bytes(mv[v[0]:v[1]]).decode("utf-8", "replace"))
        elif f == 4 and wire == 2:
            values.append(v)
        elif f == 5 and wire == 0:
            extent = v
    if name not in DRAWN or not feats or extent <= 0:
        return
    plain = name in PLAIN
    if not plain:
        values = [_value(mv[s:e]) for s, e in values]
    nkeys, nvalues = len(keys), len(values)
    by_kind = {}                          # a plain layer's style for each type of shape
    spans, styles, cands, places = [], [], [], []
    for fs, fe in feats:
        kind, tags, geom = _feature(b, fs, fe)
        if plain:
            style = by_kind.get(kind, 0)
            if style == 0:
                style = by_kind[kind] = classify(name, {}, kind)
            label = None
        else:
            props = {}
            if tags is not None:
                t = _packed(mv[tags[0]:tags[1]])
                for k, val in zip(t[::2], t[1::2]):
                    if k < nkeys and val < nvalues:
                        props[keys[k]] = values[val]
            style = classify(name, props, kind)
            label = _label_of(name, style, kind, props)
        cand = -1 if label is None else build.name(label[0], props["name"], label[1], extent)
        if (style is None and cand < 0) or geom is None:
            continue
        if style == "place":
            places.append((len(spans), props))
        spans.append(geom)
        styles.append(style)
        cands.append(cand)
    if not spans:
        return
    xs, ys, sizes, pfeat = _shapes(mv, spans)
    if not len(sizes):
        return
    ids = {}
    sid = np.array([-1 if s is None or s == "place" else ids.setdefault(s, len(ids)) for s in styles])[pfeat]
    for style, i in ids.items():
        build.add(style, extent, *_pick(xs, ys, sizes, sid == i))
    pc = np.array(cands, dtype=np.int64)[pfeat]
    if (pc >= 0).any():
        build.add_labels(*_pick(xs, ys, sizes, pc >= 0), pc[pc >= 0])
    if places:
        starts = np.cumsum(sizes) - sizes
        for i, props in places:
            p = np.searchsorted(pfeat, i)
            if p < len(pfeat) and pfeat[p] == i:
                build.places.append((int(xs[starts[p]]), int(ys[starts[p]]), extent, props))


def prepare_tile(data):
    """The prepared form (Prepared) of a vector tile's bytes: only the layers that are drawn are read, and the
    shapes' points are decoded with numpy, all of a layer at once."""
    b = bytes(data)
    mv = memoryview(b)
    build = _Builder()
    for field, wire, span in _spans(b, 0, len(b)):
        if field == 3 and wire == 2:
            _read_layer(b, mv, span[0], span[1], build)
    return build.done()


def _runs(xs, ys, sizes, x0, y0, x1, y1):
    """The runs of segments of the lines whose box meets the rectangle, as (xs, ys, starts), or None. A round-capped,
    round-joined pen covers the same ground whether a line is drawn whole or as such runs (each segment with a disc
    at both ends), so the parts outside need not be stroked at all. A run is only cut where the segment that would go
    on is outside the rectangle, so the cap there does not reach in either."""
    n = len(xs)
    if n < 2:
        return None
    ends = np.cumsum(sizes) - 1
    last = np.zeros(n, dtype=bool)
    last[ends] = True
    ax, bx, ay, by = xs[:-1], xs[1:], ys[:-1], ys[1:]
    seg = np.zeros(n, dtype=bool)           # seg[i]: the segment from point i to the next one is drawn
    seg[:-1] = (~last[:-1] & (np.maximum(ax, bx) >= x0) & (np.minimum(ax, bx) <= x1)
                & (np.maximum(ay, by) >= y0) & (np.minimum(ay, by) <= y1))
    if not seg.any():
        return None
    point = seg.copy()
    point[1:] |= seg[:-1]
    begins = point.copy()
    begins[1:] &= ~seg[:-1]                 # a point that the segment before does not reach begins a run
    idx = np.flatnonzero(point)
    flags = begins[idx]
    # A ring drawn as a line (a roundabout: its last point is its first) is joined where it meets itself when drawn
    # whole, not capped. When it is cut, the run that comes back to that point goes on into the run that starts
    # there, so the join stays.
    starts = ends - sizes + 1
    ring = ((sizes > 2) & seg[starts] & seg[np.maximum(ends - 1, 0)] & (xs[starts] == xs[ends])
            & (ys[starts] == ys[ends]))
    if ring.any():
        drawn = np.add.reduceat(seg.astype(np.int64), starts)
        ring &= drawn < sizes - 1                       # cut somewhere (drawn whole, Qt joins it itself)
    if ring.any():
        order, pieces, done = np.arange(len(idx)), [], 0
        flags = flags.copy()
        for s, e in zip(starts[ring].tolist(), ends[ring].tolist()):
            ps, pe = np.searchsorted(idx, (s, e)).tolist()
            pr = ps + int(np.flatnonzero(flags[ps:pe + 1])[-1])     # where the last run of the ring begins
            flags[ps] = False
            # ... the last run without its last point (the ring's first), then the first run and any between.
            pieces += [order[done:ps], order[pr:pe], order[ps:pr]]
            done = pe + 1
        pieces.append(order[done:])
        order = np.concatenate(pieces)
        idx, flags = idx[order], flags[order]
    return xs[idx], ys[idx], np.flatnonzero(flags)


def _apart(xs, ys, sizes, margin, most=500, batch=32):
    """The lines in sets (xs, ys, sizes) that may be drawn one after another and look as when drawn all at once: lines
    whose boxes, grown by margin, meet stay in one set. (Qt adds up the coverage of the shapes of one drawPath, and
    blends separate ones, so only lines that touch need to go together.) Qt draws a dashed pen's many small shapes far
    faster a few lines at a time. Sets of a few points are drawn together, about batch points at a time."""
    n = len(sizes)
    if n < 2 or n > most:                    # the boxes are compared two by two
        return [(xs, ys, sizes)]
    starts = np.cumsum(sizes) - sizes
    x0, x1 = np.minimum.reduceat(xs, starts) - margin, np.maximum.reduceat(xs, starts) + margin
    y0, y1 = np.minimum.reduceat(ys, starts) - margin, np.maximum.reduceat(ys, starts) + margin
    meet = ((x0[:, None] <= x1[None, :]) & (x0[None, :] <= x1[:, None])
            & (y0[:, None] <= y1[None, :]) & (y0[None, :] <= y1[:, None]))
    label = np.arange(n)                      # each line ends up labelled with the first line of its set
    while True:
        new = np.where(meet, label[None, :], n).min(axis=1)
        new = new[new]
        if np.array_equal(new, label):
            break
        label = new
    order = np.argsort(label, kind="stable")
    label, size = label[order], sizes[order]
    first = np.ones(n, dtype=bool)
    first[1:] = label[1:] != label[:-1]
    batches = np.maximum.accumulate(np.where(first, (np.cumsum(size) - size) // batch, 0))
    # Every point of the lines in their new order, then cut where a batch begins.
    idx = np.repeat(starts[order] - (np.cumsum(size) - size), size) + np.arange(int(size.sum()))
    gx, gy = xs[idx], ys[idx]
    cuts = np.flatnonzero(np.diff(batches)) + 1
    lines = np.split(np.arange(n), cuts)
    points = np.split(np.arange(len(idx)), (np.cumsum(size) - size)[cuts])
    return [(gx[p], gy[p], size[part]) for part, p in zip(lines, points)]


def _bands(v, sizes, cuts, margin):
    """Which of the bands between cuts, each grown by margin, need each point of the rings: (first, last), the bands
    from first to last do. v: the points on one axis, x or y; sizes: how many points each ring has.

    A ring is only needed near where it is. A point that lies past one edge of a band, as both its neighbours in the
    ring do, can be left out of that band: the ring then goes straight from the point before it to the one after, both
    past the same edge, and what is left out makes with that straight line a closed shape wholly on the far side. It
    covers nothing in the band, so the ring covers just what it did there, and each edge that reaches in is kept as it
    was. A big ring (a coast, a lake, a wood) thus gives each band about its own share of points, not all of them."""
    starts = np.cumsum(sizes) - sizes
    ends = starts + sizes - 1
    before, after = np.arange(len(v)) - 1, np.arange(len(v)) + 1
    before[starts], after[ends] = ends, starts          # a ring is closed: its first and last points are neighbours
    first = np.searchsorted(cuts[1:] + margin, v, side="left")        # it lies past the bands before this one
    last = np.searchsorted(cuts[:-1] - margin, v, side="right") - 1   # and has not reached those after this one
    return (np.minimum(first, np.minimum(first[before], first[after])),
            np.maximum(last, np.maximum(last[before], last[after])))


def _kept(xs, ys, sizes, keep):
    """The rings with only their points for which keep is true: (xs, ys, sizes); a ring left with none is left out."""
    counts = np.add.reduceat(keep.astype(np.int64), np.cumsum(sizes) - sizes)
    return xs[keep], ys[keep], counts[counts > 0]


def _crop(xs, ys, sizes, x0, y0, x1, y1):
    """The rings (xs, ys, sizes) without the points that only lead around outside the rectangle (_bands): what they
    cover inside it is the same. Of a big ring reaching far past a view tile, only what is near is drawn."""
    for axis, lo, hi in ((0, x0, x1), (1, y0, y1)):
        v = ys if axis else xs
        if not len(v) or (v.min() >= lo and v.max() <= hi):
            continue
        first, last = _bands(v, sizes, np.array([lo, hi], dtype=np.float64), 0.0)
        keep = (first <= 0) & (last >= 0)
        if not keep.all():
            xs, ys, sizes = _kept(xs, ys, sizes, keep)
    return xs, ys, sizes


class _Canvas:
    """A view tile's image, with block-sized and strip-sized views of it for drawing big styles.

    Qt's antialiasing rasterizer slows down sharply as one shape covers more of the image: its small pool of pixel
    cells fills up, and it walks the whole outline again for each band of rows that fits. So a style with many points
    is drawn in parts, into QImages that share the tile's memory, each given only what reaches into it: lines and small
    shapes block by block (blocks about 64 device pixels square), big shapes to fill strip by strip (a row of blocks;
    _fill). A pixel's coverage comes out as when drawn on the whole image, so the look does not change. (Qt cuts a
    path that reaches far past an image at the image's edge itself, which can move the pixels along that edge by a
    level or two.)"""

    def __init__(self, side, scale):
        self.image = QImage(side, side, QImage.Format.Format_ARGB32_Premultiplied)
        self.image.fill(QColor(STYLE["land"]))
        self.image.setText("vector", "1")
        self.scale = scale
        self.line = self.image.bytesPerLine()
        # Each block or strip: [its painter (made when first needed) or None, its memory, x, y, width, height in
        # device pixels, (left, top, right, bottom) in view pixels].
        self.blocks = []
        self.strips = []
        n = max(1, round(side / BLOCK))
        cuts = [round(i * side / n) for i in range(n + 1)]
        self.cuts = np.array(cuts, dtype=np.float64) / scale       # where the blocks meet, in view pixels
        if n > 1:
            bits = self.image.bits()
            for y0, y1 in zip(cuts, cuts[1:]):
                self.strips.append([None, bits[y0 * self.line:], 0, y0, side, y1 - y0,
                                    (0.0, y0 / scale, side / scale, y1 / scale)])
                for x0, x1 in zip(cuts, cuts[1:]):
                    self.blocks.append([None, bits[y0 * self.line + x0 * 4:], x0, y0, x1 - x0, y1 - y0,
                                        (x0 / scale, y0 / scale, x1 / scale, y1 / scale)])
        self.painter = QPainter(self.image)
        self.painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.painter.scale(scale, scale)

    def _painter(self, part):
        """The painter of a block or a strip, made when first needed."""
        if part[0] is None:
            view = QImage(part[1], part[4], part[5], self.line, QImage.Format.Format_ARGB32_Premultiplied)
            p = QPainter(view)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.translate(-part[2], -part[3])
            p.scale(self.scale, self.scale)
            part[0] = (p, view)
        return part[0][0]

    def draw(self, parts, margin, paint, size, lines=False, whole=False, apart=False):
        """Draws parts (xs, ys, sizes in view pixels) with paint(painter, path). lines: solid lines, which may be cut
        to the runs of segments that reach in; otherwise rings to fill (_fill). whole: drawn on the whole tile as they
        are, for dashes (where each dash falls depends on the image's edges) and Qt's one-pixel pens (clipped point by
        point); apart: a few lines at a time, those that touch together (_apart)."""
        xs, ys, sizes = parts
        if whole:
            for got in (_apart(xs, ys, sizes, margin) if apart else [parts]):
                paint(self.painter, fastpath.path(got[0], got[1], np.cumsum(got[2]) - got[2]))
            return
        if not lines:
            self._fill(xs, ys, sizes, margin, paint, size)
            return
        # A line is cut to the runs of its segments that reach each block, so no block draws more than its share.
        if len(xs) < BLOCK_POINTS or not self.blocks:
            got = _runs(xs, ys, sizes, -margin, -margin, size + margin, size + margin)
            if got is not None:
                paint(self.painter, fastpath.path(*got))
            return
        for block in self.blocks:
            left, top, right, bottom = block[6]
            got = _runs(xs, ys, sizes, left - margin, top - margin, right + margin, bottom + margin)
            if got is not None:
                paint(self._painter(block), fastpath.path(*got))

    def _fill(self, xs, ys, sizes, margin, paint, size):
        """Fills rings, cut first to the view tile (_crop): on the whole tile when they are few points, block by block
        when they are small, strip by strip when they are big. Block by block, each ring is drawn whole in every block
        its box reaches, so a big ring (a coast, a lake, a wood) would be drawn over and over; each strip gets only
        the stretch of a ring that reaches into it (_bands). The rings of a style stay together in one path wherever
        they meet, as a hole in a ring is a ring of its own."""
        xs, ys, sizes = _crop(xs, ys, sizes, -margin, -margin, size + margin, size + margin)
        if not len(xs):
            return
        starts = np.cumsum(sizes) - sizes
        if len(xs) < BLOCK_POINTS or not self.blocks:
            paint(self.painter, fastpath.path(xs, ys, starts))
            return
        bx0, bx1 = np.minimum.reduceat(xs, starts), np.maximum.reduceat(xs, starts)
        by0, by1 = np.minimum.reduceat(ys, starts), np.maximum.reduceat(ys, starts)
        # How many blocks each ring's box (grown by margin) meets, across and down.
        cols = (np.searchsorted(self.cuts[:-1], bx1 + margin, side="right")
                - np.searchsorted(self.cuts[1:], bx0 - margin, side="left"))
        rows = (np.searchsorted(self.cuts[:-1], by1 + margin, side="right")
                - np.searchsorted(self.cuts[1:], by0 - margin, side="left"))
        if int((sizes * cols * rows).sum()) <= BLOCK_REPEAT * len(xs):
            for block in self.blocks:
                left, top, right, bottom = block[6]
                keep = ((bx1 >= left - margin) & (bx0 <= right + margin) & (by1 >= top - margin)
                        & (by0 <= bottom + margin))
                if keep.any():
                    pxs, pys, psizes = _pick(xs, ys, sizes, keep)
                    paint(self._painter(block), fastpath.path(pxs, pys, np.cumsum(psizes) - psizes))
            return
        first, last = _bands(ys, sizes, self.cuts, margin)
        for i, strip in enumerate(self.strips):
            keep = (first <= i) & (last >= i)
            if keep.any():
                pxs, pys, psizes = _kept(xs, ys, sizes, keep)
                paint(self._painter(strip), fastpath.path(pxs, pys, np.cumsum(psizes) - psizes))

    def finish(self):
        """Ends the block and strip painters (the whole tile's painter stays, for the labels written over
        everything)."""
        for part in self.blocks + self.strips:
            if part[0] is not None:
                part[0][0].end()
                part[0] = None


def draw(tile, zoom, dx, dy, k, scale=1.0, size=TILE):
    """Draws one view tile from a prepared source tile. The source tile is k times bigger than the view tile; (dx,
    dy) is which part of it. Only the shapes that reach into the view tile are drawn: the look is the same."""
    canvas = _Canvas(int(size * scale), scale)
    p = canvas.painter
    span, ox, oy = size * k, dx * size, dy * size
    try:
        for style in FILLS:
            parts = tile.parts(style, span, ox, oy, size, PAD)
            if parts is not None:
                canvas.draw(parts, PAD, lambda q, path, colour=QColor(STYLE[style]): q.fillPath(path, colour), size)
        for style, dash in LINES:
            if style in ROAD_BASE and zoom < ROAD_FROM[style]:
                continue
            w = width(style, zoom) if style in ROAD_BASE else (1.2 if style == "waterline" else 1.0)
            # A round cap or the pen's width can reach over the edge from a line just outside it.
            parts = tile.parts(style, span, ox, oy, size, w / 2 + PAD)
            if parts is None:
                continue
            pen = QPen(QColor(STYLE[style]), w, dash or Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                       Qt.PenJoinStyle.RoundJoin)

            def stroke(q, path, pen=pen):
                q.setPen(pen)
                q.drawPath(path)
            # Qt draws pens up to one pixel wide (on the device) its own way, clipped point by point.
            thin = w * scale <= 1.05
            whole = dash is not None or thin
            canvas.draw(parts, w / 2 + PAD, stroke, size, lines=not whole, whole=whole, apart=whole and not thin)
        canvas.finish()
        taken = []
        _road_labels(p, tile.road_labels(zoom, span, ox, oy, size), taken, size)
        _place_labels(p, tile.place_labels(span, ox, oy, size), taken, size)
    finally:
        canvas.finish()
        p.end()
    return canvas.image


def render(layers, zoom, dx, dy, k, scale=1.0, size=TILE):
    """Draws one view tile from decoded layers (decode()). The source tile is k times bigger than the view tile; (dx,
    dy) is which part of it. The map's renderer keeps each source tile prepared instead (prepare_tile, draw)."""
    return draw(prepare(layers), zoom, dx, dy, k, scale, size)


def _halo_text(p, at, text, color):
    path = QPainterPath()
    path.addText(at, p.font(), text)
    p.setPen(QPen(QColor(STYLE["halo"]), 3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPath(path)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(color))
    p.drawPath(path)


def _free(rect, taken, size):
    if rect.left() < 2 or rect.top() < 2 or rect.right() > size - 2 or rect.bottom() > size - 2:
        return False
    if any(rect.intersects(t) for t in taken):
        return False
    taken.append(rect)
    return True


def _clip(a, b, size, pad=6.0):
    """The piece of the segment a-b inside the tile (Liang-Barsky), or None."""
    x0, y0, dx, dy = a.x(), a.y(), b.x() - a.x(), b.y() - a.y()
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, x0 - pad), (dx, size - pad - x0), (-dy, y0 - pad), (dy, size - pad - y0)):
        if p == 0:
            if q < 0:
                return None
            continue
        t = q / p
        if p < 0:
            t0 = max(t0, t)
        else:
            t1 = min(t1, t)
        if t0 > t1:
            return None
    return QPointF(x0 + t0 * dx, y0 + t0 * dy), QPointF(x0 + t1 * dx, y0 + t1 * dy)


def _inside(ax, ay, bx, by, size, pad=6.0):
    """The length of the piece of each segment a-b inside the tile, as _clip finds it one segment at a time (the same
    sums, in numpy), or -1 where there is none."""
    dx, dy = bx - ax, by - ay
    t0, t1 = np.zeros(len(ax)), np.ones(len(ax))
    none = np.zeros(len(ax), dtype=bool)
    with np.errstate(divide="ignore", invalid="ignore"):
        for p, q in ((-dx, ax - pad), (dx, size - pad - ax), (-dy, ay - pad), (dy, size - pad - ay)):
            none |= (p == 0) & (q < 0)
            t = q / p
            t0 = np.where(p < 0, np.maximum(t0, t), t0)
            t1 = np.where(p > 0, np.minimum(t1, t), t1)
    none |= t0 > t1
    d = np.hypot((ax + t1 * dx) - (ax + t0 * dx), (ay + t1 * dy) - (ay + t0 * dy))
    return np.where(none, -1.0, d)


def _road_labels(p, labels, taken, size):
    font = QFont()
    font.setPointSizeF(7.5)
    p.setFont(font)
    metrics = QFontMetricsF(font)
    done = set()
    labels.sort(key=lambda item: item[0])
    for _, name, lines in labels:
        if name in done:
            continue
        best = None
        for line in lines:
            for a, b in zip(line, line[1:]):
                part = _clip(a, b, size)
                if part is None:
                    continue
                d = math.hypot(part[1].x() - part[0].x(), part[1].y() - part[0].y())
                if best is None or d > best[0]:
                    best = (d, part[0], part[1])
        text_w = metrics.horizontalAdvance(name)
        if best is None or best[0] < text_w + 12:
            continue
        _, a, b = best
        mid = QPointF((a.x() + b.x()) / 2, (a.y() + b.y()) / 2)
        angle = math.degrees(math.atan2(b.y() - a.y(), b.x() - a.x()))
        if angle > 90:
            angle -= 180
        elif angle < -90:
            angle += 180
        reach = text_w / 2 + 4
        box = QRectF(mid.x() - reach, mid.y() - reach, 2 * reach, 2 * reach)
        if abs(angle) < 20 or abs(angle) > 160:
            box = QRectF(mid.x() - reach, mid.y() - 7, 2 * reach, 14)
        if not _free(box, taken, size):
            continue
        done.add(name)
        p.save()
        p.translate(mid)
        p.rotate(angle)
        _halo_text(p, QPointF(-text_w / 2, metrics.ascent() / 2 - 1), name, STYLE["label"])
        p.restore()


def _place_labels(p, places, taken, size):
    places.sort(key=lambda item: -PLACE_SIZE.get(item[1].get("kind") or item[1].get("class") or "", 8))
    for at, props in places:
        kind = props.get("kind") or props.get("class") or ""
        font = QFont()
        font.setPointSizeF(PLACE_SIZE.get(kind, 8.5))
        font.setBold(kind in ("city", "locality", "town", "country"))
        p.setFont(font)
        metrics = QFontMetricsF(font)
        name = str(props["name"])
        w = metrics.horizontalAdvance(name)
        box = QRectF(at.x() - w / 2 - 2, at.y() - metrics.height() / 2 - 2, w + 4, metrics.height() + 4)
        if _free(box, taken, size):
            _halo_text(p, QPointF(at.x() - w / 2, at.y() + metrics.ascent() / 2 - 1), name, STYLE["place"])


class TileRenderer(QObject):
    """Draws tiles from the offline library in the background. get() answers at once: an image, None while it is
    being drawn, or False when no map file has that place."""

    ready = Signal()

    def __init__(self, library):
        super().__init__()
        self.library = library
        self._library_revision = getattr(library, "revision", None)
        self._cache = TileCache(CACHE_TILES, CACHE_BYTES)
        self._prepared = TileCache(PREPARED_TILES, PREPARED_BYTES)
        self._preparing = {}                # (file, z, x, y) -> an Event while one thread prepares it
        self._generation = 0                # goes up on clear(): what was started before is not kept
        self._queue = []
        self._queued = set()
        self._lock = threading.Lock()
        self._wake = threading.Condition(self._lock)
        # Two drawing threads: while one reads a map file or works in numpy, which let go of Python's lock, the other
        # paints (Qt keeps the lock while it paints).
        self._threads = [threading.Thread(target=self._run, daemon=True, name="map-render-%d" % i)
                         for i in range(RENDER_THREADS)]
        for thread in self._threads:
            thread.start()

    def covers(self, z, x, y):
        return self.library.pick(z, x, y) is not None

    @property
    def _prepared_bytes(self):
        return self._prepared.used

    @property
    def generation(self):
        return self._generation

    def cached(self, key):
        revision = getattr(self.library, "revision", None)
        if revision != self._library_revision:
            self.clear()
            self._library_revision = revision
        with self._lock:
            return self._cache.get(key)

    def get(self, z, x, y, scale=1.0):
        key = (z, x, y, scale)
        image = self.cached(key)
        if image is not None:
            return image
        f = self.library.pick(z, x, y)
        if f is None:
            return False
        with self._lock:
            if key not in self._queued:
                self._queued.add(key)
                self._queue.append((key, f, self._generation))
                if len(self._queue) > 96:
                    old = self._queue.pop(0)
                    self._queued.discard(old[0])
                self._wake.notify()
        return None

    def clear(self):
        """Forgets every tile drawn or prepared, after the map files or the source changed. Tiles waiting to be drawn
        are dropped too: the maps ask again (ready) and get them from the files as they are now."""
        with self._lock:
            self._cache.clear()
            self._prepared.clear()
            self._queue.clear()
            self._queued.clear()
            self._generation += 1
        self.ready.emit()

    def _run(self):
        while True:
            with self._lock:
                while not self._queue:
                    self._wake.wait()
                key, f, generation = self._queue.pop()   # newest first: what is on screen now
            try:
                image = self._draw(f, generation, *key)
            except Exception:  # a broken tile is left to the next source, the rest of the map still draws
                image = QImage()
                self._pass_over(f, *key[:3])
            with self._lock:
                if generation == self._generation:
                    self._queued.discard(key)
                    if not image.isNull():
                        self._cache.keep(key, image)
            if not image.isNull() or getattr(f, "absent", None) and not f.covers(*key[:3]):
                self.ready.emit()       # drawn; or not in this file after all, so the maps ask the next source

    @staticmethod
    def _pass_over(f, z, x, y):
        absent = getattr(f, "absent", None)
        if absent is not None:
            d = max(0, z - f.maxzoom)
            absent.add((z - d, x >> d, y >> d))

    def _source(self, f, generation, z, x, y):
        """The prepared source tile, made once by one thread and shared by every view tile drawn from it; None when
        the file has no such tile (yet: online tiles arrive in the background), or when the job is from before the
        last clear() (generation: the job's). Such a job's file object may be one the library has since let go of,
        so nothing is read through it any more, and what it read before is not kept."""
        key = (str(f.path), z, x, y)
        while True:
            with self._lock:
                if generation != self._generation:
                    return None
                tile = self._prepared.get(key)
                if tile is not None:
                    return tile
                busy = self._preparing.get(key)
                if busy is None:
                    busy = self._preparing[key] = threading.Event()
                    break
            # The other thread is reading this tile: wait for it rather than read it twice.
            busy.wait()
        tile = None
        try:
            data = f.tile(z, x, y)
            if data is not None:
                tile = prepare_tile(data)
        finally:
            with self._lock:
                del self._preparing[key]
                if tile is not None and generation == self._generation:
                    self._prepared.count = PREPARED_TILES
                    self._prepared.max_bytes = PREPARED_BYTES
                    self._prepared.keep(key, tile, tile.nbytes)
            busy.set()
        return tile

    def _draw(self, f, generation, z, x, y, scale):
        if generation != self._generation:             # cleared since: what it would draw is not kept
            return QImage()
        d = max(0, z - f.maxzoom)
        sz, sx, sy = z - d, x >> d, y >> d
        k = 1 << d
        dx, dy = x - (sx << d), y - (sy << d)
        if f.vector:
            tile = self._source(f, generation, sz, sx, sy)
            if tile is None or generation != self._generation:
                return QImage()
            image = draw(tile, z, dx, dy, k, scale)
            if getattr(f, "credit", None):
                image.setText("credit", f.credit)
            return image
        data = f.tile(sz, sx, sy)
        if data is None:
            return QImage()
        image = QImage.fromData(data)
        if image.isNull() or not d:
            return image
        part = image.width() / k
        return image.copy(int(dx * part), int(dy * part), max(1, int(part)), max(1, int(part))).scaled(
            TILE, TILE, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
