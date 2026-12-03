"""The street map's vector tiles, drawn fast: a source tile is prepared once into numpy arrays, each view tile drawn
from it gets only what reaches into it, and the look stays what it was. The old way of drawing is kept here as the
reference the new one is held to."""

import gzip
import math
import random
import threading
import time
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QApplication

from mapfixture import field, geom, layer, town_tile, varint, zz
from qmdesk import fastpath, vector


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


# The reference: how a view tile was drawn before, every shape of the source tile turned into QPointFs one at a time
# and drawn whole.
OLD_LINES = (("waterline", None), ("boundary", Qt.PenStyle.DashLine), ("path", Qt.PenStyle.DotLine),
             ("rail", Qt.PenStyle.DashLine), ("minor", None), ("major", None), ("highway", None))


def old_shapes(layers, zoom, dx, dy, k, size=vector.TILE):
    groups, labels, places = {}, [], []
    for name, (extent, feats) in layers.items():
        f = size * k / extent
        for kind, props, parts in feats:
            style = vector.classify(name, props, kind)
            if style is None:
                continue
            if style in vector.ROAD_BASE and zoom < vector.ROAD_FROM[style]:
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
    return groups, labels, places


def old_render(layers, zoom, dx, dy, k, scale=1.0, size=vector.TILE):
    image = QImage(int(size * scale), int(size * scale), QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QColor(vector.STYLE["land"]))
    image.setText("vector", "1")
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(scale, scale)
    groups, labels, places = old_shapes(layers, zoom, dx, dy, k, size)
    for style in ("green", "water", "building"):
        if style in groups:
            path = QPainterPath()
            path.setFillRule(Qt.FillRule.OddEvenFill)
            for rings in groups[style]:
                for ring in rings:
                    if len(ring) > 2:
                        path.addPolygon(ring)
                        path.closeSubpath()
            p.fillPath(path, QColor(vector.STYLE[style]))
    for style, dash in OLD_LINES:
        if style not in groups:
            continue
        w = vector.width(style, zoom) if style in vector.ROAD_BASE else (1.2 if style == "waterline" else 1.0)
        p.setPen(QPen(QColor(vector.STYLE[style]), w, dash or Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                      Qt.PenJoinStyle.RoundJoin))
        path = QPainterPath()
        for lines in groups[style]:
            for line in lines:
                if len(line) > 1:
                    path.moveTo(line[0])
                    for pt in line[1:]:
                        path.lineTo(pt)
        p.drawPath(path)
    taken = []
    vector._road_labels(p, labels, taken, size)
    vector._place_labels(p, places, taken, size)
    p.end()
    return image


def old_decode(data):
    """decode() as it was, with its own number reader, to hold the new one to."""
    def packed(buf):
        out, pos = [], 0
        while pos < len(buf):
            v, pos = vector._varint(buf, pos)
            out.append(v)
        return out
    layers = {}
    for f3, _, lay in vector._fields(memoryview(data)):
        if f3 != 3:
            continue
        name, extent, keys, values, feats = "", 4096, [], [], []
        for f, _, v in vector._fields(lay):
            if f == 1:
                name = bytes(v).decode("utf-8", "replace")
            elif f == 2:
                feats.append(v)
            elif f == 3:
                keys.append(bytes(v).decode("utf-8", "replace"))
            elif f == 4:
                values.append(vector._value(v))
            elif f == 5:
                extent = v
        out = []
        for feat in feats:
            kind, tags, g = 0, [], []
            for f, _, v in vector._fields(feat):
                if f == 2:
                    tags = packed(v)
                elif f == 3:
                    kind = v
                elif f == 4:
                    g = packed(v)
            props = {}
            for k, val in zip(tags[::2], tags[1::2]):
                if k < len(keys) and val < len(values):
                    props[keys[k]] = values[val]
            out.append((kind, props, vector.geometry(g)))
        layers[name] = (extent, out)
    return layers


