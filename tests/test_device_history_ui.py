"""Local history navigation, bounded views and Qt worker/disposal boundaries."""
import os
import threading
import time
from types import SimpleNamespace

import pytest
import shiboken6
from PySide6.QtCore import QCoreApplication, QDateTime, QEvent, QTimer, Qt
from PySide6.QtWidgets import QApplication

from quartermaster import config
from qmdesk.devicehistorypage import DeviceHistoryPage, HistoryRows, RECORD_COLUMNS, record_time, verified_source


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def until(app, check, seconds=4):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        if check():
            return True
        time.sleep(.005)
    return bool(check())


class Store:
    def sources(self, cancel=None):
        return []

    def sync(self, paths=None, cancel=None, progress=None, extra_paths=(), verify=True):
        return {"status": "complete", "observations": 0, "devices": 0}

    def devices(self, filters=None, limit=200, offset=0, cancel=None):
        return {"rows": [], "total": 0}

    def history(self, kind, address, limit=200, offset=0, cancel=None):
        return {"device": {"kind": kind, "address": address}, "rows": [], "total": 0, "points": [], "visits": []}


def dispose(page):
    page.shutdown()
    page.deleteLater()
    QCoreApplication.sendPostedEvents(page, QEvent.Type.DeferredDelete)


def test_index_worker_does_not_block_input_and_cancel_releases_it(app, tmp_path):
    entered, canceled = threading.Event(), threading.Event()
    thread_ids, ticks = [], []

    class SlowStore(Store):
        def sync(self, paths=None, cancel=None, progress=None, extra_paths=(), verify=True):
            thread_ids.append(threading.get_ident())
            entered.set()
            progress({"done": 1, "total": 3, "path": "/log/example.csv"})
            if cancel.wait(3):
                canceled.set()
            return {"status": "canceled", "observations": 0, "devices": 0}

    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=SlowStore())
    try:
        page.shown()
        assert entered.wait(1)
        assert thread_ids != [threading.get_ident()]
        QTimer.singleShot(0, lambda: ticks.append(True))
        assert until(app, lambda: ticks)
        page.cancel_index()
        assert until(app, lambda: canceled.is_set() and not page._syncing)
        assert "canceled" in page.status.text().lower()
    finally:
        dispose(page)


def test_latest_filter_wins_and_only_one_query_runs_per_lane(app, tmp_path):
    entered, release = threading.Event(), threading.Event()
    calls, running = [], []

    class SlowStore(Store):
        def devices(self, filters=None, limit=200, offset=0, cancel=None):
            text = filters["text"]
            calls.append(text)
            assert not running
            running.append(True)
            if text == "old":
                entered.set()
                release.wait(3)
            running.pop()
            return {"rows": [{"kind": "WIFI", "address": text, "name": text}], "total": 1}

    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=SlowStore())
    try:
        page._started = True
        page.search.setText("old")
        page._search_timer.stop()
        page._query_devices()
        assert entered.wait(1)
        for text in ("intermediate", "latest"):
            page.search.setText(text)
            page._search_timer.stop()
            page._query_devices()
        release.set()
        assert until(app, lambda: page.device_model.rows and page.device_model.rows[0]["name"] == "latest")
        assert calls == ["old", "latest"]
    finally:
        release.set()
        dispose(page)


def test_deleted_page_cancels_query_without_late_qt_delivery(app, tmp_path):
    entered, finished = threading.Event(), threading.Event()

    class SlowStore(Store):
        def devices(self, filters=None, limit=200, offset=0, cancel=None):
            entered.set()
            cancel.wait(3)
            finished.set()
            return {"rows": [], "total": 0}

    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=SlowStore())
    page._started = True
    page._query_devices()
    assert entered.wait(1)
    page.deleteLater()
    QCoreApplication.sendPostedEvents(page, QEvent.Type.DeferredDelete)
    assert not shiboken6.isValid(page)
    assert finished.wait(1)
    app.processEvents()


def test_filters_preserve_local_time_and_explicit_place_semantics(app, tmp_path):
    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=Store())
    try:
        page.time_enabled.setChecked(True)
        page.since.setDateTime(QDateTime.fromSecsSinceEpoch(1000))
        page.until.setDateTime(QDateTime.fromSecsSinceEpoch(2000))
        page.place_enabled.setChecked(True)
        page.latitude.setValue(40)
        page.longitude.setValue(-83)
        page.radius.setValue(1.25)
        assert page.filters() == {"text": "", "kind": "bluetooth", "device_type": "all", "start": 1000,
                                  "end": 2000, "center": (40, -83, 1250)}
        page.until.setDateTime(QDateTime.fromSecsSinceEpoch(500))
        with pytest.raises(ValueError, match="start time"):
            page.filters()
        page.clear_filters()
        assert page.filters() == {"text": "", "device_type": "all"}
        page.use_map_area()
        assert "bounds" in page.filters()
    finally:
        dispose(page)


