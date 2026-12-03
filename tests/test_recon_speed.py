"""The Recon tab with a city's worth of devices around: the radar keeps its sweep smooth, the list keeps its order and
its pick, the key never sits on the scope, and months of History are worked out away from the window."""

import json
import os
import random
import time

import pytest
from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QApplication

from quartermaster import config, recon

from qmdesk import reconhistory, reconlog
from qmdesk.core import Controller
from qmdesk.reconpage import RANGES, Radar, radar_items, shown_on_radar


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def busy_recon(app, tmp_path, n=3000, flagged_every=40):
    """A demo window on Recon with `n` devices heard around a fix, one in `flagged_every` flagged."""
    from qmdesk import theme
    from qmdesk.window import MainWindow
    app.setStyleSheet(theme.STYLE)
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    w = MainWindow(ctl, splash=False)
    w.resize(1280, 800)
    w.show()
    # Only this test's devices: the demo world's own would keep arriving while a slow runner works, and a flagged
    # one landing between two looks changed what a test compares.
    ctl.world.heard = lambda items, reach: []
    ctl.start_recon()
    r = ctl.recon
    rnd = random.Random(3)
    fix = ctl.gps_fix()
    lat, lon = fix.get("latitude", 40.0), fix.get("longitude", -105.0)
    now = time.time()
    for i in range(n):
        mac = "02:%02X:%02X:%02X:%02X:%02X" % tuple(rnd.randrange(256) for _ in range(5))
        transport = "wifi" if i % 2 else "ble"
        for k in range(6):
            dev = r.observe(transport, {"bssid": mac, "address": mac, "ssid": "net%d" % i,
                                        "rssi": rnd.randint(-95, -40)}, now=now - 6 + k)
        if i % flagged_every == 0:
            dev.update(category="flock", confidence=recon.STRONG, label="Flock camera")
        for k in range(6):
            ctl.locator.add((transport, mac), transport, lat + rnd.gauss(0, 3e-4), lon + rnd.gauss(0, 3e-4),
                            rnd.randint(-90, -40), now - k)
    w.open_page("Recon")
    for _ in range(5):
        app.processEvents()
    return ctl, w, w.pages["Recon"]


def test_the_sweep_only_lays_down_pictures(app, tmp_path):
    ctl, w, page = busy_recon(app, tmp_path)
    try:
        page.refresh()
        radar = page.radar
        assert len(radar.items) > 2000
        radar.repaint()
        marks, static = radar._marks.cacheKey(), radar._static.cacheKey()
        # Frames of the sweep draw neither the scope nor the devices again.
        start = time.perf_counter()
        for _ in range(30):
            radar._turn()
            radar.repaint()
        frame = (time.perf_counter() - start) / 30
        assert radar._marks.cacheKey() == marks and radar._static.cacheKey() == static
        # It took about 50 ms a frame with 3,000 devices (more than the 33 ms between frames); now a few.
        assert frame < 0.02, frame
        # New readings draw the devices again, once.
        page.refresh()
        radar.repaint()
        assert radar._marks.cacheKey() != marks and radar._static.cacheKey() == static
        # Every device can still be picked where it is drawn.
        assert len(radar._hits) >= len(radar.items)
        pt, item = radar._hits[0]
        assert radar.item_at(pt) is not None
    finally:
        ctl.close()
        w.close()
        app.setStyleSheet("")


def test_lighter_copies_of_the_devices(app, tmp_path):
    ctl, w, page = busy_recon(app, tmp_path, n=400)
    try:
        r = ctl.recon
        # Both lists sorted at one moment, and only this test's devices compared (their addresses start 02:, which
        # the demo world's never do): the demo scan goes on hearing its own while a slow runner gets between them.
        moment = time.time()
        r.clock = lambda: moment
        light = r.device_list(show_all=True, histories=False)
        full = r.device_list(show_all=True)
        r.clock = time.time

        def ours(devices):
            return [d["address"] for d in devices if d["address"].startswith("02:")]
        assert len(ours(full)) == 400 and ours(light) == ours(full)
        for d in light:
            if d.get("category"):
                assert len(d["rssi_history"]) > 0             # the list's sparklines still have their readings
            else:
                assert len(d["rssi_history"]) == 0
        # What the locator is fed: only what was heard in the last moments, and all of it.
        since = time.time() - 2.5
        heard = r.heard_since(since)
        assert {(t, a) for t, a, _rssi, _seen in heard if a.startswith("02:")} == \
            {(d["transport"], d["address"]) for d in full if d["last_seen"] >= since and d["address"].startswith("02:")}
    finally:
        ctl.close()
        w.close()
        app.setStyleSheet("")


