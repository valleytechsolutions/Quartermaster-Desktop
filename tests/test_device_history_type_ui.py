"""Synthetic device-type discovery never narrows a selected identifier's history."""
import os
from pathlib import Path
import threading
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QFontDatabase
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QStyle, QStyleOptionComboBox

from qmdesk.devicehistorypage import DEVICE_COLUMNS, DeviceHistoryPage, HistoryRows
from qmdesk.devicehistory import DeviceHistory
from qmdesk import theme
from test_device_history_trail_ui import Store, dispose, point, source_on, wait_for
from test_device_history_workflow_qa import MAC, NOW, observation, write_log


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def signal(kind="BLE", address="02:00:00:00:00:01", **values):
    return dict(dict(kind=kind, address=address, name="Synthetic AirPods Pro", device_type="airpods",
                     device_type_label="Likely AirPods", device_type_confidence="likely",
                     device_type_evidence="Recorded Bluetooth name contains the AirPods model name."), **values)


def choose_type(page, key):
    page.device_type.setCurrentIndex(page.device_type.findData(key))


def test_visible_keyboard_filter_defaults_to_all_and_wifi_explains_disabled_state(app, tmp_path):
    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=Store())
    try:
        page.resize(960, 600)
        page.show()
        app.processEvents()
        assert page.protocol.currentData() == "bluetooth"
        assert page.device_type.isVisible() and page.device_type.isEnabled()
        assert page.filters()["device_type"] == "all"
        assert page.type_label.buddy() is page.device_type
        assert page.device_type.accessibleName() == "Likely device"
        page.device_type.setFocus()
        QTest.keyClick(page.device_type, Qt.Key.Key_Down)
        assert page.filters()["device_type"] == "phone"
        page.protocol.setCurrentIndex(page.protocol.findData("WIFI"))
        assert page.filters()["device_type"] == "all"
        assert not page.device_type.isEnabled()
        assert "SSIDs do not identify" in page.device_type.toolTip()
        assert "Wi-Fi types not inferred" in page.type_note.text()
        assert page.type_note.isVisible()
        assert page.filters()["kind"] == "WIFI"
        page.protocol.setCurrentIndex(page.protocol.findData("bluetooth"))
        assert page.device_type.isEnabled()
    finally:
        dispose(page)


@pytest.mark.parametrize("kind", [None, "BLE", "WIFI"])
def test_explicit_log_context_resets_type_filter_before_discovery(app, tmp_path, kind):
    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=Store())
    calls = []
    try:
        choose_type(page, "airpods")
        page._started = True
        page._known_sources = {os.path.normcase(str(tmp_path / "known.csv"))}
        page._queue = lambda name, method, args=(), kwargs=None: calls.append((name, args, kwargs))
        page.update_index = lambda **kwargs: None
        page.open_context([tmp_path / "known.csv"], kind, "02:00:00:00:00:01" if kind else None)
        assert page.device_type.currentData() == "all"
        assert all(args[0]["device_type"] == "all" for name, args, _ in calls if name == "devices")
        assert page.device_type.isEnabled() == (kind != "WIFI")
    finally:
        dispose(page)


def test_point_type_discovery_keeps_scope_and_selected_history_complete(app, tmp_path):
    discovery, histories = [], []

    class Capture(Store):
        def near_event(self, source, record_id, **kwargs):
            discovery.append((source, record_id, kwargs))
            return {"rows": [signal(context_records=1)], "total": 1, "classification_status": "ready"}

        def history(self, kind, address, *, limit, offset, cancel):
            histories.append((kind, address, limit, offset))
            return {"device": signal(observations=30, sources=8), "rows": [], "total": 30}

    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=Capture())
    try:
        source = str(tmp_path / "current.csv")
        source_on(page, source)
        page._anchor = point(source, 25)
        choose_type(page, "headphones")
        page._started = True
        page._query_devices()
        wait_for(app, lambda: len(page.device_model.rows) == 1)
        assert discovery[-1][0:2] == (source, 25)
        assert discovery[-1][2]["device_type"] == "headphones"
        assert discovery[-1][2]["source_sha"] == "snapshot-one"
        page.devices.setCurrentIndex(page.device_model.index(0, 0))
        wait_for(app, lambda: page._record_total == 30)
        assert histories and "Complete archive: 30 observations" in page.summary.text()
        assert "8 logs" in page.summary.text()
        assert "Likely AirPods" in page.type_detail.text()
        assert "Recorded Bluetooth name" in page.type_detail.toolTip()
        choose_type(page, "unknown")
        assert page._selected == ("BLE", "02:00:00:00:00:01")
        assert page._record_total == 30
        assert page._anchor["id"] == 25
    finally:
        dispose(page)


def test_changed_type_fences_pending_results(app, tmp_path):
    entered, release = threading.Event(), threading.Event()
    filters_seen = []

    class Slow(Store):
        def devices(self, filters, **kwargs):
            filters_seen.append(dict(filters))
            if filters["device_type"] == "all":
                entered.set()
                release.wait(3)
                return {"rows": [signal(name="Stale")], "total": 1}
            return {"rows": [], "total": 0, "classification_status": "ready"}

    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=Slow())
    try:
        page._started = True
        page._query_devices()
        assert entered.wait(1)
        choose_type(page, "unknown")
        assert page.device_model.rows == []
        release.set()
        wait_for(app, lambda: not page._busy["devices"] and len(filters_seen) == 2)
        assert page.device_model.rows == []
        assert filters_seen[-1]["device_type"] == "unknown"
    finally:
        release.set()
        dispose(page)


