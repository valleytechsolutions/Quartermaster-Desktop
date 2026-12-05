"""Plan: destinations dropped on the map and driven to Direct, Detour (a Quick sweep of every square on the way) or
Max (every street of every square on the way); and how much of each square a capture drives (Quick, Thorough,
Complete)."""

import math
import os
import time

import pytest
from PySide6.QtWidgets import QApplication

from quartermaster import config

from mapfixture import make_town
from qmdesk import offline, plans, roads
from qmdesk.core import Controller, distance_m
from qmdesk.plans import load_plan_full, run_job, squares_along
from qmdesk.roads import Area, RoadGraph, RoadNetwork, cover_area, square_box, square_key

HOME = (39.9612, -82.9988)
M_LAT = 1 / 111320.0
SIZES = ((720, 720), (600, 960), (960, 600), (1280, 800), (480, 800), (800, 480), (800, 1280))


def east(p, metres):
    return (p[0], p[1] + metres / (111320.0 * math.cos(math.radians(p[0]))))


def north(p, metres):
    return (p[0] + metres * M_LAT, p[1])


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(scope="module")
def town(tmp_path_factory):
    folder = tmp_path_factory.mktemp("maps")
    make_town(folder / "Town.pmtiles", offline.area_around(*HOME, 7), maxzoom=15)
    return offline.Library(folder)


def run(app, seconds):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.02)


def wait_plan(app, page, seconds=30):
    end = time.time() + seconds
    while time.time() < end:
        run(app, 0.05)
        if not page.pending and not page._soon.isActive():
            return
    raise AssertionError("no plan")


def open_window(tmp_path, size=(960, 600), here=None):
    from qmdesk.window import MainWindow
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    if here is not None:
        ctl.gps_fix = lambda: {"valid": True, "latitude": here[0], "longitude": here[1]}
    w = MainWindow(ctl, splash=False)
    w.resize(*size)
    w.show()
    return ctl, w


def shut(w, ctl):
    ctl.stop_wardrive(upload=False)
    w.close()
    ctl.close()


