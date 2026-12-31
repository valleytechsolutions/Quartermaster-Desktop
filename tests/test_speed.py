"""The speed pass: maps draw their heat, route and dots from cached pictures, the live list sorts in Qt, the drive's
distance grows a piece at a time, and Stop never waits on a Wi-Fi sweep under way."""

import random
import threading
import time

import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication

from quartermaster import wifi

from qmdesk import tilemap
from qmdesk.core import distance_m


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def busy_map(app, n=4000):
    m = tilemap.TileMap(online=False)
    m.resize(800, 500)
    m.following = False
    m.center = (40.0, -105.0)
    m.zoom = 15
    rnd = random.Random(5)
    m.route = [(40.0 + i * 2e-5, -105.0 + 1e-5 * (i % 40), (i % 10) / 10) for i in range(600)]
    m.heat = [(40.0 + rnd.gauss(0, .004), -105.0 + rnd.gauss(0, .005), 1.0) for _ in range(n)]
    m.points = [(lat, lon, QColor("#ff2050"), 6.0) for lat, lon, _ in m.heat]
    m.show()
    app.processEvents()
    return m


def test_map_layers_are_drawn_once_and_reused(app):
    m = busy_map(app)
    try:
        m.repaint()
        images = {name: layer["image"].cacheKey() for name, layer in m._layers.items()}
        assert set(images) == {"heat", "route", "points"}
        # The arrow moving and a small pan reuse the pictures.
        m.set_position(40.0, -105.0, 90, center=False)
        lat, lon = m.to_latlon(QPointF(m.width() / 2 + 40, m.height() / 2 + 25))
        m.center = (lat, lon)
        m.repaint()
        assert {name: layer["image"].cacheKey() for name, layer in m._layers.items()} == images
        # New dots draw the dots again, and only them.
        m.set_points(list(m.points[:100]))
        m.repaint()
        assert m._layers["points"]["image"].cacheKey() != images["points"]
        assert m._layers["heat"]["image"].cacheKey() == images["heat"]
        # A pan past the margin, or a new zoom, draws them again where the map now is.
        m.center = m.to_latlon(QPointF(m.width() / 2 + tilemap.LAYER_MARGIN + 50, m.height() / 2))
        m.repaint()
        assert m._layers["heat"]["image"].cacheKey() != images["heat"]
        m.zoom = 16
        m.repaint()
        assert m._layers["heat"]["zoom"] == 16
        # Between zoom levels, while fingers pinch, the pictures are only stretched.
        held = m._layers["points"]["image"].cacheKey()
        m.zoom = 16.3
        m.repaint()
        assert m._layers["points"]["image"].cacheKey() == held
    finally:
        m.close()


def test_cached_dots_land_where_they_belong(app):
    m = busy_map(app, n=0)
    try:
        m.heat, m.route = [], []
        spot = m.to_latlon(QPointF(300, 200))
        m.set_points([(spot[0], spot[1], QColor("#ff2050"), 6.0)])
        m.center = m.to_latlon(QPointF(m.width() / 2 + 30, m.height() / 2))     # within the margin
        image = m.grab().toImage()
        pt = m.to_screen(*spot)
        color = image.pixelColor(int(pt.x() * image.devicePixelRatio()), int(pt.y() * image.devicePixelRatio()))
        assert color.red() > 200 and color.green() < 90, color.name()
    finally:
        m.close()


def test_busy_map_draws_fast(app):
    m = busy_map(app, n=20000)
    try:
        m.repaint()
        start = time.perf_counter()
        for i in range(10):
            m.set_position(40.0 + i * 1e-5, -105.0, 0)
            m.repaint()
        assert (time.perf_counter() - start) / 10 < 0.12       # was about half a second a frame
    finally:
        m.close()


def test_drive_distance_adds_only_the_new_part():
    from qmdesk.wardrive import WardrivePage

    class Ctl:
        route = []

    class Page:
        ctl = Ctl()

    page, route = Page(), Ctl.route
    for i in range(40):
        route.append((40 + i * 1e-4, -105 + (i % 3) * 1e-4, 0))
        if i % 4 == 0:
            route[-1] = route[-1][:2] + (7,)            # finds added to the last point
        whole = sum(distance_m(a[:2], b[:2]) for a, b in zip(route, route[1:]))
        assert abs(WardrivePage.distance(page) - whole) < 1e-6
    Ctl.route = [(1.0, 1.0, 0)]                          # a new drive
    assert WardrivePage.distance(page) == 0