def test_views_are_bounded_and_labels_never_interpret_log_markup(app, tmp_path):
    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=Store())
    try:
        rows = [{"kind": "WIFI", "address": "%012x" % n, "name": "<b>Not markup</b>",
                 "lat": 40 + n * .00001, "lon": -83, "epoch": 1000 + n} for n in range(2000)]
        page.device_model.replace(rows)
        page.map.show_records(rows)
        page.timeline.set_visits([{"first": i, "last": i + 1} for i in range(1000)])
        assert page.device_model.rowCount() == 200
        assert len(page.map.records) == 1000
        assert len(page.timeline.visits) == 500
        page._selected = ("WIFI", "00:11:22:33:44:55")
        page._history_ready({"device": {"name": "<b>Not markup</b>"}, "rows": [], "total": 0})
        assert page.device_title.text() == "<b>Not markup</b>"
        assert page.device_title.textFormat() == Qt.TextFormat.PlainText
        page.set_shape("narrow")
        assert page.list_panel.isHidden() and not page.detail_panel.isHidden()
        page.back_to_devices()
        assert not page.list_panel.isHidden() and page.detail_panel.isHidden()
    finally:
        dispose(page)


def test_summary_ranges_are_distinct_from_exact_samples(app):
    model = HistoryRows(RECORD_COLUMNS)
    rows = [{"record_type": "summary", "epoch": 1000, "end_epoch": 2000, "reported_count": 80},
            {"record_type": "summary_point", "epoch": 1300}, {"record_type": "observation", "epoch": None}]
    model.replace(rows)
    assert "range" in record_time(rows[0])
    assert model.data(model.index(0, 1)) == "Summary (80 reported)"
    assert model.data(model.index(1, 1)) == "Summary sample"
    assert model.data(model.index(2, 0)) == "Time not recorded"


def test_changing_selected_record_cancels_pending_source_open(app, tmp_path):
    entered, release = threading.Event(), threading.Event()

    class SlowStore(Store):
        def verify_source(self, path, cancel=None):
            entered.set()
            release.wait(2)
            return {"ready": True}

    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=SlowStore())
    opened = []
    page.open_history_source = opened.append
    try:
        page._set_record({"id": 1, "source": "first.csv"})
        page.open_source()
        assert entered.wait(1)
        page._set_record({"id": 2, "source": "second.csv"})
        release.set()
        assert until(app, lambda: not page._busy["verify"])
        assert opened == []
        assert page._record["id"] == 2
        assert page.b_source.isEnabled()
    finally:
        release.set()
        dispose(page)


def test_new_log_context_clears_stale_filters_and_selection(app, tmp_path):
    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=Store())
    try:
        page.search.setText("previous search")
        page.protocol.setCurrentIndex(3)
        page.time_enabled.setChecked(True)
        page._selected = ("BLE", "AA:BB:CC:DD:EE:FF")
        path = tmp_path / "new.csv"
        page.open_context([path])
        assert page.filters() == {"text": "", "source": os.path.normcase(str(path.absolute())), "device_type": "all"}
        assert page._selected is None
        assert not page.b_source.isEnabled()
    finally:
        dispose(page)


def test_json_source_preview_is_one_bounded_original_record(tmp_path):
    class Verified:
        def verify_source(self, path, cancel=None):
            return {"ready": True}

    path = tmp_path / "recon_example.jsonl"
    path.write_text('{"first":1}\n' + '{"second":"' + "x" * 100000 + '"}\n', encoding="utf-8")
    result = verified_source(Verified(), {"source": str(path), "line": 2})
    assert result["ready"]
    assert result["source_text"].startswith('{"second":')
    assert len(result["source_text"]) < 65600
    assert "limited to 64 KiB" in result["source_text"]


def write_log(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    header = "MAC,SSID,AuthMode,FirstSeen,Channel,Frequency,RSSI,CurrentLatitude,CurrentLongitude,Type\n"
    path.write_text(header + "\n".join(rows) + "\n", encoding="utf-8")
    return path


def test_real_cross_log_history_and_source_drilldown(app, tmp_path):
    from qmdesk.core import Controller
    from qmdesk.window import MainWindow
    mac = "00:11:22:33:44:55"
    path1 = write_log(tmp_path / "logs" / "one.wigle.csv",
                      [mac + ",Cafe,[ESS],2026-12-01 12:00:00,1,2412,-65,40,-83,WIFI"])
    path2 = write_log(tmp_path / "logs" / "two.wigle.csv",
                      [mac + ",Cafe renamed,[ESS],2026-12-02 12:00:00,1,2412,-71,40.01,-83.02,WIFI"])
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    window = MainWindow(ctl, splash=False)
    try:
        assert window.pages.loaded("Device History") is None
        window.device_history([path1], "WIFI", mac)
        page = window.pages["Device History"]
        assert until(app, lambda: page._record_total == 2 and not page._syncing and page.devices.currentIndex().isValid()
                     and page.record_model.rowCount() == 2)
        assert page.source.currentData() == os.path.normcase(str(path1.absolute()))
        assert page.devices.currentIndex().isValid()
        assert page.device_model.rows[page.devices.currentIndex().row()]["address"] == mac
        assert {r["source"] for r in page.record_model.rows} == {os.path.normcase(str(path1.absolute())),
                                                               os.path.normcase(str(path2.absolute()))}
        assert len(page.map.records) == 2
        assert "2 logs" in page.summary.text()
        page._set_record(page.record_model.rows[0])
        page.open_source()
        analyzer = window.pages["Logs"].analyzer
        assert until(app, lambda: analyzer.book is not None)
        assert analyzer.current == "wifi"
        assert analyzer.search.text() == mac
        assert analyzer.proxy.rowCount() == 1
        captured = []
        analyzer.history.connect(lambda paths, kind, address: captured.append((paths, kind, address)))
        analyzer._history()
        assert captured[-1][1:] == ("WIFI", mac)
    finally:
        window.close()