# Tiles to draw
def dense_tile(seed=1):
    """An OpenMapTiles tile as busy as a town centre: 4000 buildings, 500 streets and 60 roundabouts, landcover, a
    lake, street names and places."""
    rnd = random.Random(seed)
    buildings = []
    for _ in range(4000):
        x, y = rnd.randrange(0, 4000), rnd.randrange(0, 4000)
        w, h = rnd.randrange(20, 90), rnd.randrange(20, 90)
        buildings.append((3, {"render_height": 6}, [[(x, y), (x + w, y), (x + w, y + h), (x + w // 2, y + h + 10),
                                                     (x, y + h)]]))
    roads = []
    classes = ["minor"] * 6 + ["service"] * 3 + ["tertiary", "secondary", "primary", "path", "track"]
    for i in range(500):
        x, y = rnd.randrange(-50, 4150), rnd.randrange(-50, 4150)
        pts = [(x, y)]
        for _ in range(rnd.randrange(4, 30)):
            x += rnd.randrange(-120, 120)
            y += rnd.randrange(-120, 120)
            pts.append((x, y))
        roads.append((2, {"class": rnd.choice(classes), "name": "Street %d" % (i % 150)}, [pts]))
    for _ in range(60):                       # roundabouts and loops: rings drawn as lines, joined where they meet
        cx, cy, r = rnd.randrange(100, 4000), rnd.randrange(100, 4000), rnd.randrange(30, 400)
        ring = [(int(cx + r * math.cos(a / 4)), int(cy + r * math.sin(a / 4))) for a in range(25)]
        roads.append((2, {"class": rnd.choice(["tertiary", "minor", "service"])}, [ring + ring[:1]]))
    land = []
    for _ in range(80):
        cx, cy = rnd.randrange(0, 4096), rnd.randrange(0, 4096)
        ring = [(int(cx + 300 * math.cos(a / 10)), int(cy + 300 * math.sin(a / 10))) for a in range(63)]
        land.append((3, {"class": rnd.choice(["park", "grass", "wood", "residential"])}, [ring]))
    water = [(3, {"class": "lake"}, [[(1000 + int(400 * math.cos(a / 40)), 3000 + int(300 * math.sin(a / 40)))
                                      for a in range(251)]])]
    names = [(2, {"name": "Street %d" % i, "class": "minor"}, [roads[i][2][0]]) for i in range(200)]
    places = [(1, {"name": "Place %d" % i, "class": "suburb"}, [[(rnd.randrange(0, 4096), rnd.randrange(0, 4096))]])
              for i in range(15)]
    pois = [(1, {"name": "Shop %d" % i, "class": "shop"}, [[(rnd.randrange(0, 4096), rnd.randrange(0, 4096))]])
            for i in range(300)]
    numbers = [(1, {"housenumber": str(i)}, [[(rnd.randrange(0, 4096), rnd.randrange(0, 4096))]]) for i in range(300)]
    return (layer("building", buildings) + layer("poi", pois) + layer("transportation", roads)
            + layer("landcover", land) + layer("housenumber", numbers) + layer("water", water)
            + layer("transportation_name", names) + layer("place", places))


def cmd(op, count):
    return (count << 3) | op


def raw_layer(name, features, extent=4096):
    """A layer of features whose drawing commands are given as they are (to try odd ones), with its own extent.
    Commands given as bytes are written as they are, broken numbers and all."""
    keys, values, body = [], [], b""
    for kind, props, cmds in features:
        tags = []
        for k, v in props.items():
            if k not in keys:
                keys.append(k)
            if v not in values:
                values.append(v)
            tags += [keys.index(k), values.index(v)]
        feature = field(2, 2, b"".join(varint(t) for t in tags)) + field(3, 0, kind)
        if isinstance(cmds, bytes):
            feature += field(4, 2, cmds)
        elif cmds is not None:
            feature += field(4, 2, b"".join(varint(c) for c in cmds))
        body += field(2, 2, feature)
    out = field(15, 0, 2) + field(1, 2, name.encode()) + body
    out += b"".join(field(3, 2, k.encode()) for k in keys)
    out += b"".join(field(4, 2, field(1, 2, str(v).encode())) for v in values)
    out += field(5, 0, extent)
    return field(3, 2, out)


def odd_tile():
    """Drawing commands as decoders meet them in the wild: a LineTo before any MoveTo, ClosePath on a line and twice
    over, several points in one MoveTo, a command not known (the rest of that feature is left), repeated points,
    numbers of several bytes, shapes reaching past the tile, no geometry at all, and layers of other extents."""
    roads = [
        (2, {"kind": "minor_road", "name": "Before"}, [cmd(2, 1), zz(10), zz(10), cmd(1, 1), zz(5), zz(5), cmd(2, 2),
                                                       zz(300), zz(0), zz(0), zz(300)]),
        (2, {"kind": "major_road", "name": "Loop"}, [cmd(1, 1), zz(1000), zz(1000), cmd(2, 2), zz(600), 0, 0, zz(600),
                                                     cmd(7, 1), cmd(7, 1), cmd(2, 1), zz(-200), zz(-50)]),
        (2, {"kind": "minor_road", "name": "Stops"}, [cmd(1, 1), zz(2000), zz(200), cmd(2, 1), zz(400), zz(10),
                                                      cmd(4, 1), 5, 5, cmd(2, 1), zz(9), zz(9)]),
        (2, {"kind": "minor_road"}, [cmd(1, 1), zz(100), zz(3000), cmd(2, 4), 0, 0, zz(250), 0, 0, 0, zz(250), zz(9)]),
        (2, {"kind": "highway", "name": "Far"}, [cmd(1, 1), zz(-5000), zz(2100), cmd(2, 2), zz(12000), zz(30),
                                                 zz(-2500), zz(4000)]),
        (2, {"kind": "minor_road", "name": "Two"}, [cmd(1, 2), zz(50), zz(50), zz(60), zz(60), cmd(2, 1), zz(900),
                                                    zz(40), cmd(1, 1), zz(-300), zz(500), cmd(2, 0), cmd(2, 1),
                                                    zz(10), zz(700)]),
        (2, {"kind": "rail"}, [cmd(1, 1), zz(0), zz(3900), cmd(2, 1), zz(4096), zz(-3800)]),
        (2, {"kind": "path", "name": "Track"}, [cmd(1, 1), zz(3000), zz(100), cmd(2, 3), zz(100), zz(900), zz(-500),
                                                zz(700), zz(300), zz(1500)]),
        (2, {"kind": "minor_road", "name": "Empty"}, None),
        (2, {"kind": "minor_road", "name": "Moves"}, [cmd(1, 0), cmd(1, 1), zz(700), zz(700), cmd(2, 1), zz(1), 0]),
        (1, {"kind": "minor_road", "name": "Dot"}, [cmd(1, 1), zz(40), zz(40)]),
    ]
    water = [(3, {"kind": "lake"}, geom([[(10, 10), (300, 10), (300, 200), (10, 200)],
                                         [(50, 50), (100, 50), (100, 100), (50, 100)]], True)),
             (2, {"kind": "river"}, geom([[(0, 256), (512, 300)]], False)),
             (1, {"kind": "spring"}, [cmd(1, 1), zz(30), zz(30)])]
    land = [(3, {"kind": "park"}, geom([[(300, 300), (3000, 280), (2900, 3100), (250, 3000)]], True)),
            (3, {"kind": "industrial"}, geom([[(0, 0), (100, 0), (100, 100)]], True)),
            (3, {"kind": "forest"}, [cmd(1, 1), zz(9000), zz(9000), cmd(2, 2), zz(10), 0, 0, zz(10), cmd(7, 1)])]
    bounds = [(2, {"kind_detail": "2"}, geom([[(0, 4000), (4096, 100)]], False)),
              (2, {"kind_detail": "8"}, geom([[(0, 100), (4096, 4000)]], False)),
              (2, {"kind_detail": "x"}, geom([[(0, 2000), (4096, 2100)]], False))]
    places = [(1, {"kind": "locality", "name": "Oddville"}, [cmd(1, 3), zz(200), zz(220), zz(5), zz(5), zz(5), zz(5)]),
              (1, {"kind": "neighbourhood", "name": "Nowhere"}, None),
              (1, {"kind": "hamlet", "name": "Edge"}, [cmd(1, 1), zz(4090), zz(10)])]
    names = [(2, {"name": "Big Avenue"}, geom([[(-100, 1700), (4300, 1750)]], False)),
             (1, {"name": "A point"}, [cmd(1, 1), zz(10), zz(10)])]
    houses = [(3, {}, geom([[(600 + i * 7, 600), (640 + i * 7, 600), (640 + i * 7, 640), (600 + i * 7, 640)]], True))
              for i in range(40)]
    return (raw_layer("roads", roads) + raw_layer("water", water, extent=512) + raw_layer("landuse", land)
            + raw_layer("boundaries", bounds, extent=8192) + raw_layer("places", places)
            + raw_layer("transportation_name", names) + raw_layer("buildings", houses, extent=1024))


def edge_tile():
    """Shapes placed against the edges of the view tiles at z17 (a view tile is 512 units of the z14 tile, half a
    pixel each): a wide road just outside an edge whose pen reaches in, a road ending just outside with only its round
    cap reaching in, buildings across an edge, dashes and dots crossing many tiles, a long named road."""
    roads = [(2, {"kind": "major_road", "name": "Outside"}, [[(518, 0), (518, 4096)]]),
             (2, {"kind": "minor_road"}, [[(1300, 1500), (1300, 1027)]]),
             (2, {"kind": "minor_road", "name": "Cross Street"}, [[(-40, 1290), (4136, 1310)]]),
             (2, {"kind": "rail"}, [[(0, 3000), (4096, 2500)]]),
             (2, {"kind": "path"}, [[(2000, 0), (2100, 4096)]]),
             (2, {"kind": "highway", "name": "Ring Road"}, [[(256, 256), (3840, 300), (3800, 3840), (300, 3800),
                                                             (256, 256)]])]
    houses = [(3, {}, [[(500, 100 + i * 120), (530, 100 + i * 120), (530, 160 + i * 120), (500, 160 + i * 120)]])
              for i in range(30)]
    houses += [(3, {}, [[(1010 + i * 150, 1020), (1040 + i * 150, 1020), (1040 + i * 150, 1050),
                         (1010 + i * 150, 1050)]]) for i in range(20)]
    return (layer("roads", roads) + layer("buildings", houses)
            + layer("landuse", [(3, {"kind": "park"}, [[(700, 700), (2600, 700), (2600, 2600), (700, 2600)]])])
            + layer("boundaries", [(2, {"kind_detail": 2}, [[(0, 100), (4096, 3996)]])])
            + layer("places", [(1, {"kind": "town", "name": "Edgeton"}, [[(1536, 1536)]])]))


def coast_tile(n):
    """A stretch of coast: the sea and the wood on the land each a ring of n points along a wavy shore right across
    the tile (the wood's shore a little off the sea's, as in real data), and on the land a lake with two islands and
    a wood with a clearing: rings inside rings, which stay holes."""
    def shore(seed):
        rnd = random.Random(seed)
        return [(-64 + i * 4224 // (n - 1), 2048 + int(600 * math.sin(i * 40 / (n - 1))) + rnd.randrange(-40, 40))
                for i in range(n)]

    def circle(cx, cy, r, count):
        return [(int(cx + r * math.cos(a * 2 * math.pi / count)), int(cy + r * math.sin(a * 2 * math.pi / count)))
                for a in range(count)]
    sea = shore(1) + [(4160, 4160), (-64, 4160)]
    wood = shore(2)[::-1] + [(-64, -64), (4160, -64)]
    lake = [circle(1200, 800, 600, n // 4), circle(1000, 700, 150, 200), circle(1500, 950, 120, 200)]
    copse = [circle(3000, 900, 500, n // 8), circle(3050, 850, 200, 300)]
    return (layer("landcover", [(3, {"class": "wood"}, [wood]), (3, {"class": "wood"}, copse)])
            + layer("water", [(3, {"class": "ocean"}, [sea]), (3, {"class": "lake"}, lake)]))


def pixels(image):
    image = image.convertToFormat(QImage.Format.Format_ARGB32)
    a = np.frombuffer(image.constBits(), dtype=np.uint8).reshape(image.height(), image.bytesPerLine())
    return a[:, :image.width() * 4].reshape(image.height(), image.width(), 4).astype(np.int16)


def assert_same_look(old, new, what):
    """Small antialiasing differences only: Qt flattens round caps a hair differently when a path is smaller. Any
    shape left out or drawn wrongly shows as a difference of tens of levels."""
    assert old.size() == new.size(), what
    d = np.abs(pixels(old) - pixels(new)).max(axis=2)
    assert d.max() <= 6 and (d > 0).mean() <= 0.01, "%s: %d pixels differ, by up to %d" % (what, (d > 0).sum(),
                                                                                         d.max())


@pytest.fixture(scope="module")
def tiles(app):
    data = {"town": gzip.decompress(town_tile(14, 0, 0)), "dense": dense_tile(), "odd": odd_tile(),
            "edge": edge_tile()}
    return {name: (blob, vector.decode(blob), vector.prepare_tile(blob)) for name, blob in data.items()}


def views(k, every=False):
    """The view tiles of a source tile to try: every one, or the corners and a few others."""
    if every or k <= 2:
        return [(dx, dy) for dx in range(k) for dy in range(k)]
    rnd = random.Random(k)
    picks = {(0, 0), (k - 1, k - 1), (0, k - 1), (k - 1, 0)}
    while len(picks) < 7:
        picks.add((rnd.randrange(k), rnd.randrange(k)))
    return sorted(picks)


@pytest.mark.parametrize("name", ["town", "odd", "edge"])
def test_drawn_as_before(tiles, name):
    blob, layers, prepared = tiles[name]
    for zoom, k in ((14, 1), (15, 2), (16, 4), (17, 8)):
        for dx, dy in views(k, every=name == "edge"):
            for scale in ((1.0, 2.0) if (dx + dy) % 3 == 0 else (1.0,)):
                assert_same_look(old_render(layers, zoom, dx, dy, k, scale),
                                 vector.draw(prepared, zoom, dx, dy, k, scale),
                                 "%s z%d (%d, %d) x%g" % (name, zoom, dx, dy, scale))


def test_a_busy_tile_drawn_as_before(tiles):
    blob, layers, prepared = tiles["dense"]
    for zoom, k, dx, dy, scale in ((14, 1, 0, 0, 1.0), (14, 1, 0, 0, 2.0), (15, 2, 1, 0, 1.0), (15, 2, 0, 1, 2.0),
                                   (16, 4, 0, 3, 1.0), (16, 4, 2, 1, 1.0), (16, 4, 3, 0, 2.0), (17, 8, 7, 0, 1.0),
                                   (17, 8, 3, 4, 1.0), (17, 8, 5, 6, 2.0)):
        assert_same_look(old_render(layers, zoom, dx, dy, k, scale), vector.draw(prepared, zoom, dx, dy, k, scale),
                         "dense z%d (%d, %d) x%g" % (zoom, dx, dy, scale))


def test_a_coast_drawn_as_before(app, monkeypatch):
    """Big shapes of many points (the sea, a wood, a lake with islands) are drawn strip by strip, each strip given
    only the stretch of a ring near it: the view tiles along the shore look as they did, holes and all."""
    blob = coast_tile(6000)
    layers, prepared = vector.decode(blob), vector.prepare_tile(blob)
    strips = []
    real = vector._bands
    monkeypatch.setattr(vector, "_bands", lambda v, sizes, cuts, margin: strips.append(len(cuts) > 2)
                        or real(v, sizes, cuts, margin))
    for zoom, k in ((14, 1), (15, 2), (16, 4), (17, 8)):
        for dy in sorted({y * k // 4096 for y in (1500, 2048, 2600)}):          # the view tiles the shore crosses
            for dx in sorted({0, k // 2, k - 1}):
                for scale in (1.0, 2.0):
                    assert_same_look(old_render(layers, zoom, dx, dy, k, scale),
                                     vector.draw(prepared, zoom, dx, dy, k, scale),
                                     "coast z%d (%d, %d) x%g" % (zoom, dx, dy, scale))
    assert any(strips)


def inside(xs, ys, sizes, px, py):
    """Whether each point (px, py) is inside the rings, even-odd (as the map fills them): how many edges a line from
    it to the right crosses."""
    starts = np.cumsum(sizes) - sizes
    after = np.arange(len(xs)) + 1
    after[starts + sizes - 1] = starts
    ax, ay, bx, by = xs[None, :], ys[None, :], xs[after][None, :], ys[after][None, :]
    px, py = px[:, None], py[:, None]
    with np.errstate(divide="ignore", invalid="ignore"):
        cross = ((ay > py) != (by > py)) & (ax + (py - ay) * (bx - ax) / (by - ay) > px)
    return cross.sum(axis=1) % 2 == 1


def test_rings_cut_to_bands_cover_the_same(app):
    """Each band (a strip, or the view tile) gets only the points of a ring that it needs: inside it, every ring
    covers just what it did, holes and crossings and all, and a big ring gives each band about its own share."""
    rnd = np.random.default_rng(3)
    rings = []
    t = np.linspace(0, 1, 3000)
    rings.append(np.c_[-100 + 456 * t, 128 + 120 * np.sin(t * 60) + rnd.uniform(-8, 8, 3000)])     # a shore ...
    rings[-1] = np.r_[rings[-1], [[356, 400], [-100, 400]]]                                         # ... and the sea
    a = np.linspace(0, 2 * np.pi, 800, endpoint=False)
    rings.append(np.c_[128 + 300 * np.cos(a), 128 + 300 * np.sin(5 * a) * np.cos(a)])               # crosses itself
    rings.append(np.c_[100 + 30 * np.cos(a[::8]), 60 + 30 * np.sin(a[::8])])                        # a small one
    rings.append(np.c_[100 + 10 * np.cos(a[::16]), 60 + 10 * np.sin(a[::16])])                      # its hole
    rings.append(np.array([[-900.0, -900], [900, -900], [900, 900], [-900, 900]]))                  # far around
    rings.append(np.array([[300.0, 600], [310, 650], [290, 640]]))                                  # all below
    xs = np.concatenate([r[:, 0] for r in rings])
    ys = np.concatenate([r[:, 1] for r in rings])
    sizes = np.array([len(r) for r in rings])
    px, py = rnd.uniform(-20, 276, 600), rnd.uniform(-20, 276, 600)
    for margin in (0.0, 2.0):
        cuts = np.array([0.0, 64, 128, 192, 256])
        first, last = vector._bands(ys, sizes, cuts, margin)
        for i in range(4):
            kx, ky, ks = vector._kept(xs, ys, sizes, (first <= i) & (last >= i))
            here = (py >= cuts[i] - margin) & (py <= cuts[i + 1] + margin)
            assert np.array_equal(inside(kx, ky, ks, px[here], py[here]), inside(xs, ys, sizes, px[here], py[here]))
            assert len(kx) < len(xs) / 2 and ks.min() >= 3 and not ((ky >= 600) & (ky <= 650)).any()
    cx, cy, cs = vector._crop(xs, ys, sizes, -2, -2, 258, 258)
    assert len(cx) < len(xs) * 0.6 and cs.min() >= 3 and not ((cy >= 600) & (cy <= 650)).any()
    here = (px >= -2) & (px <= 258) & (py >= -2) & (py <= 258)
    assert np.array_equal(inside(cx, cy, cs, px[here], py[here]), inside(xs, ys, sizes, px[here], py[here]))
    assert vector._crop(xs, ys, sizes, -1000, -1000, 1000, 1000)[0] is xs        # all inside: nothing to leave out


def test_what_reaches_over_an_edge_is_drawn(tiles):
    """The wide road just right of view tile (0, 3) at z17 reaches about a pixel into it; the road ending just below
    view tile (2, 1) reaches in only with its round cap. Both show, as they did."""
    blob, layers, prepared = tiles["edge"]
    extent, roads = layers["roads"]
    assert [f[1].get("name") for f in roads[:2]] == ["Outside", None]
    bare = vector.prepare(dict(layers, roads=(extent, roads[2:])))            # the same without those two roads
    for scale in (1.0, 2.0):
        last = int(256 * scale) - 1
        new = pixels(vector.draw(prepared, 17, 0, 3, 8, scale))
        gone = pixels(vector.draw(bare, 17, 0, 3, 8, scale))
        assert (np.abs(new[:, last] - gone[:, last]).max(axis=1) > 10).all()     # the road all down the edge
        assert np.abs(new[:, last] - pixels(old_render(layers, 17, 0, 3, 8, scale))[:, last]).max() <= 6
        new = pixels(vector.draw(prepared, 17, 2, 1, 8, scale))
        gone = pixels(vector.draw(bare, 17, 2, 1, 8, scale))
        cap = int((1300 - 2 * 512) / 2 * scale)                                     # the road's middle, in pixels
        assert np.abs(new[last, cap - 1:cap + 1] - gone[last, cap - 1:cap + 1]).max() > 10    # its cap shows
        assert np.array_equal(new[:, :cap - int(4 * scale)], gone[:, :cap - int(4 * scale)])  # and nothing more
        assert_same_look(old_render(layers, 17, 2, 1, 8, scale), vector.draw(prepared, 17, 2, 1, 8, scale), "cap")


def stroked(lines, pen, scale=1.0, size=vector.TILE):
    """Pixels of each of lines ((xs, ys, sizes) in view pixels) drawn with pen, one drawPath each, on one painter."""
    image = QImage(int(size * scale), int(size * scale), QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QColor("#151a22"))
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(scale, scale)
    p.setPen(pen)
    for xs, ys, sizes in lines:
        p.drawPath(fastpath.path(xs, ys, np.cumsum(sizes) - sizes))
    p.end()
    return pixels(image)


def test_a_ring_cut_to_a_block_keeps_its_join(app):
    """A roundabout drawn as a line is joined where it meets itself, not capped. Cut to the runs that reach a block,
    it is drawn there exactly as whole."""
    ring = [(32, 32), (200, 37), (195, 200), (37, 195), (32, 32)]
    xs, ys, sizes = np.array(ring, dtype=float)[:, 0], np.array(ring, dtype=float)[:, 1], np.array([len(ring)])
    pen = QPen(QColor("#ffffff"), 4.85, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    whole = stroked([(xs, ys, sizes)], pen)
    m = 4.85 / 2 + vector.PAD
    for x0, y0, x1, y1 in ((0, 0, 64, 64), (0, 0, 120, 40), (16, 16, 48, 48), (0, 150, 64, 256)):
        cut = vector._runs(xs, ys, sizes, x0 - m, y0 - m, x1 + m, y1 + m)
        assert len(cut[2]) == 1                     # one run, going on through the point where the ring meets
        assert np.array_equal(stroked([cut], pen)[y0:y1, x0:x1], whole[y0:y1, x0:x1]), (x0, y0)


def test_dashed_lines_drawn_a_few_at_a_time_look_the_same(app):
    """Dashed and dotted lines are drawn set by set (_apart): lines that touch together, as Qt adds up what one call
    covers. The pixels are the same as in one call."""
    rnd = random.Random(8)
    xs, ys, sizes = [], [], []
    for _ in range(70):
        x, y, n = rnd.uniform(-10, 266), rnd.uniform(-10, 266), rnd.randrange(2, 7)
        for _ in range(n):
            xs.append(x)
            ys.append(y)
            x, y = x + rnd.uniform(-12, 12), y + rnd.uniform(-12, 12)
        sizes.append(n)
    xs, ys, sizes = np.array(xs), np.array(ys), np.array(sizes)
    for width, dash, scale in ((0.8, Qt.PenStyle.DotLine, 2.0), (1.5, Qt.PenStyle.DashLine, 1.0),
                               (3.5, Qt.PenStyle.DashLine, 2.0)):
        pen = QPen(QColor("#9ea8b6"), width, dash, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        sets = vector._apart(xs, ys, sizes, width / 2 + vector.PAD)
        assert len(sets) > 4
        assert np.array_equal(np.sort(np.concatenate([s[0] for s in sets])), np.sort(xs))     # every line once
        assert np.array_equal(np.sort(np.concatenate([s[2] for s in sets])), np.sort(sizes))
        once = stroked([(xs, ys, sizes)], pen, scale)
        assert np.array_equal(stroked(sets, pen, scale), once)
        one_by_one = [(xs[s:s + n], ys[s:s + n], sizes[i:i + 1])
                      for i, (s, n) in enumerate(zip(np.cumsum(sizes) - sizes, sizes))]
        assert not np.array_equal(stroked(one_by_one, pen, scale), once)    # some lines do cross


def placed(labels, places, size=vector.TILE):
    """Where _road_labels and _place_labels put the names: the boxes they took, in order."""
    image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(0)
    p = QPainter(image)
    taken = []
    vector._road_labels(p, labels, taken, size)
    vector._place_labels(p, places, taken, size)
    p.end()
    return [(round(r.x(), 9), round(r.y(), 9), round(r.width(), 9), round(r.height(), 9)) for r in taken]


@pytest.mark.parametrize("name", ["town", "dense", "odd", "edge"])
def test_names_go_where_they_went(tiles, name):
    blob, layers, prepared = tiles[name]
    size = vector.TILE
    for zoom, k in ((15, 2), (16, 4), (17, 8)):
        for dx, dy in views(k):
            _, labels, places = old_shapes(layers, zoom, dx, dy, k)
            span, ox, oy = size * k, dx * size, dy * size
            new = placed(prepared.road_labels(zoom, span, ox, oy, size), prepared.place_labels(span, ox, oy, size))
            assert new == placed(labels, places), (name, zoom, dx, dy)
    assert prepared.road_labels(14, size, 0, 0, size) == []                    # no street names below 15


def same_prepared(a, b):
    assert sorted(a.styles) == sorted(b.styles)
    for style in a.styles:
        assert len(a.styles[style]) == len(b.styles[style]), style
        for ca, cb in zip(a.styles[style], b.styles[style]):
            assert ca.extent == cb.extent, style
            for attr in ("xs", "ys", "sizes", "x0", "y0", "x1", "y1"):
                assert np.array_equal(getattr(ca, attr), getattr(cb, attr)), (style, attr)
    assert a.names == b.names and a.least == b.least
    assert (a.segments is None) == (b.segments is None)
    if a.segments is not None:
        for attr in ("x0", "y0", "x1", "y1", "cand"):
            assert np.array_equal(getattr(a.segments, attr), getattr(b.segments, attr)), attr
        assert np.array_equal(np.asarray(a.segments.ext), np.asarray(b.segments.ext))
    assert [(x, y, e, dict(p)) for x, y, e, p in a.places] == [(x, y, e, dict(p)) for x, y, e, p in b.places]


@pytest.mark.parametrize("name", ["town", "dense", "odd", "edge"])
def test_prepared_from_bytes_as_from_decoded_layers(tiles, name):
    blob, layers, prepared = tiles[name]
    same_prepared(prepared, vector.prepare(layers))


def test_odd_commands_read_as_geometry_reads_them(tiles):
    blob, layers, prepared = tiles["odd"]
    roads = {props.get("name"): parts for kind, props, parts in layers["roads"][1]}
    assert roads["Before"] == [[(15, 15), (315, 15), (315, 315)]]       # the LineTo before any MoveTo only moves
    # ClosePath repeats the part's first point and leaves the pen where it was.
    assert roads["Loop"] == [[(1000, 1000), (1600, 1000), (1600, 1600), (1000, 1000), (1000, 1000), (1400, 1550)]]
    assert roads["Stops"] == [[(2000, 200), (2400, 210)]]
    assert roads["Empty"] == [] and roads["Dot"] == [[(40, 40)]]
    assert vector.decode(blob) == old_decode(blob)
    # Drawn: the odd ones and the others, each in its own extent, nothing dropped that was drawn before.
    assert {"minor", "major", "highway", "rail", "path", "water", "waterline", "green", "boundary",
            "building"} <= set(prepared.styles)
    assert [c.extent for c in prepared.styles["water"]] == [512] and prepared.styles["boundary"][0].extent == 8192


@pytest.mark.parametrize("name", ["town", "dense"])
def test_decode_reads_only_the_layers_asked_for(tiles, monkeypatch, name):
    blob, layers, prepared = tiles[name]
    assert vector.decode(blob) == old_decode(blob)
    for only in ({"roads", "transportation"}, {"water"}, {"building", "place", "nothing"}, set()):
        want = {k: v for k, v in layers.items() if k in only}
        read = []
        real = vector.geometry
        monkeypatch.setattr(vector, "geometry", lambda cmds: read.append(1) or real(cmds))
        assert vector.decode(blob, only=only) == want
        monkeypatch.setattr(vector, "geometry", real)
        assert len(read) == sum(len(feats) for _, feats in want.values())        # the others' features not read


def test_only_drawn_layers_are_prepared(tiles, monkeypatch):
    blob, layers, prepared = tiles["dense"]
    assert {"poi", "housenumber"} <= set(layers)
    read = []
    real = vector._feature
    monkeypatch.setattr(vector, "_feature", lambda b, pos, end: read.append(pos) or real(b, pos, end))
    vector.prepare_tile(blob)
    # Every feature of the drawn layers is read, none of the points of interest or house numbers.
    assert len(read) == sum(len(feats) for name, (_, feats) in layers.items() if name not in ("poi", "housenumber"))
    assert set(prepared.styles) == {"green", "water", "building", "minor", "major", "path"}


def test_prepared_tiles_are_read_only_and_small(tiles):
    blob, layers, prepared = tiles["dense"]
    for chunks in prepared.styles.values():
        for chunk in chunks:
            assert not chunk.xs.flags.writeable and chunk.xs.dtype == np.int32
    assert not prepared.segments.x0.flags.writeable
    assert prepared.nbytes < 1.5e6                             # a busy tile, about 750 KB
    assert prepared.nbytes >= sum(c.nbytes for chunks in prepared.styles.values() for c in chunks)


def test_the_module_render_draws_the_same(tiles):
    blob, layers, prepared = tiles["town"]
    a = pixels(vector.render(layers, 16, 1, 2, 4))
    b = pixels(vector.draw(prepared, 16, 1, 2, 4))
    assert np.array_equal(a, b)


def test_broken_tiles(app):
    # A pair cut short at the end of a feature: what came before it is still drawn.
    blob = raw_layer("roads", [(2, {"kind": "minor_road"}, [cmd(1, 1), zz(10), zz(10), cmd(2, 3), zz(500), zz(0),
                                                            zz(0), zz(500), zz(7)])])
    prepared = vector.prepare_tile(blob)
    assert prepared.styles["minor"][0].xs.tolist() == [10, 510, 510]
    # A number running past the end of the geometry: the tile cannot be read (and is left blank, as before).
    broken = raw_layer("roads", [(2, {"kind": "minor_road"}, bytes([cmd(1, 1), zz(10), zz(10), 0x85]))])
    with pytest.raises(ValueError):
        vector.prepare_tile(broken)
    with pytest.raises(IndexError):
        vector.decode(broken)
    with pytest.raises(IndexError):
        old_decode(broken)
    # Nothing at all: a blank tile.
    empty = vector.prepare_tile(b"")
    assert empty.styles == {} and empty.segments is None and not empty.places
    assert vector.draw(empty, 16, 1, 1, 4).size().width() == vector.TILE


def test_overzoomed_view_tiles_are_fast(tiles):
    """Every view tile of a busy source tile at z16, from one prepared tile: was about 150 ms each, drawing the
    whole source tile every time. Generous: other work may share the machine."""
    blob, layers, prepared = tiles["dense"]
    start = time.perf_counter()
    first = vector.prepare_tile(blob)
    vector.draw(first, 16, 0, 0, 4)
    first_s = time.perf_counter() - start
    start = time.perf_counter()
    for dx in range(4):
        for dy in range(4):
            vector.draw(prepared, 16, dx, dy, 4)
    each = (time.perf_counter() - start) / 16
    old = []
    for _ in range(2):
        start = time.perf_counter()
        old_render(layers, 16, 1, 1, 4)
        old.append(time.perf_counter() - start)
    assert first_s < 0.6 and each < 0.2, (first_s, each)
    assert each < min(old) / 2, (each, old)


def test_big_detailed_shapes_are_not_drawn_over_and_over(app, monkeypatch):
    """The sea and a wood of 20,000 points each along a shore, at z16 scale 2: a view tile on the shore hands Qt about
    the points that reach into it, not every point once for each of its 64 blocks (over two million points, nearly
    half a second a view tile; the old way of drawing took about 45 ms, this about 10). Generous: other work may share
    the machine."""
    blob = coast_tile(20000)
    layers, prepared = vector.decode(blob), vector.prepare_tile(blob)
    drawn = []
    real = fastpath.path
    monkeypatch.setattr(fastpath, "path", lambda xs, ys, starts, *rest, **kw: drawn.append(len(xs))
                        or real(xs, ys, starts, *rest, **kw))
    for dx, dy in ((1, 2), (2, 1)):
        near = 0
        for chunks in prepared.styles.values():
            for chunk in chunks:
                f = 1024 / chunk.extent
                x, y = chunk.xs * f - dx * 256, chunk.ys * f - dy * 256
                near += int(((x >= -2) & (x <= 258) & (y >= -2) & (y <= 258)).sum())
        drawn.clear()
        vector.draw(prepared, 16, dx, dy, 4, 2.0)
        assert near <= sum(drawn) < 2 * near, (dx, dy, sum(drawn), near)
    new, old = [], []
    for _ in range(2):
        start = time.perf_counter()
        vector.draw(prepared, 16, 1, 2, 4, 2.0)
        new.append(time.perf_counter() - start)
        start = time.perf_counter()
        old_render(layers, 16, 1, 2, 4, 2.0)
        old.append(time.perf_counter() - start)
    assert min(new) < 0.15 and min(new) < min(old) / 1.5, (new, old)


class Source:
    """A map file for the renderer: one z14 vector tile wherever it is asked, counted."""

    vector = True
    minzoom = 0
    maxzoom = 14
    credit = "test"

    def __init__(self, data):
        self.path = Path("test.pmtiles")
        self.data = data
        self.reads = []

    def tile(self, z, x, y):
        self.reads.append((z, x, y))
        return self.data


class Library:
    def __init__(self, source):
        self.source = source

    def pick(self, z, x, y):
        return self.source


def wait(app, until, seconds=20.0):
    end = time.time() + seconds
    while not until() and time.time() < end:
        app.processEvents()
        time.sleep(0.005)
    return until()


def test_one_source_tile_is_prepared_once_for_all_its_view_tiles(app, tiles, monkeypatch):
    blob, layers, prepared = tiles["town"]
    made = []
    real = vector.prepare_tile

    def counting(data):
        made.append(threading.current_thread().name)
        time.sleep(0.05)                       # long enough for the other drawing thread to ask for it meanwhile
        return real(data)
    monkeypatch.setattr(vector, "prepare_tile", counting)
    source = Source(blob)
    renderer = vector.TileRenderer(Library(source))
    keys = [(16, 4 * 100 + dx, 4 * 200 + dy) for dx in range(4) for dy in range(4)]
    for key in keys:
        assert renderer.get(*key) is None
    assert wait(app, lambda: all(renderer.get(*key) not in (None, False) for key in keys))
    assert len(made) == 1 and source.reads == [(14, 100, 200)]
    image = renderer.get(*keys[5])
    assert image.text("vector") == "1" and image.text("credit") == "test"
    assert np.array_equal(pixels(image), pixels(vector.draw(prepared, 16, 1, 1, 4)))
    # Another source tile is prepared on its own; clear() forgets them all, and they are read again.
    assert wait(app, lambda: renderer.get(16, 4 * 101, 4 * 200) not in (None, False))
    assert len(made) == 2 and len(renderer._prepared) == 2
    renderer.clear()
    assert not renderer._prepared and renderer._prepared_bytes == 0 and renderer.cached(keys[0] + (1.0,)) is None
    assert wait(app, lambda: renderer.get(*keys[0]) not in (None, False))
    assert len(made) == 3


def test_prepared_tiles_are_kept_within_bounds(app, tiles, monkeypatch):
    blob, layers, prepared = tiles["town"]
    monkeypatch.setattr(vector, "PREPARED_TILES", 3)
    renderer = vector.TileRenderer(Library(Source(blob)))
    for i in range(6):
        assert wait(app, lambda: renderer.get(15, 2 * (300 + i), 2 * 300) not in (None, False))
    assert len(renderer._prepared) == 3
    assert renderer._prepared_bytes == sum(t.nbytes for t in renderer._prepared.values())
    monkeypatch.setattr(vector, "PREPARED_BYTES", 1)          # the newest one is always kept
    assert wait(app, lambda: renderer.get(15, 2 * 400, 2 * 300) not in (None, False))
    assert len(renderer._prepared) == 1


def test_what_was_started_before_clear_is_not_kept(app, tiles, monkeypatch):
    """A tile being read when the map files change comes from the file as it was: it is not kept, and the maps are
    told to ask again."""
    blob, layers, prepared = tiles["town"]
    started, go = threading.Event(), threading.Event()
    real = vector.prepare_tile

    def slow(data):
        started.set()
        go.wait(10)
        return real(data)
    monkeypatch.setattr(vector, "prepare_tile", slow)
    renderer = vector.TileRenderer(Library(Source(blob)))
    told = []
    renderer.ready.connect(lambda: told.append(1))
    assert renderer.get(16, 400, 800) is None
    assert started.wait(10)
    renderer.clear()
    assert told
    go.set()
    assert wait(app, lambda: not renderer._preparing)
    time.sleep(0.2)                            # the drawing that was under way finishes, and is not kept
    assert not renderer._prepared and renderer.cached((16, 400, 800, 1.0)) is None
    assert wait(app, lambda: renderer.get(16, 400, 800) not in (None, False))
    assert len(renderer._prepared) == 1


def test_a_job_from_before_clear_does_not_read_the_old_file_again(app, tiles, monkeypatch):
    """Two view tiles of one source tile in flight: one drawing thread reads the source tile, the other waits for it.
    The map files change and the renderer is cleared meanwhile. The waiting one does not then read the tile itself
    through the old file, and keep that as if it were new: nothing from the old file is kept, and the map shows the
    new one."""
    old, new = tiles["town"][0], tiles["dense"][0]
    started, go = threading.Event(), threading.Event()
    made = {}
    real = vector.prepare_tile

    def slow(data):
        started.set()
        go.wait(10)
        tile = real(data)
        made[id(tile)] = data
        return tile
    monkeypatch.setattr(vector, "prepare_tile", slow)
    old_file = Source(old)
    library = Library(old_file)
    renderer = vector.TileRenderer(library)
    done = []
    real_draw = renderer._draw

    def counted(*args):
        try:
            return real_draw(*args)
        finally:
            done.append(1)
    renderer._draw = counted
    assert renderer.get(16, 400, 800) is None and renderer.get(16, 401, 800) is None    # both of z14 (100, 200)
    assert started.wait(10)
    assert wait(app, lambda: not renderer._queue)          # both taken: one thread reads, the other waits for it
    library.source = Source(new)                           # the map files change ...
    renderer.clear()                                       # ... and the settings page clears the renderer
    go.set()
    assert wait(app, lambda: len(done) == 2)
    assert old_file.reads == [(14, 100, 200)]              # read once, before clear(), and not again
    assert all(made[id(tile)] is new for tile in renderer._prepared.values())
    assert wait(app, lambda: renderer.get(16, 402, 800) not in (None, False))
    assert np.array_equal(pixels(renderer.get(16, 402, 800)), pixels(vector.draw(real(new), 16, 2, 0, 4)))
    assert [made[id(tile)] for tile in renderer._prepared.values()] == [new]


def test_a_missing_source_tile_is_not_kept(app, tiles):
    """An online tile not fetched yet: nothing is drawn or kept, and it is asked for again later."""
    blob, layers, prepared = tiles["town"]
    source = Source(None)
    renderer = vector.TileRenderer(Library(source))
    assert renderer.get(16, 400, 800) is None
    assert wait(app, lambda: source.reads and not renderer._queue and not renderer._preparing)
    assert not renderer._prepared and renderer.cached((16, 400, 800, 1.0)) is None
    source.data = blob
    assert wait(app, lambda: renderer.get(16, 400, 800) not in (None, False))
