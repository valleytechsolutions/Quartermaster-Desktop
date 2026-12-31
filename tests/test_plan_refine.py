"""The Plan page made for taking whole WDGWars territories: a team's ground picked in one tap (Territory), what each
square holds and takes to drive, the list of turns, what was driven kept beside the plan file, "Plan the rest", and
the Wardrive banner's offer to drive the streets missed at the end of a plan."""

import gzip
import json
import os
import time
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from quartermaster import config

from mapfixture import make_town, town_tile
from qmdesk import offline, plans, roads
from qmdesk.core import Controller, distance_m
from qmdesk.guidance import Plan, spoken_distance
from qmdesk.roads import Area, Coverage, RoadNetwork, square_corner, square_key

HOME = (39.9612, -82.9988)
SIZES = ((720, 720), (720, 684), (600, 960), (960, 600), (1280, 800), (480, 800), (800, 480), (800, 1280))


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(scope="module")
def town(tmp_path_factory):
    folder = tmp_path_factory.mktemp("maps")
    make_town(folder / "Town.pmtiles", offline.area_around(*HOME, 7), maxzoom=15)
    return offline.Library(folder)


def run(app, seconds, ctl=None):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.02)
        if ctl is not None:
            ctl._ticked = 0.0
            ctl.tick()


def wait_plan(app, page, seconds=20):
    end = time.time() + seconds
    while time.time() < end:
        run(app, 0.05)
        if not page.pending and not page._soon.isActive():
            return
    raise AssertionError("no plan")


def open_window(tmp_path, size=(960, 600)):
    from qmdesk.window import MainWindow
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    w = MainWindow(ctl, splash=False)
    w.resize(*size)
    w.show()
    return ctl, w


def shut(w, ctl):
    """Closes the window without its "Quit while wardriving?" question, which nobody would answer here."""
    ctl.stop_wardrive(upload=False)
    w.close()
    ctl.close()


def middle(key):
    s, w, n, e = roads.square_box(key)
    return (s + n) / 2, (w + e) / 2


def block(team, rows, cols, tiles=None, **more):
    tiles = {} if tiles is None else tiles
    for r in rows:
        for c in cols:
            tiles[(r, c)] = dict(team=team, **more)
    return tiles


class Ground:
    """Stands in for the WDGWars layer: who holds which square, all of it asked about already."""

    def __init__(self, tiles, mine=""):
        self.tiles, self.me = tiles, {"team": mine}
        self.territory_when, self.territory_area = 1.0, (-89.0, -179.0, 89.0, 179.0)

    def tile_at(self, lat, lon):
        return self.tiles.get(square_key(lat, lon))


