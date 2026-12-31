"""The Plan page rebuilt for taking WDGWars ground: every street of the squares picked in one drive (roads.Coverage),
start and end pins, a sweep between two pins, turn-by-turn directions while it is driven, and the squares filling
in as their streets are driven."""

import math
import os
import time

import pytest
from PySide6.QtWidgets import QApplication

from quartermaster import config

from mapfixture import make_town
from qmdesk import offline, roads
from qmdesk.core import Controller, distance_m
from qmdesk.guidance import Navigator, Plan, fmt_distance, maneuvers, point_at, spoken_distance
from qmdesk.roads import Area, RoadGraph, RoadNetwork, square_key

HOME = (39.9612, -82.9988)
M_LAT = 1 / 111320.0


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


def run(app, seconds, ctl=None):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.02)
        if ctl is not None:
            ctl._ticked = 0.0
            ctl.tick()


# Every street of an area
def steps_of(graph, points):
    """The street pieces a planned line drives, as (from, to) node pairs; asserts the line never jumps."""
    ids = [graph.nearest(*p, within=1.0) for p in points]
    assert None not in ids
    for u, v in zip(ids, ids[1:]):
        assert v in graph.adj[u], "the drive jumps between two points that are not on one street"
    return list(zip(ids, ids[1:]))


def area_streets(graph, area):
    """Street pieces with their middle inside the area (motorways aside), as {(a, b)} with a < b."""
    out = set()
    for u, nbrs in enumerate(graph.adj):
        for v, (_m, _n, cls, _ok) in nbrs.items():
            if u < v and cls != "highway":
                a, b = graph.nodes[u], graph.nodes[v]
                if area.contains((a[0] + b[0]) / 2, (a[1] + b[1]) / 2):
                    out.add((u, v))
    return out


@pytest.mark.parametrize("count", [1, 2, 4])
def test_every_street_of_the_squares_in_one_drive(town, count):
    net = RoadNetwork(town, online=None)
    k = square_key(*HOME)
    squares = [k, (k[0], k[1] + 1), (k[0] + 1, k[1]), (k[0] + 1, k[1] + 1)][:count]
    area = Area(squares)
    started = time.monotonic()
    points, names, junctions, facts = net.cover(area, start=HOME, finish="start")
    assert time.monotonic() - started < 20
    driven = {(min(u, v), max(u, v)) for u, v in steps_of(net.graph, points)}
    need = area_streets(net.graph, area)
    assert need and need <= driven                         # every street of every square
    length = sum(distance_m(a, b) for a, b in zip(points, points[1:]))
    # A route-inspection tour: little driven twice. (A greedy "nearest street not done" drive was 40-60% over.)
    assert length < facts["street_m"] * 1.25
    assert distance_m(points[0], points[-1]) < 1.0         # back where it began
    assert facts["streets"] > 50 * count and facts["missed"] == 0 and all(names)
    plan = Plan(points, names, junctions)
    assert plan.turns[0].kind == "depart" and plan.turns[-1].kind == "arrive"


def test_start_and_end_pins_and_finishing_anywhere(town):
    net = RoadNetwork(town, online=None)
    k = square_key(*HOME)
    area = Area([k])
    s, w, n, e = roads.square_box(k)
    start, end = (s + 0.001, w + 0.001), (n - 0.001, e - 0.001)
    points, _names, _j, facts = net.cover(area, start=start, end=end, finish="end")
    assert distance_m(points[0], start) < 120 and distance_m(points[-1], end) < 120
    open_end = net.cover(area, start=start, finish="anywhere")[0]
    round_trip = net.cover(area, start=start, finish="start")[0]
    length = lambda pts: sum(distance_m(a, b) for a, b in zip(pts, pts[1:]))
    assert length(open_end) <= length(round_trip) + 1
    # A start pin far outside the squares: the quickest way there first, then the sweep.
    far = (s - 0.012, w - 0.01)
    points = net.cover(area, start=far, finish="start")[0]
    assert distance_m(points[0], far) < 150 and area_streets(net.graph, area) <= {
        (min(u, v), max(u, v)) for u, v in steps_of(net.graph, points)}


def test_a_sweep_between_two_pins_with_no_squares(town):
    net = RoadNetwork(town, online=None)
    a, b = HOME, east(north(HOME, 1500), 1500)
    narrow, wide = Area([], (a, b, 200)), Area([], (a, b, 600))
    p1, _n, _j, f1 = net.cover(narrow, start=a, end=b, finish="end")
    p2, _n, _j, f2 = net.cover(wide, start=a, end=b, finish="end")
    assert f2["street_m"] > f1["street_m"] * 2
    assert distance_m(p1[0], a) < 120 and distance_m(p1[-1], b) < 120
    assert area_streets(net.graph, narrow) <= {(min(u, v), max(u, v)) for u, v in steps_of(net.graph, p1)}


