"""Recon's History tab: every past Recon session and drive, summed up from the logs, and drawn at every size."""

import json
import os
import time

import pytest
from PySide6.QtWidgets import QApplication

from quartermaster import config

from qmdesk import reconlog
from qmdesk.reconpage import heading_of, shown_on_radar

from sightfixture import DAY, town
from test_rotation import SIZES, overflow


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def recon_log(root, start, lines):
    folder = root / "recon"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / ("recon_%s.jsonl" % time.strftime("%Y%m%d-%H%M%S", time.localtime(start)))
    path.write_text("".join(json.dumps(x) + "\n" for x in lines))
    return path


def line(t, address, category="flock", rssi=-70, **extra):
    out = {"time": t, "transport": "wifi", "address": address, "rssi_dbm": rssi, "name": "", "category": category,
           "label": "Flock camera" if category == "flock" else "", "confidence": "medium", "evidence": "",
           "vendor": "", "alert": False, "following": False}
    out.update(extra)
    return out


def test_sessions_devices_and_totals(tmp_path):
    town(tmp_path)
    now = time.time()
    # A Recon session at home with no GPS fix at all: it still counts here, unlike on Sightings.
    recon_log(tmp_path, now - 3600, [line(now - 3600, "b4:1e:52:00:10:01", rssi=-50, alert=True),
                                     line(now - 3570, "B4:1E:52:00:10:01", rssi=-48),
                                     line(now - 3540, "AA:BB:CC:00:00:01", "ring", rssi=-80),
                                     {"time": now - 3500}, "not a dict", ])
    (tmp_path / "recon" / "recon_broken.jsonl").write_text("{broken\n")
    h = reconlog.build(tmp_path)
    assert len(h.sessions) == 5                     # four drives and the Recon session; the broken log is empty
    assert h.sessions[0].kind == "recon"            # the newest first
    v = h.view()
    t = v.totals()
    flock = v.devices[("flock", "B4:1E:52:00:10:01")]
    # The camera of every drive and of the Recon session is one device, on five sessions.
    assert len(flock.sessions) == 5 and flock.best == -48 and flock.rank == 3
    assert flock.alerts >= 5 and flock.visits == 5
    assert t["sessions"] == 5 and t["devices"] == len(v.devices) and t["repeat"] >= 5
    assert t["following"] == 2                      # the two AirTags that rode along
    assert dict(v.categories())["flock"] == 3
    assert t["close"] == sum(1 for d in v.devices.values() if d.best is not None and d.best >= -55)
    # Ranked: what followed you first, then what keeps coming back.
    ranked = v.ranked()
    assert ranked[0].following and len(ranked[2].sessions) >= len(ranked[-1].sessions)
    # One session alone, and one kind of log.
    only = h.view(session=h.sessions[0].id)
    assert only.totals()["sessions"] == 1 and len(only.devices) == 2
    assert h.view(kind="drive").totals()["sessions"] == 4
    rings = h.view(category="ring")
    assert {d.category for d in rings.devices.values()} == {"ring"}


def test_charts_data(tmp_path):
    town(tmp_path)
    v = reconlog.build(tmp_path).view()
    grid = v.punchcard()
    assert len(grid) == 7 and all(len(row) == 24 for row in grid)
    # Each device once per hour it was heard in, so the grid never counts more than the devices of that hour.
    assert sum(map(sum, grid)) >= len(v.devices)
    day, hour, n = v.busiest()
    assert day in reconlog.DAYS and 0 <= hour < 24 and n > 0
    bins, step = v.timeline()
    assert len(bins) <= reconlog.MAX_BINS and step in reconlog.STEPS
    assert sum(b[1] + b[2] for b in bins) == len(v.devices)        # each device counted once, when first heard
    assert sum(b[3] for b in bins) == v.totals()["alerts"]
    bands = v.closeness()
    assert [b[0] for b in bands] == [name for name, _ in reconlog.CLOSENESS]
    assert sum(b[1] for b in bands) == sum(1 for d in v.devices.values() if d.best is not None)
    for d in v.devices.values():
        assert len(d.trace(10)) <= 10


