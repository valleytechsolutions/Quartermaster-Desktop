"""Planning along streets and turn-by-turn guidance."""

import os
import time

import pytest
from PySide6.QtWidgets import QApplication

from quartermaster import config

from mapfixture import make_town
from qmdesk import offline, tilemap
from qmdesk.core import Controller, distance_m
from qmdesk.guidance import Navigator, Plan, fmt_distance, maneuvers, point_at, spoken_distance
from qmdesk.roads import RoadGraph, RoadNetwork

HOME = (39.9612, -82.9988)
M_LAT = 1 / 111320.0


def east(p, metres):
    import math
    return (p[0], p[1] + metres / (111320.0 * math.cos(math.radians(p[0]))))


def north(p, metres):
    return (p[0] + metres * M_LAT, p[1])


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(scope="module")
def town(tmp_path_factory):
    folder = tmp_path_factory.mktemp("maps")
    make_town(folder / "Town.pmtiles", offline.area_around(*HOME, 4), maxzoom=15)
    return offline.Library(folder)


def test_turns_of_an_l_shaped_drive():
    a = HOME
    b = east(a, 400)
    c = north(b, 300)
    points = [a, east(a, 200), b, north(b, 150), c]
    names = ["Oak St", "Oak St", "Pine Ave", "Pine Ave"]
    turns = maneuvers(points, names, [False, True, True, True, False])
    kinds = [(m.kind, m.side, m.street) for m in turns]
    assert kinds == [("depart", "", "Oak St"), ("turn", "left", "Pine Ave"), ("arrive", "", "")]
    assert turns[0].instruction() == "Head east on Oak St"
    assert turns[1].instruction() == "Turn left onto Pine Ave" and abs(turns[1].at - 400) < 2
    # The same street bending, with no junction there, is not a turn; a new name on a straight road is "continue".
    bend = maneuvers(points, ["Oak St"] * 4, [False, False, False, False, False])
    assert [m.kind for m in bend] == ["depart", "arrive"]
    renamed = maneuvers([a, east(a, 200), east(a, 400)], ["Oak St", "Elm St"], [False, True, False])
    assert renamed[1].instruction() == "Continue onto Elm St"
    # Freehand plans (no junctions known) turn wherever the line turns; right is right.
    free = maneuvers([a, b, north(b, -300)])
    assert free[1].kind == "turn" and free[1].side == "right"


def test_a_stop_at_a_turn_is_said_with_it():
    a = HOME
    b = east(a, 400)
    plan = Plan([a, b, north(b, 300)], ["Oak St", "Pine Ave"], [False, True, False], stops=[1])
    assert plan.turns[1].instruction() == "At stop 1, turn left onto Pine Ave"
    straight = Plan([a, east(a, 200), b], ["Oak St", "Oak St"], [False, False, False], stops=[1])
    assert [m.kind for m in straight.turns] == ["depart", "stop", "arrive"]


def test_distances_read_like_a_phone():
    assert fmt_distance(150, imperial=True) == "500 ft" and fmt_distance(30, imperial=True) == "100 ft"
    assert fmt_distance(1609.344 * 2.04, imperial=True) == "2.0 mi"
    assert fmt_distance(87) == "90 m" and fmt_distance(2400) == "2.4 km"
    assert spoken_distance(1609.344, imperial=True) == "1 mile"


def test_streets_from_the_offline_map(town):
    net = RoadNetwork(town)
    assert net.covers(*HOME)
    there = (HOME[0] + 0.012, HOME[1] + 0.015)
    points, names, junctions = net.route(HOME, there)
    assert distance_m(points[0], HOME) < 150 and distance_m(points[-1], there) < 150
    # Along the streets: never a long straight cut across the blocks, and the streets have their names.
    plan = Plan(points, names, junctions)
    crow = distance_m(HOME, there)
    assert crow * 1.15 < plan.length < crow * 1.6
    assert all(n for n in names) and len(set(names)) >= 2
    turns = [m for m in plan.turns if m.kind in ("turn", "slight", "sharp")]
    assert turns and all(m.street for m in turns)
    # Tiles meet: one connected network across tile edges.
    assert len(net.loaded) > 4 and net.graph.path(net.graph.nearest(*HOME), net.graph.nearest(*there))