def grid_graph(oneways=()):
    """A 5 x 5 street grid, 100 m blocks; oneways: {(row or col, index): +1 east/north or -1}."""
    g = RoadGraph()
    lines = []
    for i in range(5):
        row = [east(north(HOME, i * 100), j * 100) for j in range(5)]
        col = [north(east(HOME, i * 100), j * 100) for j in range(5)]
        lines.append(("minor", "Row %d" % i, dict(oneways).get(("row", i), 0), row))
        lines.append(("minor", "Col %d" % i, dict(oneways).get(("col", i), 0), col))
    g.add_lines(lines)
    return g


def test_one_way_streets_are_swept_their_own_way():
    g = grid_graph({("row", 1): 1, ("row", 3): -1, ("col", 2): 1, ("col", 4): -1})
    area = Area([], (east(north(HOME, 200), -50), east(north(HOME, 200), 450), 260))
    ids, facts = roads.cover_area(g, area, start=HOME, finish="start")
    assert ids and facts["missed"] == 0
    driven = set()
    for u, v in zip(ids, ids[1:]):
        assert v in g.adj[u] and g.adj[u][v][3], "a one-way street is driven the wrong way"
        driven.add((min(u, v), max(u, v)))
    assert area_streets(g, area) <= driven


def test_planning_graph_basics():
    g = RoadGraph()
    a, b = HOME, east(HOME, 300)
    mid = east(HOME, 150)
    g.add_lines([("minor", "Long Rd", 0, [a, b]), ("minor", "Side St", 0, [north(mid, 200), north(mid, 1.5)])])
    path = g.path(g.nearest(*north(mid, 200)), g.nearest(*a))
    assert path is not None and len(path) == 4 and g.junction(path[2])   # a T junction drawn without a shared point
    one = RoadGraph()
    one.add_lines([("minor", "One Way", 1, [a, b])])
    assert one.path(one.nearest(*a), one.nearest(*b)) and one.path(one.nearest(*b), one.nearest(*a)) is None
    assert roads.Area().bbox() is None and not roads.Area()
    k = square_key(40.0101, -105.0101)
    assert k == (2000, -5251) and roads.square_corner(k) == (40.0, -105.02)


def test_no_map_and_too_many_squares_say_why(tmp_path):
    net = RoadNetwork(offline.Library(tmp_path), online=None)
    assert net.cover(Area([square_key(*HOME)]))[3].startswith("There is no street map here")
    many = [(r, c) for r in range(6) for c in range(6)]
    assert "squares" in net.cover(Area(many))[3]


# Turn-by-turn
def drive(nav, plan, upto, step=10.0, off=None, heading=True):
    said = []
    along = nav.along
    while along < upto:
        along += step
        p = point_at(plan.points, plan.dist, along)
        q = point_at(plan.points, plan.dist, along + 5)
        if off is not None:
            p = east(p, off(along))
        from qmdesk.core import bearing
        nav.update(p[0], p[1], speed=10.0, heading=bearing(p, q) if heading else None)
        said += nav.say()
    return said


def test_turns_and_spoken_directions():
    a = HOME
    b = east(a, 400)
    c = north(b, 300)
    turns = maneuvers([a, east(a, 200), b, north(b, 150), c], ["Oak St", "Oak St", "Pine Ave", "Pine Ave"],
                      [False, True, True, True, False])
    assert [(m.kind, m.side, m.street) for m in turns] == [("depart", "", "Oak St"), ("turn", "left", "Pine Ave"),
                                                           ("arrive", "", "")]
    assert turns[1].instruction() == "Turn left onto Pine Ave"
    assert fmt_distance(150, imperial=True) == "500 ft" and fmt_distance(2400) == "2.4 km"
    assert spoken_distance(1609.344, imperial=True) == "1 mile"
    far = east(a, 900)
    plan = Plan([a, east(a, 450), far, north(far, 200), north(far, 400)],
                ["Oak St", "Oak St", "Pine Ave", "Pine Ave"], [False, True, True, True, False])
    nav = Navigator(plan)
    said = drive(nav, plan, 880)
    assert said[0].startswith("Head east on Oak St, then in 900 metres, turn left onto Pine Ave")
    assert "In 300 metres, turn left onto Pine Ave" in said and "Turn left onto Pine Ave" in said
    drive(nav, plan, plan.length)
    assert nav.state()["arrived"]


