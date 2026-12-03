"""The WDGWars layer with tens of thousands of squares kept, as after a few long drives with it on: a spot is
looked up, the key counted and the layer drawn without going through every square, an answer is folded in and
written down off the GUI thread, territory.json is small and still reads the old way, and nothing is asked while
the map moves.

Each timing here is a budget well above what it takes (a slow laptop, a busy test machine), and says what it took."""

import json
import math
import os
import random
import threading
import time

import numpy as np
import pytest
from PySide6.QtCore import QEvent, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QMouseEvent, QPainter
from PySide6.QtWidgets import QApplication, QWidget

from quartermaster import config

from qmdesk import enginefit, roads, tilemap, wars
from qmdesk.core import Controller

enginefit.apply()


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def settle(app, seconds):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def run_until(app, layer, seconds=10.0):
    end = time.time() + seconds
    while layer._busy and time.time() < end:
        app.processEvents()
        time.sleep(0.005)
    assert not layer._busy


def best(fn, times=3):
    """The quickest of a few runs, in milliseconds: the one least held up by whatever else the machine does."""
    took = []
    for _ in range(times):
        t0 = time.perf_counter()
        fn()
        took.append((time.perf_counter() - t0) * 1000)
    return min(took)


TEAMS = (("Technocracy", "#2ad4ff"), ("Crusade", "#ff4d5e"), ("Night Owls", "#ffb02e"), ("Arcanum", ""),
         (wars.SOLO, ""))


def cell(row, col, team="Technocracy", color="#2ad4ff", seen=1000, **more):
    """A grid square as an answer brings it: its south-west corner, and the grid's size on from there."""
    lat, lng = round(row * wars.GRID, 2), round(col * wars.GRID, 2)
    tile = {"box": (lat, lng, lat + wars.GRID, lng + wars.GRID), "ring": None, "team": team, "strength": None,
            "owner": "", "aps": 12, "state": "", "color": color, "users": 1, "towers": 0, "seen": seen}
    tile.update(more)
    return tile


def many(count=wars.MAX_KEPT, row0=1900, col0=-5350, side=260, seed=5, seen=1000):
    """count squares held by the teams at random, a fifth of the ground held by no one, in rows side squares wide
    from (row0, col0): Colorado, from 38N 107W."""
    rnd = random.Random(seed)
    tiles, i = [], 0
    while len(tiles) < count:
        row, col = row0 + i // side, col0 + i % side
        i += 1
        if rnd.random() < 0.2:
            continue
        team, color = TEAMS[rnd.randrange(len(TEAMS))]
        tiles.append(cell(row, col, team, color, seen, aps=rnd.randrange(1, 240)))
    return tiles


@pytest.fixture(scope="module")
def big():
    """50,000 squares, the most kept. Never changed: a territory is only ever replaced."""
    return many()


def layer_of(root, tiles, ask=None, clock=None):
    layer = wars.Wars(root, accounts=lambda: {"wdgwars_key": "k"}, ask=ask, clock=clock or (lambda: 1000.0))
    layer.territory = tiles             # as if it came in an answer: its Index is made the first time it is asked for
    return layer


def wars_map(app, layer, width=1280, height=760, zoom=12, centre=(40.0, -105.27)):
    m = tilemap.TileMap(online=False)
    m.resize(width, height)
    m.following = False
    m.wars, m.show_wars = layer, True
    m.center, m.zoom = centre, zoom
    m.show()
    app.processEvents()
    return m


# What the layer did in 0.2.37, looking at every tile, which it has to go on answering.

def old_inside(tile, lat, lon):
    if tile.get("box"):
        s, w, n, e = tile["box"]
        return s <= lat <= n and w <= lon <= e
    ring = tile.get("ring") or []
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        (yi, xi), (yj, xj) = ring[i], ring[j]
        if (yi > lat) != (yj > lat) and lon < (xj - xi) * (lat - yi) / ((yj - yi) or 1e-12) + xi:
            inside = not inside
        j = i
    return inside


def old_tile_at(layer, lat, lon):
    held = next((t for t in layer.territory if old_inside(t, lat, lon)), None)
    mine = next((t for t in layer.tiles if old_inside(t, lat, lon)), None)
    if held is None and mine is None:
        return None
    found = dict(held or mine)
    if mine is not None:
        found["state"] = mine.get("state") or found.get("state", "")
        found["team"] = found.get("team") or mine.get("team", "")
        if mine.get("strength") is not None:
            found["strength"] = mine["strength"]
    return found


def old_legend(layer, bounds=None):
    def inside(tiles):
        if bounds is None:
            return list(tiles)
        found = []
        for tile in tiles:
            s, w, n, e = tile["box"] if tile.get("box") else (
                min(c[0] for c in tile["ring"]), min(c[1] for c in tile["ring"]),
                max(c[0] for c in tile["ring"]), max(c[1] for c in tile["ring"]))
            if not (n < bounds[0] or s > bounds[2] or e < bounds[1] or w > bounds[3]):
                found.append(tile)
        return found
    counts, colors = {}, {}
    for tile in inside(layer.territory) or inside(layer.tiles):
        team = tile.get("team") or "Unclaimed"
        counts[team] = counts.get(team, 0) + 1
        if tile.get("color") and team not in colors:
            colors[team] = tile["color"]
    mine = layer.me.get("team")
    return [(team, colors.get(team) or wars.team_color(team, mine, ""), n)
            for team, n in sorted(counts.items(), key=lambda kv: (kv[0] != mine, -kv[1], kv[0]))]


def outline(team, color, corners):
    return {"box": None, "ring": corners, "team": team, "strength": None, "owner": "", "aps": None, "state": "",
            "color": color, "hull": True}


def odd_box(box, team="Crusade", color="#ff4d5e", **more):
    tile = {"box": box, "ring": None, "team": team, "strength": None, "owner": "", "aps": None, "state": "",
            "color": color}
    tile.update(more)
    return tile


def mixed():
    """Squares, and everything else a territory can hold, in an order that tests who comes first."""
    tiles = [outline("Arcanum", "#a970ff", [(40.0, -105.3), (40.0, -105.22), (40.07, -105.22)])]
    for row in range(1998, 2006):
        for col in range(-5266, -5258):
            if (row + col) % 7:
                tiles.append(cell(row, col, *TEAMS[(row * 3 + col) % len(TEAMS)]))
    tiles.insert(20, odd_box((40.01, -105.25, 40.02, -105.24)))                 # a quarter of a square
    tiles.append(cell(2001, -5262, "Night Owls", "#ffb02e"))                    # a square listed twice
    tiles.append(cell(2003, -5261, "", ""))                                      # held by no one it says
    tiles.append(cell(-1730, -2921, "Crusade", "#123456"))                       # Buenos Aires: south and west of 0
    tiles.append(cell(-1729, -2921, "Crusade", "#ff4d5e"))
    tiles.append(cell(-1, -1, "Arcanum", ""))                                    # where the equator meets Greenwich
    tiles.append(cell(0, 0, "Arcanum", ""))
    size = 360 / 2 ** 15
    tiles.append(odd_box((40.1, -105.2, 40.1 + size, -105.2 + size), "Technocracy", ""))   # a z15 map tile
    tiles.append(dict(cell(2010, -5250), strength=0.25, state="critical"))       # wearing off
    return tiles


