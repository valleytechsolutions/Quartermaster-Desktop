"""Page creation, slow storage and the optional local UI stall report."""

import os
import threading
import time

import pytest
from PySide6.QtWidgets import QApplication

from quartermaster import config
from qmdesk import edition, uistalls
from qmdesk.core import Controller
from qmdesk.window import MainWindow, NAV


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(app, tmp_path):
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    ctl.cfg["auto_start"] = False
    w = MainWindow(ctl, splash=False)
    w.timer.stop()
    w.fast.stop()
    w.resize(1280, 720)
    w.show()
    app.processEvents()
    try:
        yield w
    finally:
        w.close()


def test_only_visited_pages_are_built_and_each_is_built_once(app, window):
    w = window
    assert list(w.pages) == [name for name, _, _ in NAV]
    assert "Listen" in w.pages and "ADS-B" in w.pages and "missing" not in w.pages
    w.refresh()
    w.choose_sidebar("icons")
    w.resize(600, 960)
    app.processEvents()
    assert not w._reading_lora()
    assert w.stack.count() == 1
    assert w.pages.loaded("Settings") is None
    w.step_page(-1)
    assert w.stack.currentWidget() is w.pages["About"]
    assert w.stack.count() == 2
    w.open_page("Settings")
    settings = w.pages["Settings"]
    assert settings.side_box.currentData() == "icons"
    assert settings.shape == w.shape == "narrow"
    w.open_page("About")
    w.open_page("Settings")
    assert w.stack.count() == 3 and w.stack.currentWidget() is settings
    assert w.pages.loaded("RTL-SDR") is None
    w.open_page("Listen")
    hub = w.pages["ADS-B"]
    assert hub is w.stack.currentWidget() and hub.current == "Radio"
    assert w.stack.count() == 4 and w.pages["Listen"] is w.pages["Radio"]


def test_slow_header_read_does_not_hold_the_handheld_ui_or_queue_more_work(window, monkeypatch):
    w = window
    monkeypatch.setattr(edition, "tuned", lambda: True)
    entered, release = threading.Event(), threading.Event()
    main = threading.get_ident()
    calls = []

    def slow():
        calls.append(threading.get_ident())
        entered.set()
        release.wait(5)
        return {"keys": 1, "uploading": False, "waiting": 77}

    monkeypatch.setattr(w.ctl, "upload_indicator", slow)
    try:
        w.refresh()
        assert entered.wait(2)
        for _ in range(3):
            w.refresh()
        assert len(calls) == 1 and calls[0] != main
        assert w._upload_read.result is None
        # The list needs current data. A late result must not overwrite that when we go back.
        monkeypatch.setattr(w.ctl, "upload_indicator", lambda: {"keys": 0, "uploading": False, "waiting": 0})
        w.open_page("Logs")
        w.refresh()
        assert w.chip_up._full == "No upload keys"
        w.open_page("About")
        pending = w._upload_read
        release.set()
        limit = time.monotonic() + 2
        while pending.result is None and time.monotonic() < limit:
            time.sleep(0.01)
        assert pending.result["waiting"] == 77
        w.refresh()
        assert w.chip_up._full == "No upload keys"
    finally:
        release.set()


def test_background_results_and_failures_reach_the_header(window, monkeypatch):
    w = window
    monkeypatch.setattr(edition, "tuned", lambda: True)
    results = iter(({"keys": 1, "uploading": False, "waiting": 4}, None,
                    {"keys": 1, "uploading": False, "waiting": 0}))

    def read():
        value = next(results, None)
        if value is None:
            raise OSError("storage unavailable")
        return value

    monkeypatch.setattr(w.ctl, "upload_indicator", read)
    w.refresh()
    for expected in ("4 to send", "Uploads", "Uploads done"):
        limit = time.monotonic() + 2
        while w._upload_read.result is None and time.monotonic() < limit:
            time.sleep(0.01)
        w.refresh()
        assert w.chip_up._full == expected


def test_callbacks_yield_to_input_and_keep_their_order(window):
    called = []

    def first():
        called.append(1)
        window.later(lambda: called.append(3))

    window.later(first)
    window.later(lambda: called.append(2))
    window._run_calls()
    assert 3 not in called
    window._run_calls()
    assert called == [1, 2, 3]


