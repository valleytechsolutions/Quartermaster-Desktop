"""Analyze's Alerts tab: every alert from every past drive on one map, over the way each drive went."""

import json
import os
import time

import pytest
from PySide6.QtWidgets import QApplication

from quartermaster import config

from qmdesk import sightings, tracks

from sightfixture import DAY, loop, town
from test_analyze import HEADER, stamp
from test_rotation import SIZES, overflow


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def wigle_for(root, start, name=None):
    """The WiGLE log of the drive that started at start: the fixture's loop, a network every step."""
    rows = []
    for i, (lat, lon) in enumerate(loop()):
        rows.append("00:11:22:33:%02x:%02x,Home%d,[WPA2-PSK-CCMP][ESS],%s,6,2437,-60,%.7f,%.7f,200,5,,,WIFI" % (
            i // 256, i % 256, i, stamp(start + i * 6), lat, lon))
    (root / "logs").mkdir(parents=True, exist_ok=True)
    path = root / "logs" / (name or "quartermaster_%s.wigle.csv" % time.strftime("%Y%m%d-%H%M%S",
                                                                                  time.localtime(start)))
    path.write_text(HEADER + "\n".join(rows) + "\n")
    return path


def done(w):
    """Put a window away for good: left hidden, a whole MainWindow slows every theme change of the tests after."""
    from PySide6.QtCore import QEvent
    w.close()
    w.ctl.close()
    w.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def window(tmp_path, app, size=(1280, 800)):
    from qmdesk.core import Controller
    from qmdesk.window import MainWindow
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    w = MainWindow(ctl, splash=False)
    w.resize(*size)
    w.show()
    app.processEvents()
    return w


# Routes
def test_a_route_is_read_thinned_and_split_at_gaps(tmp_path):
    t0 = 1795900000
    fixes = [(t0 + i, 39.96, -82.99 + i * 0.00005) for i in range(200)]          # about 4 m a second
    fixes += [(t0 + 2000 + i, 39.97, -82.99 + i * 0.00005) for i in range(100)]  # after a long stop
    fixes.append((t0 + 2101, 45.0, -82.99))                                       # a GPS jump: left out
    pieces = tracks.simplify(fixes)
    assert len(pieces) == 2
    assert all(tracks.TRACK_STEP_M <= tracks.analysis.distance_m(a[:2], b[:2]) < 60
               for piece in pieces for a, b in zip(piece, piece[1:]))
    assert pieces[0][0][2] == t0 and len(pieces[0]) < 50
    assert tracks.where_at(pieces, t0 + 2050)[0] == 39.97
    assert 600 < tracks.length_m(pieces) < 1300


def test_routes_of_wigle_and_alert_logs(tmp_path):
    paths = town(tmp_path, drives=2)
    log = wigle_for(tmp_path, int(json.loads(paths[-1].read_text().splitlines()[0])["time"]))
    got = tracks.read_track(log)
    assert got["pieces"] and got["start"] < got["end"]
    live = tracks.read_track(paths[0])
    assert live["pieces"] and len(live["pieces"][0]) > 5
    bad = tmp_path / "logs" / "quartermaster_bad.wigle.csv"
    bad.write_text("hello\n")
    with pytest.raises(ValueError):
        tracks.read_track(bad)


def test_every_drive_has_its_route_and_keeps_it_when_its_log_goes(tmp_path):
    paths = town(tmp_path)
    first = int(json.loads(paths[-1].read_text().splitlines()[0])["time"])
    log = wigle_for(tmp_path, first)
    atlas = sightings.build(tmp_path)
    drives = [s for s in atlas.sessions if s.kind == "drive"]
    assert len(drives) == 4 and set(atlas.tracks) == {s.id for s in drives}
    latest = next(s for s in drives if log in s.files)
    assert atlas.tracks[latest.id] == tracks.read_track(log)["pieces"]      # the WiGLE log's, the fullest
    # The cache answers the second time; a deleted log's route stays with its alerts.
    assert json.loads(tracks.cache_path(tmp_path).read_text())["files"]
    sightings.keep(tmp_path, [log, paths[-1]])
    log.unlink()
    paths[-1].unlink()
    again = sightings.build(tmp_path)
    kept = next(s for s in again.sessions if s.archived)
    assert again.tracks[kept.id] == atlas.tracks[latest.id]
    # A drive thrown away takes its route with it.
    sightings.forget(tmp_path, [log, paths[-1]])
    assert str(log) not in json.loads(tracks.cache_path(tmp_path).read_text())["files"]


def test_the_atlas_is_shared_until_a_log_changes(tmp_path):
    town(tmp_path, drives=2)
    a = sightings.shared(tmp_path)
    assert sightings.shared(tmp_path) is a
    time.sleep(0.01)
    town(tmp_path, now=time.time() - 10 * DAY, drives=1)
    b = sightings.shared(tmp_path)
    assert b is not a and len(b.sessions) == 3
    assert sightings.shared(tmp_path, force=True) is not b


# The tab
def test_changing_the_report_keeps_the_every_drive_alert_filter(app, tmp_path):
    from qmdesk.alertatlas import EVERY
    logs = [wigle_for(tmp_path, int(json.loads(p.read_text().splitlines()[0])["time"])) for p in town(tmp_path)]
    w = window(tmp_path, app)
    try:
        page = w.pages["Analyze"]
        page._fill_picker()
        assert page.picker.count() == 1 + len(logs)       # latest and individual logs only
        page.load_now([logs[0]])
        view = page.alerts_view
        view.load_now()
        view.set_scope(EVERY)
        total = len(view.view)
        view.b_alerts.click()
        filtered = len(view.view)
        assert 0 < filtered < total
        page.load_now([logs[-1]])
        assert list(page.report.files) == [logs[-1]]
        assert view.scope == EVERY and view.b_alerts.isChecked() and len(view.view) == filtered
        assert len(set(view.map._tracks[3])) == 4
        view.b_alerts.click()
        assert len(view.view) == total
    finally:
        done(w)


def test_the_alerts_tab_maps_every_drive_and_this_one(app, tmp_path):
    from qmdesk.alertatlas import DRIVE, EVERY
    paths = town(tmp_path)
    log = wigle_for(tmp_path, int(json.loads(paths[-1].read_text().splitlines()[0])["time"]))
    w = window(tmp_path, app)
    try:
        page = w.pages["Analyze"]
        w.open_page("Analyze")
        page.load_now([log])
        view = page.alerts_view
        page.show_alerts()
        assert page.tabs.currentWidget() is view
        view.load_now()
        view.set_scope(EVERY)
        every = list(view.view)
        assert len(every) == len([s for s in view.atlas.spots if not s.hidden])
        assert view.map._tracks is not None and len(set(view.map._tracks[3])) == 4     # four drives under the pins
        assert not view.map.lit
        assert "5 drives" not in view.key.text() and "4 drives" in view.key.text()
        # This drive: only what was heard on it, its route lit over the others.
        view.set_scope(DRIVE)
        assert view.drive_sids and view.map.lit == view.drive_sids
        assert 0 < len(view.view) <= len(every)
        assert all(set(s.sessions) <= view.drive_sids for s in view.view)
        assert w.ctl.prefs["alerts_scope"] == DRIVE
        view.set_scope(EVERY)
        # A camera passed on every drive: its drives light up, each listed with when it was heard.
        flock = next(s for s in view.view if s.address == "B4:1E:52:00:10:01")
        view.open_spot(flock)
        assert view.side.currentIndex() == 1 and view.map.lit == flock.sessions
        assert len(view.rows) == flock.drives == 4
        assert view.rows[0].sid == max(flock.sessions, key=lambda sid: view.atlas.session(sid).start)
        # One of them: where you were on that drive when it was heard.
        oldest = view.rows[-1].sid
        view.show_detection(oldest)
        assert view.map.lit == {oldest} and view.map.moment and "You were here" in view.map.moment[2]
        first = min((x for x in flock.sightings if x[4] == oldest), key=lambda x: x[2])
        assert tracks.analysis.distance_m(view.map.moment[:2], first[:2]) < 60
        view.back()
        assert view.side.currentIndex() == 0 and not view.map.lit and view.map.moment is None
        # The Overview's kind bars open this drive's alerts of that kind.
        if page._ov_alert_kinds:
            page.ov_alerts.picked.emit(0)
            assert view.scope == DRIVE and view.only == {page._ov_alert_kinds[0]}
        # The counter opens the tab too.
        page.tabs.setCurrentIndex(0)
        page.s_alerts.clicked.emit()
        assert page.tabs.currentWidget() is view
    finally:
        done(w)


def test_a_log_from_elsewhere_is_read_on_its_own(app, tmp_path):
    from qmdesk.alertatlas import DRIVE
    town(tmp_path)
    other = tmp_path / "elsewhere"
    other.mkdir()
    log = wigle_for(other, int(time.time() - 40 * DAY), "friend.csv")
    with open(log, "a") as f:
        f.write("B4:1E:52:00:99:01,Flock-99AA01,[WPA2-PSK-CCMP][ESS],%s,6,2437,-62,39.9612,-82.9960,200,5,,,WIFI\n"
                % stamp(time.time() - 40 * DAY + 30))
    w = window(tmp_path, app)
    try:
        page = w.pages["Analyze"]
        page.open_paths([log])
        page.load_now()
        view = page.alerts_view
        view.load_now()
        view.set_scope(DRIVE)
        view.load_now()
        assert view.mini is not None and [s.address for s in view.view] == ["B4:1E:52:00:99:01"]
        assert view.map.lit
    finally:
        done(w)


@pytest.mark.linux_fonts
def test_the_alerts_tab_fits_every_shape(app, tmp_path):
    from qmdesk import theme
    from qmdesk.alertatlas import DRIVE, EVERY
    paths = town(tmp_path)
    log = wigle_for(tmp_path, int(json.loads(paths[-1].read_text().splitlines()[0])["time"]))
    app.setStyleSheet(theme.STYLE)
    w = window(tmp_path, app, (960, 600))
    try:
        page = w.pages["Analyze"]
        w.open_page("Analyze")
        page.load_now([log])
        view = page.alerts_view
        page.show_alerts()
        view.load_now()
        for size in SIZES:
            w.resize(*size)
            for scope in (EVERY, DRIVE):
                view.set_scope(scope)
                for spot in (None, view.view[0]):
                    if spot is None:
                        view.back()
                    else:
                        view.open_spot(spot)
                    for _ in range(4):
                        app.processEvents()
                        time.sleep(0.005)
                    assert page.minimumSizeHint().width() <= page.width(), size
                    bad = overflow(page)
                    assert not bad, (size, scope, spot is not None, bad[:5])
                    # The map keeps a real share of the room.
                    assert view.map.height() >= 150 and view.map.width() >= 250, (size, view.map.size())
            # The counters give their room to the map on its tabs.
            assert page.stats_row.isHidden(), size
    finally:
        app.setStyleSheet("")
        done(w)


def test_the_maps_draw_their_pins_once(app, tmp_path):
    from qmdesk.analyzepage import AnalyzeMap
    from qmdesk.sightingspage import SightingsMap
    calls = []
    for cls in (SightingsMap, AnalyzeMap):
        m = cls()
        m.resize(400, 300)
        m.center, m.zoom = (39.9612, -82.9988), 16
        pin = {"lat": 39.9612, "lon": -82.9988, "category": "flock", "label": "Flock camera", "alert": True,
               "first": 1.0, "spot": None, "drives": 1, "count": 1, "moving": False}
        if cls is SightingsMap:
            m.set_pins([pin])
        else:
            m.pins = [pin]
        original = m._draw_pins
        m._draw_pins = lambda p, original=original: (calls.append(cls), original(p))
        m.grab()
        assert calls.count(cls) == 1, cls
        if cls is AnalyzeMap:
            m.show_pins = False          # the Alerts switch off: no pins at all
            m.grab()
            assert calls.count(cls) == 1


def test_a_year_of_drives_draws_quickly(app):
    """100 drives of 2,000 points each under the pins: drawn once per zoom into a cached picture, then copied."""
    import random
    from qmdesk.sightingspage import SightingsMap
    rnd = random.Random(7)
    routes = {}
    for sid in range(100):
        lat, lon = 39.96 + rnd.uniform(-.1, .1), -82.99 + rnd.uniform(-.1, .1)
        piece = []
        for i in range(2000):
            lat += rnd.choice((0.0002, -0.0002, 0.0))
            lon += rnd.choice((0.0003, -0.0003, 0.0))
            piece.append([lat, lon, i])
        routes[sid] = [piece]
    m = SightingsMap()
    m.resize(1280, 800)
    t = time.perf_counter()
    m.set_tracks(routes)
    assert time.perf_counter() - t < 1.0
    m.fit(m.track_bounds(), margin=40)
    m.zoom = 13
    m.grab()                                     # the picture is drawn
    t = time.perf_counter()
    for _ in range(5):
        m.grab()                                 # and copied
    assert (time.perf_counter() - t) / 5 < 0.05
    assert m._layers["tracks"]["key"][0] == (m._track_serial,)


@pytest.mark.linux_fonts
def test_every_analyze_tab_fits_every_shape_with_a_drive_open(app, tmp_path):
    """With a real drive in it, not only the empty page: every tab, on every shape."""
    from qmdesk import theme
    paths = town(tmp_path)
    log = wigle_for(tmp_path, int(json.loads(paths[-1].read_text().splitlines()[0])["time"]))
    app.setStyleSheet(theme.STYLE)
    w = window(tmp_path, app, (960, 600))
    try:
        page = w.pages["Analyze"]
        w.open_page("Analyze")
        page.load_now([log])
        page.alerts_view.load_now()
        for size in SIZES:
            w.resize(*size)
            for i in range(page.tabs.count()):
                page.tabs.setCurrentIndex(i)
                for _ in range(4):
                    app.processEvents()
                    time.sleep(0.005)
                bad = overflow(page)
                assert not bad, (size, page.tabs.tabText(i), bad[:5])
            # Seven tabs across, with no scroll arrows on the tab bar.
            bar = page.tabs.tabBar()
            assert bar.tabRect(bar.count() - 1).right() <= bar.width() + 1, size
        page.tabs.setCurrentIndex(0)
    finally:
        app.setStyleSheet("")
        done(w)


def test_late_alert_read_after_window_closes(app, tmp_path, monkeypatch):
    import threading
    started, release = threading.Event(), threading.Event()
    threads = []

    def delayed(*args, **kwargs):
        threads.append(threading.current_thread())
        started.set()
        release.wait(5)
        return None

    w = window(tmp_path, app)
    view = w.pages["Analyze"].alerts_view
    monkeypatch.setattr(sightings, "shared", delayed)
    try:
        view.load()
        assert started.wait(2)
    finally:
        done(w)
        release.set()
    threads[0].join(3)
    app.processEvents()
    assert not threads[0].is_alive()


def test_pending_alert_fit_is_cancelled_when_map_is_deleted(app, monkeypatch):
    from types import SimpleNamespace
    from PySide6.QtCore import QCoreApplication, QEvent
    from qmdesk.alertatlas import AlertAtlas

    view = AlertAtlas(SimpleNamespace(prefs={}))
    view.atlas = object()
    calls = []
    monkeypatch.setattr(view, "load", lambda: None)
    monkeypatch.setattr(view, "fit", lambda: calls.append(True))
    view.shown()
    view.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()
    assert not calls