def test_t_junction_without_a_shared_point_joins():
    g = RoadGraph()
    a, b = HOME, east(HOME, 300)
    mid = east(HOME, 150)
    g.add_lines([("minor", "Long Rd", 0, [a, b]), ("minor", "Side St", 0, [north(mid, 200), north(mid, 1.5)])])
    top = g.nearest(*north(mid, 200))
    path = g.path(top, g.nearest(*a))
    # Down Side St, a step onto Long Rd where it meets it, then along Long Rd.
    assert path is not None and len(path) == 4 and g.junction(path[2])


def test_one_way_streets_are_driven_one_way():
    g = RoadGraph()
    a, b = HOME, east(HOME, 200)
    g.add_lines([("minor", "One Way", 1, [a, b])])
    assert g.path(g.nearest(*a), g.nearest(*b)) is not None
    assert g.path(g.nearest(*b), g.nearest(*a)) is None


def test_cover_an_area_drives_every_street(town):
    net = RoadNetwork(town)
    center = (HOME[0] + 0.002, HOME[1])
    points, names, junctions = net.cover(center, 400.0, start=HOME)
    edges = net.graph.edges_within(center, 400.0)
    driven = set()
    ids = [net.graph.nearest(*p, within=1.0) for p in points]
    for u, v in zip(ids, ids[1:]):
        driven.add((min(u, v), max(u, v)))
    assert edges and edges <= driven
    assert distance_m(points[0], points[-1]) < 5     # back where it started


def drive(nav, plan, upto, step=10.0, off=None):
    """Feeds fixes every `step` metres along the plan; off(m) moves a fix sideways."""
    said = []
    along = nav.along
    while along < upto:
        along += step
        p = point_at(plan.points, plan.dist, along)
        if off is not None:
            p = east(p, off(along))
        nav.update(p[0], p[1], speed=10.0)
        said += nav.say()
    return said


def test_navigator_speaks_turns_in_time_and_arrives():
    a = HOME
    b = east(a, 900)
    c = north(b, 400)
    plan = Plan([a, east(a, 450), b, north(b, 200), c], ["Oak St", "Oak St", "Pine Ave", "Pine Ave"],
                [False, True, True, True, False])
    nav = Navigator(plan, imperial=False)
    said = drive(nav, plan, 450)
    assert said[0].startswith("Head east on Oak St, then in 900 metres, turn left onto Pine Ave")
    st = nav.state()
    assert st["next"].kind == "turn" and 400 < st["to_next"] < 460 and not st["off_route"]
    said = drive(nav, plan, 880)
    assert said == ["In 300 metres, turn left onto Pine Ave", "Turn left onto Pine Ave"]
    drive(nav, plan, plan.length)
    assert nav.state()["arrived"] and nav.done_share() > 0.95


def test_leaving_the_plan_and_finding_the_way_back():
    a = HOME
    plan = Plan([a, east(a, 600), east(a, 1200)], ["Oak St", "Oak St"], [False, True, False])
    asked = []
    nav = Navigator(plan, reroute=lambda here, p, along: asked.append((here, along)))
    drive(nav, plan, 300)
    # Swerve 120 m north for a while.
    for i in range(4):
        p = north(point_at(plan.points, plan.dist, 300 + i * 10), 120)
        nav.update(p[0], p[1], speed=8.0)
    st = nav.state()
    assert st["off_route"] and st["rerouting"] and asked
    bearing_back, metres = st["back"]
    assert 100 < metres < 140 and 150 < bearing_back < 210    # the line is to the south
    here = asked[0][0]
    detour = ([here, (HOME[0], here[1])], ["Back Rd"], [None, True])
    nav.rerouted(plan.spliced(detour, asked[0][1] + 60))
    assert not nav.off_route and nav.plan.points[0] == here and nav.plan.length < plan.length
    assert "Back Rd" in nav.plan.names


def test_back_on_the_plan_without_a_reroute():
    a = HOME
    plan = Plan([a, east(a, 1000)], ["Oak St"], [False, False])
    nav = Navigator(plan)
    drive(nav, plan, 200)
    drive(nav, plan, 300, off=lambda m: 0.0)
    for i in range(4):
        p = north(point_at(plan.points, plan.dist, 300), 90)
        nav.update(p[0], p[1], speed=5.0)
    assert nav.off_route
    said = drive(nav, plan, 400)
    assert not nav.off_route and "Back on the plan" in said


