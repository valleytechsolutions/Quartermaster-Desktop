"""Independent UI/index boundaries for the local cross-recording workflow."""
import csv
import threading
import time
from types import SimpleNamespace

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication
import pytest

from qmdesk.devicehistory import DeviceHistory
from qmdesk.devicehistorypage import DeviceHistoryPage


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def wait_for(app, condition, seconds=3):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        app.processEvents()
        if condition():
            return
        time.sleep(.005)
    assert condition(), "Asynchronous history operation did not finish"


def dispose(page):
    page.shutdown()
    page.deleteLater()
    QCoreApplication.sendPostedEvents(page, QEvent.Type.DeferredDelete)


def make_log(root):
    folder = root / "logs"
    folder.mkdir()
    path = folder / "quartermaster_20260101-120000.wigle.csv"
    with path.open("w", newline="", encoding="utf-8") as out:
        writer = csv.writer(out)
        writer.writerow(("MAC", "SSID", "FirstSeen", "CurrentLatitude", "CurrentLongitude", "Type"))
        writer.writerow(("02:00:00:00:00:01", "Synthetic", "2026-01-01 12:00:00", 35, -100, "WIFI"))
    store = DeviceHistory(root)
    assert not store.sync()["errors"]
    return store


def test_selecting_the_current_map_point_keeps_original_source_action(app, tmp_path):
    store = make_log(tmp_path)
    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=store)
    try:
        page._selected = ("WIFI", "02:00:00:00:00:01")
        result = store.history(*page._selected)
        page._history_ready(result)
        assert page.b_source.isEnabled()
        source = page._record["source"]
        page._map_record(result["points"][0])
        assert page.b_source.isEnabled()
        assert page._record["source"] == source
    finally:
        dispose(page)


def test_hidden_index_completion_does_not_repopulate_released_models(app, tmp_path):
    entered, release, finished = threading.Event(), threading.Event(), threading.Event()

    class Store:
        def sync(self, **kwargs):
            entered.set()
            release.wait(3)
            finished.set()
            return {"status": "canceled", "observations": 1, "devices": 1}

        def sources(self, **kwargs):
            return []

        def devices(self, *args, **kwargs):
            return {"total": 1, "rows": [{"kind": "WIFI", "address": "02:00:00:00:00:01"}]}

    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=Store())
    try:
        page.update_index()
        assert entered.wait(1)
        assert not page.isVisible()
        page._release_hidden()
        release.set()
        wait_for(app, lambda: finished.is_set() and not page._syncing and not any(page._busy.values()))
        assert page.device_model.rowCount() == 0
        assert page.record_model.rowCount() == 0
        assert not page.map.records
    finally:
        release.set()
        finished.wait(1)
        dispose(page)


def test_off_page_map_and_timeline_selection_load_the_matching_record_page(app, tmp_path):
    store = make_log(tmp_path)
    path = next((tmp_path / "logs").iterdir())
    with path.open("a", newline="", encoding="utf-8") as out:
        writer = csv.writer(out)
        for index in range(260):
            writer.writerow(("02:00:00:00:00:01", "Synthetic", 1768000000 + index * 660,
                             35 + (index + 1) * .00002, -100, "WIFI"))
    assert not store.sync()["errors"]
    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=store)
    try:
        page._selected = ("WIFI", "02:00:00:00:00:01")
        result = store.history(*page._selected)
        page._history_ready(result)
        page.show_visits(False)
        selected = result["points"][-2]
        assert selected["id"] not in {row["id"] for row in page.record_model.rows}
        page._map_record(selected)
        wait_for(app, lambda: not any(page._busy.values()) and not any(page._pending.values()))
        assert page._record_offset == 200
        assert page._record["id"] == selected["id"]
        assert page.b_source.isEnabled()
        assert page._record["source"] == store._path(path)

        page._page_records(-1)
        wait_for(app, lambda: not any(page._busy.values()))
        visit = result["visits"][-1]
        page._visit_picked(visit)
        wait_for(app, lambda: not any(page._busy.values()) and not any(page._pending.values()))
        assert page._record_offset == 200
        assert visit["first"] <= page._record["epoch"] <= visit["last"]
        assert page.b_source.isEnabled()
    finally:
        dispose(page)


def test_source_changed_after_selection_is_not_opened_as_indexed_record(app, tmp_path):
    store = make_log(tmp_path)
    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=store)
    opened = []
    page.open_history_source = opened.append
    try:
        page._selected = ("WIFI", "02:00:00:00:00:01")
        page._history_ready(store.history(*page._selected))
        path = next((tmp_path / "logs").iterdir())
        path.write_text(path.read_text().replace("Synthetic", "Different"))
        page.open_source()
        wait_for(app, lambda: not any(page._busy.values()))
        assert not opened
        assert "changed" in page.status.text().lower()
        assert not page.b_source.isEnabled()
    finally:
        dispose(page)


def test_discarding_a_live_capture_forgets_its_indexed_history(app, tmp_path, monkeypatch):
    from qmdesk.core import Controller
    from qmdesk import sightings

    store = make_log(tmp_path)
    path = next((tmp_path / "logs").iterdir())
    monkeypatch.setattr(sightings, "forget", lambda *args: None)
    drive = SimpleNamespace(state="running", _made=[path], stop=lambda **kwargs: path.unlink())
    ctl = SimpleNamespace(root=tmp_path, drive=drive, sky_by_drive=None, sensor_by_drive=False,
                          _drive_files=Controller._drive_files, _resume_sky=lambda: None,
                          keep_progress=lambda **kwargs: None)
    Controller.stop_wardrive(ctl, save=False)
    wait_for(app, lambda: store.status()["observations"] == 0)
    assert not store.history("WIFI", "02:00:00:00:00:01")["rows"]
