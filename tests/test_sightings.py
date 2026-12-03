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
    # A deleted log is not read again, but its drive stays: what it gave lives on in the history.
    assert d.read == 0 and len(d.sessions) == 4 and d.archived == 1
    assert sum(s.archived for s in d.sessions) == 1 and len(d.spots) == len(c.spots)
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


# Past alerts stay
def test_deleted_logs_keep_their_alerts(tmp_path):
    paths = town(tmp_path)
    a = build(tmp_path)
    before = {s.key: s.drives for s in a.spots}
    # Gone from disk after the page read it: its finds come back from the history.
    paths[0].unlink()
    b = build(tmp_path)
    assert {s.key: s.drives for s in b.spots} == before and b.archived == 1
    assert sightings.history_path(tmp_path).exists()
    # Still there after the cache is lost: the history is its own file.
    sightings.cache_path(tmp_path).unlink()
    c = build(tmp_path)
    assert {s.key: s.drives for s in c.spots} == before and c.read == 3


def test_an_update_keeps_what_a_log_removed_by_hand_gave(tmp_path):
    """The detections changed, so the cache of the version before is not used. A log it had read that was removed
    by hand since cannot be read again: what it gave still goes into the history."""
    paths = town(tmp_path)
    a = build(tmp_path)
    before = {s.key: s.drives for s in a.spots}
    cache = sightings.cache_path(tmp_path)
    data = json.loads(cache.read_text())
    data["version"] = sightings.CACHE_VERSION - 1
    cache.write_text(json.dumps(data))
    paths[0].unlink()
    b = build(tmp_path)
    assert b.read == 3 and b.archived == 1                           # the three still here are read again
    assert {s.key: s.drives for s in b.spots} == before
    assert json.loads(cache.read_text())["version"] == sightings.CACHE_VERSION
    assert len(json.loads(cache.read_text())["files"]) == 3
    c = build(tmp_path)
    assert c.read == 0 and c.archived == 1 and {s.key: s.drives for s in c.spots} == before
    # A cache of another shape is thrown away, as before.
    cache.write_text(json.dumps({"version": 1, "files": {str(paths[1]): "x", "gone": None}}))
    assert build(tmp_path).read == 3


def test_logs_deleted_before_they_were_ever_read_are_kept(tmp_path):
    paths = town(tmp_path)
    # The Logs page keeps them first, without the Sightings page ever having been opened.
    assert sightings.keep(tmp_path, paths[:2]) == 2
    for p in paths[:2]:
        p.unlink()
    a = build(tmp_path)
    assert by_address(a, "B4:1E:52:00:10:01").drives == 4 and a.archived == 2
    # A log kept but never really deleted counts once, not twice.
    sightings.keep(tmp_path, paths[2:3])
    b = build(tmp_path)
    assert by_address(b, "B4:1E:52:00:10:01").drives == 4 and b.archived == 2


def test_a_discarded_drive_is_forgotten(tmp_path):
    paths = town(tmp_path)
    build(tmp_path)
    tags = {s.address for s in build(tmp_path).spots if s.category == "airtag"}
    paths[-1].unlink()
    sightings.forget(tmp_path, [paths[-1], paths[0]])      # paths[0] is still there: it is read as it is
    a = build(tmp_path)
    assert a.archived == 0 and len(a.sessions) == 3
    assert by_address(a, "B4:1E:52:00:10:01").drives == 3
    assert {s.address for s in a.spots if s.category == "airtag"} == tags - {"D2:00:00:00:03:99"}


def test_discard_forgets_the_drive_files(tmp_path, monkeypatch):
    from qmdesk.core import Controller
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    try:
        ctl.start_wardrive()
        made = ctl._drive_files(ctl.drive)
        seen = []
        monkeypatch.setattr(sightings, "forget", lambda root, paths: seen.append((root, list(paths))))
        ctl.stop_wardrive(save=False)
        assert seen and seen[0][0] == ctl.root and seen[0][1] == made
    finally:
        ctl.close()


def test_hidden_and_new(tmp_path):
    town(tmp_path)
    a = build(tmp_path)
    # The newest drive's own tag is the only thing first heard on it.
    assert {s.address for s in a.spots if s.new} == {"D2:00:00:00:03:99"}
    assert [s.address for s in a.filter(new=True)] == ["D2:00:00:00:03:99"]
    ring = by_address(a, "34:3E:A4:10:00:01")
    sightings.set_hidden(tmp_path, [ring.key])
    b = build(tmp_path)
    assert by_address(b, ring.address).hidden
    assert all(s.address != ring.address for s in b.filter())
    assert [s.address for s in b.filter(hidden=True)] == [ring.address]
    assert b.categories()["ring"] == a.categories()["ring"] - 1
    sightings.set_hidden(tmp_path, [ring.key], False)
    assert not by_address(build(tmp_path), ring.address).hidden
    # One drive alone: nothing is "new", everything is.
    one = tmp_path / "one"
    town(one, drives=1)
    assert not any(s.new for s in build(one).spots)