def test_trace_is_opt_in_bounded_and_reports_once_per_pause(app, tmp_path, monkeypatch):
    monkeypatch.delenv("QMDESK_UI_TRACE", raising=False)
    assert uistalls.start(tmp_path) is None
    assert not (tmp_path / "ui-stalls.log").exists()
    monkeypatch.setenv("QMDESK_UI_TRACE", "1")
    trace = uistalls.start(tmp_path)
    trace.stop()
    assert not trace.timer.isActive() and not trace.worker.is_alive()
    assert "closed" in trace.path.read_text()
    trace.path.write_bytes(b"x" * uistalls.MAX_BYTES)
    trace.last = 0
    trace._sample(1)
    trace._sample(4)
    trace._sample(6)
    trace.last = 7
    trace._sample(7.1)
    text = trace.path.read_text()
    assert text.count("UI stalled") == 1 and "resumed after 7.0 s" in text
    assert "qmdesk.uistalls:" in text and str(tmp_path) not in text
    assert trace.path.stat().st_size < uistalls.MAX_BYTES


def test_callback_timer_sleeps_until_work_or_a_toast_arrives(window, app):
    window._run_calls()
    assert not window.fast.isActive()
    seen = []
    worker = threading.Thread(target=lambda: window.later(lambda: seen.append(threading.get_ident())))
    worker.start()
    worker.join()
    end = time.monotonic() + 3
    while not seen and time.monotonic() < end:
        app.processEvents()
        time.sleep(.005)
    assert seen == [threading.get_ident()] and not window.fast.isActive()
    window.toast("Ready", seconds=0)
    assert window.fast.isActive()
    window._run_calls()
    assert not window.fast.isActive()


def test_pressure_limits_and_recovery_do_not_wake_pages(window, tmp_path, monkeypatch):
    from qmdesk import memory, tilecache
    info = tmp_path / "meminfo"
    info.write_text("MemTotal: 4000000 kB\nMemFree: 30 kB\nMemAvailable: 300000 kB\n")
    assert memory.linux_memory(info) == (300000 * 1024, 4000000 * 1024)
    assert memory.low(None, True) and not memory.low((0, 0), False)
    budget = tilecache.CacheBudget()
    monkeypatch.setattr(tilecache, "SHARED", budget)
    monkeypatch.setattr(tilecache, "CACHE_BYTES", 100)
    cache = tilecache.TileCache(8)
    for k in range(4):
        cache.keep(k, str(k), 24)
    window.open_page("Logs")
    logs = window.pages["Logs"]
    window.open_page("About")
    window._memory_sample((90, 1000))
    assert budget.pressure and budget.used == 48
    assert list(cache.images) == [2, 3] and logs._restore is not None
    assert window.pages.loaded("Plan") is None and window.pages.loaded("Analyze") is None
    window._memory_sample((124, 1000))
    assert budget.pressure
    window._memory_sample((160, 1000))
    assert not budget.pressure
    cache.keep(4, "4", 24)
    assert budget.used == 72


def test_crash_trace_is_opt_in_and_preserves_previous_evidence(tmp_path, monkeypatch):
    records = []
    monkeypatch.delenv("QMDESK_CRASH_TRACE", raising=False)
    monkeypatch.setattr(uistalls.faulthandler, "is_enabled", lambda: False)
    monkeypatch.setattr(uistalls.faulthandler, "enable", lambda **kw: records.append(kw))
    trace = tmp_path / "native-crash.log"
    uistalls.start_crash_trace(tmp_path)
    assert not trace.exists() and not records
    payload = b"evidence" * 32768
    trace.write_bytes(payload)
    monkeypatch.setenv("QMDESK_CRASH_TRACE", "1")
    uistalls.start_crash_trace(tmp_path)
    try:
        assert records[0]["all_threads"]
        assert b"version=" in trace.read_bytes()
        assert trace.with_suffix(".previous.log").read_bytes() == payload
        monkeypatch.setattr(uistalls.faulthandler, "is_enabled", lambda: True)
        uistalls.start_crash_trace(tmp_path)
        assert len(records) == 1
    finally:
        records[0]["file"].close()
