"""Sightings: alerts and detections from every past drive, merged, filtered, mapped and exported."""

import json
import os
import time
import xml.dom.minidom

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from quartermaster import config

from qmdesk import sightings
from qmdesk.sightings import FIXED, MOVING, build

from sightfixture import DAY, town
from test_analyze import write_log


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def by_address(atlas, address):
    return next(s for s in atlas.spots if s.address == address)


def test_the_same_camera_on_every_drive_is_one_device(tmp_path):
    town(tmp_path)
    a = build(tmp_path)
    assert len(a.sessions) == 4 and not a.errors
    flock = by_address(a, "B4:1E:52:00:10:01")
    assert flock.drives == 4 and flock.motion == FIXED and len(flock.places) == 1 and flock.alert
    assert flock.label == "Flock camera" and flock.confidence == "high"
    # Missed on two of the drives: heard on the other two only.
    assert by_address(a, "B4:1E:52:00:10:03").drives == 2
    # Each drive's own tag rides along: one drive each, and it moves.
    tags = [s for s in a.spots if s.category == "airtag"]
    assert len(tags) == 2 and all(t.drives == 1 and t.motion == MOVING and t.following for t in tags)
    assert all(t.spread > sightings.MOVING_M for t in tags)
    # Alerted devices come first.
    assert a.spots[0].alert and not a.spots[-1].alert


def test_where_a_fixed_device_is(tmp_path):
    from sightfixture import FIXED as PLACES, LAT, LON
    town(tmp_path)
    a = build(tmp_path)
    for cat, _label, mac, _name, dlat, dlon in PLACES:
        s = by_address(a, mac)
        # The receiver heard it from up to 160 m away; the middle of where it was heard is
        # never further than that, even when it was only heard from one street.
        assert sightings.distance_m((s.lat, s.lon), (LAT + dlat, LON + dlon)) < 160, (cat, mac)


def test_filters(tmp_path):
    town(tmp_path)
    a = build(tmp_path)
    assert {s.category for s in a.filter(categories={"flock", "ring"})} == {"flock", "ring"}
    assert all(s.alert for s in a.filter(alerts_only=True))
    assert not any(s.category in ("camera", "raven") for s in a.filter(alerts_only=True))
    assert all(s.drives >= 2 for s in a.filter(repeat=True))
    assert {s.category for s in a.filter(motion=MOVING)} == {"airtag"}
    assert len(a.filter(search="ring-door")) == 1
    assert len(a.filter(search="b41e5200")) == 3          # an address without its colons
    assert len(a.filter(search="b4:1e:52:00:10:02")) == 1
    # One drive: every device narrowed to that drive's sightings.
    newest = max(a.sessions, key=lambda s: s.start)
    one = a.filter(session=newest.id)
    assert one and all(s.drives == 1 and s.sessions == {newest.id} for s in one)
    # The last day and a half: only the newest drive.
    recent = a.filter(since=time.time() - 1.5 * DAY)
    assert recent and all(s.sessions == {newest.id} for s in recent)
    assert a.filter(since=time.time() + 60) == []
    # Narrowing never changes the merged devices themselves.
    assert by_address(a, "B4:1E:52:00:10:01").drives == 4
    counts = a.categories(a.filter(alerts_only=True))
    assert counts["flock"] == 3 and counts["ring"] == 3 and "raven" not in counts


def test_pins_and_hotspots(tmp_path):
    town(tmp_path)
    a = build(tmp_path)
    pins = a.pins(a.spots)
    tag = next(s for s in a.spots if s.category == "airtag")
    assert sum(p["spot"] is tag for p in pins) == len(tag.places) > 1
    flock = by_address(a, "B4:1E:52:00:10:01")
    assert sum(p["spot"] is flock for p in pins) == 1
    assert all(p["drives"] >= 1 for p in pins)
    spots = [s for g in a.hotspots(a.spots) for s in g[2]]
    assert spots and len(set(map(id, spots))) == len(spots)


def test_the_cache_reads_only_what_changed(tmp_path):
    paths = town(tmp_path)
    a = build(tmp_path)
    assert a.read == 4 and sightings.cache_path(tmp_path).exists()
    b = build(tmp_path)
    assert b.read == 0 and len(b.spots) == len(a.spots)
    with paths[-1].open("a") as f:
        f.write(json.dumps({"time": time.time(), "category": "ring", "label": "Ring camera",
                            "address": "34:3E:A4:10:00:09", "receiver": {"latitude": 40.0, "longitude": -83.0}})
                + "\n")
    os.utime(paths[-1], (time.time() + 5, time.time() + 5))
    c = build(tmp_path)
    assert c.read == 1 and len(c.spots) == len(a.spots) + 1
    paths[0].unlink()
    d = build(tmp_path)
    assert d.read == 0 and len(d.sessions) == 3
    # A cache from an older version, or a broken one, is read again.
    sightings.cache_path(tmp_path).write_text("{not json")
    assert build(tmp_path).read == 3