def spots_on(tiles):
    """Each tile's middle, corners and sides, and just past them."""
    spots = []
    for t in tiles:
        if t.get("box"):
            s, w, n, e = t["box"]
            spots += [((s + n) / 2, (w + e) / 2), (s, w), (s, e), (n, w), (n, e), (s, (w + e) / 2),
                      (n, (w + e) / 2), ((s + n) / 2, w), ((s + n) / 2, e), (s - 1e-12, w), (n + 1e-12, e),
                      (s, w - 1e-12), (n, e + 1e-12)]
        else:
            spots += [c[:2] for c in t["ring"]]
            spots.append((sum(c[0] for c in t["ring"]) / len(t["ring"]), sum(c[1] for c in t["ring"]) / len(t["ring"])))
    return spots


def test_a_spot_is_looked_up_with_the_answer_a_search_finds(tmp_path, big):
    """tile_at goes straight to the square and finds what a look through every tile in order found: on a side or
    a corner (two or four squares hold it: the first in the list), under an outline or an odd box listed before
    the squares, a square listed twice, south and west of 0, and your own cells wearing off folded in."""
    tiles = mixed()
    layer = layer_of(tmp_path, tiles)
    layer.tiles = [dict(cell(2000, -5262, "Technocracy", ""), state="critical", strength=0.3),
                   dict(cell(2012, -5262, "Technocracy", ""), state="vulnerable"),        # where no one else is
                   odd_box((40.0, -105.25, 40.01, -105.24), "Technocracy", "", state="decaying")]
    rnd = random.Random(1)
    spots = spots_on(tiles + layer.tiles)
    spots += [(rnd.uniform(39.9, 40.3), rnd.uniform(-105.4, -105.1)) for _ in range(3000)]
    spots += [(rnd.uniform(-34.62, -34.56), rnd.uniform(-58.44, -58.40)) for _ in range(300)]
    spots += [(math.nan, -105.25), (40.0, math.inf), (-math.inf, 0.0), (91.0, 0.0), (0.0, 0.0), (-0.0, -0.0)]
    for lat, lon in spots:
        assert layer.tile_at(lat, lon) == old_tile_at(layer, lat, lon), (lat, lon)
    assert layer.tile_at(40.015, -105.245)["team"] == "Arcanum"        # the outline, first in the list
    assert layer.tile_at(40.03, -105.23)["team"] == "Arcanum"
    assert layer.tile_at(40.03, -105.21)["team"] == TEAMS[(2001 * 3 - 5261) % len(TEAMS)][0]
    # Your own cell wearing off, where no one else is: found too, as it was.
    assert layer.tile_at(40.25, -105.23)["state"] == "vulnerable"

    # Fifty thousand squares kept: two thousand GPS fixes take a few milliseconds, where each took seconds.
    many_kept = layer_of(tmp_path / "big", big)
    many_kept.index()                   # made in the background with the answer
    spots = [(rnd.uniform(38.0, 42.8), rnd.uniform(-107.0, -101.8)) for _ in range(2000)]
    took = best(lambda: [many_kept.tile_at(a, b) for a, b in spots])
    print("tile_at, 2000 spots among 50,000 squares: %.1f ms" % took)
    assert took < 150, "2000 lookups took %.1f ms" % took
    for a, b in spots[:25]:
        assert many_kept.tile_at(a, b) == old_tile_at(many_kept, a, b)


def test_a_square_is_found_by_its_row_and_column(tmp_path, big):
    """held(key) is the square that roads.square_key names, as the Plan page's flood fill asks for it."""
    layer = layer_of(tmp_path, big)
    for t in big[::997]:
        s, w, n, e = t["box"]
        assert layer.held(roads.square_key((s + n) / 2, (w + e) / 2)) is t
        assert layer.held(roads.square_key(s, w)) is t          # its own corner: a corner is the square's
    assert layer.held((0, 0)) is None and layer.held((1950, -5600)) is None
    twice = layer_of(tmp_path / "twice", mixed())
    first = next(t for t in twice.territory if t.get("box") == cell(2001, -5262)["box"])
    assert twice.held((2001, -5262)) is first and first["team"] != "Night Owls"
    keys = [(r, c) for r in range(2000, 2040) for c in range(-5280, -5230)]
    took = best(lambda: [layer.held(k) for k in keys])
    print("held, 2000 squares: %.1f ms" % took)
    assert took < 100, took


def test_squares_on_a_grid_of_another_size_are_squares_too(app, tmp_path):
    """A grid that is not a whole number of billionths of a degree (30 arc seconds, a 120th of a degree, the corners
    to six decimals as the site gives them; or a 48th): its squares are still looked up by row and column, drawn
    with the rest and kept in short rows, none sent the slow way one by one, and a spot finds what a look through
    every tile found."""
    gangs = {"1": {"name": "Technocracy", "color": "#2ad4ff"}, "2": {"name": "Crusade", "color": "#ff4d5e"},
             "3": {"name": "Night Owls", "color": "#ffb02e"}}
    for size in (1 / 120, 1 / 48):
        row0, col0 = math.floor(40.0 / size), math.floor(-105.3 / size)
        answer = {"grid_lat": size, "grid_lng": size, "gangs": gangs,
                  "cells": [{"lat": round((row0 + r) * size, 6), "lng": round((col0 + c) * size, 6),
                             "gang_id": (r + c) % 3 + 1, "count": 5, "users": 1, "towers": 0}
                            for r in range(60) for c in range(60) if (r * c) % 7]}
        tiles, unread = wars.read_member_territories(answer)
        assert unread == 0 and len(tiles) == len(answer["cells"])
        index = wars.Index(tiles)
        assert (index.glat, index.glng) == (size, size)
        assert len(index.cells) == len(tiles) and not index.others, size
        layer = layer_of(tmp_path / str(round(1 / size)), tiles)
        rnd = random.Random(3)
        spots = spots_on(tiles[::41]) + [(rnd.uniform(row0 * size, (row0 + 60) * size),
                                          rnd.uniform(col0 * size, (col0 + 60) * size)) for _ in range(500)]
        for lat, lon in spots:
            assert layer.tile_at(lat, lon) == old_tile_at(layer, lat, lon), (size, lat, lon)
        # Each square in its team's colour where it is.
        m = wars_map(app, layer, 600, 600, 14, centre=((row0 + 30) * size, (col0 + 30) * size))
        try:
            image = layer_pixels(m)
            for t in tiles[::7]:
                s, w, n, e = t["box"]
                at = m.to_screen((s + n) / 2, (w + e) / 2)
                if 0 <= at.x() < 600 and 0 <= at.y() < 600:
                    color = image.pixelColor(int(at.x()), int(at.y()))
                    want = QColor(t["color"])
                    assert color.alpha() == 72 and abs(color.red() - want.red()) <= 3 and \
                        abs(color.blue() - want.blue()) <= 3, (size, t["box"], color.name(QColor.NameFormat.HexArgb))
        finally:
            m.hide()
        # Kept in short rows, and read back the same.
        path = tmp_path / ("grid%d" % round(1 / size)) / wars.CELLS
        wars.save_cells(path, tiles, None, 0.0)
        data = json.loads(path.read_text())
        assert len(data["cells"]) == len(tiles) and not data["other"]
        loaded, _area, _when, columns = wars.load_cells(path)
        assert [plain(t) for t in loaded] == [plain(t) for t in tiles]
        again = wars.Index(loaded, columns)
        assert (again.glat, again.glng) == (size, size) and len(again.cells) == len(tiles) and not again.others


