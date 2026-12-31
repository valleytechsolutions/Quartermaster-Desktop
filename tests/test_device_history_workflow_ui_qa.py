"""Independent offscreen checks for discovery scope transitions and stale workers."""
import threading
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication

from qmdesk.devicehistory import DeviceHistory
from qmdesk.devicehistorypage import DeviceHistoryPage
from test_device_history_trail_ui import Store, dispose, point, source_on, wait_for
from test_device_history_workflow_qa import MAC, NOW, observation, write_log


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_ordinary_filter_change_hides_previous_rows_while_loading(app, tmp_path):
    entered, release = threading.Event(), threading.Event()

    class Slow(Store):
        def devices(self, *args, **kwargs):
            entered.set()
            release.wait(3)
            return {"rows": [], "total": 0}

    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=Slow())
    try:
        page.device_model.replace([{"kind": "BLE", "address": "02:00:00:00:00:01", "name": "Old result"}])
        page._device_total = 1
        page._started = True
        page.search.setText("Different signal")
        page._search_timer.stop()
        page._query_devices()
        assert entered.wait(1)
        assert page.device_model.rows == []
        assert not page.device_empty.isHidden()
        assert "finding" in page.device_empty.text().lower() or "searching" in page.device_empty.text().lower()
        release.set()
        wait_for(app, lambda: not page._busy["devices"])
    finally:
        release.set()
        dispose(page)


def test_invalid_time_scope_fences_inflight_discovery_results(app, tmp_path):
    entered, release = threading.Event(), threading.Event()

    class Slow(Store):
        def devices(self, *args, **kwargs):
            entered.set()
            release.wait(3)
            return {"rows": [{"kind": "BLE", "address": "02:00:00:00:00:01", "name": "Stale"}], "total": 1}

    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=Slow())
    try:
        page._started = True
        page._query_devices()
        assert entered.wait(1)
        generation = page._sequence["devices"]
        page.time_enabled.blockSignals(True)
        page.time_enabled.setChecked(True)
        page.time_enabled.blockSignals(False)
        page.since.setDateTime(page.until.dateTime().addDays(1))
        page._search_timer.stop()
        page._query_devices()
        assert page._sequence["devices"] > generation
        release.set()
        wait_for(app, lambda: not page._busy["devices"])
        assert page.device_model.rows == []
        assert "start time" in page.status.text().lower()
    finally:
        release.set()
        dispose(page)


def test_removed_selected_source_clears_its_trail_and_point_scope(app, tmp_path):
    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=Store())
    source = str(tmp_path / "removed.csv")
    try:
        source_on(page, source)
        page.b_trail.setEnabled(True)
        page.b_trail.setChecked(True)
        page.trail_panel.show()
        selected = point(source)
        page._trail_ready({"source": source, "points": [selected]})
        page._trail_picked(selected)
        assert page._anchor is not None
        page._sources_ready([])
        assert page.source.currentData() == ""
        assert page._anchor is None
        assert page.trail_map.records == [] and page.trail_map.overlays == []
        assert page.trail_point.count() == 1
        assert page.trail_panel.isHidden()
        assert not page.b_trail.isChecked() and not page.b_trail.isEnabled()
    finally:
        dispose(page)


def test_previous_drive_action_skips_same_log_samples_and_duplicate_copies(app, tmp_path):
    selected = write_log(tmp_path, "selected.wigle.csv", [observation(), observation(when=NOW - 10)])
    selected.with_name("copy.wigle.csv").write_bytes(selected.read_bytes())
    previous = write_log(tmp_path, "imported/previous.wigle.csv", [observation(when=NOW - 100, lat=41)])
    store = DeviceHistory(tmp_path)
    store.sync()
    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=store)
    try:
        page._started = True
        source_on(page, store._path(selected))
        page._source_changed()
        wait_for(app, lambda: bool(page.trail_map.records))
        selected_point = next(item for item in page.trail_map.records if item["epoch"] == NOW)
        page._trail_picked(selected_point)
        wait_for(app, lambda: bool(page.device_model.rows) and "earlier_other_records" in page.device_model.rows[0])
        page.devices.setCurrentIndex(page.device_model.index(0, 0))
        wait_for(app, lambda: page._record_total == 3)
        assert page._selected == ("BLE", MAC)
        assert page._selected_context["earlier_records"] == 2
        assert page._selected_context["earlier_other_records"] == 1
        assert "1 other logs" in page.earlier_note.text()
        assert "including this log: 2 records" in page.earlier_note.text()
        assert "previous drive" in page.b_earlier.text().lower()
        page._show_earlier()
        wait_for(app, lambda: bool(page._record) and page._record["epoch"] == NOW - 100)
        assert page._record["source"] == store._path(previous)
        assert page._record_total == 3
    finally:
        dispose(page)