def test_live_list_sorts_by_real_values(app):
    from qmdesk.wardrive import COL, LiveModel, SortProxy
    model, proxy = LiveModel(), SortProxy()
    proxy.setSourceModel(model)
    rows = []
    for i, rssi in enumerate((-80, -45, None, -62)):
        rows.append({"kind": "wifi", "type": "Wi-Fi", "name": "n%d" % i, "mac": "00:11:22:33:44:%02d" % i,
                     "channel": 6, "band": "2.4", "security": "WPA2", "rssi": rssi, "best": rssi,
                     "sightings": i, "age": 1.0, "since": 99, "ignored": False})
    model.set_rows(rows)
    proxy.sort(COL["Signal"], Qt.SortOrder.DescendingOrder)
    order = [proxy.index(r, COL["Name"]).data() for r in range(proxy.rowCount())]
    assert order == ["n1", "n3", "n0", "n2"]


def test_stop_does_not_wait_for_a_sweep(monkeypatch):
    release = threading.Event()
    handed = []

    class SlowScanner:
        def __init__(self, adapter):
            self.adapter, self.interface, self.last_error = adapter, adapter["interface"], ""

        def scan(self):
            release.wait(10)        # a long sweep on a tri-band adapter
            return [{"bssid": "x"}]

    fleet = wifi.WifiFleet([{"interface": "wlan1"}], lambda nets, a: handed.append(nets), scanner=SlowScanner)
    fleet.start()
    time.sleep(0.1)
    start = time.monotonic()
    fleet.stop()
    assert time.monotonic() - start < 1.5
    release.set()
    time.sleep(0.2)
    assert handed == []         # the sweep that came back after Stop was not handed on


# The second pass: tables that are refilled, the list nobody sees, and the once-a-second floor

def demo_window(app, tmp_path, size=(1280, 800)):
    import os
    from quartermaster import config
    from qmdesk import enginefit
    from qmdesk.core import Controller
    from qmdesk.window import MainWindow
    enginefit.apply()
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    window = MainWindow(ctl, splash=False)
    window.timer.stop()                 # the test says when a second passes
    window.resize(*size)
    window.show()
    settle(app)
    return ctl, window


def settle(app, rounds=5):
    for _ in range(rounds):
        app.processEvents()


def table_shape(t):
    return ([t.columnWidth(c) for c in range(t.columnCount())],
            [t.isColumnHidden(c) for c in range(t.columnCount())],
            [int(t.horizontalHeader().sectionResizeMode(c).value) for c in range(t.columnCount())])


def test_a_table_refilled_with_the_same_rows_does_not_measure_every_row_for_every_cell(app):
    from PySide6.QtWidgets import QHeaderView
    from qmdesk import widgets
    from qmdesk.pages import cell, fit_columns, table
    t = table(["Name"] + ["Column %d" % n for n in range(1, 12)], stretch=3)
    fit_columns(t, range(12))
    t.resize(1400, 700)
    t.show()

    def fill(name="TST"):
        t.setRowCount(80)
        with widgets.filling(t):
            for row in range(80):
                for col in range(12):
                    t.setItem(row, col, cell("%s%d" % (name, row) if col == 0 else "%d ft" % (row * col)))

    try:
        fill()
        settle(app)                     # the row count settles: from here on every fill is a refill
        before = table_shape(t)
        took = []
        for _ in range(3):
            start = time.perf_counter()
            fill()
            took.append(time.perf_counter() - start)
            settle(app)
        # It was about a second for 80 rows on a fast computer, every second. Held, it is some 25 ms.
        assert min(took) < 0.3, took
        # The same widths, the same columns shown, and every column sizing itself to its contents again.
        assert table_shape(t) == before
        modes = set(before[2]) - {int(QHeaderView.ResizeMode.Stretch.value)}
        assert modes == {int(QHeaderView.ResizeMode.ResizeToContents.value)}
        # A fill that fails half way still gives the columns back.
        with pytest.raises(RuntimeError):
            with widgets.filling(t):
                raise RuntimeError("stopped half way")
        assert table_shape(t) == before
        # And the columns still follow what is in them: a longer name widens its column.
        fill("A VERY LONG CALLSIGN INDEED ")
        settle(app)
        assert t.columnWidth(0) > before[0][0]
    finally:
        t.close()
        t.deleteLater()


def test_a_crowded_sky_is_listed_quickly_and_keeps_its_rows(app, tmp_path):
    from qmdesk import core
    ctl, window = demo_window(app, tmp_path)
    try:
        page = window.pages["Aircraft"]
        window.open_page("Aircraft")
        sky = ctl.sky_open()
        rnd = random.Random(1)
        while len(sky.seen) < 80:
            code = "a%05x" % rnd.randrange(1 << 20)
            sky.seen[code] = core.DemoPlane(code, "TST%d" % len(sky.seen), 39.96 + rnd.uniform(-0.3, 0.3),
                                            -82.99 + rnd.uniform(-0.3, 0.3), rnd.uniform(0, 360), 30000, 400)
        page.refresh()
        settle(app)
        assert page.list.count() == 80
        first, took = page.list.item(0), []
        for _ in range(3):
            start = time.perf_counter()
            page.refresh()
            took.append(time.perf_counter() - start)
            settle(app)
        assert min(took) < 0.3, took
        assert page.list.count() == 80 and page.list.item(0) is first
    finally:
        ctl.sky_close()
        window.close()
        ctl.close()