def test_the_key_counts_what_a_count_of_every_tile_counted(app, tmp_path, big):
    """The map's key: the same teams, counts, colours and order as before, from numpy, and counted again only when
    an edge of the map reaches another row or column of squares, or another outline."""
    tiles = mixed() + list(big[:30000])
    layer = layer_of(tmp_path, tiles)
    layer.me = {"team": "Night Owls"}
    rnd = random.Random(4)
    views = [None, (39.9, -105.4, 40.1, -105.1), (38.8, -107.5, 41.2, -103.0), (10.0, 10.0, 11.0, 11.0),
             (40.0, -105.3, 40.0, -105.3), (40.02, -105.26, 40.02, -105.26), (-34.7, -58.5, -34.5, -58.3),
             (-0.01, -0.01, 0.01, 0.01), (40.05, -105.23, 40.06, -105.22)]
    for _ in range(40):
        s, w = rnd.uniform(37.5, 43.0), rnd.uniform(-107.5, -101.5)
        views.append((s, w, s + rnd.uniform(0.0, 2.0), w + rnd.uniform(0.0, 3.0)))
    for bounds in views:
        assert layer.legend(bounds) == old_legend(layer, bounds), bounds
    for mine in ("", "Crusade", "Nobody"):
        layer.me = {"team": mine}
        assert layer.legend() == old_legend(layer)
    # Only your own cells wearing off on screen (or no territory feed at all): they are the key.
    layer.tiles = [dict(cell(2500, -5000, "Technocracy", ""), state="critical"),
                   odd_box((50.0, -100.0, 50.01, -99.99), "Crusade", "", state="vulnerable")]
    for bounds in ((49.9, -100.1, 50.1, -99.9), (49.9, -100.1, 50.1, -99.995), None):
        assert layer.legend(bounds) == old_legend(layer, bounds), bounds
    alone = layer_of(tmp_path / "alone", [])
    alone.tiles = layer.tiles
    assert alone.legend() == old_legend(alone) and alone.legend()

    # Fifty thousand squares: a zoom 9 view is counted in about a millisecond (it took 7 before).
    full = layer_of(tmp_path / "full", big)
    full.index()
    took = best(lambda: full.legend((38.8, -107.5, 41.2, -103.0)), 5)
    print("legend, zoom 9 view of 50,000 squares: %.1f ms" % took)
    assert took < 40, took

    # The map counts again only when the squares or outlines on screen can have changed.
    m = wars_map(app, layer, 720, 720, 12, centre=(40.03, -105.25))
    try:
        bounds = m.geo_bounds()
        rows, seen = m._wars_rows(layer, bounds)
        assert rows == layer.legend(bounds) and seen == layer.index().latest(bounds) == 1000
        kept = m._wars_key
        nudged = tuple(v + 1e-7 for v in bounds)            # a pixel's worth of a pan: the same squares
        assert all(i.view_key(nudged) == i.view_key(bounds) for i in (layer.index(), layer.own_index()))
        assert m._wars_rows(layer, nudged)[0] is rows and m._wars_key is kept
        s, w, n, e = bounds
        far = (s + 0.05, w + 0.07, n + 0.05, e + 0.07)
        assert m._wars_rows(layer, far)[0] == layer.legend(far) and m._wars_key is not kept
        layer.me = {"team": "Crusade"}                       # another team: your own goes first, counted again
        assert m._wars_rows(layer, far)[0] == layer.legend(far)
        layer.territory = layer.territory[:-5]               # another territory: counted again
        assert m._wars_rows(layer, far)[0] == layer.legend(far) == old_legend(layer, far)
    finally:
        m.hide()


def plain(tile):
    """A tile as it is kept: the parts the layer reads, in the form it reads them."""
    out = {k: tile.get(k) for k in ("box", "ring", "team", "strength", "owner", "aps", "state", "color", "users",
                                    "towers", "seen")}
    out["box"] = tuple(out["box"]) if out["box"] else None
    out["ring"] = [tuple(c) for c in out["ring"]] if out["ring"] else None
    for k in ("team", "owner", "state", "color"):
        out[k] = out[k] or ""
    out["seen"] = out["seen"] or 0
    return out


