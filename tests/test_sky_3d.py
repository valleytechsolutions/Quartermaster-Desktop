"""The 3D view of the sky, the Save this map sheet, and what the maps do where a tile is missing."""

import math
import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import qmdesk
assert qmdesk.__version__          # imported for the engine's path it sets
from quartermaster import config
from mapfixture import make_town
from qmdesk import mapsave, offline, skytilt, tilemap, vector
from qmdesk.core import Controller
from qmdesk.skypage import AircraftPage, SkyMap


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
    page.refresh()
    page.set_view("3d")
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


@pytest.mark.parametrize("turn, tilt", [(0, 34), (75, 20), (200, 60), (310, 85)])
def test_the_map_lies_where_the_planes_stand(turn, tilt):
    """The picture of the map and the planes over it go through two sums that have to agree."""
    v = skytilt.View(QRectF(0, 0, 600, 420), turn, tilt)
    flat = v.flat(500)
    for x, y in ((0, 0), (0.5, 0.2), (-0.7, 0.6), (0.1, -0.95)):
        on_map = flat.map(QPointF((x + 1) * 250, (1 - y) * 250))
        there = v.at(x, y)
        assert (on_map.x(), on_map.y()) == pytest.approx((there.x(), there.y()), abs=1e-6)
    for bearing in range(0, 360, 15):               # the whole map and the height scale over it fit
        a = math.radians(bearing)
        for up in (0, skytilt.HIGH):
            assert QRectF(-1, -1, 602, 422).contains(v.at(math.sin(a), math.cos(a), up))


def test_higher_planes_stand_higher(app):
    sky = SkyMap()
    sky.resize(700, 500)
    tilt = skytilt.SkyTilt(sky)
    tilt.resize(700, 500)
    sky.set_position(40.0, -105.0)
    sky.planes = [("a%d" % i, 40.1, -105.1, 90, feet, "P%d" % i, []) for i, feet in
                  enumerate((0, 5000, 20000, 40000, 120000, None, float("nan"), "junk"))]
    tilt.fit(tilt.rows())
    spots = {s[0][0]: s for s in tilt.spots(tilt.view())}
    heights = [spots["a%d" % i][2].y() - spots["a%d" % i][1].y() for i in range(8)]
    assert heights[0] == 0 and heights[0] < heights[1] < heights[2] < heights[3]
    assert heights[4] == pytest.approx(heights[3] * 45 / 40, rel=0.05)   # kept in scale
    assert heights[5] == heights[6] == heights[7] == 0          # not known: on the ground, and nothing breaks
    assert len({(round(s[2].x()), round(s[2].y())) for s in spots.values()}) == 1
    tilt.grab()
    sky.deleteLater()


def test_the_3d_view_turns_tilts_and_picks(app, page):
    tilt = page.tilted
    assert tilt.isVisible() and page.b_tilt.isChecked() and page.radar.isHidden()
    assert page.ctl.prefs["sky_view"] == "3d" and page.map.scope() is tilt
    tilt.grab()
    QTest.mousePress(tilt, Qt.MouseButton.LeftButton, pos=QPoint(300, 380))
    QTest.mouseMove(tilt, QPoint(400, 420))
    QTest.mouseRelease(tilt, Qt.MouseButton.LeftButton, pos=QPoint(400, 420))
    assert tilt.turn == pytest.approx(45, abs=1) and tilt.tilt > skytilt.LOW_TILT and page.map.selected is None
    tilt.look(0, 500)
    assert tilt.tilt == skytilt.STEEPEST
    tilt.look(0, None)
    was = tilt.ring()
    page.b_out.click()
    assert tilt.ring() > was and not page.b_all.isChecked()
    page.b_all.click()
    assert tilt.step is None
    spot = tilt.spots(tilt.view())[-1]
    QTest.mouseClick(tilt, Qt.MouseButton.LeftButton, pos=spot[1].toPoint())
    assert page.map.selected is not None and page.panel.currentIndex() == 1
    settle(app, page)
    tilt.grab()
    page.b_unfollow.click()
    page.b_map.click()
    assert tilt.isHidden() and page.map.scope() is None


def test_fingers_on_the_3d_view(app, page):
    tilt = page.tilted
    tilt.touch([QPointF(300, 300)])
    tilt.touch([QPointF(360, 300)])
    tilt.touch([], QPointF(360, 300))
    assert tilt.turn == pytest.approx(27, abs=1) and page.map.selected is None
    was = tilt.ring()
    tilt.touch([QPointF(300, 300), QPointF(340, 300)])
    tilt.touch([QPointF(260, 300), QPointF(400, 300)])
    assert tilt.ring() < was                        # spread: closer
    tilt.touch([QPointF(260, 300)])
    tilt.touch([], QPointF(260, 300))
    assert page.map.selected is None and tilt._pinch is None


