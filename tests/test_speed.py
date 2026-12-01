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