def test_territory_json_reads_the_old_way_and_keeps_the_new_one_small(app, tmp_path, big):
    folder = tmp_path / "wdgwars"
    folder.mkdir()
    old = [cell(2000, -5262, "Crusade", "#ff4d5e", seen=1500.5),
           outline("Arcanum", "#a970ff", [(40.0, -105.3), (40.0, -105.22), (40.07, -105.22)]),
           dict(cell(2001, -5262, "Technocracy", ""), strength=0.5, state="critical", owner="someone"),
           cell(2002, -5262, "", "", seen=0)]
    # 0.2.31 to 0.2.37 kept territory.json as {"cells": [tile, ...]}, its area and time in map.json.
    (folder / wars.CELLS).write_text(json.dumps({"cells": [dict(t, box=list(t["box"]) if t["box"] else None)
                                                           for t in old]}))
    (folder / wars.FILE).write_text(json.dumps({"territory_area": [39.9, -105.4, 40.1, -105.1],
                                                "territory_when": 1500.5, "me": {"team": "Crusade"}}))
    layer = wars.Wars(tmp_path, accounts=lambda: {})
    assert [plain(t) for t in layer.territory] == [plain(t) for t in old]
    assert layer.territory_area == (39.9, -105.4, 40.1, -105.1) and layer.territory_when == 1500.5
    assert layer.tile_at(40.005, -105.235)["team"] == "Crusade" and layer.me["team"] == "Crusade"
    # Before 0.2.31 the squares were in map.json itself.
    (folder / wars.CELLS).unlink()
    (folder / wars.FILE).write_text(json.dumps({"territory": [dict(t, box=list(t["box"]) if t["box"] else None)
                                                              for t in old]}))
    assert [plain(t) for t in wars.Wars(tmp_path, accounts=lambda: {}).territory] == [plain(t) for t in old]

    # Written the new way (with each answer: here as the bench writes it), read back the same.
    layer._save(None, None, True)
    data = json.loads((folder / wars.CELLS).read_text())
    assert data["version"] == wars.CELLS_VERSION and len(data["cells"]) == 2 and len(data["other"]) == 2
    again = wars.Wars(tmp_path, accounts=lambda: {})
    assert [plain(t) for t in again.territory] == [plain(t) for t in old]
    assert again.territory_area == layer.territory_area and again.territory_when == layer.territory_when

    # Everything a territory can hold goes round: squares in short rows, the rest whole and in its place.
    path = tmp_path / "round" / wars.CELLS
    tiles = mixed() + [cell(2100, -5300, "Technocracy", "#2ad4ff", seen=1764650000, aps=None, users=None,
                            towers=None)]
    wars.save_cells(path, tiles, (39.9, -105.4, 40.3, -105.1), 1764650000.25)
    loaded, area_, when, columns = wars.load_cells(path)
    assert [plain(t) for t in loaded] == [plain(t) for t in tiles]
    assert area_ == (39.9, -105.4, 40.3, -105.1) and when == 1764650000.25
    # The columns read straight from the rows are the tiles' own: the Index made from them answers alike.
    a, b = wars.Index(loaded, columns), wars.Index(loaded)
    assert a.count() == b.count() and a.keys.tolist() == b.keys.tolist() and a.others == b.others
    assert [a.styles[k] for k in a.style] == [b.styles[k] for k in b.style]
    assert np.array_equal(a.share, b.share) and np.array_equal(a.seen, b.seen) and a.teams == b.teams
    for lat, lon in spots_on(tiles):
        assert a.first_at(lat, lon) == b.first_at(lat, lon), (lat, lon)

    # Fifty thousand squares: a small file, quickly read when the app starts.
    root = tmp_path / "big"
    wars.save_cells(root / "wdgwars" / wars.CELLS, big, (38.0, -107.0, 42.8, -101.8), 1000.0)
    size = (root / "wdgwars" / wars.CELLS).stat().st_size
    took = best(lambda: wars.Wars(root, accounts=lambda: {}))
    print("territory.json, 50,000 squares: %.2f MB, read in %.0f ms" % (size / 1e6, took))
    assert size < 2.5e6, size                       # 8.8 MB in 0.2.37
    assert took < 700, took                         # 235 ms in 0.2.37, here
    started = wars.Wars(root, accounts=lambda: {})
    assert len(started.territory) == len(big) and started.territory_area == (38.0, -107.0, 42.8, -101.8)
    assert started.tile_at(40.015, -105.245) == old_tile_at(started, 40.015, -105.245)

    # A broken file is no territory, never a crash.
    for text in ("{", "[]", "null", '{"version": 2}', '{"version": 2, "grid": "x", "cells": []}',
                 '{"version": 2, "grid": [0.02, 0.02], "teams": [["A", ""]], "cells": [[40, -105, 3, 1, 1, 0, 0]]}',
                 '{"version": 2, "grid": [0.02, 0.02], "teams": [["A", ""]], "cells": [[40, -105, -1, 1, 1, 0, 0]]}',
                 '{"version": 2, "grid": [0.02, 0.02], "teams": [["A", ""]], "cells": [["x", -105, 0, 1, 1, 0, 0]]}',
                 '{"version": 2, "grid": [0.02, 0.02], "teams": [], "cells": [], "other": [[0, {"box": "x"}]]}'):
        (root / "wdgwars" / wars.CELLS).write_text(text)
        broken = wars.Wars(root, accounts=lambda: {})
        assert broken.territory == [] and broken.legend() == [] and broken.tile_at(40.0, -105.0) is None, text


def test_territory_kept_the_old_way_is_read_quickly_and_written_the_new_way_after(app, tmp_path, big, monkeypatch):
    """territory.json as 0.2.37 kept it (version 1), fifty thousand squares: read as the app starts as quickly as
    0.2.37 read it; then, in the background, its Index made (never on the GUI thread) and, once the window is up, the
    file written the new way, so that the next start reads it in a third of the time. An answer that comes in
    meanwhile is newer: never written over by the old territory."""
    monkeypatch.setattr(wars, "CONVERT_AFTER", 0.0)     # at once here
    old = json.dumps({"cells": [dict(t, box=list(t["box"])) for t in big]})

    def kept(name):
        folder = tmp_path / name / "wdgwars"
        folder.mkdir(parents=True)
        (folder / wars.CELLS).write_text(old)
        (folder / wars.FILE).write_text(json.dumps({"territory_area": [38.0, -107.0, 42.8, -101.8],
                                                    "territory_when": 1000.0}))
        return tmp_path / name

    def settled(before):
        """The background work of each Wars made since before (the threads then), done."""
        for thread in set(threading.enumerate()) - before:
            if thread.name == "wdgwars-load":
                thread.join(60)

    made = []
    real_index, real_save = wars.Index, wars.save_cells

    class Index(real_index):
        def __init__(self, *args, **kwargs):
            made.append(threading.current_thread().name)
            super().__init__(*args, **kwargs)
    monkeypatch.setattr(wars, "Index", Index)
    took = []
    for name in ("a", "b", "c"):
        root = kept(name)
        before = set(threading.enumerate())
        t0 = time.perf_counter()
        layer = wars.Wars(root, accounts=lambda: {})
        took.append((time.perf_counter() - t0) * 1000)
        assert len(layer.territory) == len(big) and layer.territory_area == (38.0, -107.0, 42.8, -101.8)
        settled(before)
    print("territory.json kept the old way, 50,000 squares: read at start in %.0f ms" % min(took))
    assert min(took) < 700, took                    # about 170 ms in 0.2.37, here
    assert made == ["wdgwars-load"] * 3, made       # each made in the background as it started
    assert layer.index().tiles is layer.territory and len(made) == 3     # that one, not another made now
    loaded, area_, when, columns = wars.load_cells(root / "wdgwars" / wars.CELLS)
    assert columns is not None                      # written the new way
    assert [plain(t) for t in loaded] == [plain(t) for t in big]
    assert area_ == (38.0, -107.0, 42.8, -101.8) and when == 1000.0

    # An answer comes in before the old territory is written the new way: the answer is what is kept, whichever is
    # written last, the old territory's serial being taken as it was read, before any answer's.
    gate = threading.Event()

    def save_later(*args, **kwargs):
        if threading.current_thread().name == "wdgwars-load":
            gate.wait(30)
        real_save(*args, **kwargs)
    monkeypatch.setattr(wars, "save_cells", save_later)
    root = kept("answer")
    path = root / "wdgwars" / wars.CELLS
    before = set(threading.enumerate())
    layer = wars.Wars(root, accounts=lambda: {})
    read, _columns, serial = layer._loaded
    fresh = [cell(2000, -5262, "Crusade", "#ff4d5e", seen=2000.0)]
    layer._put(fresh, real_index(fresh))
    real_save(path, fresh, (39.9, -105.4, 40.1, -105.1), 2000.0, layer.index())
    gate.set()
    settled(before)
    real_save(path, read, (38.0, -107.0, 42.8, -101.8), 1000.0, real_index(read, None, serial))   # even last
    loaded, area_, when, _columns = wars.load_cells(path)
    assert [plain(t) for t in loaded] == [plain(t) for t in fresh] and when == 2000.0


def member_answer(rows, cols, row0, col0, seed=9):
    """/api/member-territories for rows x cols squares from (row0, col0), as the portal sends it."""
    rnd = random.Random(seed)
    return {"ok": True, "grid_lat": wars.GRID, "grid_lng": wars.GRID,
            "gangs": {"1": {"name": "Technocracy", "color": "#2ad4ff"}, "2": {"name": "Crusade", "color": "#ff4d5e"},
                      "3": {"name": "Night Owls", "color": "#ffb02e"}},
            "cells": [{"lat": round((row0 + r) * wars.GRID, 2), "lng": round((col0 + c) * wars.GRID, 2),
                       "count": rnd.randrange(1, 200), "users": 1, "towers": 0, "gang_id": rnd.randrange(1, 4)}
                      for r in range(rows) for c in range(cols)],
            "solo_cells": [], "gang_hulls": []}


