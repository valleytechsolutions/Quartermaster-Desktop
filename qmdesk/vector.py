"""Draws offline map tiles: Mapbox Vector Tiles from a region file in the colours of the app's theme, or raster
tiles as they are. Tiles are drawn in a background thread and kept in memory, so panning stays smooth on small CPUs.

Both common vector schemas are understood: Protomaps (what the region download makes) and OpenMapTiles.
"""

from collections import OrderedDict
import math
import struct
import threading

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPen

from . import theme

TILE = 256
CACHE_TILES = 240
RENDER_THREADS = 2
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


def _packed(buf):
    out, pos = [], 0
    while pos < len(buf):
        v, pos = _varint(buf, pos)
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


def decode(data):
    """{layer name: (extent, [(type, properties, parts)])}"""
    layers = {}
    for field, _, layer in _fields(memoryview(data)):
        if field != 3:
            continue
        name, extent, keys, values, feats = "", 4096, [], [], []
        for f, _, v in _fields(layer):
            if f == 1:
                name = bytes(v).decode("utf-8", "replace")
            elif f == 2:
                feats.append(v)
            elif f == 3:
                keys.append(bytes(v).decode("utf-8", "replace"))
            elif f == 4:
                values.append(_value(v))
            elif f == 5:
                extent = v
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
    """The style a feature is drawn with, or None to leave it out."""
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


def render(layers, zoom, dx, dy, k, scale=1.0, size=TILE):
    """Draws one view tile. The source tile is k times bigger than the view tile; (dx, dy) is which part of it."""
    image = QImage(int(size * scale), int(size * scale), QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QColor(STYLE["land"]))
    image.setText("vector", "1")
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(scale, scale)
    groups = {}
    labels, places = [], []
    for name, (extent, feats) in layers.items():
        f = size * k / extent
        for kind, props, parts in feats:
            style = classify(name, props, kind)
            if style is None:
                continue
            if style in ROAD_BASE and zoom < ROAD_FROM[style]:
                continue
            pts = [[QPointF(x * f - dx * size, y * f - dy * size) for x, y in part] for part in parts]
            if style == "place":
                if pts and pts[0]:
                    places.append((pts[0][0], props))
                continue
            groups.setdefault(style, []).append(pts)
            if style in ("major", "minor", "highway") and props.get("name") and zoom >= 15:
                labels.append(({"highway": 0, "major": 1}.get(style, 2), props["name"], pts))
        if name == "transportation_name":
            for kind, props, parts in feats:
                if props.get("name") and zoom >= 15 and kind == 2:
                    labels.append((1, props["name"], [[QPointF(x * f - dx * size, y * f - dy * size) for x, y in part]
                                                    for part in parts]))
    for style in ("green", "water", "building"):
        if style in groups:
            path = QPainterPath()
            path.setFillRule(Qt.FillRule.OddEvenFill)
            for rings in groups[style]:
                for ring in rings:
                    if len(ring) > 2:
                        path.addPolygon(ring)
                        path.closeSubpath()
            p.fillPath(path, QColor(STYLE[style]))
    for style, dash in (("waterline", None), ("boundary", Qt.PenStyle.DashLine), ("path", Qt.PenStyle.DotLine),
                        ("rail", Qt.PenStyle.DashLine), ("minor", None), ("major", None), ("highway", None)):
        if style not in groups:
            continue
        w = width(style, zoom) if style in ROAD_BASE else (1.2 if style == "waterline" else 1.0)
        pen = QPen(QColor(STYLE[style]), w, dash or Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                   Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        path = QPainterPath()
        for lines in groups[style]:
            for line in lines:
                if len(line) > 1:
                    path.moveTo(line[0])
                    for pt in line[1:]:
                        path.lineTo(pt)
        p.drawPath(path)
    taken = []
    _road_labels(p, labels, taken, size)
    _place_labels(p, places, taken, size)
    p.end()
    return image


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
        self._cache = OrderedDict()
        self._decoded = OrderedDict()
        self._queue = []
        self._queued = set()
        self._lock = threading.Lock()
        self._wake = threading.Condition(self._lock)
        # Two drawing threads: Qt draws with Python's lock let go, so a second core draws the next tile meanwhile.
        self._threads = [threading.Thread(target=self._run, daemon=True, name="map-render-%d" % i)
                         for i in range(RENDER_THREADS)]
        for thread in self._threads:
            thread.start()

    def covers(self, z, x, y):
        return self.library.pick(z, x, y) is not None

    def cached(self, key):
        with self._lock:
            image = self._cache.get(key)
            if image is not None:
                self._cache.move_to_end(key)
            return image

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
                self._queue.append((key, f))
                if len(self._queue) > 96:
                    old, _ = self._queue.pop(0)
                    self._queued.discard(old)
                self._wake.notify()
        return None

    def clear(self):
        with self._lock:
            self._cache.clear()
            self._decoded.clear()

    def _run(self):
        while True:
            with self._lock:
                while not self._queue:
                    self._wake.wait()
                key, f = self._queue.pop()   # newest first: what is on screen now
            try:
                image = self._draw(f, *key)
            except Exception:  # a broken tile is left blank, the rest of the map still draws
                image = QImage()
            with self._lock:
                self._queued.discard(key)
                if not image.isNull():
                    self._cache[key] = image
                    while len(self._cache) > CACHE_TILES:
                        self._cache.popitem(last=False)
            if not image.isNull():
                self.ready.emit()

    def _draw(self, f, z, x, y, scale):
        d = max(0, z - f.maxzoom)
        sz, sx, sy = z - d, x >> d, y >> d
        k = 1 << d
        dx, dy = x - (sx << d), y - (sy << d)
        if f.vector:
            skey = (str(f.path), sz, sx, sy)
            with self._lock:
                layers = self._decoded.get(skey)
            if layers is None:
                data = f.tile(sz, sx, sy)
                if data is None:
                    return QImage()
                layers = decode(data)
                with self._lock:
                    self._decoded[skey] = layers
                    while len(self._decoded) > 24:
                        self._decoded.popitem(last=False)
            image = render(layers, z, dx, dy, k, scale)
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
