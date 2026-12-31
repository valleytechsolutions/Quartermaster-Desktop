"""The Aircraft tab's overview: every plane in view without the map ever twitching, the Radar view, the small scope
that keeps the sky in sight, the kinds and the order of the list."""

import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import qmdesk
assert qmdesk.__version__          # imported for the engine's path it sets
from quartermaster import config
from qmdesk import skylist, skyscope
from qmdesk.core import Controller
from qmdesk.locate import bearing_distance
from qmdesk.skypage import AircraftPage, SkyMap, kinds_of, matches

HERE = (40.0, -105.0)


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def page(app, tmp_path):
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    page = AircraftPage(ctl)
    page.resize(1040, 660)
    page.show()
    ctl.sky_open()
    settle(app, page)
    yield page
    ctl.sky_close()
    page.close()
    ctl.close()


def settle(app, page, seconds=0.1):
    page.refresh()
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)


def plane(code, lat, lon, name=None):
    return (code, lat, lon, 90, 31000, name or code.upper(), [])


def row(code, **said):
    info = {"name": code.upper(), "military": "", "emergency": "", "family": "large", "model": "", "type_code": "",
            "what": "Airliner", "kind": "Airliner", "operator": "", "owner": "", "country": ""}
    info.update(said.pop("info", {}))
    base = {"code": code, "info": info, "km": None, "feet": None, "gs": None, "first": None, "rate": None,
            "lat": None, "lon": None, "bearing": None, "heading": None}
    base.update(said)
    return base


def test_with_no_gps_the_map_rests_until_a_plane_nears_its_edge(app):
    m = SkyMap()
    m.resize(700, 500)
    spots = [HERE, (40.3, -105.4), (39.7, -104.6)]
    m.show_all(spots)
    view = m.center, m.zoom
    for lat, lon in spots:
        pt = m.to_screen(lat, lon)
        assert 40 < pt.x() < 660 and 50 < pt.y() < 460
    m.show_all([HERE, (40.302, -105.402), (39.7, -104.598)])            # they flew a little: the map does not move
    assert (m.center, m.zoom) == view
    far = [HERE, (41.6, -107.0), (39.7, -104.6)]
    m.show_all(far)                                                     # one left the view
    assert m.zoom < view[1]
    assert all(m.rect().contains(m.to_screen(*spot).toPoint()) for spot in far)
    m.show_all(spots)                                                   # it is gone: closer again
    assert m.zoom == view[1]
    m.user_moved()
    assert m._fitted is None and not m.following
    m.deleteLater()


def test_with_a_gps_fix_you_stay_in_the_middle_with_every_plane_in_view(app):
    m = SkyMap()
    m.resize(700, 500)
    m.set_position(*HERE)
    spots = [(40.5, -105.9), (40.1, -105.2)]                            # all to one side
    m.show_all(spots, here=HERE)
    zoom = m.zoom
    assert m.center == HERE
    assert all(m.rect().contains(m.to_screen(*spot).toPoint()) for spot in spots)
    moved = (HERE[0] + 0.01, HERE[1] + 0.01)
    m.set_position(*moved)                                              # you drive: the map goes with you
    m.show_all(spots, here=moved)
    assert m.center == moved and m.zoom == zoom
    m.user_moved()                                                      # looking around: it stays put
    m.set_position(HERE[0] + 0.05, HERE[1])
    assert m.center == moved
    m.follow(True)
    assert m.center == (HERE[0] + 0.05, HERE[1])
    m.deleteLater()


def test_rings_carry_true_distances(app):
    m = SkyMap()
    m.resize(700, 500)
    m.set_position(*HERE)
    for miles in (False, True):
        m.ring_miles = miles
        for zoom in range(5, 15):
            m.zoom = zoom
            step = m.ring_every() * skyscope.unit_metres(miles)
            assert step / m.metres_per_px(HERE[0]) >= 70
            for at in m._ring_path(*HERE, step)[::9]:
                assert bearing_distance(HERE, at)[1] == pytest.approx(step, rel=0.02)
    m.grab()
    m.deleteLater()


def test_the_scope_puts_each_plane_where_it_is_from_you(app):
    m = SkyMap()
    m.resize(600, 600)
    m.set_position(*HERE)
    scope = skyscope.SkyScope(m, large=True)
    scope.resize(600, 600)
    m.planes = [plane("north", 40.2, -105.0), plane("east", 40.0, -104.8), plane("bad", float("nan"), -105.0)]
    rows = scope.rows()
    assert [r[0][0] for r in rows] == ["north", "east"]
    scope.fit(rows)
    c, r = scope.frame()
    north, east = (scope.place(c, r, b, d)[0] for _p, b, d in rows)
    assert abs(north.x() - c.x()) < 1 and north.y() < c.y() - 20
    assert abs(east.y() - c.y()) < 1 and east.x() > c.x() + 20
    assert scope.ring() * skyscope.RINGS >= 22.3                        # km: the furthest is on it
    assert scope.plane_at(north + QPointF(5, 5)) == "north" and scope.plane_at(QPointF(3, 3)) is None
    # Set closer by hand, a plane past the last ring waits on the rim, still there to be tapped.
    scope.step = 1
    pt, past = scope.place(c, r, 0.0, 22000.0)
    assert past and pt.y() == pytest.approx(c.y() - r)
    scope.grab()
    m.position = None                                                   # no GPS: the planes' own middle
    m.planes = m.planes[:2]
    assert scope.centre() == pytest.approx((40.1, -104.9))
    scope.grab()
    m.planes = []
    assert scope.centre() is None and scope.rows() == []
    scope.grab()
    m.deleteLater()