def test_an_answer_is_folded_in_off_the_gui_thread(app, tmp_path, big):
    """Twenty thousand squares come in on top of fifty thousand kept: read, folded in, indexed and written to disk in
    the background; the window only swaps them in (it took a quarter of a second in 0.2.37)."""
    answers = {}

    def ask(method, url, headers, body=None, timeout=15, agent=None):
        if wars.TERRITORY_PATH in url:
            return 200, answers["next"]
        return 200, b'{"ok": true, "rabbits": [], "decay_nearby": []}'
    clock = [5000.0]
    layer = layer_of(tmp_path, big, ask, lambda: clock[0])
    layer.index()
    layer._next_rabbits = layer._next_state = 1e12      # the territory alone
    took = []
    for round_, (row0, view) in enumerate(((2150, (43.0, -106.0, 45.0, -102.0)), (2260, (45.2, -106.0, 47.2, -102.0)))):
        answers["next"] = json.dumps(member_answer(100, 200, row0, -5300, seed=round_)).encode()
        before, first, count = layer.territory, layer.territory[0], len(layer.territory)
        clock[0] += 10
        assert layer.poll(((view[0] + view[2]) / 2, (view[1] + view[3]) / 2), view, 12)
        assert layer.asking                             # the key says it is updating
        end = time.time() + 20
        while time.time() < end:
            with layer._lock:
                if layer._result is not None:
                    break
            time.sleep(0.01)
        layer.timer.stop()
        made = layer._result["merged"][2]
        t0 = time.perf_counter()
        layer._collect()
        took.append((time.perf_counter() - t0) * 1000)
        assert not layer.asking and not layer.territory_failed and layer.note == ""
        assert layer._index is made and layer.index() is made                  # made in the background, not here
        assert layer.territory is not before and len(before) == count and before[0] is first   # never changed
        assert len(layer.territory) == wars.MAX_KEPT                            # the oldest went
        assert sum(1 for t in layer.territory if t["seen"] == int(clock[0])) == 20000
        assert wars.covers(layer.territory_area, wars.area(view)) and layer.territory_when == clock[0]
        saved = wars.load_cells(tmp_path / "wdgwars" / wars.CELLS)            # written in the background too
        assert len(saved[0]) == wars.MAX_KEPT and saved[1] == layer.territory_area and saved[2] == clock[0]
    print("_collect after 20,000 squares with 50,000 kept: %s ms" % ", ".join("%.1f" % t for t in took))
    assert min(took) < 50, took
    # The next start has them all, as they were.
    again = wars.Wars(tmp_path, accounts=lambda: {})
    assert [plain(t) for t in again.territory] == [plain(t) for t in layer.territory]


def test_the_layer_is_drawn_quickly_with_tens_of_thousands_of_squares(app, tmp_path, big):
    """Drawn anew (a pan past the cached margin, a zoom): a few milliseconds where it took about half a second."""
    layer = layer_of(tmp_path, big)
    layer.index()
    took = {}
    for width, height in ((1280, 760), (760, 1280)):
        m = wars_map(app, layer, width, height)
        try:
            for zoom in (14, 13, 12, 9):
                m.zoom = zoom
                m.repaint()
                took[(width, zoom)] = best(lambda: (m._layers.clear(), m.repaint()))
        finally:
            m.hide()
    print("map frame with the layer drawn anew: " + ", ".join(
        "%dpx z%d %.1f ms" % (w, z, t) for (w, z), t in sorted(took.items())))
    assert took[(1280, 12)] < 120 and took[(760, 12)] < 120, took
    assert max(took.values()) < 250, took