def test_into_a_dead_end_and_out_again_keeps_its_place():
    """A sweep drives a dead end in and back out by the same street: the way out is not taken for the way in."""
    a = HOME
    end = north(a, 300)
    out = east(a, 400)
    plan = Plan([a, north(a, 150), end, north(a, 150), a, east(a, 200), out], ["Cul", "Cul", "Cul", "Cul", "Main",
                                                                               "Main"])
    nav = Navigator(plan)
    drive(nav, plan, 250)
    assert 230 < nav.along < 270
    drive(nav, plan, 450)
    assert 430 < nav.along < 470 and not nav.off_route
    drive(nav, plan, plan.length)
    assert nav.arrived


def test_leaving_the_plan_finds_the_way_back_without_skipping_far_ahead():
    a = HOME
    plan = Plan([a, east(a, 600), east(a, 1200)], ["Oak St", "Oak St"], [False, True, False])
    asked = []
    nav = Navigator(plan, reroute=lambda here, p, along: asked.append((here, along)))
    drive(nav, plan, 300)
    for i in range(4):
        p = north(point_at(plan.points, plan.dist, 300 + i * 10), 120)
        nav.update(p[0], p[1], speed=8.0)
    st = nav.state()
    assert st["off_route"] and st["rerouting"] and asked
    here = asked[0][0]
    nav.rerouted(plan.spliced(([here, (HOME[0], here[1])], ["Back Rd"], [None, True]), asked[0][1] + 60))
    assert not nav.off_route and "Back Rd" in nav.plan.names
    # Far along a long sweep, the same street comes back much later: a car near it now is not moved there.
    loop = [a, east(a, 1500), north(east(a, 1500), 1500), north(a, 1500), north(a, 30)]
    nav = Navigator(Plan(loop))
    drive(nav, nav.plan, 200)
    p = north(a, 60)
    for _ in range(3):
        nav.update(p[0], p[1], speed=8.0)
    assert nav.along < 400


# How much is driven
def test_progress_square_by_square():
    from qmdesk.plans import Progress
    k = square_key(*HOME)
    s, w, n, e = roads.square_box(k)
    inside = [(s + 0.002, w + 0.002), (s + 0.002, w + 0.012), (s + 0.010, w + 0.012)]
    outside = [(s + 0.010, w + 0.012), (s + 0.010, e + 0.005)]
    plan = inside + outside[1:]
    prog = Progress(plan, [k])
    assert prog.share() == 0.0 and prog.by_square() == {k: 0.0}
    route = [(lat, lon, 0) for lat, lon in Progress(inside[:2]).samples]
    prog.feed(route)
    assert 0.3 < prog.share() < 0.45           # the first of three streets inside the square
    route = route + [(lat, lon, 0) for lat, lon in Progress(plan[1:]).samples]
    prog.feed(route)                           # only the new part is looked at
    assert prog.share() > 0.97 and prog.by_square()[k] > 0.97
    # The way out of the square is not what the square needs: it is not counted for it.
    assert None in prog.square_of and prog.total[None] < prog.total[k]


def test_plan_files_keep_streets_turns_and_squares(tmp_path):
    from qmdesk.plans import export_gpx, load_plan, load_plan_full, save_plan
    a = HOME
    b = east(a, 400)
    plan = Plan([a, east(a, 200), b, north(b, 300)], ["Oak St", "Oak St", "Pine Ave"], [None, True, True, False],
                stops=[2])
    k = square_key(*a)
    path = save_plan(tmp_path, "Loop", plan.points, plan, {"squares": [list(roads.square_corner(k))],
                                                           "kind": "cover"})
    assert load_plan(path) == [(round(x, 7), round(y, 7)) for x, y in plan.points]
    full = load_plan_full(path)
    assert full["squares"] == [k] and full["plan"].names == plan.names and full["plan"].stops == [2]
    assert [m.instruction() for m in full["plan"].turns] == [m.instruction() for m in plan.turns]
    export_gpx(tmp_path / "loop.gpx", "Loop", plan.points, (), plan)
    text = (tmp_path / "loop.gpx").read_text()
    assert "At stop 1, turn left onto Pine Ave" in text and "<trkpt" in text


# The page
def wait_plan(app, page, seconds=20):
    end = time.time() + seconds
    while time.time() < end:
        run(app, 0.05)
        if not page.pending and not page._soon.isActive():
            return
    raise AssertionError("no plan")