def test_the_sensors_table_is_refilled_in_a_blink(app, tmp_path):
    ctl, window = demo_window(app, tmp_path)
    try:
        page = window.pages["Sensors"]
        window.open_page("Sensors")
        hub, rnd = ctl.sensor_hub, random.Random(3)
        fix = {"valid": True, "latitude": 39.96, "longitude": -82.99}

        def heard(ident, pressure):
            hub.feed({"model": "Ford", "type": "TPMS", "id": ident, "pressure_kPa": pressure, "rssi": -14.0,
                      "snr": 8.0, "freq": 315.0}, fix, time.time())
        idents = ["%08x" % rnd.randrange(1 << 32) for _ in range(100)]
        for ident in idents:
            heard(ident, 220)
        page.refresh()
        settle(app)
        assert page.table.rowCount() >= 100
        before = table_shape(page.table)
        took = []
        for k in range(3):
            heard(idents[k], 230 + k)   # one more message from one sensor: the whole table is filled again
            start = time.perf_counter()
            page.refresh()
            took.append(time.perf_counter() - start)
            settle(app)
        assert min(took) < 0.3, took    # it froze the window for three seconds each time
        assert table_shape(page.table)[1:] == before[1:]
    finally:
        window.close()
        ctl.close()


def test_the_live_list_rests_while_the_full_screen_map_hides_it(app, tmp_path):
    from qmdesk import wardrive
    ctl, window = demo_window(app, tmp_path)
    page = window.pages["Wardrive"]
    fills = []
    real = wardrive.LiveModel.set_rows

    def counted(model, rows):
        fills.append(len(rows))
        real(model, rows)
    wardrive.LiveModel.set_rows = counted
    try:
        ctl.start_wardrive()
        end = time.monotonic() + 8
        while time.monotonic() < end and not ctl.live():
            app.processEvents()
            time.sleep(0.05)
        page.refresh()
        assert fills and page.model.rowCount() == fills[-1]
        shown = len(fills)
        page.full_screen(True)
        settle(app)
        assert page.live_box.isHidden()
        for _ in range(3):
            page.refresh()
        assert len(fills) == shown      # nobody sees the list: it is not filled or sorted
        # The map, the counters and the bars go on as before.
        assert page.s_wifi.isVisible() and page.map.isVisible()
        time.sleep(1.6)                 # more is heard meanwhile
        page.refresh()
        page.full_screen(False)
        settle(app)
        assert len(fills) == shown + 1  # back on screen: filled at once, with what is known now
        # What it was filled with, not what is known a moment later: the scan goes on meanwhile.
        assert page.model.rowCount() == fills[-1] >= fills[shown - 1]
        page.refresh()
        assert len(fills) == shown + 2
    finally:
        wardrive.LiveModel.set_rows = real
        ctl.stop_wardrive(upload=False, save=False)
        window.close()
        ctl.close()


def test_a_second_of_the_window_asks_for_the_uploads_once_and_leaves_a_settled_top_bar_alone(app, tmp_path, monkeypatch):
    from quartermaster import accounts
    monkeypatch.setattr(accounts, "PATH", tmp_path / "accounts.json")
    ctl, window = demo_window(app, tmp_path)
    try:
        window.open_page("About")
        asked = []
        real = ctl.upload_status
        ctl.upload_status = lambda: (asked.append(1), real())[1]
        window.refresh()
        assert not asked                # without keys there is no reason to list the logs folder
        assert window.chip_up._full == "No upload keys"
        # With nothing new the upload chip is not touched: no layout and no repaint of the top bar every second.
        changes = []
        real_elide = window.chip_up._elide
        window.chip_up._elide = lambda: (changes.append(1), real_elide())[1]
        for _ in range(3):
            window.refresh()
        assert not changes
        assert not asked
        accounts.save({"wdgwars_key": "test"})
        window.refresh()
        assert len(asked) == 1          # the header and badges share one status
        assert window.chip_up._full == "Uploads done"
        # Asked for by itself, the badges still read the status themselves.
        del asked[:]
        window._badges()
        assert len(asked) == 1
        window.open_page("Settings")
        asked.clear()
        window.refresh()
        assert len(asked) == 1          # share the Settings count with the header too
        assert window.chip_up._full == "Uploads done"
    finally:
        window.close()
        ctl.close()