def layer_pixels(m):
    """The territory layer alone, as it is laid over the streets, its colours as they are (not premultiplied)."""
    image = QImage(m.width(), m.height(), QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    p = QPainter(image)
    m._layers.clear()
    m._draw_layer(p, "wars", m._draw_wars_tiles, "test")
    p.end()
    return image.convertToFormat(QImage.Format.Format_ARGB32)


def test_squares_are_their_team_colour_with_no_seams_and_nothing_spilt(app, tmp_path):
    """Each square in its team's colour at the one strength, right up to the next: no lighter seam between two
    squares (as smoothing left), no darker line where two overlap, no square laid twice, nothing outside."""
    red, blue = "#ff0000", "#0000ff"
    block = [(r, c) for r in range(2000, 2003) for c in range(-5263, -5260)]     # 3 x 3, its middle empty
    hole = (2001, -5262)
    tiles = [cell(r, c, "Crusade", red) for r, c in block if (r, c) != hole]
    tiles.append(cell(2000, -5263, "Arcanum", blue))        # listed twice: the first holds it, laid once
    tiles.append(cell(2004, -5258, "Arcanum", blue))        # alone
    layer = layer_of(tmp_path, tiles)
    m = wars_map(app, layer, 600, 600, 12, centre=(40.03, -105.23))
    try:
        for zoom, fill in ((12, 95), (13, 72)):            # zoomed in, each square is edged too
            m.zoom = zoom
            image = layer_pixels(m)

            def box(row, col, inset):
                """(left, top, right, bottom): the pixels of a square, inset from its sides."""
                top_left = m.to_screen((row + 1) * wars.GRID, col * wars.GRID)
                bottom_right = m.to_screen(row * wars.GRID, (col + 1) * wars.GRID)
                return (int(math.ceil(top_left.x())) + inset, int(math.ceil(top_left.y())) + inset,
                        int(math.floor(bottom_right.x())) - inset, int(math.floor(bottom_right.y())) - inset)

            def pixels(x0, y0, x1, y1):
                assert 0 <= x0 <= x1 < image.width() and 0 <= y0 <= y1 < image.height(), (x0, y0, x1, y1)
                return [image.pixelColor(x, y) for y in range(y0, y1 + 1) for x in range(x0, x1 + 1)]

            inset = 2 if zoom == 12 else 3              # the edges zoomed in are a pixel or two wide
            for row, col in block:
                inside = pixels(*box(row, col, inset))
                if (row, col) == hole:
                    assert all(c.alpha() == 0 for c in inside), (zoom, "the hole is filled")
                    continue
                assert all(c.alpha() == fill and (c.red(), c.green(), c.blue()) == (255, 0, 0) for c in inside), (
                    zoom, row, col, {c.name(QColor.NameFormat.HexArgb) for c in inside})
            if zoom == 12:
                assert {(c.alpha(), c.red(), c.blue()) for c in pixels(*box(2004, -5258, inset))} == {(fill, 0, 255)}
            # Along the top row, from one side to the other: the one fill all the way (edged where squares meet).
            left, top, _r, bottom = box(2002, -5263, inset)
            _l, _t, right, _b = box(2002, -5261, inset)
            across = pixels(left, (top + bottom) // 2, right, (top + bottom) // 2)
            if zoom == 12:
                assert {c.alpha() for c in across} == {fill}, "a seam, or a square laid twice"
            else:
                assert min(c.alpha() for c in across) == fill and max(c.alpha() for c in across) > 150
                assert all(c.green() == 0 and c.blue() == 0 for c in across)
            # Nothing outside the block.
            left, top, _r, _b = box(2002, -5263, 0)
            _l, _t, right, bottom = box(2000, -5261, 0)
            out = inset + 2
            around = (pixels(left - out, top - out, right + out, top - out) +
                      pixels(left - out, bottom + out, right + out, bottom + out) +
                      pixels(left - out, top, left - out, bottom) + pixels(right + out, top, right + out, bottom))
            assert all(c.alpha() == 0 for c in around), zoom
            if zoom == 13:
                # The block's west side is edged in its colour, on the pixels where the fill begins.
                west = pixels(left - 1, (top + bottom) // 2, left + 1, (top + bottom) // 2)
                assert max(c.alpha() for c in west) > 150 and all(c.green() == 0 for c in west if c.alpha())
    finally:
        m.hide()


def device_layer(m, dpr):
    """The territory layer alone as a screen with dpr device pixels to the pixel shows it: its device pixels, each
    (blue, green, red, alpha), the colours as they are (not premultiplied)."""
    m.devicePixelRatioF = lambda: dpr               # the layer's picture is made at the screen's scale
    try:
        image = QImage(int(m.width() * dpr), int(m.height() * dpr), QImage.Format.Format_ARGB32_Premultiplied)
        image.setDevicePixelRatio(dpr)
        image.fill(Qt.GlobalColor.transparent)
        p = QPainter(image)
        m._layers.clear()
        m._draw_layer(p, "wars", m._draw_wars_tiles, "test")
        p.end()
    finally:
        del m.devicePixelRatioF
    image = image.convertToFormat(QImage.Format.Format_ARGB32)
    bgra = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine() // 4, 4)
    return bgra[:, :image.width()].copy()


def kinds(pixels):
    """What each of a line of device_layer's pixels is: -1 nothing, 0, 1 or 2 a fill mostly red, green or blue, 9
    an edge (over 150 strong)."""
    pixels = pixels.astype(np.int32)
    kind = np.argmax(pixels[:, [2, 1, 0]], axis=1)
    return np.where(pixels[:, 3] == 0, -1, np.where(pixels[:, 3] > 150, 9, kind)).tolist()


def sides_along(line, sides, edged):
    """How far (device pixels) each side along a line of kinds is drawn from where it truly is, sides being
    (where it truly is, the fill before it, the fill after it). The fill before is followed by the fill after on the
    very next pixel, or zoomed in by an edge two pixels wide and then the fill after: the side is where the change
    is, or the middle of the edge. inf: something else is there."""
    out = []
    for at, before, after in sides:
        if not 12 < at < len(line) - 12:
            continue
        near = line[int(at) - 10:int(at) + 11]
        last = max((i for i, k in enumerate(near) if k == before), default=None)
        first = min((i for i, k in enumerate(near) if k == after and (last is None or i > last)), default=None)
        if last is None or first is None:
            out.append(math.inf)
            continue
        between = near[last + 1:first]
        if list(between) != ([9, 9] if edged else []):
            out.append(math.inf)
            continue
        out.append(abs(int(at) - 10 + (last + 1 + first) / 2.0 - at) if edged else abs(int(at) - 10 + first - at))
    return out


def test_each_side_is_where_its_square_is_on_any_screen(app, tmp_path):
    """Every side of every square across a wide map and down it, fill and edge, on the device pixel nearest where the
    square truly begins: on an ordinary screen and on high-resolution ones (1.5 and 2 device pixels to the pixel),
    zoomed out where squares are only filled and zoomed in where they are edged too. Left to Qt to stretch, the fills
    slid off their edges and off the squares, by up to 6 device pixels across a wide map. Squares are red, green and
    blue in turn, so that every side is a change of colour."""
    teams = (("Crusade", "#ff0000"), ("Night Owls", "#00ff00"), ("Technocracy", "#0000ff"))
    g = wars.GRID
    layer = layer_of(tmp_path, [])
    # Zoomed right in, a side near each end of the map and one across it.
    m = wars_map(app, layer, 1280, 760, 12, centre=(40.016, -105.2524))
    worst = {}
    try:
        for zoom in (11, 12.5, 13, 14.5, 15, 16):
            m.zoom = zoom
            s, w, n, e = m.geo_bounds()
            layer.territory = [cell(row, col, *teams[(row + col) % 3])
                               for row in range(math.floor(s / g) - 2, math.floor(n / g) + 3)
                               for col in range(math.floor(w / g) - 2, math.floor(e / g) + 3)]
            mid_lat, mid_lon = m.to_latlon(QPointF(m.width() / 2, m.height() / 2))
            row, col = math.floor(mid_lat / g), math.floor(mid_lon / g)
            # Across the middle of the row of squares in the map's middle, and down the middle of its column.
            y = (max(m.to_screen((row + 1) * g, mid_lon).y(), 0.0) + min(m.to_screen(row * g, mid_lon).y(),
                                                                         m.height())) / 2
            x = (max(m.to_screen(mid_lat, col * g).x(), 0.0) + min(m.to_screen(mid_lat, (col + 1) * g).x(),
                                                                   m.width())) / 2
            for dpr in (1.0, 1.5, 2.0):
                pixels = device_layer(m, dpr)
                across = [(m.to_screen(mid_lat, c * g).x() * dpr, (row + c - 1) % 3, (row + c) % 3)
                          for c in range(math.floor(w / g) - 1, math.floor(e / g) + 2)]
                down = [(m.to_screen((r + 1) * g, mid_lon).y() * dpr, (r + 1 + col) % 3, (r + col) % 3)
                        for r in range(math.floor(n / g) + 1, math.floor(s / g) - 2, -1)]
                off_across = sides_along(kinds(pixels[int(y * dpr)]), across, zoom >= 13)
                off_down = sides_along(kinds(pixels[:, int(x * dpr)]), down, zoom >= 13)
                assert len(off_across) >= 2 and len(off_down) >= 1, (zoom, dpr)
                worst[(zoom, dpr)] = max(off_across + off_down)
    finally:
        m.hide()
    print("sides, device pixels from where they are at most: " + ", ".join(
        "z%g x%g %.2f" % (z, d, v) for (z, d), v in sorted(worst.items())))
    assert max(worst.values()) <= 0.6, worst


def test_far_out_a_pixel_is_the_squares_under_it_mixed(app, tmp_path):
    """Zoomed far out, where a square is under a pixel and a pixel's worth of squares is laid down as one, it is their
    colours mixed by how many of each it covers, as strong as the share of it held: as they blended when drawn one by
    one, not all in the colour of one of them."""
    red, blue = ("Crusade", "#ff0000"), ("Arcanum", "#0000ff")
    rows = range(1990, 2050)
    checks = [cell(r, c, *(red if (r + c) % 2 else blue)) for r in rows for c in range(-5300, -5240)]
    stripes = [cell(r, c, *red) for r in rows if r % 2 == 0 for c in range(-5220, -5160)]   # every other row
    layer = layer_of(tmp_path, checks + stripes)
    m = wars_map(app, layer, 400, 300, 6, centre=(40.4, -104.6))
    try:
        image = layer_pixels(m)
        g = wars.GRID

        def inside(col0, col1):
            """The pixels well inside the squares from column col0 to col1, all rows."""
            top_left = m.to_screen((rows[-1] + 1) * g, col0 * g)
            bottom_right = m.to_screen(rows[0] * g, col1 * g)
            return [image.pixelColor(x, y) for y in range(int(top_left.y()) + 3, int(bottom_right.y()) - 3)
                    for x in range(int(top_left.x()) + 3, int(bottom_right.x()) - 3)]

        mixed = inside(-5300, -5240)
        assert len(mixed) > 1000
        assert all(c.alpha() == 95 and abs(c.red() - c.blue()) <= 3 and c.red() > 100 and c.green() == 0
                   for c in mixed), {c.name(QColor.NameFormat.HexArgb) for c in mixed}
        half = inside(-5220, -5160)
        assert len(half) > 1000
        assert all(45 <= c.alpha() <= 50 and c.red() > 240 and c.blue() < 10 for c in half), \
            {c.name(QColor.NameFormat.HexArgb) for c in half}
    finally:
        m.hide()


def test_nothing_is_asked_while_the_map_moves_and_once_when_it_rests(app, tmp_path):
    asked = []
    demo = wars.demo_ask()

    def ask(method, url, headers, body=None, timeout=15, agent=None):
        if wars.TERRITORY_PATH in url:
            asked.append(url)
        return demo(method, url, headers, body, timeout, agent)
    clock = [10000.0]
    layer = wars.Wars(tmp_path, accounts=lambda: {"wdgwars_key": "k"}, ask=ask, clock=lambda: clock[0])
    m = wars_map(app, layer, 720, 720, 13, centre=(40.015, -105.27))

    def page_tick():
        """What the Wardrive and Plan pages do every second."""
        clock[0] += 1.0
        layer.poll(m.center, m.geo_bounds(), m.zoom, moving=m.moving())
        run_until(app, layer)

    try:
        page_tick()
        assert len(asked) == 1                          # a still map is asked about at once
        # A finger drags the map across town: nothing is asked on the way, however long it takes.
        m.touch({0: QPointF(360, 360)})
        for step in range(1, 25):
            m.touch({0: QPointF(360 - 60 * step, 360 + 20 * step)})
            assert m.moving()
            page_tick()
        m.touch({})
        page_tick()                                     # just let go: it may still be on its way
        assert len(asked) == 1 and m.moving()
        assert not wars.covers(layer.territory_area, wars.area(m.geo_bounds()))
        settle(app, tilemap.STILL_S + 0.15)
        assert not m.moving()
        page_tick()
        assert len(asked) == 2                          # at rest: what it shows now, asked once
        assert wars.covers(layer.territory_area, wars.area(m.geo_bounds()))
        for _ in range(3):
            page_tick()
        assert len(asked) == 2
        # A mouse drag, the wheel and the zoom buttons move it too.
        m.mousePressEvent(mouse(QEvent.Type.MouseButtonPress, QPointF(300, 300)))
        m.mouseMoveEvent(mouse(QEvent.Type.MouseMove, QPointF(200, 250)))
        assert m.moving()
        m.mouseReleaseEvent(mouse(QEvent.Type.MouseButtonRelease, QPointF(200, 250)))
        settle(app, tilemap.STILL_S + 0.15)
        assert not m.moving()
        m.zoom_by(-1)
        assert m.moving()
        clock[0] += wars.TERRITORY_EVERY                # due again by the clock: still not while it moves
        page_tick()
        assert len(asked) == 2
        settle(app, tilemap.STILL_S + 0.3)
        assert not m.moving()
        page_tick()
        assert len(asked) == 3
        # Following the GPS is not moving it: the map glides with you all the time you drive.
        m.follow(True)
        m.set_position(40.2, -105.0)
        assert not m.moving()
    finally:
        m.hide()


def mouse(kind, at):
    button = Qt.MouseButton.LeftButton
    buttons = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseButtonRelease else button
    return QMouseEvent(kind, at, at, button, buttons, Qt.KeyboardModifier.NoModifier)


def test_the_wardrive_page_asks_once_a_pan_ends(app, tmp_path):
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    ctl.prefs.set("wars_layer", True)
    from qmdesk.window import MainWindow
    w = MainWindow(ctl, splash=False)
    w.resize(960, 600)
    w.show()
    try:
        page = w.pages["Wardrive"]
        layer = page.wars
        run_until(app, layer)
        settle(app, 0.2)
        run_until(app, layer)
        asked = []
        demo = layer._ask

        def ask(method, url, *args, **kwargs):
            if wars.TERRITORY_PATH in url:
                asked.append(url)
            return demo(method, url, *args, **kwargs)
        layer._ask = ask
        clock = [time.time()]
        layer.clock = lambda: clock[0]
        page.map.follow(False)
        page.map.touch({0: QPointF(400, 300)})
        for step in range(1, 12):
            page.map.touch({0: QPointF(400 - 70 * step, 300)})
            clock[0] += 5
            page._wars_poll()
            run_until(app, layer)
        page.map.touch({})
        assert asked == []                              # not while the finger was on it
        # Rested, with room to spare: on Windows time.monotonic() steps every ~16 ms, so the clock may not have moved
        # since, and now - (then - STILL_S) can round to just under STILL_S.
        page.map._moved_at -= tilemap.STILL_S + 0.1
        clock[0] += 5
        page._wars_poll()
        run_until(app, layer)
        assert len(asked) == 1
        assert wars.covers(layer.territory_area, wars.area(page.map.geo_bounds()))
    finally:
        w.close()
        ctl.close()


@pytest.mark.linux_fonts
def test_the_key_says_loading_updating_or_how_old_and_fits_a_small_screen(app, tmp_path):
    two_pm = time.mktime((2026, 12, 2, 14, 5, 0, 0, 0, -1))
    clock = [two_pm]
    layer = wars.Wars(tmp_path, accounts=lambda: {"wdgwars_key": "k"}, ask=wars.demo_ask(), clock=lambda: clock[0])
    view = (39.99, -105.3, 40.04, -105.22)
    # Nothing heard yet: loading, whether or not the question is out yet.
    assert layer.key_words(True, view) == (wars.LOADING, False) and wars.LOADING.endswith("…")
    assert "loading squares…" in layer.words() and "asking" not in layer.words()
    layer.asking = True
    assert layer.key_words(True, view) == (wars.LOADING, False)
    layer.asking = False
    # An answer: the squares, and nothing more to say while they are fresh.
    asked = wars.area((39.9, -105.4, 40.1, -105.1))
    status, found, _shape = wars.fetch_territories("k", asked, layer._ask)
    layer._merge(found["tiles"], asked, True, clock[0])
    layer.territory_area, layer.territory_when = asked, clock[0]
    seen = layer.index().latest(view)
    assert seen == int(two_pm) and layer.key_words(False, view, seen) == ("", False)
    assert layer.key_words(True, view) == ("No WDGWars squares here", False)
    assert layer.key_words(True, (45.0, -100.0, 45.1, -99.9)) == (wars.LOADING, False)    # not asked about yet
    # Zoomed out wider than MAX_SPAN only the ground around you is asked about: there is nothing more to wait for.
    assert layer.key_words(True, (0.0, 0.0, 40.0, 50.0)) == ("No WDGWars squares here", False)
    # Asked again: updating.
    layer.asking = True
    assert layer.key_words(False, view, seen) == ("updating…", False) and "updating…" in layer.words()
    layer.asking = False
    # An hour on with no new answer: how old they are.
    clock[0] += 3600
    assert layer.key_words(False, view, seen) == ("as of 14:05", False)
    assert "territory as of 14:05" in layer.words()
    # A fresh answer about somewhere else leaves the squares here as old as they are.
    elsewhere = wars.area((41.0, -104.0, 41.1, -103.9))
    _status, found, _shape = wars.fetch_territories("k", elsewhere, layer._ask)
    layer._merge(found["tiles"], elsewhere, True, clock[0])
    layer.territory_area, layer.territory_when = elsewhere, clock[0]
    assert layer.as_of() == "" and layer.key_words(False, view, layer.index().latest(view)) == ("as of 14:05", False)
    both = (39.99, -105.3, 41.1, -103.9)                # a view with fresh squares in it is as fresh as they are
    assert layer.key_words(False, both, layer.index().latest(both)) == ("", False)
    # The last question came to nothing: said in amber.
    layer.territory_failed, layer.note = True, "offline"
    assert layer.key_words(False, view, seen) == ("as of 14:05", True)
    assert layer.key_words(True, (45.0, -100.0, 45.1, -99.9)) == ("WDGWars offline", True)
    layer.note = "busy"
    assert layer.key_words(True, (45.0, -100.0, 45.1, -99.9)) == ("WDGWars busy", True)
    clock[0] += 86400
    assert layer.key_words(False, view, seen) == ("as of 02 Dec", True)
    assert "territory as of 02 Dec 15:05" in layer.words()         # the tooltip: the last answer, anywhere
    layer.note = "no key"
    assert layer.key_words(True, view) == ("WDGWars: no API key", True)
    layer.note, layer.territory_note = "", "refused"
    assert layer.key_words(True, view) == ("WDGWars refused the key", True)
    layer.territory_note = "no route"
    assert layer.key_words(True, view) == ("No WDGWars territory feed", True)
    layer.territory_note, layer.territory_failed = "", False
    clock[0] = two_pm + 3600

    # On the map: in the bottom left corner, leaving the scale and the credit their room, on a portrait map about
    # 760 wide and the HackberryPi's 720 square; on a narrower one the key goes over the credit, all of it shown.
    layer.me = {"team": "Technocracy"}
    states = [("fresh", lambda: None), ("updating", lambda: setattr(layer, "asking", True)),
              ("old", lambda: setattr(layer, "territory_failed", True)),
              ("refused", lambda: setattr(layer, "territory_note", "refused")),
              ("loading", lambda: setattr(layer, "territory_when", 0.0))]
    for width, height in ((760, 1000), (720, 720), (600, 600), (480, 640)):
        m = wars_map(app, layer, width, height, 12, centre=(40.015, -105.27))
        try:
            for name, setup in states:
                layer.asking, layer.territory_failed, layer.territory_note = False, False, ""
                layer.territory_when = two_pm
                setup()
                if name in ("refused", "loading"):
                    m.center = (45.0, -100.0)               # nothing held on screen
                else:
                    m.center = (40.015, -105.27)
                m.repaint()
                rect = m.wars_key_rect
                assert rect is not None, (width, name)
                assert rect.left() >= 0 and rect.right() <= width - 8, (width, name, rect)
                if width - 16 - 360 >= 320:
                    assert rect.right() <= width - 360, (width, name, rect)     # beside the scale and the credit
            m.show_wars = False
            m.repaint()
            assert m.wars_key_rect is None
            m.show_wars = True
        finally:
            m.hide()


def test_the_key_keeps_clear_of_the_wardrive_maps_own_controls(app, tmp_path):
    """On the Wardrive page the key never lies under the map's own controls (the Follow me pill while the map is off
    you, the readout, the zoom buttons) at every size the window is tried at turned each way, with five teams in it
    or a few words: just above them where it fits, beside them on a short map. The pill came down over it on the
    HackberryPi's 720 square screen."""
    from test_rotation import SIZES
    from qmdesk import theme
    from qmdesk.window import MainWindow
    app.setStyleSheet(theme.STYLE)                  # with the app's own padding and fonts, as people see it
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    ctl.prefs.set("wars_layer", True)
    w = MainWindow(ctl, splash=False)
    w.show()
    page = w.pages["Wardrive"]
    layer = page.wars
    teams = TEAMS[:3] + (("Arcanum", "#b07cff"), ("Free Radicals", "#4dff88"))
    drawn = {}
    try:
        w.open_page("Wardrive")
        page.toggle()                               # driving: the radios' bars lie over the map too
        for _ in range(3):
            ctl.tick()
            w.refresh()
            settle(app, 0.05)
        for size in dict.fromkeys(SIZES):
            w.resize(*size)
            settle(app, 0.1)
            m = page.map
            m.follow(False)                         # moved off you
            w.refresh()
            settle(app, 0.05)
            assert page.b_back.isVisible(), size
            lat, lon = m.center
            row, col = math.floor(lat / wars.GRID), math.floor(lon / wars.GRID)
            for teams_on_it in (True, False):
                if teams_on_it:
                    layer._put([cell(r, c, *teams[(r // 3 + c // 3) % len(teams)])
                                for r in range(row - 15, row + 15) for c in range(col - 25, col + 25)], None)
                    layer.territory_area, layer.territory_when = (lat - 1, lon - 1, lat + 1, lon + 1), time.time()
                else:
                    layer._put([], None)            # "Loading WDGWars squares…"
                    layer.territory_area, layer.territory_when = None, 0.0
                m.repaint()
                key = m.wars_key_rect
                controls = {(c.text() if callable(getattr(c, "text", None)) else type(c).__name__): QRectF(c.geometry())
                            for c in m.children() if isinstance(c, QWidget) and c.isVisibleTo(m)}
                under = [name for name, rect in controls.items() if key is not None and key.intersects(rect)]
                assert not under, (size, teams_on_it, key, under)
                drawn[(size, teams_on_it)] = key is not None and (key.width() > 120 if teams_on_it else True)
        print("key drawn: " + ", ".join("%dx%d%s %s" % (size[0], size[1], " with teams" if t else "",
                                                        "yes" if d else "no") for (size, t), d in drawn.items()))
        # Drawn, and with its teams, wherever there is room: at every size but the shortest and narrowest map (the
        # 480 x 800 window's), where with five teams it waits for the pill to go.
        assert all(d for (size, t), d in drawn.items() if size != (480, 800)), drawn
        assert drawn[((480, 800), False)], drawn
    finally:
        ctl.stop_wardrive()
        w.close()
        ctl.close()
        app.setStyleSheet("")