def test_the_cache_reads_only_changed_logs(tmp_path):
    now = time.time()
    path = recon_log(tmp_path, now, [line(now, "AA:00:00:00:00:01")])
    first = reconlog.build(tmp_path)
    assert reconlog.cache_path(tmp_path).exists() and len(first.view().devices) == 1
    cache = reconlog.Cache(reconlog.cache_path(tmp_path))
    assert str(path) in cache.files
    with open(path, "a") as f:
        f.write(json.dumps(line(now + 30, "AA:00:00:00:00:02")) + "\n")
    os.utime(path, (now + 5, now + 5))
    assert len(reconlog.build(tmp_path).view().devices) == 2
    path.unlink()
    assert reconlog.build(tmp_path).sessions == []
    assert reconlog.Cache(reconlog.cache_path(tmp_path)).files == {}


def test_empty_folder(tmp_path):
    h = reconlog.build(tmp_path)
    v = h.view()
    assert h.sessions == [] and v.totals()["devices"] == 0 and v.timeline() == ([], 60) and v.busiest() is None


def test_live_helpers():
    assert heading_of([-80] * 4 + [-70] * 4) == 1
    assert heading_of([-60] * 4 + [-70] * 4) == -1
    assert heading_of([-70, -71, -69, -70, -70, -69, -71, -70]) == 0
    assert heading_of([-70, -60]) == 0
    items = [{"key": ("wifi", "A"), "flagged": True}, {"key": ("ble", "B"), "flagged": False},
             {"key": ("wifi", "C"), "flagged": False}]
    assert len(shown_on_radar(items)) == 3
    assert [i["key"][1] for i in shown_on_radar(items, "flagged")] == ["A"]
    assert [i["key"][1] for i in shown_on_radar(items, "ble")] == ["B"]
    assert [i["key"][1] for i in shown_on_radar(items, "wifi")] == ["A", "C"]


def test_history_tab_fits_every_shape(app, tmp_path):
    from qmdesk import theme
    from qmdesk.core import Controller
    from qmdesk.window import MainWindow
    town(tmp_path)
    app.setStyleSheet(theme.STYLE)
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    w = MainWindow(ctl, splash=False)
    w.resize(960, 600)
    w.show()
    try:
        w.open_page("Recon")
        page = w.pages["Recon"]
        page.show_history()
        page.history.load_now()
        hist = page.history
        assert hist.devices.count() == len(hist.view.devices) and hist.history.sessions
        assert hist.scope.count() == 1 + len(hist.history.sessions)
        assert hist.trace.points                      # the first device is picked and its signal drawn
        # A kind picked on the ring: only that kind, and a chip to undo it.
        hist._ring_picked("Flock cameras")
        assert hist.category == "flock" and not hist.b_kind.isHidden()
        assert {hist.devices.item(i).data(reconlog_row()).category for i in range(hist.devices.count())} == {"flock"}
        hist._clear_kind()
        assert hist.category is None
        # One session alone.
        hist.scope.setCurrentIndex(1)
        assert hist.view.totals()["sessions"] == 1
        hist.scope.setCurrentIndex(0)
        for size in SIZES:
            w.resize(*size)
            for _ in range(5):
                app.processEvents()
                time.sleep(0.01)
            w.refresh()
            app.processEvents()
            assert page.minimumSizeHint().width() <= page.width(), size
            bad = overflow(page)
            assert not bad, (size, bad[:5])
        # Back to Live: the radar and its lists are drawn again.
        page.tabs.setCurrentIndex(0)
        w.refresh()
        assert page.tabs.currentWidget() is page.live
    finally:
        w.close()
        ctl.close()
        app.setStyleSheet("")


def reconlog_row():
    from qmdesk.reconhistory import ROW
    return ROW


def test_a_day_of_logs_in_one_session_bins_by_the_hour(tmp_path):
    start = time.time() - DAY
    recon_log(tmp_path, start, [line(start + i * 900, "AA:00:00:00:00:%02X" % i) for i in range(80)])
    bins, step = reconlog.build(tmp_path).view().timeline()
    assert step == 1800 and 40 <= len(bins) <= 41 and sum(b[1] for b in bins) == 80