def dense(points, step=10.0):
    out = [points[0]]
    for a, b in zip(points, points[1:]):
        n = max(1, int(distance_m(a, b) // step))
        out += [(a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n) for k in range(1, n + 1)]
    return out


def farthest_street(graph, area, line):
    """How far the street point of the area furthest from the drive is from it (any more than about 340 m counts as
    1e9): street points every 20 m against drive points every 10 m, a block of the map at a time."""
    import numpy as np
    lat0 = math.radians(line[0][0])
    kx, ky = 111320.0 * math.cos(lat0), 111320.0
    size = 170.0
    drive = {}
    for p in dense(line):
        x, y = p[1] * kx, p[0] * ky
        drive.setdefault((int(x // size), int(y // size)), []).append((x, y))
    streets = {}
    for u, nbrs in enumerate(graph.adj):
        for v in nbrs:
            if u < v and nbrs[v][2] != "highway":
                for p in dense([graph.nodes[u], graph.nodes[v]], 20.0):
                    if area.contains(*p):
                        x, y = p[1] * kx, p[0] * ky
                        streets.setdefault((int(x // size), int(y // size)), []).append((x, y))
    worst = 0.0
    for (cx, cy), pts in streets.items():
        near = [q for dx in (-2, -1, 0, 1, 2) for dy in (-2, -1, 0, 1, 2) for q in drive.get((cx + dx, cy + dy), ())]
        if not near:
            return 1e9
        a, b = np.array(pts), np.array(near)
        d = np.sqrt(((a[:, None, :] - b[None, :, :]) ** 2).sum(axis=2)).min(axis=1)
        worst = max(worst, float(d.max()))
    return worst if worst <= 2 * size else 1e9


def grid_town(spacing=60.0, size=1500.0):
    """A suburb of streets `spacing` m apart both ways, each its own name, around the middle of the square at
    HOME; a point where every two streets cross, as map tiles have."""
    s, w, n, e = square_box(square_key(*HOME))
    origin = north(east(((s + n) / 2, (w + e) / 2), -size / 2), -size / 2)
    g = RoadGraph()
    n = int(size // spacing)
    lines = []
    for i in range(n + 1):
        lines.append(("minor", "Row %d" % i, 0, [east(north(origin, i * spacing), j * spacing) for j in range(n + 1)]))
        lines.append(("minor", "Col %d" % i, 0, [north(east(origin, i * spacing), j * spacing) for j in range(n + 1)]))
    g.add_lines(lines)
    return g, origin


# How much of each square
def test_three_levels_of_a_square():
    g, origin = grid_town()
    k = square_key(*HOME)
    area = Area([k])
    got = {}
    for key, reach, _name, _what in roads.COVERAGES:
        ids, facts = cover_area(g, area, start=north(east(origin, 30), 30), finish="start", reach=reach)
        assert ids is not None, key
        line = [g.nodes[i] for i in ids]
        got[key] = (facts, line)
        if reach:
            # Every street of the square is within reach of the drive (give or take the sampling step).
            assert farthest_street(g, area, line) <= reach + reach / 3 + 5, key
            assert facts["street_m"] < facts["area_m"]
        else:
            assert facts["street_m"] == pytest.approx(facts["area_m"])
    complete = got["complete"][0]["street_m"]
    thorough = got["thorough"][0]["street_m"]
    quick = got["quick"][0]["street_m"]
    assert quick < thorough < complete
    # Streets 60 m apart: Thorough drives about every other one, Quick far fewer.
    assert thorough < 0.75 * complete and quick < 0.4 * complete

    def length(line):
        return sum(distance_m(a, b) for a, b in zip(line, line[1:]))

    # And the drive itself is shorter, not a scatter of blocks linked up the long way.
    assert length(got["quick"][1]) < length(got["thorough"][1]) < length(got["complete"][1])
    assert length(got["quick"][1]) < 2.5 * quick


def test_the_rest_of_a_plan_drives_every_street_it_left_whatever_the_level():
    g, origin = grid_town(spacing=60.0, size=600.0)
    area = Area([square_key(*HOME)])
    todo = [g.nodes[i] for i in range(len(g.nodes))]
    _ids, facts = cover_area(g, area, todo=todo, reach=roads.REACH["quick"])
    assert facts["reach"] == 0.0 and facts["street_m"] == pytest.approx(facts["area_m"])


# Destinations
def test_squares_along_a_line_in_order_without_clipped_corners():
    k = square_key(*HOME)
    s, w, n, e = square_box(k)
    mid = (s + n) / 2
    line = [(mid, w + 0.001), (mid, e + 0.019), (mid, e + 0.0395)]
    assert squares_along(line) == [k, (k[0], k[1] + 1), (k[0], k[1] + 2)]
    # Cutting 20 m across a corner is not passing through a square.
    corner = [(n - 0.003, e - 0.001), (n + 0.0001, e + 0.0006), (n + 0.003, e + 0.001)]
    keys = squares_along(corner)
    assert (k[0], k[1] + 1) not in keys and keys[0] == k and keys[-1] == (k[0] + 1, k[1] + 1)


def test_direct_detour_and_max(town):
    net = RoadNetwork(town, online=None)
    a = east(north(HOME, -300), -300)
    b = east(north(HOME, 1500), 2400)
    c = east(north(HOME, 2600), 900)
    got = {}
    for style in ("direct", "detour", "max"):
        answer = run_job({"kind": "route", "stops": [a, b, c], "style": style}, net)
        assert answer["ok"] and answer["kind"] == "route", style
        pts, facts = answer["points"], answer["facts"]
        assert facts["style"] == style and facts["straight"] == 0 and facts["legs"] == 2
        # Each destination is reached, in order.
        assert len(answer["stops"]) == 1
        assert distance_m(pts[answer["stops"][0]], b) < 120 and distance_m(pts[-1], c) < 120
        got[style] = answer
    direct = got["direct"]
    assert "swept" not in direct["facts"]
    on_the_way = squares_along(direct["points"])
    for style in ("detour", "max"):
        facts = got[style]["facts"]
        assert facts["swept"] and set(facts["swept"]) <= set(on_the_way) | set(facts["swept"])
        assert len(set(facts["swept"])) == len(facts["swept"])       # no square swept twice
        assert set(on_the_way) <= set(facts["swept"])

    def length(answer):
        return sum(distance_m(p, q) for p, q in zip(answer["points"], answer["points"][1:]))

    assert length(got["direct"]) < length(got["detour"]) < length(got["max"])
    # Max drives every street of each square it sweeps: none further than a street's half block from the drive.
    area = Area(got["max"]["facts"]["swept"])
    assert farthest_street(net.graph, area, got["max"]["points"]) < 40
    detour_area = Area(got["detour"]["facts"]["swept"])
    assert farthest_street(net.graph, detour_area, got["detour"]["points"]) < roads.REACH["quick"] + 100


def test_a_trip_too_long_to_sweep_says_so(town, monkeypatch):
    net = RoadNetwork(town, online=None)
    monkeypatch.setattr(plans, "TRIP_SQUARES_MOST", 2)
    answer = run_job({"kind": "route", "stops": [HOME, east(HOME, 6000)], "style": "max"}, net)
    assert not answer["ok"] and "Direct" in answer["why"]
    assert run_job({"kind": "route", "stops": [HOME, east(HOME, 6000)], "style": "direct"}, net)["ok"]


def test_route_mode_on_the_plan_page(app, tmp_path, town):
    here = east(north(HOME, -300), -300)
    ctl, w = open_window(tmp_path, here=here)
    try:
        w.open_page("Plan")
        page = w.pages["Plan"]
        page.planner.net = RoadNetwork(town, online=None)
        page.modes["stops"].click()
        assert page.mode == "stops" and page.style_box.isVisibleTo(page) and not page.cover_box.isVisibleTo(page)
        assert not page.finish.isVisibleTo(page)
        b, c = east(north(HOME, 1500), 2400), east(north(HOME, 2600), 900)
        page.map.center, page.map.zoom = HOME, 14
        page._tap(*b)
        wait_plan(app, page)
        # One destination is enough: the drive starts where you are.
        assert page.result is not None and distance_m(page.points[0], here) < 120
        assert "from your position" in page.choice.text() and "1 destination" in page.choice.text()
        page._tap(*c)
        stray = east(HOME, 900)
        page._tap(*stray)
        assert page.stops == [b, c, stray]
        page._tap(*east(stray, 5))                # tapped again: taken out
        assert page.stops == [b, c]
        wait_plan(app, page)
        assert "The quickest way to 2 destinations" in page.facts.text() and not page.map.squares
        page.style_buttons["max"].click()
        assert ctl.prefs["plan_route"] == "max" and page.route_style == "max"
        wait_plan(app, page)
        swept = list(page.result["facts"]["swept"])
        assert swept and page.swept == swept and len(page.map.squares) == len(swept)
        assert "Max to 2 destinations" in page.facts.text() and "Sweeps %d square" % len(swept) in page.facts.text()
        page.name.setText("Max run")
        path = page._save()
        props = load_plan_full(path)["props"]
        assert props["kind"] == "route" and props["route_style"] == "max" and len(props["squares"]) == len(swept)
        # Opened again: shown as it was, in Route, with its squares swept shown and not picked.
        page.style_buttons["direct"].click()
        page.set_mode("squares")
        page._clear()
        page._listed = None
        page._fill()
        asked = page.planner.number
        page._open(page.list.item(0))
        assert page.mode == "stops" and page.route_style == "max" and page.style_buttons["max"].isChecked()
        assert page.squares == [] and page.swept == swept and page.stops == [b, c]
        assert page.planner.number == asked and page.result["kind"] == "route"
        assert "Sweeps %d square" % len(swept) in page.facts.text()
    finally:
        shut(w, ctl)


def test_coverage_choice_on_the_plan_page(app, tmp_path, town):
    ctl, w = open_window(tmp_path, here=HOME)
    try:
        w.open_page("Plan")
        page = w.pages["Plan"]
        page.planner.net = RoadNetwork(town, online=None)
        assert page.cover_box.isVisibleTo(page) and not page.style_box.isVisibleTo(page)
        assert page.coverage == "complete" and page.cover_buttons["complete"].isChecked()
        page._tap(*HOME)
        wait_plan(app, page)
        complete = page.result["facts"]["street_m"]
        page.cover_buttons["quick"].click()
        assert ctl.prefs["plan_coverage"] == "quick" and page.pending
        wait_plan(app, page)
        quick = page.result["facts"]
        assert quick["street_m"] < complete and quick["reach"] == roads.REACH["quick"]
        assert "of street there, none of it more than" in page.facts.text()
        path = page._save()
        assert load_plan_full(path)["props"]["coverage"] == "quick"
        page.cover_buttons["complete"].click()
        wait_plan(app, page)
        page._listed = None
        page._fill()
        page._open(page.list.item(0))
        assert page.coverage == "quick" and page.cover_buttons["quick"].isChecked()
        assert "of street there" in page.facts.text()
    finally:
        shut(w, ctl)


@pytest.mark.linux_fonts
def test_the_plan_page_fits_every_screen_in_every_mode(app, tmp_path, town):
    from test_rotation import overflow
    from qmdesk import theme
    app.setStyleSheet(theme.STYLE)
    ctl, w = open_window(tmp_path, here=HOME)
    try:
        w.open_page("Plan")
        page = w.pages["Plan"]
        page.planner.net = RoadNetwork(town, online=None)
        page._tap(*HOME)
        wait_plan(app, page)
        for mode in ("squares", "stops"):
            page.set_mode(mode)
            if mode == "stops":
                page._tap(*east(HOME, 1500))
                wait_plan(app, page)
            for size in SIZES:
                w.resize(*size)
                for _ in range(5):
                    app.processEvents()
                    time.sleep(0.01)
                box = page.style_box if mode == "stops" else page.cover_box
                assert box.isVisibleTo(page)
                bad = overflow(page)
                assert not bad, (mode, size, bad[:5])
                for b in (page.style_buttons if mode == "stops" else page.cover_buttons).values():
                    assert b.height() >= 34
                    assert b.mapTo(page.side, b.rect().topRight()).x() <= page.side.width()
    finally:
        shut(w, ctl)
        app.setStyleSheet("")