def test_wigle_logs_add_what_the_live_logs_missed(tmp_path):
    (tmp_path / "logs").mkdir()
    write_log(tmp_path / "logs" / "quartermaster_20261128-000000.wigle.csv")
    a = build(tmp_path)
    flock = [s for s in a.spots if s.category == "flock"]
    assert len(flock) == 1 and flock[0].name == "Flock-ABC123" and flock[0].sources == {"log"}
    assert not flock[0].alert and flock[0].drives == 1
    # A broken log is reported and the rest still read.
    (tmp_path / "logs" / "quartermaster_20261129-000000.wigle.csv").write_text("not,a,wigle,log\n1,2,3,4\n")
    b = build(tmp_path)
    assert len(b.errors) == 1 and any(s.category == "flock" for s in b.spots)


def test_logs_of_one_drive_are_one_drive(tmp_path):
    (tmp_path / "logs").mkdir()
    write_log(tmp_path / "logs" / "quartermaster_20261128-000000.wigle.csv")
    from test_analyze import START
    (tmp_path / "recon").mkdir()
    (tmp_path / "recon" / "drive_20261128-000000.jsonl").write_text(json.dumps({
        "time": START + 20, "category": "flock", "label": "Flock camera", "address": "AA:BB:CC:11:22:33",
        "alert": True, "confidence": "high", "receiver": {"latitude": 39.9612, "longitude": -82.99}}) + "\n")
    a = build(tmp_path)
    assert len(a.sessions) == 1 and len(a.sessions[0].files) == 2
    flock = by_address(a, "AA:BB:CC:11:22:33")
    assert flock.drives == 1 and flock.alert and flock.sources == {"drive", "log"}
    assert a.sessions[0].wigle_files


def test_exports(tmp_path):
    town(tmp_path)
    a = build(tmp_path)
    gj = json.loads(sightings.to_geojson(a.spots))
    points = [f for f in gj["features"] if f["geometry"]["type"] == "Point"]
    assert len(points) == len(a.spots)
    assert any(f["geometry"]["type"] == "LineString" for f in gj["features"])
    lon, lat = points[0]["geometry"]["coordinates"]
    assert abs(lat - a.spots[0].lat) < 1e-6 and abs(lon - a.spots[0].lon) < 1e-6
    kml = xml.dom.minidom.parseString(sightings.to_kml(a.spots))
    assert len(kml.getElementsByTagName("Placemark")) == len(a.spots)
    assert len(kml.getElementsByTagName("Folder")) == len(a.categories())
    rows = sightings.to_csv(a.spots).splitlines()
    assert rows[0].startswith("label,category") and len(rows) == len(a.spots) + 1
    path = sightings.export(a.spots, tmp_path, "kml")
    assert path.parent == tmp_path / "reports" and path.suffix == ".kml" and path.stat().st_size > 500


def test_nothing_yet(tmp_path):
    a = build(tmp_path)
    assert a.spots == [] and a.sessions == [] and a.filter() == []


# The page
def make_page(app, root):
    from qmdesk.core import Controller
    from qmdesk.window import MainWindow
    ctl = Controller(cfg=config.load(os.devnull), root=root, demo=True)
    window = MainWindow(ctl, splash=False)
    return ctl, window, window.pages["Sightings"]