def drawn_sum(m):
    image = QImage(m.size(), QImage.Format.Format_RGB32)
    image.fill(QColor("black"))
    p = QPainter(image)
    full = m._draw_tiles(p)
    p.end()
    return full, image


def test_a_tile_missing_from_a_map_file_is_left_to_the_next_source(app, tmp_path):
    make_town(tmp_path / "Town.pmtiles", offline.area_around(40.0, -105.0, 4), maxzoom=12)
    render = vector.TileRenderer(offline.Library(tmp_path))
    told = []
    render.ready.connect(lambda: told.append(1))
    f = render.library.scan()[0]
    f.bounds = (-180.0, -85.0, 180.0, 85.0)         # a file that says it has more than it does
    assert render.get(12, 10, 10) is None
    end = time.time() + 4
    while not told and time.time() < end:
        app.processEvents()
        time.sleep(0.01)
    assert told and render.get(12, 10, 10) is False and render.get(14, 40, 40) is False
    x, y = (int(v // 256) for v in tilemap.world_px(40.0, -105.0, 12))
    end = time.time() + 4
    while render.get(12, x, y) is None and time.time() < end:
        app.processEvents()
        time.sleep(0.01)
    assert render.get(12, x, y)                     # what it has is still drawn from it


def test_a_failed_tile_is_asked_for_again(app, monkeypatch):
    m = tilemap.TileMap()
    m.resize(300, 300)
    asked = []

    class Net:
        def get(self, request):
            asked.append(request.url().toString())
    m._net = Net()
    monkeypatch.setitem(tilemap.SOURCE, "mode", "auto")
    monkeypatch.setattr(tilemap, "online_renderer", lambda: None)
    key = (3, 1, 1)
    monkeypatch.setattr(m, "_disk_tile", lambda _key: None)
    assert m._tile(*key) is None and len(asked) == 1
    m._pending.clear()
    m._failed[key] = time.monotonic()
    m._tile(*key)
    assert len(asked) == 1                          # not at once
    m._failed[key] -= tilemap.FAILED_S + 1
    m._tile(*key)
    assert len(asked) == 2
    m._net = None
    m.deleteLater()


def test_zooming_out_shows_the_finer_tiles_until_the_new_ones_are_there(app, monkeypatch):
    m = tilemap.TileMap(online=False)
    m.resize(256, 256)
    red = QImage(256, 256, QImage.Format.Format_RGB32)
    red.fill(QColor(255, 0, 0))
    red.setText("vector", "1")
    monkeypatch.setattr(m, "_tile", lambda *key: None)
    monkeypatch.setattr(m, "_disk_tile", lambda _key: None)
    m.zoom, m.center = 5, tilemap.latlon(256 * 10 + 128, 256 * 12 + 128, 5)
    for i in range(4):
        m._tiles.keep((6, 20 + i % 2, 24 + i // 2), red)
    full, image = drawn_sum(m)
    assert not full and image.pixelColor(60, 60) == image.pixelColor(200, 200) == QColor(255, 0, 0)
    m.deleteLater()


def test_save_this_map(app, tmp_path):
    from qmdesk.mapsettings import MapsCard
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path / "data", demo=True)
    card = MapsCard(ctl)
    card.toast = lambda *_a: None                   # the window's, which this card is in here by itself
    begun = []

    class Job:
        def __init__(self):
            self.state = {"stage": "Downloading", "done": 3, "total": 9, "bytes": 4000, "error": None,
                          "finished": False, "path": None}

    def begin(name, bbox, maxzoom):
        begun.append((name, bbox, maxzoom))
        card.job = Job()
        card.refresh()
        return True
    card.begin = begin
    small, wide = mapsave.around(40.0, -105.0, 5000), mapsave.around(40.0, -105.0, 250000)
    assert [c[0] for c in mapsave.details_for(small)] == [15, 14, 11]
    assert [c[0] for c in mapsave.details_for(wide)] == [11]            # a sky of planes: main roads and towns
    assert mapsave.details_for((-170.0, -80.0, 170.0, 80.0)) == []
    (tmp_path / "Aircraft map.mbtiles").touch()
    assert mapsave.free_name(tmp_path, "Aircraft map") == "Aircraft map 2" and mapsave.free_name(tmp_path, "") == ""
    sheet = mapsave.SaveMap(card, wide, "Aircraft map")
    assert sheet.b_go.isEnabled() and "500 × 500 km" in mapsave.size_words(wide)
    sheet.b_go.click()
    assert begun == [("Aircraft map", wide, 11)]
    assert sheet.b_go.text() == "Cancel" and sheet.progress.maximum() == 9 and sheet.progress.value() == 3
    card.job.state.update(finished=True, error="Cancelled")
    card.refresh()
    sheet.follow()
    assert sheet.b_go.text() == "Download" and sheet.status.text() == "Cancelled"
    sheet.deleteLater()
    card.deleteLater()
    ctl.close()