def test_the_scope_zooms_out_at_once_and_back_in_slowly(app, monkeypatch):
    radar = Radar()
    radar.resize(400, 400)
    radar.show()
    clock = [1000.0]
    monkeypatch.setattr("qmdesk.reconpage.time.monotonic", lambda: clock[0])

    def items(distance):
        return [{"key": ("wifi", "A"), "address": "A", "flagged": True, "distance": distance, "strong": True,
                 "kind": "ring", "color": "#ff0000", "fresh": True, "label": "x", "signal": -60, "device": {}}]
    radar.set_items(items(150))
    assert radar.range_m == 200
    radar.set_items(items(20))
    assert radar.range_m == 200                     # not at once: it may come back out a second later
    clock[0] += 2
    radar.set_items(items(20))
    assert radar.range_m == 200
    clock[0] += 3
    radar.set_items(items(20))
    assert radar.range_m == RANGES[0]
    radar.set_items(items(390))
    assert radar.range_m == 400                     # out at once
    radar.close()


def test_the_list_keeps_its_order_and_its_pick(app, tmp_path):
    ctl, w, page = busy_recon(app, tmp_path, n=300, flagged_every=10)
    try:
        page.refresh()
        from qmdesk.reconpage import DEVICE
        keys = [page.flagged.item(i).data(DEVICE)["key"] for i in range(page.flagged.count())]
        assert len(keys) >= 30
        page.flagged.setCurrentRow(4)
        picked = keys[4]
        assert page.picked_key == picked and page.radar.target == picked
        # New signals every second: the rows stay where they are, and the pick stays on its device.
        r = ctl.recon
        rnd = random.Random(9)
        for d in list(r.devices.values()):
            d["rssi"] = rnd.randint(-95, -40)
        page.refresh()
        # The demo scan keeps hearing devices of its own, and on a slow machine a flagged one can arrive between
        # the two refreshes: newcomers may join the list, but the rows already there keep their order.
        now = [page.flagged.item(i).data(DEVICE)["key"] for i in range(page.flagged.count())]
        assert [key for key in now if key in set(keys)] == keys
        assert page.flagged.currentItem().data(DEVICE)["key"] == picked
        # A device unheard for a while fades in place, and says how long.
        r.devices[picked]["last_seen"] = time.time() - 40
        page.refresh()
        row = next(page.flagged.item(i).data(DEVICE) for i in range(page.flagged.count())
                   if page.flagged.item(i).data(DEVICE)["key"] == picked)
        assert row["stale"] and "unheard 40 s" in row["detail"]
        assert page.flagged.currentItem().data(DEVICE)["key"] == picked
        # An alert taps through to its device.
        page._pick_key(keys[7])
        assert page.flagged.currentItem().data(DEVICE)["key"] == keys[7] and page.radar.target == keys[7]
        # Every row explains itself.
        assert "Strong signature" in row["tip"] and "Double-tap" in row["tip"]
    finally:
        ctl.close()
        w.close()
        app.setStyleSheet("")


def test_the_key_never_sits_on_the_scope(app, tmp_path):
    ctl, w, page = busy_recon(app, tmp_path, n=50)
    try:
        for size in ((600, 960), (480, 800), (720, 720), (960, 600), (1280, 800), (800, 480)):
            w.resize(*size)
            for _ in range(6):
                app.processEvents()
            w.refresh()
            app.processEvents()
            radar, key = page.radar.geometry(), page.legend.geometry()
            assert radar.bottom() < key.top(), (size, radar, key)
            assert page.legend.minimumHeight() >= page.legend.fontMetrics().height(), size
        # A square screen keeps the scope beside the lists; a tall one puts it above them.
        w.resize(720, 720)
        for _ in range(6):
            app.processEvents()
        assert page.radar.parentWidget().geometry().right() < page.side.geometry().left()
        w.resize(600, 960)
        for _ in range(6):
            app.processEvents()
        assert page.radar.parentWidget().geometry().bottom() < page.side.geometry().top()
    finally:
        ctl.close()
        w.close()
        app.setStyleSheet("")


def test_radar_filter_still_applies(app, tmp_path):
    ctl, w, page = busy_recon(app, tmp_path, n=100, flagged_every=10)
    try:
        page.radar.show_only = "flagged"
        page.refresh()
        assert page.radar.items and all(i["flagged"] for i in page.radar.items)
        assert len(page.radar.items) == len(shown_on_radar(radar_items(ctl, ctl.recon.device_list(show_all=True)),
                                                           "flagged"))
        page.radar.show_only = "all"
    finally:
        ctl.close()
        w.close()
        app.setStyleSheet("")


