"""The audit of 0.2.49: what a whole-app sweep found, each pinned here."""

import os

import pytest
from PySide6.QtWidgets import QApplication

from quartermaster import config

from qmdesk.core import Controller


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_closing_during_a_wardrive_does_not_start_listening_for_aircraft_again(tmp_path, monkeypatch):
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    ctl.start()
    ctl.start_wardrive()
    opened = []
    monkeypatch.setattr(ctl, "sky_open", lambda for_drive=None: opened.append(for_drive))
    # The RTL-SDR tab was listening when the drive took its stick; then the app is closed mid-drive.
    ctl.demo, ctl._sky_resume = False, True
    ctl.cfg["adsb"] = "auto"
    try:
        ctl.close()
    finally:
        ctl.demo = True
    assert opened == [] and ctl.sky is None


def live_rows(n):
    rows = []
    for i in range(n):
        rssi = None if i % 7 == 0 else -40 - (i * 13) % 50
        rows.append({"kind": "wifi", "type": "Wi-Fi", "name": "n%03d" % ((i * 37) % n), "mac": "00:11:22:33:%02x:%02x"
                     % (i // 256, i % 256), "channel": 1 + i % 11, "band": "2.4", "security": "WPA2",
                     "rssi": rssi, "best": rssi, "sightings": i % 5, "age": float(i % 9), "since": 99,
                     "ignored": False})
    return rows


def test_the_live_list_sorts_as_qt_did_with_far_fewer_calls(app, monkeypatch):
    """The live list sorts its rows itself, once per refill, instead of Qt asking two values per comparison: the same
    order (equal values stay newest first), at a fraction of the cost."""
    from PySide6.QtCore import QSortFilterProxyModel, Qt
    from qmdesk.wardrive import COL, LiveModel, SortProxy
    rows = live_rows(400)
    for col in (COL["Signal"], COL["Name"], COL["Last"], COL["Ch"], COL["Seen"]):
        for order in (Qt.SortOrder.AscendingOrder, Qt.SortOrder.DescendingOrder):
            qt_model, qt_proxy = LiveModel(), QSortFilterProxyModel()
            qt_proxy.setSortRole(Qt.ItemDataRole.UserRole)
            qt_proxy.setSourceModel(qt_model)
            qt_model.set_rows(list(rows))
            qt_proxy.sort(col, order)
            key = LiveModel._SORT[col]
            want = [key(qt_model, qt_model.rows[qt_proxy.mapToSource(qt_proxy.index(r, 0)).row()])
                    for r in range(qt_proxy.rowCount())]
            model, proxy = LiveModel(), SortProxy()
            proxy.setSourceModel(model)
            proxy.sort(col, order)
            model.set_rows(list(rows))          # refilled after the header was clicked: sorted as it goes in
            shown = [model.rows[proxy.mapToSource(proxy.index(r, 0)).row()] for r in range(proxy.rowCount())]
            assert [key(model, row) for row in shown] == want, (col, order)        # Qt's order of values
            for a, b in zip(shown, shown[1:]):
                if key(model, a) == key(model, b):                               # equal: newest first, as heard
                    assert rows.index(a) < rows.index(b)
    calls = []
    real = LiveModel.data
    monkeypatch.setattr(LiveModel, "data", lambda self, *a: calls.append(1) or real(self, *a))
    model.set_rows(list(rows))
    assert len(calls) < 50          # was two for every comparison: some 7,000 for 400 rows


def test_the_live_list_filter_keeps_the_sorted_order(app, tmp_path):
    from PySide6.QtCore import Qt
    from qmdesk.wardrive import COL
    from qmdesk.window import MainWindow
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    window = MainWindow(ctl, splash=False)
    window.timer.stop()
    page = window.pages["Wardrive"]
    page.table.sortByColumn(COL["Signal"], Qt.SortOrder.DescendingOrder)
    page.model.set_rows(live_rows(120))
    page.proxy.setFilterFixedString("n01")
    shown = [page.model.rows[page.proxy.mapToSource(page.proxy.index(r, 0)).row()] for r in
             range(page.proxy.rowCount())]
    assert shown and all("n01" in r["name"] for r in shown)
    signals = [r["rssi"] if r["rssi"] is not None else -999 for r in shown]
    assert signals == sorted(signals, reverse=True)
    assert page.table.horizontalHeader().sortIndicatorSection() == COL["Signal"]
    ctl.close()


def busy_sky_map(app, trail_points=600):
    """A Wardrive map with planes on long trails, as rtl_adsb gives them after five minutes of a plane."""
    from qmdesk import drivefeeds
    from qmdesk.core import DEMO_START, DemoGps, DemoSky
    m = drivefeeds.WardriveMap()
    m.resize(700, 450)
    m.following = False
    planes = drivefeeds.sky_planes(DemoSky(DemoGps(DEMO_START)), DEMO_START, lookup=lambda code: {})
    for k, plane in enumerate(planes):
        plane["gs"] = 0
        plane["trail"] = [(plane["lat"] - 0.0004 * i, plane["lon"] - 0.0006 * i + 0.00001 * k)
                          for i in range(trail_points, 0, -1)]
    m.center, m.zoom = (planes[0]["lat"], planes[0]["lon"]), 10
    m.set_planes(planes)
    m.show()
    app.processEvents()
    return m, planes


def test_plane_trails_are_placed_once_not_on_every_frame(app, monkeypatch):
    from qmdesk import drivefeeds
    m, planes = busy_sky_map(app)
    try:
        m.grab()
        asked = []
        real = drivefeeds.WardriveMap.to_screen
        monkeypatch.setattr(drivefeeds.WardriveMap, "to_screen", lambda self, *a: asked.append(1) or real(self, *a))
        for _ in range(3):
            m.grab()
        # Each frame places each plane, not every point of every trail (600 a plane).
        assert len(asked) < 3 * 4 * len(planes)
        # A new trail, a pan, or a new zoom draws it where it belongs.
        before = m.grab().toImage()
        m.zoom = 11
        after = m.grab().toImage()
        assert before != after
    finally:
        m.close()


def test_plane_trails_and_labels_draw_as_they_did(app):
    """The trail and the label pictures land where drawing them straight on the map put them."""
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QImage, QPainter, QPainterPath, QPen, QColor
    from qmdesk import drivefeeds
    m, planes = busy_sky_map(app, trail_points=40)
    try:
        plane = planes[0]
        pt = m.to_screen(plane["lat"], plane["lon"])
        path, last = m._trail_path(plane, m.zoom)
        origin = m._origin()
        cached = QImage(700, 450, QImage.Format.Format_ARGB32_Premultiplied)
        straight = QImage(cached)
        for img, draw in ((cached, "cached"), (straight, "straight")):
            img.fill(Qt.GlobalColor.black)
            p = QPainter(img)
            p.setPen(QPen(QColor("#ffffff"), 2))
            if draw == "cached":
                p.translate(-origin[0], -origin[1])
                p.drawPath(path)
                p.translate(origin[0], origin[1])
                p.drawLine(QPointF(last.x() - origin[0], last.y() - origin[1]), pt)
            else:
                old = QPainterPath(m.to_screen(*plane["trail"][0]))
                for lat, lon in plane["trail"][1:]:
                    old.lineTo(m.to_screen(lat, lon))
                old.lineTo(pt)
                p.drawPath(old)
            p.end()
        lit = lambda img: {(x, y) for x in range(0, 700, 3) for y in range(0, 450, 3)  # noqa: E731
                           if QColor(img.pixel(x, y)).lightness() > 128}
        a, b = lit(cached), lit(straight)
        assert a and len(a ^ b) <= 0.05 * len(a | b)
        # One picture for one label, kept while its words stay.
        held = len(drivefeeds._LABELS)
        m.grab()
        m.grab()
        assert len(drivefeeds._LABELS) == held or len(drivefeeds._LABELS) <= drivefeeds.LABELS_KEPT
        pictures = dict(drivefeeds._LABELS)
        m.grab()
        assert all(drivefeeds._LABELS.get(k) is v for k, v in pictures.items())
    finally:
        m.close()


def test_the_radar_sweep_looks_the_same_drawn_as_a_slice(app, monkeypatch):
    """The sweep's glow is filled over its own slice of the scope, not the whole scope, on every frame."""
    from PySide6.QtGui import QColor
    from qmdesk import reconpage
    radar = reconpage.Radar()
    radar.resize(420, 420)
    radar.running = True
    for angle in (0, 47, 200, 359):
        radar.angle = angle
        monkeypatch.setattr(reconpage, "SWEEP_SPAN", 360)       # the whole scope, as it was drawn
        whole = radar.grab().toImage()
        monkeypatch.setattr(reconpage, "SWEEP_SPAN", 37)
        slice_ = radar.grab().toImage()
        differ = 0
        for x in range(0, 420, 2):
            for y in range(0, 420, 2):
                a, b = QColor(whole.pixel(x, y)), QColor(slice_.pixel(x, y))
                if max(abs(a.red() - b.red()), abs(a.green() - b.green()), abs(a.blue() - b.blue())) > 40:
                    differ += 1
        assert differ <= 12, angle
