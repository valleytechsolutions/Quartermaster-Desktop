"""Synthetic/offscreen trail discovery keeps full archive history and bounded Qt state."""
import csv
import os
import threading
import time
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication

from qmdesk.devicehistory import DeviceHistory
from qmdesk.devicehistorypage import DeviceHistoryPage, HistoryMap, TRAIL_LIMIT


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def wait_for(app, check, timeout=5):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if check():
            return
        time.sleep(.005)
    assert check()


def dispose(page):
    page.shutdown()
    page.deleteLater()
    QCoreApplication.sendPostedEvents(page, QEvent.Type.DeferredDelete)


class Store:
    def devices(self, *args, **kwargs):
        return {"rows": [], "total": 0}

    def trail(self, source, **kwargs):
        return {"source": source, "points": [], "total": 0}

    def sources(self, **kwargs):
        return []

    def sync(self, **kwargs):
        return {"status": "complete", "observations": 0, "devices": 0}

    def history(self, kind, address, **kwargs):
        assert "filters" not in kwargs
        return {"device": {"kind": kind, "address": address}, "rows": [], "total": 0}


def point(source, index=1):
    return {"source": source, "source_sha": "snapshot-one", "id": index,
            "epoch": 1768000000 + index, "lat": 35 + index * .000001, "lon": -100}


def source_on(page, source):
    page.source.blockSignals(True)
    page.source.addItem("Synthetic log", source)
    page.source.setCurrentIndex(page.source.count() - 1)
    page.source.blockSignals(False)


def test_bluetooth_first_and_wifi_context_override(app, tmp_path):
    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=Store())
    try:
        assert page.protocol.currentData() == "bluetooth"
        assert page.filters()["kind"] == "bluetooth"
        page.open_context([tmp_path / "wifi.csv"], "WIFI", "02:00:00:00:00:01")
        assert page.protocol.currentData() == "WIFI"
        assert page.filters()["kind"] == "WIFI"
        assert page._pending_identity == ("WIFI", "02:00:00:00:00:01")
        page.open_context([tmp_path / "mixed.csv"])
        assert page.protocol.currentData() == ""
        assert page.b_trail.isEnabled() and page.b_trail.isChecked()
    finally:
        dispose(page)


def test_large_log_picker_searches_filename_without_creating_fake_sources(app, tmp_path):
    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=Store())
    try:
        page._sources_ready([{"path": str(tmp_path / ("wardrive_%03d.csv" % n)), "present": True}
                             for n in range(300)])
        page.source.completer().setCompletionPrefix("DRIVE_125")
        assert page.source.completer().completionCount() == 1
        page.source.setCurrentIndex(126)
        selected = page.source.currentData()
        page.source.setEditText("not an indexed file")
        page._restore_source_label()
        assert page.source.currentData() == selected
        assert page.source.currentText() == "wardrive_125.csv"
        assert page.source.count() == 301
    finally:
        dispose(page)


def test_narrow_back_to_signals_survives_layout_refresh(app, tmp_path):
    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=Store())
    try:
        page.resize(480, 800)
        page.set_shape("narrow")
        page.select_device("BLE", "02:00:00:00:00:01")
        assert page.list_panel.isHidden()
        page.back_to_devices()
        page._fit_height()
        assert not page.list_panel.isHidden()
        assert page.detail_panel.isHidden()
        page.select_device("BLE", "02:00:00:00:00:01")
        assert page.list_panel.isHidden()
    finally:
        dispose(page)


def test_short_trail_map_fit_does_not_collapse_to_world_zoom(app):
    view = HistoryMap()
    try:
        view.setMinimumHeight(80)
        view.resize(320, 100)
        view.show_records([{"lat": 35, "lon": -100}, {"lat": 35.001, "lon": -99.999}])
        assert view.zoom >= 15
        first = view.to_screen(35, -100)
        last = view.to_screen(35.001, -99.999)
        assert abs(first.x() - last.x()) > 10
        assert 0 <= first.y() < view.height() and 0 <= last.y() < view.height()
    finally:
        view.deleteLater()
        QCoreApplication.sendPostedEvents(view, QEvent.Type.DeferredDelete)