def test_the_page_maps_filters_and_exports(app, tmp_path):
    root = tmp_path / "data"
    town(root)
    ctl, window, page = make_page(app, root)
    window.resize(960, 600)
    window.show()
    window.open_page("Sightings")
    page.load_now()
    app.processEvents()
    assert page.stack.currentIndex() == 1 and len(page.view) == len(page.atlas.spots)
    assert page.map.pins and page.b_export.isEnabled()
    assert "13 devices" in page.summary.text()
    # A kind chip, with every kind on, shows that kind alone; All brings the rest back.
    QTest.mouseClick(page.chips["ring"], Qt.MouseButton.LeftButton)
    assert {s.category for s in page.view} == {"ring"} and page.only == {"ring"}
    QTest.mouseClick(page.chips["flock"], Qt.MouseButton.LeftButton)
    assert {s.category for s in page.view} == {"ring", "flock"}
    QTest.mouseClick(page.chips["ring"], Qt.MouseButton.LeftButton)
    assert {s.category for s in page.view} == {"flock"}
    QTest.mouseClick(page.chips["*"], Qt.MouseButton.LeftButton)
    assert page.only is None and len(page.view) == len(page.atlas.spots)
    # Alerted only and 2+ drives
    QTest.mouseClick(page.b_alerts, Qt.MouseButton.LeftButton)
    assert page.view and all(s.alert for s in page.view)
    assert not page.chips["raven"].isVisible() or page.chips["raven"].text().endswith(" 0")
    QTest.mouseClick(page.b_alerts, Qt.MouseButton.LeftButton)
    QTest.mouseClick(page.b_repeat, Qt.MouseButton.LeftButton)
    assert all(s.drives >= 2 for s in page.view)
    QTest.mouseClick(page.b_repeat, Qt.MouseButton.LeftButton)
    page.search.setFocus()
    QTest.keyClicks(page.search, "flock-5a1001")      # F types an F here, it does not fit the map
    assert page.search.text() == "flock-5a1001" and len(page.view) == 1
    page.search.clear()
    page.drive.setCurrentIndex(1)            # the newest drive
    assert page.view and all(s.drives == 1 for s in page.view)
    page.drive.setCurrentIndex(0)
    page.motion.setCurrentIndex(2)
    assert {s.category for s in page.view} == {"airtag"}
    page.motion.setCurrentIndex(0)
    # Picking a row opens its details; Escape goes back to the list.
    flock = next(s for s in page.view if s.address == "B4:1E:52:00:10:01")
    page.open_spot(flock)
    assert page.side.currentIndex() == 1 and page.map.selected is flock
    assert page.f_drives.value.text() == "4" and page.d_drives.count() == 4
    page.back()
    assert page.side.currentIndex() == 0 and page.map.selected is None
    # Clicking its pin on the map picks it too.
    page.map.zoom = 18
    page.map.center = (flock.lat, flock.lon)
    pt = page.map.to_screen(flock.lat, flock.lon)
    page.map._pick(*page.map.to_latlon(pt.__class__(pt.x(), pt.y() - 18)))
    assert page.picked_spot is not None and page.picked_spot.category == "flock"
    page.back()
    # Sorting
    page.sort.setCurrentIndex(page.sort.findData("name"))
    first = page.proxy.index(0, 0).data(Qt.ItemDataRole.UserRole)
    assert first.name and first.name.lower() == min((s.name or "~").lower() for s in page.view)
    path = page.export("geojson")
    assert path is not None and path.exists()
    ctl.close()


def test_the_page_fits_small_and_turned_screens(app, tmp_path):
    root = tmp_path / "data"
    town(root)
    ctl, window, page = make_page(app, root)
    window.resize(960, 600)
    window.show()
    window.open_page("Sightings")
    page.load_now()
    app.processEvents()
    assert page.split.orientation() == Qt.Orientation.Horizontal
    # Nothing is wider than the page, so it never scrolls sideways.
    assert page.minimumSizeHint().width() <= page.width()
    assert page.table.horizontalScrollBar().maximum() == 0
    # Every filter chip is inside the page.
    for chip in page.chips.values():
        if chip.isVisible():
            right = chip.mapTo(page, chip.rect().topRight()).x()
            assert right <= page.width(), chip.text()
    # Turned on its side: the list goes under the map.
    page.setParent(None)
    page.resize(560, 960)
    page.show()
    app.processEvents()
    assert page.split.orientation() == Qt.Orientation.Vertical
    for chip in page.chips.values():
        if chip.isVisible():
            assert chip.mapTo(page, chip.rect().topRight()).x() <= page.width(), chip.text()
    assert page.search.mapTo(page, page.search.rect().topRight()).x() <= page.width()
    page.resize(1100, 700)
    app.processEvents()
    assert page.split.orientation() == Qt.Orientation.Horizontal
    page.close()
    ctl.close()


def test_the_page_with_no_logs(app, tmp_path):
    ctl, window, page = make_page(app, tmp_path)
    page.actions()
    page.load_now()
    assert page.stack.currentIndex() == 0 and not page.b_export.isEnabled()
    assert page.export() is None
    ctl.close()


def test_a_drive_opens_in_analyze(app, tmp_path):
    from PySide6.QtWidgets import QPushButton
    root = tmp_path / "data"
    (root / "logs").mkdir(parents=True)
    write_log(root / "logs" / "quartermaster_20261128-000000.wigle.csv")
    ctl, window, page = make_page(app, root)
    window.resize(960, 600)
    window.show()
    window.open_page("Sightings")
    page.load_now()
    flock = next(s for s in page.view if s.category == "flock")
    page.open_spot(flock)
    go = [b for b in page.findChildren(QPushButton) if b.text() == "Analyze ›" and b.isVisible()]
    assert len(go) == 1
    go[0].click()
    assert window.stack.currentWidget() is window.pages["Analyze"]
    ctl.close()