def test_known_changed_source_reopens_cached_history_then_refreshes_only_its_metadata(app, tmp_path):
    entered, release = threading.Event(), threading.Event()
    calls = []

    class Capture(DeviceHistory):
        blocking = False

        def sync(self, *args, **kwargs):
            if self.blocking:
                calls.append((args, kwargs))
                entered.set()
                release.wait(3)
            return super().sync(*args, **kwargs)

    selected = write_log(tmp_path, "known.wigle.csv", [observation()])
    store = Capture(tmp_path)
    store.sync()
    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path, import_revision=0), store=store)
    try:
        page._sources_ready(store.sources())
        page._started = True
        store.blocking = True
        write_log(tmp_path, "known.wigle.csv", [observation(), observation(when=NOW + 60, lat=41)])
        page.open_context([selected], "BLE", MAC)
        assert entered.wait(1)
        wait_for(app, lambda: page._record_total == 1)
        args, kwargs = calls[0]
        paths = kwargs.get("paths", args[0] if args else None)
        assert paths is not None and {store._path(path) for path in paths} == {store._path(selected)}
        assert kwargs["verify"] is False
        release.set()
        wait_for(app, lambda: not page._syncing and page._record_total == 2)
        assert {row["epoch"] for row in page.record_model.rows} == {NOW, NOW + 60}
    finally:
        release.set()
        dispose(page)


@pytest.mark.parametrize("visible", [False, True])
def test_native_drive_completion_discovers_new_history_visible_or_on_next_show(app, tmp_path, visible):
    calls = []

    class Capture(DeviceHistory):
        def sync(self, *args, **kwargs):
            calls.append((args, kwargs))
            return super().sync(*args, **kwargs)

    store = Capture(tmp_path)
    store.sync()
    calls.clear()
    ctl = SimpleNamespace(root=tmp_path, import_revision=0, drive=SimpleNamespace(state="running"))
    page = DeviceHistoryPage(ctl, store=store)
    try:
        page._started = True
        if visible:
            page.show()
            app.processEvents()
        new_log = write_log(tmp_path, "quartermaster_20261230-120000.wigle.csv", [observation()])
        ctl.drive.state = "stopped"
        page.refresh()
        if not visible:
            assert calls == []
            page.shown()
        wait_for(app, lambda: bool(calls) and not page._syncing and page._device_total == 1)
        assert all(kwargs.get("verify") is False for _, kwargs in calls)
        assert store._path(new_log) in {source["path"] for source in store.sources()}
        assert store.history("BLE", MAC)["total"] == 1
    finally:
        dispose(page)


@pytest.mark.parametrize("failure", ["cancel", "error"])
def test_native_refresh_interrupted_by_hidden_release_retries_on_reopen(app, tmp_path, failure):
    entered, release = threading.Event(), threading.Event()

    class Interruptible(DeviceHistory):
        interrupt_next = False

        def sync(self, *args, **kwargs):
            if self.interrupt_next:
                self.interrupt_next = False
                entered.set()
                release.wait(3)
                if failure == "error":
                    raise OSError("Synthetic refresh interruption")
            return super().sync(*args, **kwargs)

    store = Interruptible(tmp_path)
    store.sync()
    ctl = SimpleNamespace(root=tmp_path, import_revision=0, drive=SimpleNamespace(state="running"))
    page = DeviceHistoryPage(ctl, store=store)
    try:
        page._started = True
        page.show()
        app.processEvents()
        write_log(tmp_path, "quartermaster_20261230-120000.wigle.csv", [observation()])
        store.interrupt_next = True
        ctl.drive.state = "stopped"
        page.refresh()
        assert entered.wait(1)
        page.hide()
        page._release_hidden()
        release.set()
        wait_for(app, lambda: not page._syncing)
        assert store.devices()["total"] == 0
        page.show()
        page.shown()
        wait_for(app, lambda: not page._syncing and page._device_total == 1)
        assert store.history("BLE", MAC)["total"] == 1
    finally:
        release.set()
        dispose(page)


@pytest.mark.parametrize("cancel_second_refresh", [False, True])
def test_repeated_hidden_completed_drives_refresh_even_when_state_stays_stopped(app, tmp_path, cancel_second_refresh):
    entered, release = threading.Event(), threading.Event()

    class Interruptible(DeviceHistory):
        interrupt_next = False

        def sync(self, *args, **kwargs):
            if self.interrupt_next:
                self.interrupt_next = False
                entered.set()
                release.wait(3)
            return super().sync(*args, **kwargs)

    write_log(tmp_path, "first.wigle.csv", [observation()])
    store = Interruptible(tmp_path)
    store.sync()
    ctl = SimpleNamespace(root=tmp_path, import_revision=0, recording_revision=0,
                          drive=SimpleNamespace(state="stopped"))
    page = DeviceHistoryPage(ctl, store=store)
    try:
        page._started = True
        # The page never observes running; completion revisions still identify both new drives.
        for revision in (1, 2):
            page.hide()
            write_log(tmp_path, f"completed-{revision}.wigle.csv", [observation(when=NOW + revision * 100)])
            ctl.recording_revision = revision
            if revision == 2 and cancel_second_refresh:
                store.interrupt_next = True
            page.show()
            page.shown()
            if revision == 2 and cancel_second_refresh:
                assert entered.wait(1)
                page.hide()
                page._release_hidden()
                release.set()
                wait_for(app, lambda: not page._syncing)
                assert store.history("BLE", MAC)["total"] == 2
                page.show()
                page.shown()
            wait_for(app, lambda: not page._syncing and store.history("BLE", MAC)["total"] == revision + 1)
            assert ctl.drive.state == "stopped"
    finally:
        release.set()
        dispose(page)