def test_plan_files_keep_streets_turns_and_stops(tmp_path):
    from qmdesk.plans import export_gpx, import_gpx, load_plan, load_plan_full, save_plan
    a = HOME
    b = east(a, 400)
    plan = Plan([a, east(a, 200), b, north(b, 300)], ["Oak St", "Oak St", "Pine Ave"], [None, True, True, False],
                stops=[2])
    path = save_plan(tmp_path, "Loop", plan.points, plan, stops=[a, b, north(b, 300)], extra={"round_trip": False})
    assert load_plan(path) == plan.points
    full = load_plan_full(path)
    again = full["plan"]
    assert again.names == plan.names and again.junctions == plan.junctions and again.stops == [2]
    assert [m.instruction() for m in again.turns] == [m.instruction() for m in plan.turns]
    export_gpx(tmp_path / "loop.gpx", "Loop", plan.points, plan)
    text = (tmp_path / "loop.gpx").read_text()
    assert "At stop 1, turn left onto Pine Ave" in text and "<trkpt" in text
    stops, line = import_gpx(tmp_path / "loop.gpx")
    assert len(line) == 4 and len(stops) == len(plan.turns)
    kml = tmp_path / "r.kml"
    kml.write_text('<kml xmlns="http://www.opengis.net/kml/2.2"><Placemark><LineString><coordinates>'
                   '-82.99,39.96,0 -82.98,39.96,0 -82.98,39.97,0</coordinates></LineString></Placemark></kml>')
    stops, line = import_gpx(kml)
    assert stops == [(39.96, -82.99), (39.96, -82.98), (39.97, -82.98)] and line == []


def run(app, seconds, ctl=None):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.02)
        if ctl is not None:
            ctl._ticked = 0.0
            ctl.tick()


def test_plan_page_follows_streets_and_drives_it(app, tmp_path, town):
    from qmdesk.window import MainWindow
    old = tilemap.renderer().library
    tilemap.renderer().library = town
    try:
        ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
        window = MainWindow(ctl, splash=False)
        window.show()
        window.open_page("Plan")
        page = window.pages["Plan"]
        stops = [HOME, (HOME[0], HOME[1] + 0.008), (HOME[0] + 0.006, HOME[1] + 0.008)]
        for p in stops:
            page._add(*p)
            page.join()
            run(app, 0.1)
        assert page.plan is not None and any(page.plan.names) and not page.notice.isVisible()
        assert page.directions.count() >= 3 and page.b_drive.isEnabled()
        # Move the last stop, then take it away: the drive is planned again each time.
        before = page.plan.length
        page._moved(2, HOME[0] + 0.009, HOME[1] + 0.008)
        page.join()
        run(app, 0.1)
        assert page.plan.length > before
        page._removed(2)
        page.join()
        run(app, 0.1)
        assert len(page.stops) == 2
        page._add(*stops[2])
        page.join()
        run(app, 0.1)
        page.name.setText("Test drive")
        page._drive()
        assert ctl.nav is not None and ctl.prefs["guiding"].endswith("Test drive.geojson")
        assert window.stack.currentWidget() is window.pages["Wardrive"]
        run(app, 1.5, ctl)
        ward = window.pages["Wardrive"]
        ward.refresh()
        assert ward.nav.isVisible() and ward.nav.what.text()
        assert not ward.live_box.isVisible()           # the map gets the page while guiding
        # The demo car drives the plan, so guidance moves along it.
        start = ctl.nav.along
        run(app, 3.0, ctl)
        assert ctl.nav.along > start and not ctl.nav.off_route
        assert ctl.voice.spoken and ctl.voice.spoken[0].startswith("Head")
        ward._end_guidance()
        assert ctl.nav is None and ctl.prefs["guiding"] == "" and not ward.nav.isVisible()
        assert ward.live_box.isVisible()
        # A saved plan opens with its streets, without planning them again.
        page.legs.clear()
        page._thread = None
        page.open_path(ctl.prefs["plan"])
        assert page.plan is not None and any(page.plan.names) and page._thread is None
        ctl.close()
    finally:
        tilemap.renderer().library = old


def test_guidance_comes_back_after_a_restart(app, tmp_path):
    from qmdesk.plans import save_plan
    from qmdesk.window import MainWindow
    a = HOME
    plan = Plan([a, east(a, 500), north(east(a, 500), 400)])
    path = save_plan(tmp_path, "Resume me", plan.points, plan, stops=[a, north(east(a, 500), 400)])
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    ctl.prefs["guiding"] = str(path)
    window = MainWindow(ctl, splash=False)
    run(app, 0.3)
    assert ctl.nav is not None and ctl.prefs["plan"] == str(path)
    window.pages["Wardrive"].refresh()
    assert window.pages["Wardrive"].nav.isVisibleTo(window)
    ctl.close()