def test_trail_is_bounded_and_picks_stable_record_identity(app, tmp_path):
    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=Store())
    source = os.path.normcase(str(tmp_path / "synthetic.csv"))
    try:
        source_on(page, source)
        points = [point(source, n + 9000) for n in range(TRAIL_LIMIT + 500)]
        page._trail_ready({"source": source, "points": points, "total": 4500000, "sampled": True})
        assert len(page.trail_map.records) == TRAIL_LIMIT
        assert page.trail_point.count() == TRAIL_LIMIT + 1
        assert len(page.trail_map.overlays[0][0]) == TRAIL_LIMIT
        page._trail_picked(points[750])
        assert page._anchor["id"] == 9750
        assert page._anchor["source_sha"] == "snapshot-one"
        assert page.trail_point.currentIndex() == 751
        assert "sampled" in page.trail_note.text()
        page.b_trail.setChecked(False)
        page._toggle_trail()
        assert page.trail_panel.isHidden()
        assert not page.b_clear_scope.isHidden()
        page.clear_point_scope()
        assert page._anchor is None and page.source.currentData() == source
        assert page.protocol.currentData() == "bluetooth"
    finally:
        dispose(page)


def test_point_query_passes_snapshot_search_and_explicit_scope(app, tmp_path):
    calls = []

    class Capture(Store):
        def near_event(self, source, record_id, **kwargs):
            calls.append((source, record_id, kwargs))
            return {"rows": [], "total": 0}

    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=Capture())
    source = os.path.normcase(str(tmp_path / "synthetic.csv"))
    try:
        source_on(page, source)
        page._trail_ready({"source": source, "points": [point(source, 501)]})
        page._started = True
        page.search.setText("sensor")
        page._search_timer.stop()
        page.time_enabled.setChecked(True)
        page.trail_radius.setValue(250)
        page.trail_window.setValue(90)
        page._trail_picked(point(source, 501))
        wait_for(app, lambda: calls and not page._busy["devices"])
        source_arg, record_id, kwargs = calls[-1]
        assert source_arg == source and record_id == 501
        assert kwargs["source_sha"] == "snapshot-one"
        assert kwargs["radius_m"] == 250 and kwargs["window_seconds"] == 90
        assert kwargs["text"] == "sensor" and kwargs["kind"] == "bluetooth"
        assert not page.time_enabled.isChecked()
        assert "250 m" in page.scope_note.text() and "90 seconds" in page.scope_note.text()
    finally:
        dispose(page)


def test_source_switch_discards_stale_trail_and_point_results(app, tmp_path):
    entered, release = threading.Event(), threading.Event()
    source_a = os.path.normcase(str(tmp_path / "a.csv"))
    source_b = os.path.normcase(str(tmp_path / "b.csv"))

    class Slow(Store):
        def trail(self, source, **kwargs):
            if source == source_a:
                entered.set()
                release.wait(3)
            return {"source": source, "points": [point(source, 1 if source == source_a else 2)]}

    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=Slow())
    try:
        page._started = True
        source_on(page, source_a)
        page._source_changed()
        assert entered.wait(1)
        source_on(page, source_b)
        page._source_changed()
        release.set()
        wait_for(app, lambda: page._trail_source == source_b and not page._busy["trail"])
        assert page.trail_map.records[0]["source"] == source_b
        assert page.trail_map.records[0]["id"] == 2
        assert page._anchor is None
    finally:
        release.set()
        dispose(page)


def test_clearing_point_scope_discards_late_nearby_results(app, tmp_path):
    entered, release = threading.Event(), threading.Event()

    class Slow(Store):
        def near_event(self, *args, **kwargs):
            entered.set()
            release.wait(3)
            return {"rows": [{"kind": "BLE", "address": "stale", "context_records": 100}], "total": 1}

    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=Slow())
    source = os.path.normcase(str(tmp_path / "synthetic.csv"))
    try:
        source_on(page, source)
        page._started = True
        page._anchor = point(source)
        page._query_devices()
        assert entered.wait(1)
        page.clear_point_scope()
        release.set()
        wait_for(app, lambda: not page._busy["devices"] and page._pending["devices"] is None)
        assert not page.device_model.rows and page._anchor is None
        assert page.earlier_note.isHidden()
    finally:
        release.set()
        dispose(page)