def test_every_kind_has_words(tmp_path):
    from qmdesk import deskwatch
    deskwatch.register()
    for kind in list(sightings.LABELS):
        assert sightings.about_of(kind), kind
        assert sightings.short_of(kind) and not sightings.short_of(kind).endswith("ss"), kind
    assert sightings.label_of("karma") == "Karma AP"


def test_clusters_are_quick_and_the_same_as_before(app):
    import random
    from qmdesk.sightingspage import CLUSTER_PX, SightingsMap
    m = SightingsMap()
    m.resize(960, 600)
    rnd = random.Random(4)

    class S:
        pass
    pins = []
    for i in range(6000):
        s = S()
        pins.append({"lat": 39.96 + rnd.uniform(-0.02, 0.02), "lon": -83.0 + rnd.uniform(-0.03, 0.03),
                     "category": rnd.choice(["flock", "ring", "airtag"]), "alert": rnd.random() < 0.3, "spot": s,
                     "label": "x", "drives": 1, "count": 1, "moving": False, "first": 0})
    m.zoom = 15
    m.center = (39.96, -83.0)
    m.set_pins(pins)
    started = time.perf_counter()
    for _ in range(10):
        groups = m.clusters()
    took = (time.perf_counter() - started) / 10
    assert took < 0.08, took
    # The same groups as one pin against every group, the old way.
    old = []
    for a in m._order:
        pt = m.to_screen(a["lat"], a["lon"])
        if not (-30 < pt.x() < m.width() + 30 and -40 < pt.y() < m.height() + 30):
            continue
        for g in old:
            if (g[0].x() - pt.x()) ** 2 + (g[0].y() - pt.y()) ** 2 < CLUSTER_PX ** 2:
                g[1].append(a)
                break
        else:
            old.append((pt, [a]))
    assert [[id(x) for x in g[1]] for g in groups] == [[id(x) for x in g[1]] for g in old]


@pytest.mark.linux_fonts
def test_details_say_what_and_where_and_fit_turned_screens(app, tmp_path):
    from qmdesk import theme
    from qmdesk.sightingspage import pin_tip
    from test_rotation import overflow
    app.setStyleSheet(theme.STYLE)
    root = tmp_path / "data"
    town(root)
    ctl, window, page = make_page(app, root)
    try:
        window.resize(960, 600)
        window.show()
        window.open_page("Sightings")
        page.load_now()
        app.processEvents()
        assert page.b_new.isVisible() and not page.b_hidden.isVisible()
        assert "1 new on your last drive" in page.summary.text()
        flock = next(s for s in page.view if s.address == "B4:1E:52:00:10:01")
        page.open_spot(flock)
        assert "licence plate" in page.d_about.text() and page.d_about.isVisible()
        tag = next(s for s in page.view if s.address == "D2:00:00:00:03:99")
        page.open_spot(tag)
        assert page.d_about.text().startswith("New:")
        app.processEvents()
        from qmdesk.sightingspage import PlaceRow
        rows = [r for r in page.findChildren(PlaceRow) if r.isVisibleTo(page) and "Most heard" in r.top.text()]
        assert len(rows) == 1
        QTest.mouseClick(rows[0], Qt.MouseButton.LeftButton)
        assert page.map.zoom >= 17
        assert "AirTag" in pin_tip([{"spot": tag}]) and "2 devices" in pin_tip([{"spot": tag}, {"spot": flock}])
        for size in ((960, 600), (600, 960), (480, 800), (800, 480)):
            window.resize(*size)
            for _ in range(4):
                app.processEvents()
            page.open_spot(tag, zoom=False)
            app.processEvents()
            bad = overflow(page)
            assert not bad, (size, "\n".join(bad))
        # Hide it: off the list, counted under Hidden, and back with Show again.
        window.resize(960, 600)
        app.processEvents()
        page.open_spot(flock, zoom=False)
        page.b_hide.click()
        assert all(s.key != flock.key for s in page.view) and page.b_hidden.isVisibleTo(page)
        assert page.b_hidden.text() == "Hidden  1"
        page.b_hidden.click()
        assert [s.key for s in page.view] == [flock.key]
        page.open_spot(page.view[0], zoom=False)
        assert page.b_hide.text() == "Show again"
        page.b_hide.click()
        assert not page.b_hidden.isVisibleTo(page) and any(s.key == flock.key for s in page.view)
        # The drive picked stays picked when a new drive shows up.
        page.drive.setCurrentIndex(2)
        picked = page.drive.currentText()
        from sightfixture import drive as one_drive
        one_drive(root, int(time.time() - 3600))
        page.load_now()
        assert page.drive.currentText() == picked
    finally:
        app.setStyleSheet("")
        ctl.close()