def test_planes_take_no_frames_from_a_map_that_is_not_on_screen(app):
    from qmdesk import drivefeeds
    m = drivefeeds.WardriveMap()
    m.resize(600, 400)
    from qmdesk.core import DEMO_START, DemoGps, DemoSky
    plane = drivefeeds.sky_planes(DemoSky(DemoGps(DEMO_START)), DEMO_START, lookup=lambda code: {})[0]
    assert plane["lat"] is not None and plane["gs"]
    m.center, m.zoom = (plane["lat"], plane["lon"]), 11
    m.set_planes([plane])
    assert not m._flying.isActive()     # not shown yet: nothing to draw
    m.show()
    app.processEvents()
    assert m._flying.isActive()
    m.hide()
    app.processEvents()
    assert not m._flying.isActive()     # another page is open: ten wake-ups a second saved
    m.set_planes([plane])
    assert not m._flying.isActive()
    m.show()
    app.processEvents()
    assert m._flying.isActive()         # and they fly again the moment the map is back
    m.set_planes([dict(plane, gs=0)])
    assert not m._flying.isActive()     # nothing moves: no frames
    m.close()


def test_points_land_in_the_same_place_after_the_map_moves(app):
    m = tilemap.TileMap(online=False)
    m.resize(800, 500)
    m.following = False
    for center, zoom in (((40.0, -105.0), 15), ((40.01, -105.02), 15), ((40.01, -105.02), 12.5),
                         ((-33.9, 151.2), 9), ((40.0, -105.0), 15)):
        m.center, m.zoom = center, zoom
        cx, cy = tilemap.world_px(center[0], center[1], zoom)
        for lat, lon in ((center[0] + 0.001, center[1] - 0.002), (center[0] - 0.02, center[1] + 0.03)):
            x, y = tilemap.world_px(lat, lon, zoom)
            spot = m.to_screen(lat, lon)
            assert abs(spot.x() - (x - cx + m.width() / 2)) < 1e-6
            assert abs(spot.y() - (y - cy + m.height() / 2)) < 1e-6
            back = m.to_latlon(spot)
            assert abs(back[0] - lat) < 1e-6 and abs(back[1] - lon) < 1e-6
    m.close()


def test_map_budget_is_shared_and_does_not_retain_closed_caches(monkeypatch):
    import gc
    import weakref
    from qmdesk import tilecache
    budget = tilecache.CacheBudget()
    monkeypatch.setattr(tilecache, "SHARED", budget)
    monkeypatch.setattr(tilecache, "CACHE_BYTES", 10)
    a, b = tilecache.TileCache(4), tilecache.TileCache(4)
    a.keep("same", "a", 4)
    b.keep("same", "b", 5)
    assert a.get("same") == "a"
    b.keep("new", "c", 3)
    assert b.get("same") is None and budget.used == a.used + b.used == 7
    a.keep("same", "d", 2)
    assert budget.used == 5
    ref = weakref.ref(b)
    del b
    gc.collect()
    assert ref() is None and budget.used == 2
    a.keep("big", "e", 11)
    assert len(a) == 1 and budget.used == 11
    a.clear()
    assert not budget.entries and not budget.used


def test_inactive_map_releases_drawing_memory_and_restores_the_view(app, monkeypatch):
    from qmdesk import tilecache
    monkeypatch.setattr(tilecache, "IDLE_MS", 0)
    m = busy_map(app)
    try:
        before = m.grab().toImage()
        center, zoom, route = m.center, m.zoom, m.route
        assert m._layers.used and m._projected.used and m._sprites.used
        m.hide()
        m.show()                 # do not evict a map the user immediately returned to
        app.processEvents()
        assert m._layers.used
        m.hide()
        app.processEvents()
        assert not any(c.used for c in (m._tiles, m._layers, m._projected, m._sprites))
        assert m.route is route and (m.center, m.zoom) == (center, zoom)
        m.show()
        assert m.grab().toImage() == before
    finally:
        m.close()


def test_table_fit_finishes_before_a_narrow_refill_returns(app):
    from qmdesk.pages import cell, filling, fit_columns, table
    view = table(["Column %d" % i for i in range(8)])
    fit_columns(view, range(8))

    def refill():
        with filling(view):
            for i in range(view.rowCount()):
                for j in range(view.columnCount()):
                    view.setItem(i, j, cell("Column number %d" % j))

    try:
        view.resize(980, 300)
        view.show()
        view.setRowCount(8)
        refill()
        app.processEvents()
        wide = sum(not view.isColumnHidden(i) for i in range(8))
        view.resize(300, 300)
        refill()
        # No extra event processing between the refill and the check.
        assert 0 < sum(not view.isColumnHidden(i) for i in range(8)) < wide
        assert view.horizontalScrollBar().maximum() == 0
        view.resize(980, 300)
        refill()
        assert sum(not view.isColumnHidden(i) for i in range(8)) == wide
    finally:
        view.close()