def test_the_scopes_range_does_not_flap():
    assert skyscope.ring_step(0, True) == 1
    assert skyscope.ring_step(79 * 1609.344, True) == 20 and skyscope.ring_step(81 * 1609.344, True) == 25
    assert skyscope.ring_step(9e6, False) == skyscope.STEPS[-1]

    class Sky:
        planes, position = [], HERE
    fit = skyscope.SkyScope.fit

    class Scope:
        miles, step, _auto = False, None, 10
        ring = skyscope.SkyScope.ring
    s = Scope()
    assert fit(s, [(None, 0, 41_000.0)]) == 15
    assert fit(s, [(None, 0, 39_000.0)]) == 15                          # just inside: not back at once
    assert fit(s, [(None, 0, 30_000.0)]) == 10


def test_map_radar_all_and_near(app, page):
    m = page.map
    assert m.planes and page.b_map.isChecked() and page.b_all.isChecked() and page.mini.isHidden()
    page.b_near.click()
    settle(app, page)
    assert m.near and page.b_near.isChecked() and not page.b_all.isChecked()
    assert m.center == pytest.approx(m.position[:2], abs=0.01)
    assert page.mini.isVisible()                                        # the whole sky stays in sight
    QTest.mouseClick(page.mini, Qt.MouseButton.LeftButton, pos=QPoint(40, 40))
    settle(app, page)
    assert not m.near and page.b_all.isChecked() and page.mini.isHidden()
    for p in m.planes:
        assert m.rect().contains(m.to_screen(p[1], p[2]).toPoint())
    # Zoomed by hand: not every plane any more, until the map comes back to them by itself.
    page.b_in.click()
    settle(app, page)
    assert not m.following and page.mini.isVisible() and m._resume.isActive()
    m._come_back()
    settle(app, page)
    assert m.following and page.mini.isHidden()
    page.b_radar.click()
    settle(app, page)
    assert page.radar.isVisible() and page.ctl.prefs["sky_view"] == "radar" and page.radar.size() == m.size()
    page.radar.grab()
    was = page.radar.ring()
    page.b_out.click()
    assert page.radar.ring() > was and not page.b_all.isChecked()
    page.b_all.click()
    assert page.radar.step is None and page.b_all.isChecked()
    code, spot = next((r[0][0], r) for r in page.radar.rows())
    at = page.radar.place(*page.radar.frame(), spot[1], spot[2])[0]
    QTest.mouseClick(page.radar, Qt.MouseButton.LeftButton, pos=at.toPoint())
    assert m.selected == page.radar.plane_at(at) or m.selected == code
    assert page.panel.currentIndex() == 1
    page.b_unfollow.click()
    page.b_map.click()
    assert page.radar.isHidden() and m.selected is None


def test_the_map_alone_and_back(app, page):
    page.b_full.click()
    settle(app, page)
    assert page.side.isHidden() and page.counters.isHidden() and "Exit" in page.b_full.text()
    page.b_full.click()
    settle(app, page)
    assert not page.side.isHidden() and not page.counters.isHidden()


def test_names_never_cover_each_other(app, page):
    m, boxes = page.map, []
    real = m._draw_plane
    assert real
    from PySide6.QtGui import QImage, QPainter
    image = QImage(m.size(), QImage.Format.Format_ARGB32)
    p = QPainter(image)
    crowd = [plane("p%02d" % i, 40 + i * 0.001, -105 + i * 0.001) for i in range(30)]
    spots = [QPointF(200 + i * 9, 200 + (i % 5) * 9) for i in range(30)]
    draw = p.drawRoundedRect

    class Pen:
        def __getattr__(self, name):
            return getattr(p, name)

        def drawRoundedRect(self, box, *rest):
            boxes.append(box)
            draw(box, *rest)
    m.draw_labels(Pen(), [m.label_of(c, s) for c, s in zip(crowd, spots)], [], m.rect(), m.controls_over())
    p.end()
    assert 2 <= len(boxes) < 30
    assert not any(a.intersects(b) for i, a in enumerate(boxes) for b in boxes[i + 1:])
    assert not any(a.intersects(c) for a in boxes for c in m.controls_over())


def test_the_order_of_the_list_and_an_emergency_first():
    rows = [row("far", km=90.0, feet=1000, gs=400, first=1.0), row("near", km=2.0, feet=39000, gs=100, first=2.0),
            row("mute", first=9.0), row("help", km=300.0, feet=20000, gs=200, first=3.0, info={"emergency": "hijack"}),
            row("taxi", km=5.0, feet="ground", gs=10, first=4.0)]

    def order(how):
        return [r["code"] for r in skylist.sorted_rows(rows, how)]
    assert order("near") == ["help", "near", "taxi", "far", "mute"]
    assert order("high") == ["help", "near", "far", "taxi", "mute"]
    assert order("fast") == ["help", "far", "near", "taxi", "mute"]
    assert order("new") == ["help", "mute", "taxi", "near", "far"]
    assert order("name") == ["help", "far", "mute", "near", "taxi"]
    assert order(None) == order("near")


def test_the_kinds_heard_are_the_key_and_the_filter():
    rows = [row("a"), row("b"), row("c", info={"family": "heli"}), row("d", info={"military": "US Air Force"})]
    kinds = {key: count for key, _w, _c, count in kinds_of(rows, "all")}
    assert kinds == {"all": 4, "military": 1, "airliner": 2, "heli": 1, "civil": 3}
    assert "light" in {k[0] for k in kinds_of(rows, "light")}           # the one picked stays, to be tapped off
    assert [r["code"] for r in rows if matches(r, "heli")] == ["c"]
    assert [r["code"] for r in rows if matches(r, "civil")] == ["a", "b", "c"]
    assert kinds_of([], "all") == [("all", "All", None, 0)]
