"""The drive planner (tour.Tour) on towns with one-way streets and dead ends, the shortest order of destinations,
and what the Plan page does with them: pins that can be dragged, a time on each choice, plans kept ready."""

import itertools
import random
import threading
import time

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

from qmdesk import offline, plans, roads, tour
from qmdesk.core import distance_m
from qmdesk.roads import Area, RoadGraph, RoadNetwork, best_order, cover_area, square_key
from mapfixture import make_town
from test_plan_cover import HOME, east, north, wait_plan
from test_plan_routes import open_window, shut

BLOCK = 0.0014


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(scope="module")
def streets(tmp_path_factory):
    folder = tmp_path_factory.mktemp("maps")
    make_town(folder / "Town.pmtiles", offline.area_around(*HOME, 7), maxzoom=15)
    return offline.Library(folder)


def rough_town(seed, size=11, oneway=0.35):
    """Uneven blocks, missing streets, one-way streets and courts: what a real town does to a planner."""
    r = random.Random(seed)
    at = {(i, j): (HOME[0] + (i + r.uniform(-.25, .25)) * BLOCK, HOME[1] + (j + r.uniform(-.25, .25)) * BLOCK)
          for i in range(size) for j in range(size)}
    lines = []
    for i in range(size):
        for across in (True, False):
            way = r.choice((1, -1)) if r.random() < oneway else 0
            for j in range(size - 1):
                if r.random() < .82:
                    a, b = ((i, j), (i, j + 1)) if across else ((j, i), (j + 1, i))
                    lines.append(("minor", "%s %d" % ("Row" if across else "Col", i), way, [at[a], at[b]]))
    for k in range(size * size // 5):
        a = at[r.randrange(size), r.randrange(size)]
        lines.append(("minor", "Court %d" % k, 0,
                      [a, (a[0] + BLOCK * r.uniform(-.4, .4), a[1] + BLOCK * r.uniform(-.4, .4))]))
    g = RoadGraph()
    g.add_lines(lines)
    return g


def legal_pieces(graph, ids):
    for u, v in zip(ids, ids[1:]):
        assert v in graph.adj[u] and graph.adj[u][v][3], "the drive jumps, or goes against a one-way street"
    return {(min(u, v), max(u, v)) for u, v in zip(ids, ids[1:])}


@pytest.mark.parametrize("seed", range(8))
@pytest.mark.parametrize("finish", ["start", "end", "anywhere"])
def test_one_way_streets_never_spoil_the_whole_plan(seed, finish):
    g = rough_town(seed)
    area = Area([square_key(*HOME)])
    start, end = north(east(HOME, 300), 300), north(east(HOME, 900), 800)
    ids, facts = cover_area(g, area, start, end, finish)
    assert ids, facts
    driven = legal_pieces(g, ids)
    if finish == "start":
        assert distance_m(g.nodes[ids[0]], g.nodes[ids[-1]]) <= roads.NEAREST_M
    # Whatever is not driven is what no car could get to or away from, and is owned up to (but for the last few
    # metres of a street that ends just inside).
    left = [metres for u, row in enumerate(g.adj) for v, (metres, *_rest) in row.items()
            if u < v and (u, v) not in driven and area.contains(*(
                (g.nodes[u][k] + g.nodes[v][k]) / 2 for k in (0, 1)))]
    assert sum(left) <= facts["missed_m"] + 3 * roads.INSIDE_LEAST_M
    assert facts["missed_m"] < 0.2 * facts["area_m"]


def test_a_tour_is_always_found_where_every_street_can_be_come_back_from():
    for seed in range(12):
        g = rough_town(seed, 9, 0.5)
        for reach in (0.0, 250.0):
            made = roads.Coverage(g, Area([square_key(*HOME)]), None, None, "start", None, reach)
            made._open_tour = None              # not needed
            assert made.plan() is not None, (seed, reach)


def test_one_cut_off_street_is_left_out_and_counted():
    a, b, c, d = HOME, east(HOME, 200), north(east(HOME, 200), 200), north(HOME, 200)
    g = RoadGraph()
    g.add_lines([("minor", "Loop", 0, [a, b, c, d, a]), ("minor", "No way back", 1, [c, north(c, 150)])])
    ids, facts = cover_area(g, Area([square_key(*HOME)]), a, finish="start")
    legal_pieces(g, ids)
    assert facts["missed"] == 1 and 140 < facts["missed_m"] < 160 and facts["street_m"] < facts["area_m"]


def test_the_way_back_is_looked_for_further_out():
    """A one-way pair that only meets again 1 km past the area: found, so no street is left out."""
    s, w, n, _e = roads.square_box(square_key(*HOME))
    a = (n - 0.004, w + 0.004)
    b, far, back = north(a, 300), north(a, 1500), north(east(a, 60), 1500)
    net = RoadNetwork(online=None)
    net.ensure = lambda *args, **kwargs: True
    net.graph.add_lines([("minor", "Up", 1, [a, b, far]), ("minor", "Over", 1, [far, back]),
                         ("minor", "Down", 1, [back, east(a, 60)]), ("minor", "Home", 0, [east(a, 60), a])])
    points, _names, _j, facts = net.cover(Area([square_key(*HOME)]), a, None, "start")
    assert points and facts["missed"] == 0
    assert max(p[0] for p in points) > n + roads.REGION_PAD_M / 111320.0


def test_straight_on_before_turning():
    g = RoadGraph()
    for i in range(6):
        g.add_lines([("minor", "Row %d" % i, 0, [east(north(HOME, i * 100), j * 100) for j in range(6)]),
                     ("minor", "Col %d" % i, 0, [north(east(HOME, i * 100), j * 100) for j in range(6)])])
    ids, _facts = cover_area(g, Area([square_key(*HOME)]), HOME, finish="start")
    points, names, junctions = g.leg(ids)
    legal_pieces(g, ids)
    back = sum(1 for a, c in zip(ids, ids[2:]) if a == c)
    changes = sum(1 for a, b in zip(names, names[1:]) if a != b)
    assert back == 0 and changes <= 40          # 60 blocks and 16 of them again


# The order of destinations
@pytest.mark.parametrize("ends", [False, True])
def test_best_order_is_the_cheapest(ends):
    r = random.Random(4)
    for n in (3, 5, 7):
        table = [[0 if i == j else r.uniform(1, 100) for j in range(n)] for i in range(n)]
        cost = lambda way: sum(table[a][b] for a, b in zip(way, way[1:]))
        tail = [n - 1] if ends else []
        best = min(([0] + list(p) + tail for p in itertools.permutations(range(1, n - len(tail)))), key=cost)
        got = best_order(table, ends)
        assert cost(got) == pytest.approx(cost(best)) and got[0] == 0 and sorted(got) == list(range(n))
        assert not ends or got[-1] == n - 1


def test_many_stops_are_put_in_order_quickly():
    r = random.Random(1)
    spots = [(r.random(), r.random()) for _ in range(40)]
    table = [[((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5 * 10000 for b in spots] for a in spots]
    started = time.monotonic()
    way = best_order(table, True)
    assert time.monotonic() - started < 5
    assert way[0] == 0 and way[-1] == 39 and sorted(way) == list(range(40))
    assert sum(table[a][b] for a, b in zip(way, way[1:])) < 70000       # as they came: about 200,000


def test_a_long_trip_reads_the_streets_along_it():
    a, b = (40.0, -83.0), (40.4, -82.0)
    tiles = RoadNetwork._strip(a, b, 14, 900)
    assert tiles and len(tiles) <= 1200
    for p in (a, b, ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)):
        x, y, _x, _y = offline.tile_range((p[1], p[0], p[1], p[0]), 14)
        assert (x, y) in tiles
    assert RoadNetwork._strip(a, (45.0, -60.0), 14, 900) is None


def test_online_pieces_are_read_several_at_once():
    class Slow:
        maxzoom = 14
        most = now = 0
        lock = threading.Lock()

        def fetch_now(self, z, x, y):
            with self.lock:
                self.now += 1
                self.most = max(self.most, self.now)
            time.sleep(0.02)
            with self.lock:
                self.now -= 1
            return None

    source = Slow()
    net = RoadNetwork(None, online=source)
    assert net.ensure(bbox=(-83.0, 40.0, -82.9, 40.1))
    assert 2 <= source.most <= roads.READERS and net.failed > 4


# The planner thread
def test_a_newer_plan_drops_the_older_one_and_spare_plans(app, monkeypatch):
    begun, made, done, spare = threading.Event(), [], [], []

    def job(work, _net, progress):
        if work["name"] == "slow":
            begun.set()
            for n in range(500):
                time.sleep(0.01)
                progress(n, 500)
        made.append(work["name"])
        return {"ok": True, "name": work["name"]}

    monkeypatch.setattr(plans, "run_job", job)
    planner = plans.Planner(object())
    planner.done.connect(lambda n, a: done.append((n, a["name"])))
    planner.spare.connect(lambda k, a: spare.append((k, a["name"])))
    planner.ask({"name": "slow"})
    assert begun.wait(3)
    number = planner.ask({"name": "new"})
    planner.ahead([("k", {"name": "ahead"})])
    end = time.time() + 5
    while time.time() < end and not spare:
        app.processEvents()
        time.sleep(0.01)
    assert done == [(number, "new")] and spare == [("k", "ahead")] and made == ["new", "ahead"]


# The page
@pytest.fixture
def page(app, tmp_path, streets):
    ctl, w = open_window(tmp_path, here=HOME)
    w.open_page("Plan")
    p = w.pages["Plan"]
    p.planner.net = RoadNetwork(streets, online=None)
    yield p
    shut(w, ctl)


def settle(app, page, ready, seconds=15):
    end = time.time() + seconds
    while time.time() < end and not ready():
        app.processEvents()
        time.sleep(0.01)
    assert ready()


def test_each_choice_shows_its_time_and_changing_it_is_instant(app, page):
    page._tap(*HOME)
    wait_plan(app, page)
    settle(app, page, lambda: all("\n" in b.text() for b in page.cover_buttons.values()))
    asked, whole = page.planner.number, page.result["facts"]["street_m"]
    page.cover_buttons["quick"].click()
    assert not page.pending and page.planner.number == asked and page.b_go.isEnabled()
    assert page.result["facts"]["street_m"] < whole
    page._undo()
    assert not page.pending and page.coverage == "complete" and page.result["facts"]["street_m"] == whole
    page._clear()
    assert [b.text() for b in page.cover_buttons.values()] == ["Quick", "Thorough", "Complete"]


def mouse(widget, kind, at):
    held = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseButtonRelease else Qt.MouseButton.LeftButton
    QApplication.sendEvent(widget, QMouseEvent(kind, at, widget.mapToGlobal(at), Qt.MouseButton.LeftButton, held,
                                               Qt.KeyboardModifier.NoModifier))


@pytest.mark.parametrize("finger", [False, True])
def test_a_pin_is_dragged_and_the_map_stays(app, page, finger):
    page._tap(*HOME)
    page.set_mode("start")
    page._tap(*HOME)
    assert page.mode == "squares" and page.start == HOME      # the next tap must not end the drive by surprise
    wait_plan(app, page)
    m = page.map
    m.center, m.zoom = HOME, 15
    centre, at = m.center, m.to_screen(*HOME) - QPointF(0, 20)
    to = at + QPointF(60, 40)
    if finger:
        m.touch({1: at})
        m.touch({1: at + QPointF(20, 20)})
        m.touch({1: to})
        m.touch({})
    else:
        mouse(m, QEvent.Type.MouseButtonPress, at)
        mouse(m, QEvent.Type.MouseMove, at + QPointF(20, 20))
        mouse(m, QEvent.Type.MouseMove, to)
        mouse(m, QEvent.Type.MouseButtonRelease, to)
    spot = m.to_screen(*page.start)
    want = m.to_screen(*HOME) + QPointF(60, 40)
    assert m.center == centre and abs(spot.x() - want.x()) < 1 and abs(spot.y() - want.y()) < 1
    assert page.squares == [square_key(*HOME)] and page.pending
    page._undo()
    assert page.start == HOME
    # A second finger makes it a pinch: the pin goes back.
    m.touch({1: at})
    m.touch({1: to})
    m.touch({1: to, 2: at})
    assert m.start_pin == HOME
    m.touch({}, cancel=True)


def test_a_pin_tapped_again_comes_out(app, page):
    page._tap(*HOME)
    page.set_mode("start")
    page._tap(*HOME)
    page.set_mode("start")
    assert "remove" in page.hint.text()
    page._tap(*HOME)
    assert page.start is None and page.map.start_pin is None and "starts" in page.hint.text()


def test_finishing_at_the_end_pin_asks_for_one(app, page):
    page._tap(*HOME)
    page.finish.setCurrentIndex(page.finish.findData("end"))
    assert page.mode == "end"
    page._tap(*east(HOME, 600))
    assert page.end is not None and page.finish.currentData() == "end"


def test_shortest_order_keeps_names_with_their_stops(app, page):
    page.set_mode("stops")
    far, near, middle = east(HOME, 3000), east(HOME, 1000), east(HOME, 2000)
    page._tap(*far)
    assert not page.b_order.isVisibleTo(page)
    page._tap(*near)
    page._tap(*middle)
    panel = page.workspace
    panel.stop_name.setText("Depot")
    panel.stop_name.textEdited.emit("Depot")            # the first one: far
    wait_plan(app, page)
    before = page.result["plan"].length
    assert page.b_order.isVisibleTo(page)
    page.b_order.click()
    wait_plan(app, page)
    assert page.stops == [near, middle, far] and page.map.stops == page.stops
    assert page.workspace.edits.labels["3"]["name"] == "Depot" and "1" not in page.workspace.edits.labels
    assert page.result["plan"].length < before
    page._undo()
    assert page.stops == [far, near, middle] and page.workspace.edits.labels["1"]["name"] == "Depot"


def test_start_drive_stays_in_view(app, page):
    page.window().resize(800, 480)
    app.processEvents()
    assert not page.workspace.stop_box.isVisibleTo(page) and not page.workspace.notes.isVisibleTo(page)
    page._tap(*HOME)
    wait_plan(app, page)
    bar = page.scroll.verticalScrollBar()
    for spot in (0, bar.maximum()):
        bar.setValue(spot)
        assert page.side.rect().contains(page.b_go.geometry())


def test_unions():
    u = tour.Union()
    assert u.join(1, 2) and u.join(3, 4) and u.join(2, 3) and not u.join(1, 4)
    assert u.find(1) == u.find(4) != u.find(5)