def test_plan_page_squares_pins_and_drive(app, tmp_path, town):
    from qmdesk.window import MainWindow
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    window = MainWindow(ctl, splash=False)
    window.resize(960, 600)
    window.show()
    try:
        window.open_page("Plan")
        page = window.pages["Plan"]
        page.planner.net = RoadNetwork(town, online=None)
        assert page.mode == "squares" and not page.b_go.isEnabled()
        page._tap(*HOME)
        page._tap(HOME[0], HOME[1] + 0.02)
        assert len(page.squares) == 2 and len(page.map.squares) == 2
        wait_plan(app, page)
        assert page.result is not None and page.b_go.isEnabled() and "2 squares" in page.facts.text()
        assert page.map.overlays and page.map.grab()
        # Tapping a square again takes it out; the plan follows.
        page._tap(HOME[0], HOME[1] + 0.02)
        wait_plan(app, page)
        assert len(page.squares) == 1 and "1 square" in page.facts.text()
        # Start and end pins: a start with squares picked goes back to picking squares.
        k = square_key(*HOME)
        s, w, n, e = roads.square_box(k)
        page.modes["start"].click()
        page._tap(s + 0.001, w + 0.001)
        assert page.start is not None and page.mode == "squares"
        page.modes["end"].click()
        page._tap(n - 0.001, e - 0.001)
        assert page.finish.currentData() == "end"
        wait_plan(app, page)
        plan = page.result["plan"]
        assert distance_m(plan.points[-1], page.end) < 150
        # Start drive: saved, wardriving, directions on the Wardrive map.
        page.name.setText("Take it")
        page._start_drive()
        assert ctl.wardriving and ctl.nav is not None and ctl.prefs["guiding"].endswith("Take it.geojson")
        assert window.stack.currentWidget() is window.pages["Wardrive"]
        ward = window.pages["Wardrive"]
        run(app, 2.0, ctl)
        ward.refresh()
        assert ward.nav.isVisibleTo(window) and ward.nav.what.text() and ward.map.squares
        assert ctl.voice.spoken and ctl.voice.spoken[0].startswith("Head")
        start = ctl.nav.along
        run(app, 3.0, ctl)
        assert ctl.nav.along > start and not ctl.nav.off_route
        ward._covered_at = 0.0
        ward.refresh()
        assert ward.b_plan.text().startswith("Plan ") and ward._progress is not None
        ward._end_guidance()
        assert ctl.nav is None and ctl.prefs["guiding"] == "" and not ward.nav.isVisibleTo(window)
        assert ward.b_guide.isVisibleTo(window)
        # The saved plan opens again with its squares and pins, without planning again.
        window.open_page("Plan")
        page._clear()
        page._listed = None
        page._fill()
        asked = page.planner.number
        page._open(page.library.index(0))
        assert page.squares == [k] and page.start and page.end and page.result is not None
        assert page.planner.number == asked
        ctl.stop_wardrive()
    finally:
        ctl.close()


def test_stops_mode_and_no_map(app, tmp_path):
    from qmdesk.window import MainWindow
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    window = MainWindow(ctl, splash=False)
    window.show()
    try:
        window.open_page("Plan")
        page = window.pages["Plan"]
        page.planner.net = RoadNetwork(offline.Library(tmp_path / "none"), online=None)
        page.set_mode("stops")
        for p in (HOME, east(HOME, 500), north(east(HOME, 500), 400)):
            page._tap(*p)
        wait_plan(app, page)
        assert page.result is not None and "straight lines" in page.facts.text()
        page.set_mode("squares")
        page._clear()
        page._tap(*HOME)
        wait_plan(app, page)
        assert page.result is None and "no street map" in page.status.text().lower()
    finally:
        ctl.close()


def test_directions_come_back_after_a_restart(app, tmp_path):
    from qmdesk.plans import save_plan
    from qmdesk.window import MainWindow
    plan = Plan([HOME, east(HOME, 500), north(east(HOME, 500), 400)])
    path = save_plan(tmp_path, "Resume me", plan.points, plan)
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    ctl.prefs["guiding"] = str(path)
    window = MainWindow(ctl, splash=False)
    run(app, 0.3)
    try:
        assert ctl.nav is not None and ctl.prefs["plan"] == str(path)
        window.pages["Wardrive"].refresh()
        assert window.pages["Wardrive"].nav.isVisibleTo(window)
    finally:
        ctl.close()