# History
def big_logs(root, sessions=12, lines=2500):
    folder = root / "recon"
    folder.mkdir(parents=True, exist_ok=True)
    rnd = random.Random(4)
    now = time.time()
    cats = ("flock", "axon", "airtag", "tile", "ring")
    for s in range(sessions):
        t0 = now - (sessions - s) * 86400 / 3
        name = "recon_%s.jsonl" % time.strftime("%Y%m%d-%H%M%S", time.localtime(t0))
        with open(folder / name, "w") as f:
            for i in range(lines):
                a = rnd.randrange(300)
                f.write(json.dumps({"time": t0 + i * 7, "transport": "wifi" if a % 2 else "ble",
                                    "address": "AA:BB:CC:00:%02X:%02X" % (a // 256, a % 256),
                                    "rssi_dbm": rnd.randint(-95, -40), "name": "dev%d" % a,
                                    "category": cats[a % 5], "label": "", "confidence": "medium",
                                    "evidence": "", "vendor": "", "alert": i % 40 == 0,
                                    "following": a == 7}) + "\n")


def naive_punchcard(view):
    grid = [[0] * 24 for _ in range(7)]
    seen = set()
    for line, _sid in view.lines:
        lt = time.localtime(line[reconlog.T])
        mark = (line[reconlog.CAT], line[reconlog.ADDR], (lt.tm_year, lt.tm_yday, lt.tm_hour))
        if mark not in seen:
            seen.add(mark)
            grid[lt.tm_wday][lt.tm_hour] += 1
    return grid


def test_quicker_history_numbers_are_the_same(tmp_path):
    big_logs(tmp_path, sessions=6, lines=1500)
    h = reconlog.build(tmp_path)
    v = h.view()
    assert v.punchcard() == naive_punchcard(v)
    assert v.busiest() is not None
    ready = reconlog.Prepared(h)
    assert ready.totals == v.totals() and ready.punchcard == v.punchcard()
    assert [d.key for d in ready.ranked] == [d.key for d in v.ranked(300)]
    one = reconlog.Prepared(h, category="flock")
    assert {d.category for d in one.ranked} == {"flock"}
    assert len(one.categories) == len(v.categories())              # the ring still shows every kind
    assert reconlog.line_count(h) == 6 * 1500
    assert reconlog.line_count(h, session=h.sessions[0].id) == 1500


def test_big_history_is_worked_out_away_from_the_window(app, tmp_path, monkeypatch):
    from qmdesk.window import MainWindow
    big_logs(tmp_path)
    monkeypatch.setattr(reconhistory, "WORKER_LINES", 1000)
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    w = MainWindow(ctl, splash=False)
    w.resize(1280, 800)
    w.show()
    try:
        page = w.pages["Recon"]
        page.show_history()
        hist = page.history
        end = time.time() + 30
        while hist.view is None and time.time() < end:
            app.processEvents()
            time.sleep(0.01)
        assert hist.view is not None and hist.devices.count() > 0
        # A kind picked: the window answers at once and the numbers follow from the worker.
        start = time.perf_counter()
        hist._ring_picked(next(iter(reconhistory.plural(c) for c, _n in hist.view.categories())))
        # The tap must answer within a moment. Windows runners redraw the page about twice as slowly as Linux ones
        # (0.38 s seen once), so they get more room for the same check.
        assert time.perf_counter() - start < (0.6 if os.name == "nt" else 0.2)
        assert "Working out" in hist.summary.text()
        end = time.time() + 30
        while hist.view.category is None and time.time() < end:
            app.processEvents()
            time.sleep(0.01)
        assert hist.view.category is not None
        assert {hist.devices.item(i).data(reconhistory.ROW).category for i in range(hist.devices.count())} == \
            {hist.view.category}
        # The cache file is written once for the new logs, and not again for every look.
        stamp = reconlog.cache_path(tmp_path).stat().st_mtime_ns
        hist._build(tmp_path)
        assert reconlog.cache_path(tmp_path).stat().st_mtime_ns == stamp
    finally:
        ctl.close()
        w.close()


def test_hits_follow_the_drawn_marks(app):
    radar = Radar()
    radar.resize(400, 400)
    radar.show()
    item = {"key": ("wifi", "A"), "address": "A", "flagged": False, "distance": 50, "strong": False, "kind": "fixed",
            "bearing": 90.0, "radius": 10, "color": "#3388ff", "fresh": True, "label": "x", "signal": -60,
            "device": {}}
    app.processEvents()
    radar.set_items([item])
    radar.repaint()
    c, r = radar._frame()
    # East, half way out on a 50 m... range: wherever the scope put it, the hit is where it was drawn.
    pt, hit = radar._hits[0]
    assert hit is item and pt.x() > c.x() and abs(pt.y() - c.y()) < 1
    assert radar.item_at(QPointF(pt.x() + 3, pt.y())) is item
    assert radar.item_at(QPointF(c.x() - r * 0.9, c.y())) is None
    radar.close()