def test_pending_type_backfill_is_not_presented_as_zero_matches(app, tmp_path):
    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=Store())
    try:
        page.update_index = lambda **kwargs: pytest.fail("A pending response must not restart canceled indexing")
        choose_type(page, "phone")
        page._sync_progress["latest"] = {"phase": "classifying", "done": 0, "total": 0}
        page._show_progress()
        assert "Preparing local device-type hints" in page.status.text()
        assert page.progress.maximum() == 0
        page._devices_ready({"rows": [], "total": 0, "classification_status": "pending",
                             "error": "Preparing device-type estimates. Update the local index."})
        assert "pending" in page.device_count.text().lower()
        assert "Preparing" in page.device_empty.text()
        assert "No signals match" not in page.device_empty.text()
        assert not page.b_previous.isEnabled() and not page.b_next.isEnabled()
        page._devices_ready({"rows": [], "total": 0, "classification_status": "ready"})
        assert page.device_count.text() == "0–0 of 0 · results ready"
    finally:
        dispose(page)


def test_real_index_log_type_filter_opens_every_local_sighting(app, tmp_path):
    selected = write_log(tmp_path, "selected.csv", [
        observation(name="Synthetic AirPods Pro"),
        observation(mac="02:00:00:00:00:02", name="Synthetic iPhone 16"),
        observation(mac="02:00:00:00:00:03", name="Apple"),
    ])
    write_log(tmp_path, "imported/earlier.csv", [
        observation(name="Renamed earbuds", when=NOW - 86400, lat=41),
    ])
    store = DeviceHistory(tmp_path)
    assert not store.sync()["errors"]
    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=store)
    try:
        source_on(page, store._path(selected))
        choose_type(page, "headphones")
        page._started = True
        page._query_devices()
        wait_for(app, lambda: bool(page.device_model.rows))
        assert [row["address"] for row in page.device_model.rows] == [MAC]
        page.devices.setCurrentIndex(page.device_model.index(0, 0))
        wait_for(app, lambda: page._record_total == 2)
        assert "2 logs" in page.summary.text()
        assert "Likely AirPods" in page.type_detail.text()
        assert {row["name"] for row in page.record_model.rows} == {"Synthetic AirPods Pro", "Renamed earbuds"}
        choose_type(page, "unknown")
        wait_for(app, lambda: bool(page.device_model.rows) and page.device_model.rows[0]["address"] != MAC)
        assert [row["name"] for row in page.device_model.rows] == ["Apple"]
        assert page._selected == ("BLE", MAC)
        assert page._record_total == 2
    finally:
        dispose(page)


def test_estimate_tooltip_is_evidence_not_manufacturer_identity(app):
    model = HistoryRows(DEVICE_COLUMNS)
    row = signal()
    model.replace([row])
    column = next(i for i, item in enumerate(DEVICE_COLUMNS) if item[0] == "Likely device")
    assert model.data(model.index(0, column)) == "Likely AirPods"
    tooltip = model.data(model.index(0, column), Qt.ItemDataRole.ToolTipRole)
    assert row["device_type_evidence"] in tooltip
    assert "not verified hardware identity" in tooltip


@pytest.mark.parametrize("size,shape", [((404, 698), "narrow"), ((480, 800), "narrow"),
                                       ((960, 600), "wide"), ((1068, 732), "wide")])
def test_type_controls_fit_compact_layout_and_evidence_remains_bounded(app, tmp_path, size, shape):
    # Windows offscreen Qt has no native font database. Match the app's
    # bundled face and styling before making text-width assertions.
    folder = Path(__file__).resolve().parents[1] / "engine" / "quartermaster" / "assets" / "fonts"
    font_ids = [QFontDatabase.addApplicationFont(str(path)) for path in folder.glob("Inter-*.otf")] \
        if "Inter" not in QFontDatabase.families() else []
    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=Store())
    try:
        page.setFont(theme.ui_font(10))
        page.setStyleSheet(theme.STYLE)
        page.resize(*size)
        page.set_shape(shape)
        page.show()
        choose_type(page, "headphones")
        page._set_type_detail(dict(signal(), device_type_evidence="A recorded name is a hint. " * 200))
        app.processEvents()
        assert page.width() <= size[0]
        assert page.height() <= size[1]
        assert page.device_type.geometry().right() < page.width()
        assert page.device_type.width() >= 100
        assert page.device_type.isVisible()
        option = QStyleOptionComboBox()
        page.device_type.initStyleOption(option)
        text_rect = page.device_type.style().subControlRect(QStyle.ComplexControl.CC_ComboBox, option,
                                                           QStyle.SubControl.SC_ComboBoxEditField, page.device_type)
        assert text_rect.width() >= page.device_type.fontMetrics().horizontalAdvance(page.device_type.currentText())
        assert page.devices.columnWidth(0) >= 145
        assert len(page.type_detail.text()) < (160 if size[1] < 610 or shape == "narrow" else 220)
        assert len(page.type_detail.toolTip()) > 1000
    finally:
        dispose(page)
        for font_id in font_ids:
            if font_id >= 0:
                QFontDatabase.removeApplicationFont(font_id)
