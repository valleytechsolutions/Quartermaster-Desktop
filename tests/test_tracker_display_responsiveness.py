"""Desktop reads stay responsive while real summary spilling owns the tracker transaction."""

import gc
import os
import threading
import time
from types import SimpleNamespace
import weakref

import pytest
from PySide6.QtWidgets import QApplication

from quartermaster import config, engine, tones, tracker, wigle
from qmdesk.core import Controller, LIVE_CACHE_QUERIES, LIVE_LIMIT
from qmdesk.wardrive import LiveModel
from test_summary_visit_accounting import ADAPTERS, NOW, QuietFleet, networks, rows_of, summary_of


@pytest.fixture
def controller(tmp_path, monkeypatch):
    monkeypatch.setattr(tones, "find_player", lambda: None)
    cfg = config.load(os.devnull)
    cfg.update(log_rows="extremes", ble=False, adsb=False, lora=False, drive_alerts=False,
               deep_scan=False, direct_scan=False, power_guard=False)
    ctl = Controller(cfg=cfg, root=tmp_path, demo=True)
    ctl.prefs.set("drive_aircraft", False)
    yield ctl
    ctl.close()


def test_real_spill_keeps_controller_reads_and_visible_rows_responsive(controller, monkeypatch):
    app = QApplication.instance() or QApplication([])
    ctl = controller
    monkeypatch.setattr(engine.Wardrive, "_housekeeping", lambda self: None)
    monkeypatch.setattr(engine, "MAX_TRACKED", 10)
    clock = [float(NOW)]
    ctl.gps = SimpleNamespace(snapshot=lambda: {"valid": True, "latitude": 35.0, "longitude": -110.0,
                                              "accuracy": 5.0, "age_seconds": 0})
    drive = ctl.drive = engine.Wardrive(ctl.cfg, ctl.gps, root=ctl.root, adapters=ADAPTERS,
                                       fleet=QuietFleet, clock=lambda: clock[0])
    drive.start()
    heard = networks(40)
    drive._wifi_sink(heard, ADAPTERS[0])
    before = ctl.status()
    visible = ctl.live()
    hunted = ctl.hunt_candidates()
    model = LiveModel()
    model.set_rows(visible)
    ctl.tick()
    heat, points = list(ctl.heat), list(ctl.points)
    assert before["total"] == model.rowCount() == 40 and heat and hunted
    clock[0] += 600

    entered, release, exact_done = threading.Event(), threading.Event(), threading.Event()
    fsync = wigle.fsync
    errors, exact = [], []

    def delayed(fd):
        if threading.current_thread() is spill and drive.tracker.lock.locked():
            entered.set()
            assert release.wait(10), "spill test was not released"
        return fsync(fd)

    def spill_now():
        try:
            drive._tidy()
        except BaseException as exc:
            errors.append(exc)

    def exact_read():
        exact.append(drive.status())
        exact.append(drive.tracker.recent())
        exact_done.set()

    monkeypatch.setattr(wigle, "fsync", delayed)
    spill = threading.Thread(target=spill_now)
    waiting = threading.Thread(target=exact_read)
    watchdog = threading.Timer(3, release.set)
    try:
        spill.start()
        assert entered.wait(3)
        waiting.start()
        assert not exact_done.wait(.03), "normal engine reads stopped waiting for the transaction"
        watchdog.start()
        started = time.perf_counter()
        status = ctl.status()
        rows = ctl.live()
        candidates = ctl.hunt_candidates()
        reading = ctl.hunt_reading(candidates[0]["key"])
        ctl._ticked = ctl._heat_at = 0
        ctl.tick()
        model.set_rows(rows)
        app.processEvents()
        assert time.perf_counter() - started < .5
        assert not release.is_set(), "the UI waited until storage resumed"
        assert status["total"] == 40
        assert [row["mac"] for row in rows] == [row["mac"] for row in visible]
        assert model.rowCount() == 40 and reading[0] is not None
        assert [row["key"] for row in candidates] == [row["key"] for row in hunted]
        assert ctl.heat == heat and ctl.points == points
        assert len(drive.tracker.devices) == 40  # Nothing was removed before fsync completed.
        assert drive.tracker.recent(wait=False) is None and drive.tracker.found(wait=False) is None
    finally:
        watchdog.cancel()
        release.set()
        if spill.ident is not None:
            spill.join(5)
        if waiting.ident is not None:
            waiting.join(5)
    assert not errors and not spill.is_alive() and not waiting.is_alive()
    assert exact_done.is_set() and exact[0]["total"] <= 10
    assert len(exact[1]) == ctl.status()["total"] == len(ctl.live()) <= 10
    ctl._ticked = ctl._heat_at = 0
    ctl.tick()
    assert len(ctl.heat) <= 10
    drive._wifi_sink([dict(heard[0], rssi=-40)], ADAPTERS[0])
    drive.stop()
    saved = summary_of(drive.log_path)
    assert len(saved) == 41 and sum(int(row["LogRows"]) for row in saved) == 41
    assert len(rows_of(drive.log_path)) == 41