def far_from(points, line, metres):
    """The points farther than metres from the line."""
    dense = plans.densify(line, step=5.0)
    cell = (0.0006, 0.0008)
    grid = {}
    for p in dense:
        grid.setdefault((int(p[0] // cell[0]), int(p[1] // cell[1])), []).append(p)
    out = []
    for p in points:
        cy, cx = int(p[0] // cell[0]), int(p[1] // cell[1])
        if not any(distance_m(p, q) <= metres for dy in (-1, 0, 1) for dx in (-1, 0, 1)
                   for q in grid.get((cy + dy, cx + dx), ())):
            out.append(p)
    return out


def steps_of(graph, points):
    """The street pieces a planned line drives, as (from, to) node pairs; asserts the line never jumps."""
    ids = [graph.nearest(*p, within=1.0) for p in points]
    assert None not in ids
    for u, v in zip(ids, ids[1:]):
        assert v in graph.adj[u], "the drive jumps between two points that are not on one street"
    return list(zip(ids, ids[1:]))


def cover_plan(net, squares, name="Plan"):
    points, names, junctions, facts = net.cover(Area(squares), start=HOME, finish="start")
    plan = Plan(points, names, junctions, (), name)
    return {"ok": True, "points": points, "names": names, "junctions": junctions, "stops": [], "facts": facts,
            "plan": plan, "kind": "cover"}


# A team's ground in one tap
def test_flood_takes_a_teams_joined_ground_nearest_first():
    k = (100, 200)
    ground = block("Crusade", range(98, 103), range(198, 203))         # 5 x 5 around k
    ground[(100, 206)] = {"team": "Crusade"}                            # theirs, but apart
    ground[(103, 203)] = {"team": "Crusade"}                            # touching at a corner only
    ground[(103, 200)] = {"team": "Arcanum"}                            # beside it, another team's
    order, team = plans.flood(ground.get, k)
    assert team == "Crusade" and order[0] == k and len(order) == 25 and len(set(order)) == 25
    assert (100, 206) not in order and (103, 203) not in order and (103, 200) not in order
    steps = [abs(r - k[0]) + abs(c - k[1]) for r, c in order]
    assert steps == sorted(steps)                                       # nearest first, in steps across the grid
    assert plans.flood(ground.get, k, most=7)[0] == order[:7]
    assert plans.flood(ground.get, (0, 0)) == ([], "")                  # a free square: no one's ground
    # The picked squares joined to one, side by side: what a tap on a picked square takes out.
    picked = [(1, 1), (1, 2), (5, 5), (1, 3), (2, 3)]
    assert plans.connected(picked, (1, 2)) == [(1, 1), (1, 2), (1, 3), (2, 3)]
    assert plans.connected(picked, (5, 5)) == [(5, 5)] and plans.connected(picked, (9, 9)) == []


def test_territory_mode_picks_and_drops_a_teams_ground(app, tmp_path):
    ctl, w = open_window(tmp_path)
    try:
        w.open_page("Plan")
        page = w.pages["Plan"]
        page.planner.net = RoadNetwork(offline.Library(tmp_path / "no-maps"), online=None)
        k = square_key(*HOME)
        tiles = block("Crusade", range(k[0] - 1, k[0] + 2), range(k[1] - 1, k[1] + 2))     # 9 around k
        tiles[(k[0], k[1] + 3)] = {"team": "Crusade"}                                     # apart
        tiles[(k[0] - 2, k[1])] = {"team": "Arcanum"}
        big = block("Night Owls", range(k[0] + 10, k[0] + 18), range(k[1], k[1] + 8))     # 64 ...
        for key in ((k[0] + 17, k[1] + 7), (k[0] + 17, k[1] + 6), (k[0] + 16, k[1] + 7)):
            del big[key]                                                                   # ... 61
        tiles.update(big)
        layer = page.wars
        ground = Ground(tiles, mine="Arcanum")
        layer.held, layer.tile_at, layer.poll = tiles.get, ground.tile_at, lambda *a, **kw: False
        layer.has_key = lambda: True
        layer.territory_when, layer.territory_area, layer.me = ground.territory_when, ground.territory_area, ground.me
        said = []
        page._toast = lambda text, color=None, seconds=3.5: said.append(text)
        assert not page.map.show_wars
        page.modes["territory"].click()
        # A team's ground is picked off the WDGWars layer: it comes on with the mode.
        assert page.mode == "territory" and page.map.show_wars and ctl.prefs["wars_layer"] is True
        assert page.hint.text() == "Tap a team's square for all its ground"
        page._tap(*middle(k))
        assert said[-1] == "Picked 9 Crusade squares"
        assert page.squares[0] == k and len(page.squares) == 9 and (k[0], k[1] + 3) not in page.squares
        assert (k[0] - 2, k[1]) not in page.squares and len(page.map.squares) == 9
        # Its holder on each square while it is planned.
        assert all(sq["label"].startswith("Crusade") for sq in page.map.squares)
        # A free square: nothing to pick. Nor before the territory there is known.
        page._tap(*middle((k[0] + 5, k[1] - 5)))
        assert said[-1] == "No team holds this square" and len(page.squares) == 9
        layer.territory_area = None
        page._tap(*middle((k[0] + 5, k[1] - 5)))
        assert "still loading" in said[-1] and len(page.squares) == 9
        layer.territory_area = ground.territory_area
        # A tap on a picked square takes its whole group out.
        page._tap(*middle((k[0] + 1, k[1] + 1)))
        assert said[-1] == "Took out 9 squares" and page.squares == []
        # More ground than one plan holds: the nearest of it, as many as fit.
        first = (k[0] + 10, k[1])
        page._tap(*middle(first))
        assert len(page.squares) == roads.MAX_SQUARES and page.squares[0] == first
        assert said[-1] == "Picked the 25 nearest of 61 Night Owls squares (the most one plan holds)"
        steps = lambda key: abs(key[0] - first[0]) + abs(key[1] - first[1])
        left = set(big) - set(page.squares)
        assert max(map(steps, page.squares)) <= min(map(steps, left))
        # Full: nothing more fits.
        page._tap(*middle(k))
        assert said[-1] == "At most 25 squares in one plan" and len(page.squares) == 25
        page._clear()
        # Your own team's ground, and no API key.
        page._tap(*middle((k[0] - 2, k[1])))
        assert said[-1] == "Picked 1 of your team's squares"
        page._clear()
        layer.has_key = lambda: False
        page._tap(*middle(k))
        assert "Settings > API Keys" in said[-1] and page.squares == []
        wait_plan(app, page)
        page.map.grab()
    finally:
        shut(w, ctl)


# What each square holds and takes to drive
def test_each_squares_street_adds_up_to_the_plan(tmp_path, town):
    net = RoadNetwork(town, online=None)
    k = square_key(*HOME)
    squares = [k, (k[0], k[1] + 1)]
    result = cover_plan(net, squares)
    facts = result["facts"]
    per = facts["per_square"]
    assert set(per) == set(squares) and all(m > 1000 for m in per.values())
    assert sum(per.values()) == pytest.approx(facts["street_m"], abs=1.0)
    # Kept in the plan file square by square, in the order of its squares, and read back.
    extra = plans.plan_extra(result, squares[::-1], "start", HOME)
    assert extra["square_m"] == [round(per[squares[1]]), round(per[squares[0]])]
    assert extra["length_m"] == round(result["plan"].length) and extra["kind"] == "cover"
    path = plans.save_plan(tmp_path, "Two", result["points"], result["plan"], extra)
    full = plans.load_plan_full(path)
    assert full["squares"] == squares[::-1] and full["per_square"] == {key: round(m) for key, m in per.items()}
    # A square's label on the Plan page: who holds it over its street and the time that takes.
    a, b, c = k, (k[0], k[1] + 1), (k[0] + 1, k[1])
    layer = Ground({a: {"team": "Crusade", "aps": 120}, b: {"team": "Arcanum"}}, mine="Arcanum")
    labels = [sq["label"] for sq in plans.square_overlays([a, b, c], None, (), layer, {a: 6100, b: 2000})]
    assert labels == ["Crusade · 120 nets\n6.1 km · 15 min", "Yours\n2.0 km · 5 min", "Free"]
    assert plans.square_overlays([a], None, (), None, {a: 6100}, miles=True)[0]["label"] == "3.8 mi · 15 min"
    assert plans.square_overlays([a], {a: 0.37}, (), None, {a: 6100})[0]["label"] == "6.1 km · 15 min · 37%"
    assert plans.square_overlays([a], {a: 0.37})[0]["label"] == "37%"            # on the Wardrive map
    layer.territory_area = None                     # not asked about yet: no "Free" said for it
    assert plans.square_overlays([c], None, (), layer)[0]["label"] == ""


def test_two_line_square_labels_are_drawn(app):
    from PySide6.QtGui import QFont, QFontMetrics
    from qmdesk import theme
    from qmdesk.tilemap import TileMap
    k = square_key(*HOME)
    m = TileMap()
    m.resize(500, 400)
    m.follow(False)
    m.center, m.zoom = middle(k), 14

    def drawn(label):
        m.squares = [{"box": roads.square_box(k), "color": "#2ad4ff", "fill": 0, "width": 2.0, "label": label}]
        m.update()
        return m.grab().toImage()
    one, two = drawn("Crusade · 120 nets"), drawn("Crusade · 120 nets\n6.1 km · 15 min")
    s, w, n, e = roads.square_box(k)
    corner = m.to_screen(n, w)
    line = QFontMetrics(theme.ui_font(9, QFont.Weight.Bold)).height()
    # Beside the second line, where a one-line label ends: the label's dark box only when it has two lines.
    at = (int(corner.x() + 7), int(corner.y() + 7 + line * 1.5))
    assert two.pixelColor(*at) != one.pixelColor(*at)
    assert two.pixelColor(*at).lightness() <= one.pixelColor(*at).lightness()


def test_street_tiles_read_only_their_street_layers(monkeypatch):
    seen = []
    real = roads.decode

    def spy(data, only=None):
        seen.append(only)
        return real(data, only)
    monkeypatch.setattr(roads, "decode", spy)
    lines = roads.tile_lines(gzip.decompress(town_tile(15, 9000, 12000)), 15, 9000, 12000)
    assert lines and {name for _cls, name, _o, _pts in lines} >= {"Main Street", "Elm 512"}
    assert seen == [roads.ROAD_LAYERS] and set(roads.ROAD_LAYERS) == {"roads", "transportation"}


# The rest of a plan
def test_the_rest_of_a_plan_drives_only_the_streets_left_and_links_them(town):
    net = RoadNetwork(town, online=None)
    k = square_key(*HOME)
    area = Area([k])
    whole = cover_plan(net, [k])
    points = whole["points"]
    prog = plans.Progress(points, [k])
    prog.feed([(lat, lon, 0) for lat, lon in plans.densify(points[:int(len(points) * 0.45)])])
    todo = prog.todo()
    share = prog.share()
    assert 0.2 < share < 0.9 and todo and prog.missed_m() > 1000
    started = time.monotonic()
    rest, _names, _j, facts = net.cover(area, start=HOME, finish="start", todo=todo)
    assert time.monotonic() - started < 10
    assert facts["street_m"] < whole["facts"]["street_m"] * (1 - share / 2)
    assert facts["streets"] < whole["facts"]["streets"]
    # Every street still to drive is on it, and it is one drive along the streets, back where it began.
    assert far_from(todo, rest, 45.0) == []
    steps_of(net.graph, rest)
    assert distance_m(rest[0], rest[-1]) < 1.0
    # Only streets with a point still to drive near them are required; driven ones only link them.
    with net.graph.lock:
        tour = Coverage(net.graph, area, HOME, None, "start", todo)
        tour.plan()
    required = [e for e in tour.edges if e.required]
    driven = [e for e in tour.edges if e.inside / max(e.metres, 1.0) >= roads.INSIDE_SHARE and not e.required]
    assert required and driven and sum(e.metres for e in required) == pytest.approx(facts["street_m"], abs=1.0)
    lats, lons = np.array([p[0] for p in todo]), np.array([p[1] for p in todo])

    def near_todo(e):
        line = [net.graph.nodes[i] for i in e.ids]
        pad = 0.0006
        box = ((lats > min(p[0] for p in line) - pad) & (lats < max(p[0] for p in line) + pad) &
               (lons > min(p[1] for p in line) - pad) & (lons < max(p[1] for p in line) + pad))
        return any(roads._project(todo[j], a, b)[2] <= roads.TODO_NEAR_M for j in np.flatnonzero(box)
                   for a, b in zip(line, line[1:]))
    assert all(near_todo(e) for e in required)
    assert not any(near_todo(e) for e in driven)            # streets driven already: only to get between
    # Nothing left: nothing to plan.
    assert net.cover(area, start=HOME, todo=[])[3] == "Every street of the plan is driven already."


# What was driven, kept beside the plan
def test_progress_is_kept_beside_the_plan(tmp_path):
    a, b = HOME, (HOME[0], HOME[1] + 0.01)
    c = (HOME[0] + 0.008, HOME[1] + 0.01)
    k = square_key(*a)
    extra = {"squares": [list(square_corner(k))], "kind": "cover"}
    path = plans.save_plan(tmp_path, "Loop", [a, b, c], None, extra)
    full = plans.load_plan_full(path)
    prog = plans.load_progress(path, full)
    assert prog.file == tmp_path / "plans" / "Loop.progress.json" and prog.share() == 0.0
    assert not prog.file.exists() and not prog.save(now=50.0)          # nothing driven: nothing written
    route = [(lat, lon, 0) for lat, lon in plans.densify([a, b])]
    prog.feed(route)
    share = prog.share()
    assert 0.3 < share < 0.8 and prog.dirty
    assert prog.save(now=100.0) and prog.file.exists() and not prog.dirty      # the first change at once
    route += [(lat, lon, 0) for lat, lon in plans.densify([b, c])[1:5]]
    prog.feed(route)
    assert prog.dirty and not prog.save(now=110.0)                     # then at most every half minute
    assert prog.save(now=131.0) and prog.share() > share
    kept = json.loads(prog.file.read_text())
    assert kept["points"] == 3 and kept["share"] == round(prog.share(), 4) and kept["done"] == prog.runs()
    assert "done" not in json.loads(path.read_text())["properties"]    # never in the plan file itself
    # Read back, as after a restart.
    again = plans.load_progress(path, plans.load_plan_full(path))
    assert again.done == prog.done and again.share() == pytest.approx(prog.share())
    assert again.by_square() == prog.by_square() and again.missed_m() == pytest.approx(prog.missed_m())
    # The plan saved again over other streets: what was driven was of the old ones, so it starts afresh.
    plans.save_plan(tmp_path, "Loop", [a, b, (c[0] + 0.002, c[1])], None, extra)
    fresh = plans.load_progress(path, plans.load_plan_full(path))
    assert fresh.share() == 0.0 and not fresh.done
    # A damaged file is no progress, never a crash.
    prog.file.write_text("{not json")
    assert plans.load_progress(path, plans.load_plan_full(path)).share() == 0.0
    # Nor is a plan with a point that is no place: the rest of it still counts.
    nowhere = [a, (float("nan"), b[1]), b, (c[0], float("inf"))]
    assert plans.Progress(nowhere).samples == plans.Progress([a, b]).samples
    assert plans.fingerprint(nowhere) == plans.fingerprint(list(nowhere))


def test_a_long_drive_fed_at_once_counts_the_same_streets(town):
    """A plan chosen part way through a long drive is fed the whole drive in one go, all at once with numpy, and
    must count just what feeding it a few points at a time during the drive counts."""
    a, b = HOME, (HOME[0], HOME[1] + 0.0117)            # about 1 km
    line = plans.Progress([a, b])
    assert len(line.samples) == int(distance_m(a, b) // 20) + 1
    assert sum(line.weight) == pytest.approx(distance_m(a, b))
    there_and_back = plans.Progress([a, b, a])          # the same street twice is one street to drive
    assert len(there_and_back.samples) == len(line.samples)
    assert all(type(p) is tuple for p in there_and_back.samples)
    net = RoadNetwork(town, online=None)
    k = square_key(*HOME)
    squares = [k, (k[0], k[1] + 1)]
    points = net.cover(Area(squares), start=HOME, finish="start")[0]
    dense = plans.densify(points[:len(points) // 2])
    # Driven a few metres either side of the plan, then off away from it
    route = [(lat + 0.00008 * (i % 5 - 2), lon - 0.0001 * (i % 3 - 1), 0) for i, (lat, lon) in enumerate(dense)]
    route += [(route[-1][0] + 0.0002 * i, route[-1][1], 0) for i in range(1, 300)]
    assert len(route) > 3 * plans.BULK
    bit_by_bit = plans.Progress(points, squares)
    growing = []
    for r in route:
        growing.append(r)
        if len(growing) % 4 == 0:
            bit_by_bit.feed(growing)
    bit_by_bit.feed(growing)
    at_once = plans.Progress(points, squares)
    at_once.feed(list(route))
    assert at_once.done == bit_by_bit.done and at_once.drive == bit_by_bit.drive
    assert at_once.got == bit_by_bit.got and 0.2 < at_once.share() < 0.95 and at_once.dirty
    # More of the drive fed at once after a part of it: the same again, and nothing new from the same points
    halves = plans.Progress(points, squares)
    halves.feed(route[:len(route) // 3])
    halves.feed(route)
    assert halves.done == at_once.done
    changes = at_once.changes
    at_once.feed(list(route))
    assert at_once.changes == changes


def test_a_drive_stopped_or_thrown_away_is_kept_so(tmp_path):
    a, b = HOME, (HOME[0], HOME[1] + 0.012)
    path = plans.save_plan(tmp_path, "Line", [a, b], None, {"kind": "cover"})
    full = plans.load_plan_full(path)
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    try:
        prog = ctl.progress = plans.load_progress(path, full)
        half = [(lat, lon, 0) for lat, lon in plans.densify([a, (a[0], a[1] + 0.006)])]
        ctl.start_wardrive()
        ctl.route[:] = half
        prog.feed(ctl.route)
        prog.save(every=0)
        assert plans.load_progress(path, full).share() > 0.4
        ctl.stop_wardrive(save=False)                   # thrown away: what it drove is taken back, on disk too
        assert prog.share() == 0.0 and plans.load_progress(path, full).share() == 0.0
        ctl.start_wardrive()
        ctl.route[:] = half
        prog.feed(ctl.route)
        ctl.route.extend((lat, lon, 0) for lat, lon in plans.densify([(a[0], a[1] + 0.006), b]))  # not fed yet
        ctl.stop_wardrive()                             # stopped: all of it, written at once
        assert plans.load_progress(path, full).share() > 0.97
    finally:
        ctl.close()


def test_a_rest_plan_counts_for_the_plan_it_is_the_rest_of(tmp_path):
    a, b, c = HOME, (HOME[0], HOME[1] + 0.012), (HOME[0] + 0.01, HOME[1] + 0.012)
    first = plans.save_plan(tmp_path, "Take it", [a, b, c], None, {"kind": "cover"})
    assert plans.rest_name(tmp_path, "Take it") == "Take it (rest)"
    second = plans.save_plan(tmp_path, "Take it (rest)", [b, c], None, {"kind": "cover", "rest_of": first.name})
    assert plans.rest_name(tmp_path, "Take it (rest)") == "Take it (rest 2)"
    prog = plans.load_progress(second, plans.load_plan_full(second))
    assert [p.file for p in prog.also] == [plans.progress_path(first)]
    prog.feed([(lat, lon, 0) for lat, lon in plans.densify([b, c])])
    prog.save(every=0)
    assert prog.share() > 0.97 and 0.4 < plans.load_progress(first, plans.load_plan_full(first)).share() < 0.6


# The list of plans
def test_the_list_of_plans_says_what_each_holds(app, tmp_path, town):
    when = time.mktime((2026, 12, 1, 12, 0, 0, 0, 0, -1))
    facts = {"squares": 2, "length_m": 48 * 1609.344, "share": 0.37, "when": when}
    assert plans.facts_line(facts, miles=True, now=when) == "2 squares · 48 mi · 37% driven · 1 Dec"
    assert plans.facts_line(dict(facts, squares=0, share=None), now=when) == "77 km · 1 Dec"
    last_year = time.mktime((2025, 3, 5, 12, 0, 0, 0, 0, -1))
    assert plans.facts_line(dict(facts, squares=1, when=last_year), now=when) == "1 square · 77 km · 37% driven · " \
                                                                                    "5 Mar 2025"
    net = RoadNetwork(town, online=None)
    k = square_key(*HOME)
    result = cover_plan(net, [k, (k[0], k[1] + 1)], "Take downtown")
    path = plans.save_plan(tmp_path, "Take downtown", result["points"], result["plan"],
                           plans.plan_extra(result, [k, (k[0], k[1] + 1)], "start", HOME))
    prog = plans.load_progress(path, plans.load_plan_full(path))
    prog.feed([(lat, lon, 0) for lat, lon in plans.densify(result["points"][:len(result["points"]) // 3])])
    prog.save(every=0)
    got = plans.plan_facts(path)
    assert got["squares"] == 2 and got["share"] == pytest.approx(prog.share(), abs=1e-3)
    assert got["length_m"] == pytest.approx(result["plan"].length, abs=1)
    ctl, w = open_window(tmp_path)
    try:
        w.open_page("Plan")
        page = w.pages["Plan"]
        page._listed = None
        page._fill()
        item = page.library.index(0)
        assert item.data() == "Take downtown"
        end = time.time() + 10
        while not item.data(plans.DETAIL_ROLE) and time.time() < end:
            run(app, 0.05)
        line = item.data(plans.DETAIL_ROLE)
        assert line == plans.facts_line(got, page._miles()) and line.startswith("2 squares · ")
        assert "%d%% driven" % int(prog.share() * 100) in line
        # Read again only when the plan or its progress changes.
        assert not page.facts_reader.want([path])
        prog.feed([(lat, lon, 0) for lat, lon in plans.densify(result["points"][:len(result["points"]) // 2])])
        time.sleep(0.01)
        prog.save(every=0)
        assert page.facts_reader.want([path])
        page.list.grab()
    finally:
        shut(w, ctl)


# The turns
def test_a_turn_tapped_in_the_list_is_shown_on_the_map(app, tmp_path, town):
    ctl, w = open_window(tmp_path)
    try:
        w.open_page("Plan")
        page = w.pages["Plan"]
        page.planner.net = RoadNetwork(town, online=None)
        assert not page.turns.isVisibleTo(page)
        page._tap(*HOME)
        wait_plan(app, page)
        turns = page.result["plan"].turns
        assert page.turns.isVisibleTo(page) and page.turn_model.rowCount() == len(turns) > 20
        assert page.turns.height() <= 8 * 38 + 14              # about eight in view, then it scrolls
        row = 12
        m = turns[row]
        index = page.turn_model.index(row)
        assert page.turn_model.data(index) == m.instruction()
        assert page.turn_model.data(index, plans.DETAIL_ROLE).startswith("at ")
        assert page.turn_model.data(page.turn_model.index(0), plans.DETAIL_ROLE) == "Start"
        page.turns.scrollTo(index)
        QTest.mouseClick(page.turns.viewport(), Qt.MouseButton.LeftButton, pos=page.turns.visualRect(index).center())
        assert page.map.zoom == 16 and distance_m(page.map.center, (m.lat, m.lon)) < 2
        assert page.map.turn[:2] == (m.lat, m.lon) and not page.map.following
        page.map.grab()                                      # draws the turn picked
        page._clear()
        assert page.map.turn is None and not page.turns.isVisibleTo(page)
    finally:
        shut(w, ctl)


# Plan the rest, on the Plan page
def test_plan_the_rest_on_the_plan_page(app, tmp_path, town):
    ctl, w = open_window(tmp_path)
    try:
        w.open_page("Plan")
        page = w.pages["Plan"]
        page.planner.net = RoadNetwork(town, online=None)
        page._tap(*HOME)
        wait_plan(app, page)
        whole = page.result["facts"]["street_m"]
        page.name.setText("Take downtown")
        path = page._save(quiet=True)
        assert not page.b_rest.isVisibleTo(page)
        # Driven another day: some of it, kept beside the plan.
        full = plans.load_plan_full(path)
        prog = plans.load_progress(path, full)
        prog.feed([(lat, lon, 0) for lat, lon in plans.densify(full["points"][:int(len(full["points"]) * 0.4)])])
        prog.save(every=0)
        share = prog.share()
        assert 0.1 < share < 0.9
        page._clear()
        page._listed = None
        page._fill()
        page._open(page.library.index(0))
        assert page.b_rest.isVisibleTo(page) and page.b_rest.text() == "Plan the rest (%d%% left)" % (
            100 - int(share * 100))
        assert "%d%% driven" % int(share * 100) in page.facts.text()
        assert all(sq["label"].endswith("%") for sq in page.map.squares)
        page.b_rest.click()
        assert page.name.text() == "Take downtown (rest)" and page.todo and not page.b_rest.isVisibleTo(page)
        wait_plan(app, page, 30)
        rest = page.result
        assert rest is not None and rest["facts"]["street_m"] < whole * 0.85
        assert "The rest of Take downtown" in page.facts.text()
        assert far_from(prog.todo(), rest["points"], 45.0) == []
        # Start drive: kept as a plan of its own that says what it is the rest of, and driven with directions.
        page._start_drive()
        assert ctl.nav is not None and ctl.wardriving
        assert ctl.prefs["plan"].endswith("Take downtown (rest).geojson") and ctl.nav_path == ctl.prefs["plan"]
        props = json.loads(Path(ctl.prefs["plan"]).read_text())["properties"]
        assert props["rest_of"] == "Take downtown.geojson" and props["kind"] == "cover" and len(props["squares"]) == 1
        ward = w.pages["Wardrive"]
        assert ward._progress is ctl.progress and [p.file for p in ward._progress.also] == [prog.file]
        assert ward._progress.also[0].share() == pytest.approx(share, abs=0.02)
        ctl.stop_wardrive()
    finally:
        shut(w, ctl)


# The end of a plan, on the Wardrive map
def drive_to_the_end(app, ctl, w, route):
    """The car at the end of the plan being driven, after driving route. (A drive's route only ever grows.)"""
    nav = ctl.nav
    plan = nav.plan
    ctl.route.extend(route)
    ctl.gps.drive_along([plan.points[-1], plan.points[-1]])
    nav.along, nav.seg = plan.length - 20.0, len(plan.points) - 2
    ctl._ticked = 0.0
    ctl.tick()
    assert nav.arrived
    w.pages["Wardrive"].refresh()
    app.processEvents()


def test_the_end_of_a_plan_offers_the_streets_missed(app, tmp_path, town):
    from qmdesk.navview import NavBanner
    banner = NavBanner()
    st = {"imperial": False, "remaining": 0.0, "eta": 0.0, "done": 1.0, "arrived": True, "length": 9000.0,
          "off_route": False, "next": None, "then": None, "to_next": None}
    banner.show_state(dict(st, missed=1234.0, share=0.62))
    assert not banner.b_rest.isHidden() and banner.b_rest.text() == "Drive the 1.2 km missed"
    assert banner.distance.text() == "End of the plan" and "62% driven" in banner.what.text()
    banner.show_state(dict(st, missed=1234.0, share=0.62, rest_busy=True))
    assert not banner.b_rest.isEnabled() and "Planning" in banner.b_rest.text()
    banner.show_state(dict(st, missed=0.0, share=0.99))
    assert banner.b_rest.isHidden() and banner.distance.text() == "Plan complete"
    banner.show_state(dict(st, arrived=False, next=None))
    assert banner.b_rest.isHidden()

    net = RoadNetwork(town, online=None)
    k = square_key(*HOME)
    result = cover_plan(net, [k], "Take it")
    path = plans.save_plan(tmp_path, "Take it", result["points"], result["plan"],
                           plans.plan_extra(result, [k], "start", HOME))
    points = result["points"]
    ctl, w = open_window(tmp_path)
    try:
        ctl.prefs.set("plan", str(path))
        ctl.prefs.set("show_plan", True)
        w.open_page("Wardrive")
        ward = w.pages["Wardrive"]
        ward.rest_planner.net = net
        ctl.start_wardrive()
        ward.guide()
        assert ctl.nav is not None and ward._progress is ctl.progress and ward._progress is not None
        run(app, 1.2, ctl)                  # the start said, a little of the way driven
        ward.refresh()
        assert ward.nav.isVisibleTo(w) and not ward.nav.b_rest.isVisibleTo(w)      # not before the end
        # Half of it driven, then the end of the plan.
        drive_to_the_end(app, ctl, w, [(lat, lon, 0) for lat, lon in plans.densify(points[:len(points) // 2])])
        missed = ctl.progress.missed_m()
        assert missed > 1000 and ctl.progress.share() < 0.9
        assert ward.nav.b_rest.isVisibleTo(w) and ward.nav.b_rest.text().startswith("Drive the ")
        assert ward.nav.distance.text() == "End of the plan"
        said = [line for line in ctl.voice.spoken if "missed" in line]
        assert len(said) == 1 and said[0].endswith("You have reached the end of the plan. About %s of its streets "
                                                    "were missed. Tap Drive the missed to drive them" % spoken_distance(
                                                        missed, ctl.nav.imperial))
        # Kept on disk at once, the moment the end is reached.
        assert plans.load_progress(path, plans.load_plan_full(path)).share() == pytest.approx(ctl.progress.share(),
                                                                                              abs=0.01)
        old = ctl.nav
        ward.nav.b_rest.click()
        assert ward._rest_asked is not None and not ward.nav.b_rest.isEnabled()
        end = time.time() + 30
        while ward._rest_asked is not None and time.time() < end:
            run(app, 0.05)
        assert ctl.nav is not None and ctl.nav is not old
        assert ctl.nav_path.endswith("Take it (rest).geojson") and ctl.prefs["plan"] == ctl.nav_path
        rest = plans.load_plan_full(ctl.nav_path)
        assert rest["props"]["rest_of"] == "Take it.geojson" and rest["squares"] == [k]
        assert far_from(ward._progress.also[0].todo(), rest["points"], 45.0) == []
        run(app, 1.5, ctl)
        assert len([line for line in ctl.voice.spoken if "missed" in line]) == 1        # said once
        ward.refresh()
        assert not ward.nav.b_rest.isVisibleTo(w)
        # Driven to the end with every street of it: done, nothing more to offer.
        rest_points = rest["points"]
        drive_to_the_end(app, ctl, w, [(lat, lon, 0) for lat, lon in plans.densify(rest_points)])
        assert ward.nav.distance.text() == "Plan complete" and not ward.nav.b_rest.isVisibleTo(w)
        assert ctl.voice.spoken[-1].endswith("Every street of the plan is driven")
        # The plan it is the rest of counts what the rest drove too.
        assert ward._progress.also[0].share() > 0.97
        ward.grab()
        ctl.stop_wardrive()
    finally:
        shut(w, ctl)


# Fitting every screen
def test_the_wdgwars_line_fits_every_screen(app, tmp_path):
    from qmdesk import theme
    app.setStyleSheet(theme.STYLE)
    ctl, w = open_window(tmp_path)
    try:
        w.open_page("Plan")
        page = w.pages["Plan"]
        page.wars.words = lambda: ("WDGWars  ·  Arcanum  ·  #12 of 340  ·  1,204 cells held by 4 teams  ·  "
                                   "territory as of 14:05  ·  3 targets  ·  2 of yours wearing off")
        page.b_wars.click()
        for size in SIZES:
            w.resize(*size)
            for _ in range(5):
                app.processEvents()
                time.sleep(0.01)
            page._wars_changed()
            app.processEvents()
            note, hint, area = page.wars_note, page.hint, page.map
            assert note.isVisibleTo(page)
            for label in (note, hint):
                right = label.mapTo(area, QPoint(label.width(), 0)).x()
                assert right <= area.width(), (size, label.text(), right, area.width())
                assert label.height() >= label.heightForWidth(label.width()) - 1, (size, label.text())
            for b in list(page.modes.values()) + [page.b_wars]:
                assert b.mapTo(area, QPoint(b.width(), 0)).x() <= area.width(), (size, b.text())
                assert b.height() >= 36
    finally:
        shut(w, ctl)
        app.setStyleSheet("")


def test_library_search_sort_copy_and_cancel_delete(app, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from qmdesk import popups
    paths = [plans.save_plan(tmp_path, name, [(40., -105.), (40., lon)]) for name, lon in
             (("East loop", -104.99), ("Airport", -104.98), ("West loop", -104.97))]
    original = paths[0].read_bytes()
    progress = plans.progress_path(paths[0])
    progress.write_text("{}")
    ctl, w = open_window(tmp_path)
    try:
        w.open_page("Plan")
        page = w.pages["Plan"]
        end = time.monotonic() + 5
        while not all(page.facts_reader.get(p) for p in paths) and time.monotonic() < end:
            run(app, .02)
        page.plan_sort.setCurrentIndex(1)
        assert page.library.index(0).data() == "Airport"
        page._select(paths[0])
        page.plan_search.setText("LOOP")
        assert page.library.rowCount() == 2 and page._current_path() == str(paths[0])
        page.plan_sort.setCurrentIndex(2)
        assert page.library.index(0).data() == "West loop" and page._current_path() == str(paths[0])
        page.plan_search.setText("nowhere")
        assert not page.library.rowCount() and page._current_path() is None and not page.b_delete.isEnabled()
        page.plan_search.clear()
        page._select(paths[0])
        page._open(page.list.currentIndex())
        copy = page._save(copy=True)
        assert copy != paths[0] and copy.is_file() and not plans.progress_path(copy).exists()
        assert paths[0].read_bytes() == original and progress.read_text() == "{}"
        assert page._current_path() == str(copy)
        w.resize(720, 720)
        run(app, .15)
        for point in page.points:
            pos = page.map.to_screen(*point)
            assert 0 <= pos.x() <= page.map.width() and 0 <= pos.y() <= page.map.height()
        page.map.center = (4., 5.)
        w.resize(1280, 720)
        run(app, .15)
        assert page.map.center == (4., 5.)
        monkeypatch.setattr(popups, "ask", lambda *a, **kw: QMessageBox.StandardButton.No)
        page._delete()
        assert copy.exists()
        monkeypatch.setattr(popups, "ask", lambda *a, **kw: QMessageBox.StandardButton.Yes)
        page._delete()
        assert not copy.exists() and paths[0].exists() and str(copy) not in page.facts_reader.known
    finally:
        shut(w, ctl)


def test_plan_refresh_uses_background_index_and_ignores_stale_results(app, tmp_path, monkeypatch):
    import threading
    ctl, w = open_window(tmp_path)
    release, started = threading.Event(), threading.Event()
    try:
        w.open_page("Plan")
        page = w.pages["Plan"]
        original = plans.plan_index
        calls = []

        def delayed(root):
            result = original(root)
            calls.append(threading.get_ident())
            started.set()
            release.wait(5)
            return result

        plans.save_plan(tmp_path, "Existing", [(40., -105.), (40., -104.98)])
        page._fill()
        monkeypatch.setattr(plans, "plan_index", delayed)
        page._next_index = 0
        page.shown()
        for _ in range(4):
            page.refresh(periodic=True)
        assert started.wait(2) and len(calls) == 1 and calls[0] != threading.get_ident()
        monkeypatch.setattr(plans, "plan_index", original)
        saved = plans.save_plan(tmp_path, "New", [(40., -105.), (40., -104.99)])
        page._fill()
        release.set()
        end = time.monotonic() + 3
        while page._index_read.busy and time.monotonic() < end:
            run(app, .01)
        assert not page._index_read.busy and saved in page.library.paths
    finally:
        release.set()
        shut(w, ctl)


def test_plan_details_can_finish_after_page_is_destroyed(app, tmp_path, monkeypatch):
    import threading
    from PySide6.QtCore import QCoreApplication, QEvent
    started, release = threading.Event(), threading.Event()
    threads = []

    def delayed(path):
        threads.append(threading.current_thread())
        started.set()
        release.wait(5)
        return None

    plans.save_plan(tmp_path, "Example", [(40., -105.), (40., -104.99)])
    monkeypatch.setattr(plans, "plan_facts", delayed)
    ctl, w = open_window(tmp_path)
    try:
        w.open_page("Plan")
        assert started.wait(3)
    finally:
        shut(w, ctl)
        w.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        release.set()
    threads[0].join(3)
    app.processEvents()
    assert not threads[0].is_alive()