def test_real_trail_to_bluetooth_and_previous_sighting_preserves_all_history(app, tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    address = "02:00:00:00:00:01"
    for filename, stamp, longitude in (("old.csv", "2026-01-01 12:00:00", -99),
                                       ("current.csv", "2026-01-02 12:00:00", -100)):
        with (logs / filename).open("w", encoding="utf-8", newline="") as out:
            writer = csv.writer(out)
            writer.writerow(("MAC", "SSID", "FirstSeen", "CurrentLatitude", "CurrentLongitude", "Type"))
            writer.writerow((address, "Synthetic Bluetooth", stamp, 35, longitude, "BLE"))
            writer.writerow(("04:00:00:00:00:02", "Synthetic Wi-Fi", stamp, 35, longitude, "WIFI"))
    store = DeviceHistory(tmp_path)
    assert not store.sync()["errors"]
    source = store._path(logs / "current.csv")
    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=store)
    try:
        page._started = True
        source_on(page, source)
        page._source_changed()
        wait_for(app, lambda: bool(page.trail_map.records))
        page._trail_picked(page.trail_map.records[0])
        wait_for(app, lambda: page.device_model.rows and "context_records" in page.device_model.rows[0])
        assert [row["kind"] for row in page.device_model.rows] == ["BLE"]
        page.devices.setCurrentIndex(page.device_model.index(0, 0))
        wait_for(app, lambda: page._record_total == 2 and len(page.record_model.rows) == 2)
        assert page._selected_context["earlier_records"] == 1
        assert "1 other logs" in page.earlier_note.text()
        assert "Complete archive" in page.summary.text()
        assert {row["source"] for row in page.record_model.rows} == {source, store._path(logs / "old.csv")}
        previous_id = page._selected_context["earlier_other_record_id"]
        page._show_earlier()
        wait_for(app, lambda: page._record and page._record["id"] == previous_id)
        assert page._record["source"] == store._path(logs / "old.csv")
        page.clear_point_scope()
        assert page._selected == ("BLE", address)
        assert page._record_total == 2 and page.earlier_note.isHidden()
    finally:
        dispose(page)


def test_import_revision_triggers_index_refresh_without_resetting_search(app, tmp_path):
    ctl = SimpleNamespace(root=tmp_path, import_revision=0)
    page = DeviceHistoryPage(ctl, store=Store())
    try:
        page._started = True
        page.search.setText("Bluetooth name")
        page._search_timer.stop()
        calls = []
        page.update_index = lambda **kwargs: calls.append(kwargs)
        ctl.import_revision = 1
        page.shown()
        assert calls == [{"verify": False}]
        assert page.search.text() == "Bluetooth name"
        assert page.protocol.currentData() == "bluetooth"
        assert page._import_revision == 0  # Only a completed full refresh acknowledges the revision.
    finally:
        dispose(page)


def test_manual_update_verifies_content_while_initial_open_reuses_metadata(app, tmp_path):
    calls = []

    class Capture(Store):
        def sync(self, **kwargs):
            calls.append(kwargs)
            return super().sync(**kwargs)

    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=Capture())
    try:
        page.shown()
        wait_for(app, lambda: calls and not page._syncing)
        assert calls[0]["verify"] is False and calls[0]["paths"] is None
        page.b_index.click()
        wait_for(app, lambda: len(calls) == 2 and not page._syncing)
        assert calls[1]["verify"] is True and calls[1]["paths"] is None
        page._sync_progress = {"latest": {"phase": "summarizing", "done": 256, "total": 256, "path": ""}}
        page._show_progress()
        assert page.status.text() == "Building signal and visit summaries…"
    finally:
        dispose(page)


def test_controller_completion_revision_counts_new_drives_not_duplicate_stop_calls():
    from qmdesk.core import Controller

    def make_drive():
        drive = SimpleNamespace(state="running", status=lambda: {"state": "stopped"})
        drive.stop = lambda **kwargs: setattr(drive, "state", "stopped")
        return drive

    ctl = Controller.__new__(Controller)
    ctl.drive = make_drive()
    ctl.recording_revision = 0
    ctl.sky_by_drive = None
    ctl.sensor_by_drive = False
    ctl._resume_sky = lambda: None
    ctl.keep_progress = lambda **kwargs: None
    ctl.cfg = {"auto_upload": False}
    ctl.demo = True
    Controller.stop_wardrive(ctl, upload=False)
    assert ctl.recording_revision == 1
    Controller.stop_wardrive(ctl, upload=False)
    assert ctl.recording_revision == 1
    ctl.drive = make_drive()
    Controller.stop_wardrive(ctl, upload=False)
    assert ctl.recording_revision == 2
    ctl.drive = make_drive()

    def failed_stop(**kwargs):
        raise RuntimeError("Synthetic stop failure")

    ctl.drive.stop = failed_stop
    with pytest.raises(RuntimeError, match="Synthetic stop failure"):
        Controller.stop_wardrive(ctl, upload=False)
    assert ctl.recording_revision == 2