def test_nonblocking_summary_is_an_independent_last_complete_snapshot():
    subject = tracker.Tracker()
    subject.observe(tracker.WIFI, "fixture", -60, 1, band="2.4", security="WPA2")
    exact = subject.summary()
    with subject.lock:
        copy = subject.summary(wait=False)
        copy["bands"]["2.4"] = 99
        copy["security"].clear()
        assert subject.summary(wait=False) == exact
        assert subject.recent(wait=False) is None and subject.found(wait=False) is None
    assert subject.summary() == exact


def test_nonblocking_recent_does_not_wait_for_the_optional_cache_publication(monkeypatch):
    subject = tracker.Tracker()
    device, _, _ = subject.observe(tracker.WIFI, "fixture", -60, 1)
    nsmallest = tracker.heapq.nsmallest
    acquired = []

    def sort_then_spill(*args, **kwargs):
        result = nsmallest(*args, **kwargs)
        if not acquired:
            subject.lock.acquire()
            acquired.append(True)
        return result

    monkeypatch.setattr(tracker.heapq, "nsmallest", sort_then_spill)
    done, result = threading.Event(), []
    worker = threading.Thread(target=lambda: (result.append(subject.recent(wait=False)), done.set()))
    try:
        worker.start()
        assert done.wait(2), "cache publication waited on a newly started spill"
        assert result == [[device]] and not subject._recent_cache
    finally:
        if acquired:
            subject.lock.release()
        worker.join(3)


def test_controller_row_snapshots_are_bounded_detached_and_do_not_retain_devices(controller):
    subject = tracker.Tracker()
    controller.drive = SimpleNamespace(tracker=subject, clock=lambda: 1000, state="stopped")
    for i in range(1200):
        subject.observe(tracker.WIFI, str(i), -60, i)
    for size in range(350, 420):
        controller.live(limit=size)
    assert len(controller._live_rows) <= LIVE_CACHE_QUERIES
    assert all(len(rows) <= LIVE_LIMIT for rows in controller._live_rows.values())
    shown = controller.live()
    name = shown[0]["name"]
    shown[0]["name"] = "caller mutation"
    with subject.lock:
        assert controller.live()[0]["name"] == name
    old = weakref.ref(subject)
    controller.drive = None
    del subject
    gc.collect()
    assert old() is None
    assert controller.live() == [] and not controller._live_rows


def test_controller_does_not_reuse_another_drives_rows_when_new_tracker_is_busy(controller):
    first, second = tracker.Tracker(), tracker.Tracker()
    first.observe(tracker.WIFI, "old drive", -60, 1)
    controller.drive = SimpleNamespace(tracker=first, clock=lambda: 1, state="stopped")
    assert controller.live()[0]["mac"] == "old drive"
    controller.drive = SimpleNamespace(tracker=second, clock=lambda: 2, state="stopped")
    with second.lock:
        assert controller.live() == []
    second.observe(tracker.WIFI, "new drive", -40, 2)
    assert controller.live()[0]["mac"] == "new drive"
