"""Synthetic archive-search UX, complete paging and asynchronous detail resets."""
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QFontDatabase
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QVBoxLayout, QWidget

from qmdesk import theme
from qmdesk.devicehistorypage import DeviceHistoryPage, MAP_NOTE, PAGE_SIZE, record_time
from test_device_history_trail_ui import Store, dispose, source_on, wait_for


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


MAC = "02:11:22:33:44:55"


def record(number=1, **values):
    return dict(dict(id=number, kind="BLE", address=MAC, name="Example headphones", record_type="observation",
                     epoch=1800000000 + number, lat=40.0, lon=-80.0, source="synthetic/first.csv",
                     source_present=True, line=number), **values)


def history(rows=None, **values):
    rows = [record()] if rows is None else rows
    return dict(dict(device=dict(kind="BLE", address=MAC, name="Example headphones", observations=5,
                                sources=2, first=1800000001, last=1800000005, names=["Old alias"]),
                     rows=rows, total=len(rows), points=rows, points_total=5,
                     visits=[dict(first=1800000001, last=1800000005)], visits_total=2), **values)


def seed_detail(page):
    page._selected = ("BLE", MAC)
    page._history_ready(history())
    assert page.b_source.isEnabled()
    assert "5 reception locations" in page.map_note.toolTip()
    page.timeline._hits = [(None, dict(first=1))]
    page.timeline.setToolTip("old visit")
    return page.map.center


def assert_empty_detail(page):
    assert page.record_model.rows == [] and page._record_total == 0
    assert page.map.records == [] and page.map.markers == []
    assert page.timeline.visits == [] and page.timeline._hits == []
    assert page.timeline.toolTip() == ""
    assert page.map_note.text() == MAP_NOTE and page.map_note.toolTip() == ""
    assert page.summary.toolTip() == "" and page.identity.toolTip() == ""
    assert page.b_source.toolTip() == "" and not page.b_source.isEnabled()
    assert not page.b_details.isEnabled()
    assert page.encounter.toolTip() == ""
    assert not page.record_page.isEnabled()
    assert not page.b_record_first.isEnabled() and not page.b_record_last.isEnabled()


def test_new_context_clears_details_and_tooltips_through_reflow_but_keeps_camera(app, tmp_path):
    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=Store())
    try:
        camera = seed_detail(page)
        page.open_context([tmp_path / "next.csv"])
        for size, shape in (((1280, 800), "wide"), ((480, 800), "narrow"), ((800, 480), "short"), ((1280, 800), "wide")):
            page.resize(*size)
            page.set_shape(shape)
            app.processEvents()
            assert_empty_detail(page)
            assert page.map.center == camera
        assert page._selected is None and not page.b_copy.isEnabled()
    finally:
        dispose(page)


def test_loading_identity_clears_old_actions_and_rejects_late_old_history(app, tmp_path):
    entered, release, newer = threading.Event(), threading.Event(), threading.Event()

    class Slow(Store):
        def history(self, kind, address, **kwargs):
            if address == MAC:
                entered.set()
                release.wait(3)
                return history()
            newer.set()
            kwargs["cancel"].wait(3)
            return history([], device=dict(kind=kind, address=address, name="New identity"))

    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=Slow())
    try:
        seed_detail(page)
        page._query_history()
        assert entered.wait(1)
        page.select_device("BLE", "02:11:22:33:44:66")
        assert_empty_detail(page)
        release.set()
        wait_for(app, newer.is_set)
        assert_empty_detail(page)
        assert page.device_title.text().endswith("66")
        assert "Loading" in page.summary.text()
        assert page.b_copy.isEnabled()
    finally:
        release.set()
        dispose(page)


def test_new_context_rejects_history_and_source_verification_from_previous_selection(app, tmp_path):
    entered, release = threading.Event(), threading.Event()

    class Slow(Store):
        def verify_source(self, source, **kwargs):
            entered.set()
            release.wait(3)
            return {"ready": True}

    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=Slow())
    opened = []
    page.open_history_source = opened.append
    try:
        seed_detail(page)
        old_generation = page._sequence["history"]
        page.open_source()
        assert entered.wait(1)
        page.open_context([tmp_path / "next.csv"])
        page._received("history", old_generation, history(), None)
        release.set()
        wait_for(app, lambda: not page._busy["verify"])
        assert_empty_detail(page)
        assert opened == [] and page.device_title.text() == "Select a signal"
    finally:
        release.set()
        dispose(page)


def test_log_selector_resets_old_selection_and_rejects_its_late_workers(app, tmp_path):
    history_entered, verify_entered, release = threading.Event(), threading.Event(), threading.Event()

    class Slow(Store):
        def history(self, *args, **kwargs):
            history_entered.set()
            release.wait(3)
            return history()

        def verify_source(self, *args, **kwargs):
            verify_entered.set()
            release.wait(3)
            return {"ready": True}

    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=Slow())
    opened = []
    page.open_history_source = opened.append
    try:
        page._sources_ready([dict(path=str(tmp_path / name), present=True) for name in ("first.csv", "next.csv")])
        page.source.setCurrentIndex(1)
        camera = seed_detail(page)
        page._started = True
        page._queue("history", page.store.history, ("BLE", MAC))
        page.open_source()
        assert history_entered.wait(1) and verify_entered.wait(1)
        old_record_generation = page._sequence["record"]
        page._pending_identity = ("BLE", MAC)
        page._context_source = str(tmp_path / "first.csv")
        page.source.setCurrentIndex(2)
        assert_empty_detail(page)
        assert page._selected is None and page._pending_identity is None and page._context_source is None
        assert page._showing_devices and page.detail_panel.isHidden()
        assert page.map.center == camera
        page._received("record", old_record_generation, dict(row=record(), offset=0), None)
        release.set()
        wait_for(app, lambda: not page._busy["history"] and not page._busy["verify"] and not page._busy["devices"])
        for size, shape in (((1280, 800), "wide"), ((480, 800), "narrow"), ((800, 480), "short")):
            page.resize(*size)
            page.set_shape(shape)
            app.processEvents()
            assert_empty_detail(page)
            assert page.map.center == camera
        assert opened == [] and page.device_title.text() == "Select a signal"
        assert page.source.currentData() == str(tmp_path / "next.csv")
    finally:
        release.set()
        dispose(page)


def test_typing_invalidates_old_results_before_debounce_and_explicit_search_has_no_duplicate(app, tmp_path):
    entered, release = threading.Event(), threading.Event()
    calls = []

    class Search(Store):
        def devices(self, filters, **kwargs):
            calls.append(filters["text"])
            if filters["text"] == "old":
                entered.set()
                release.wait(3)
            return {"rows": [dict(kind="BLE", address=MAC, name=filters["text"])], "total": 1}

    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=Search())
    try:
        page._started = True
        page.search.setText("old")
        page.search_now()
        assert entered.wait(1)
        page.search.setText("new")
        page._search_timer.stop()  # Hold the debounce boundary while the old worker returns.
        release.set()
        wait_for(app, lambda: not page._busy["devices"])
        assert page.device_model.rows == []
        assert "changed" in page.device_empty.text().lower()
        assert "results ready" not in page.device_count.text()
        QTest.keyClick(page.search, Qt.Key.Key_Return)
        wait_for(app, lambda: page.device_model.rows and page.device_model.rows[0]["name"] == "new")
        assert "results ready" in page.device_count.text()
        assert not page._search_timer.isActive()
        page.search.setText("button")
        page.b_search.click()
        wait_for(app, lambda: page.device_model.rows and page.device_model.rows[0]["name"] == "button")
        assert calls == ["old", "new", "button"]
    finally:
        release.set()
        dispose(page)


def test_ctrl_f_is_scoped_to_history_children_and_selects_search_text(app, tmp_path):
    window = QWidget()
    layout = QVBoxLayout(window)
    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=Store())
    other = QLineEdit()
    layout.addWidget(page)
    layout.addWidget(other)
    try:
        window.resize(1100, 800)
        window.show()
        window.activateWindow()
        page.search.setText("AirPods")
        page._search_timer.stop()
        page.protocol.setFocus()
        app.processEvents()
        QTest.keyClick(page.protocol, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
        app.processEvents()
        assert page.search.hasFocus() and page.search.selectedText() == "AirPods"
        other.setFocus()
        QTest.keyClick(other, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
        assert other.hasFocus()
        page.hide()
        QTest.keyClick(other, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
        assert other.hasFocus()
    finally:
        dispose(page)
        window.close()


def test_clicking_same_selected_signal_reopens_detail_after_devices_return(app, tmp_path):
    calls = []

    class Counting(Store):
        def history(self, kind, address, **kwargs):
            calls.append((kind, address))
            return super().history(kind, address, **kwargs)

    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=Counting())
    try:
        page.resize(480, 800)
        page.set_shape("narrow")
        page.show()
        page._devices_ready(dict(rows=[dict(kind="BLE", address=MAC, name="Travel headphones"),
                                       dict(kind="BLE", address="02:11:22:33:44:66", name="Other signal")], total=2))
        page.devices.setCurrentIndex(page.device_model.index(0, 0))
        wait_for(app, lambda: not page._busy["history"])
        assert page.detail_panel.isVisible()
        page.back_to_devices()
        app.processEvents()
        assert page.list_panel.isVisible() and page.detail_panel.isHidden()
        index = page.devices.currentIndex()
        assert index.isValid()
        QTest.mouseClick(page.devices.viewport(), Qt.MouseButton.LeftButton,
                         pos=page.devices.visualRect(index).center())
        app.processEvents()
        assert page.detail_panel.isVisible() and page.list_panel.isHidden()
        assert page._selected == ("BLE", MAC)
        assert calls == [("BLE", MAC)]
        page.back_to_devices()
        page.devices.setFocus()
        QTest.keyClick(page.devices, Qt.Key.Key_Return)
        assert page.detail_panel.isVisible() and page.list_panel.isHidden()
        assert calls == [("BLE", MAC)]
        page.back_to_devices()
        app.processEvents()
        QTest.mouseClick(page.devices.viewport(), Qt.MouseButton.LeftButton,
                         pos=page.devices.visualRect(page.device_model.index(1, 0)).center())
        wait_for(app, lambda: not page._busy["history"])
        assert calls == [("BLE", MAC), ("BLE", "02:11:22:33:44:66")]
    finally:
        dispose(page)


def test_all_logs_removes_old_selection_and_scope_but_retains_search_and_type(app, tmp_path):
    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=Store())
    try:
        source_on(page, str(tmp_path / "selected.csv"))
        page.search.setText("Beats")
        page.device_type.setCurrentIndex(page.device_type.findData("headphones"))
        page.time_enabled.setChecked(True)
        page.place_enabled.setChecked(True)
        page._anchor = dict(source=str(tmp_path / "selected.csv"), epoch=1, lat=40, lon=-80, id=1)
        page.area = (1, 2, 3, 4)
        page._context_source = "old pending context"
        seed_detail(page)
        page.all_logs()
        assert page.filters() == {"text": "Beats", "device_type": "headphones", "kind": "bluetooth"}
        assert page._anchor is None and page._context_source is None
        assert page._selected is None
        assert_empty_detail(page)
        assert page.trail_panel.isHidden()
        assert "All indexed logs" in page.scope_note.text()
    finally:
        dispose(page)


def test_duplicate_filenames_are_disambiguated_without_creating_sources(app, tmp_path):
    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=Store())
    try:
        paths = [str(tmp_path / directory / "drive.csv") for directory in ("biscuit", "desktop")]
        page._sources_ready([dict(path=path, present=True) for path in paths])
        assert page.source.itemText(1) != page.source.itemText(2)
        assert page.source.itemData(1) == paths[0] and page.source.itemData(2) == paths[1]
        page.source.setCurrentIndex(2)
        page.source.setEditText("not an indexed log")
        page._restore_source_label()
        assert page.source.currentText() == page.source.itemText(2)
        assert page.source.currentData() == paths[1]
    finally:
        dispose(page)


def test_all_encounters_are_reachable_with_first_last_and_bounded_page_entry(app, tmp_path):
    total, calls = 1001, []

    class Paged(Store):
        def history(self, kind, address, *, limit, offset, cancel):
            calls.append((kind, address, limit, offset))
            return history([record(i + 1) for i in range(offset, min(total, offset + limit))], total=total)

    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=Paged())
    try:
        page.select_device("BLE", MAC)
        wait_for(app, lambda: page._record_total == total)
        assert page.record_page.maximum() == 6
        page.b_record_last.click()
        wait_for(app, lambda: page.record_model.rows and page.record_model.rows[0]["id"] == 1001)
        assert page.record_model.rowCount() == 1
        assert not page.b_record_next.isEnabled() and not page.b_record_last.isEnabled()
        page.b_record_first.click()
        wait_for(app, lambda: page.record_model.rows and page.record_model.rows[0]["id"] == 1)
        assert not page.b_record_first.isEnabled() and not page.b_record_previous.isEnabled()
        page.record_page.selectAll()
        QTest.keyClicks(page.record_page, "3")
        QTest.keyClick(page.record_page, Qt.Key.Key_Return)
        wait_for(app, lambda: page.record_model.rows and page.record_model.rows[0]["id"] == 401)
        seen = set()
        for number in range(1, 7):
            page.record_page.setValue(number)
            wait_for(app, lambda: page.record_model.rows and page.record_model.rows[0]["id"] == (number - 1) * PAGE_SIZE + 1)
            seen.update(row["id"] for row in page.record_model.rows)
            assert page.record_model.rowCount() <= PAGE_SIZE
        assert seen == set(range(1, total + 1))
        page._go_record_page(999999)
        assert page._record_offset == 1000
        page._go_record_page(-20)
        wait_for(app, lambda: page.record_model.rows and page.record_model.rows[0]["id"] == 1)
        assert all(kind == "BLE" and address == MAC and limit == PAGE_SIZE for kind, address, limit, offset in calls)
        assert "All encounters" in page.record_count.text()
        assert "pages" in page.record_count.toolTip() and "bounded previews" in page.record_count.toolTip()
        assert record_time(record()) in page.encounter.toolTip()
        assert "40.00000, -80.00000" in page.encounter.toolTip()
        assert "synthetic/first.csv" in page.encounter.toolTip()
    finally:
        dispose(page)


def test_unknown_time_and_location_are_not_inferred_in_selected_encounter(app, tmp_path):
    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=Store())
    try:
        page._set_record(record(epoch=None, lat=None, lon=None))
        assert "Time not recorded" in page.encounter.toolTip()
        assert "GPS not recorded" in page.encounter.toolTip()
        assert page.map.markers == []
    finally:
        dispose(page)


def test_search_reveals_results_without_discarding_active_point_scope(app, tmp_path):
    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=Store())
    try:
        page.resize(800, 480)
        page.set_shape("short")
        source_on(page, "synthetic/point.csv")
        page._anchor = dict(source="synthetic/point.csv", id=1, epoch=1, lat=40, lon=-80)
        page.b_trail.setChecked(True)
        page.trail_panel.show()
        page.b_filters.setChecked(True)
        page.advanced.show()
        page.search.setText("AirPods")
        page._search_timer.stop()
        assert not page.b_trail.isChecked() and page.trail_panel.isHidden()
        assert not page.b_filters.isChecked() and page.advanced.isHidden()
        assert page._anchor["id"] == 1 and page.source.currentData() == "synthetic/point.csv"
        assert not page.devices.isHidden() and not page.body.isHidden()
    finally:
        dispose(page)


def test_failed_query_does_not_leave_searching_or_ready_status(app, tmp_path):
    class Broken(Store):
        def devices(self, *args, **kwargs):
            raise OSError("Synthetic read failure")

    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=Broken())
    try:
        page._started = True
        page.search_now()
        wait_for(app, lambda: not page._busy["devices"])
        assert page.device_count.text() == "Search unavailable"
        assert "Synthetic read failure" in page.device_empty.text()
        assert page.device_model.rows == []
        page._sync_progress["latest"] = {"phase": "preparing_search"}
        page._show_progress()
        assert "Preparing local name search" in page.status.text()
    finally:
        dispose(page)


def test_search_visible_historical_name_in_unnamed_log_then_point_keeps_all_context_records(app, tmp_path):
    from qmdesk.devicehistory import DeviceHistory
    from test_device_history import NOW, OTHER, log, row

    selected = log(tmp_path, "selected.csv", [row(name="", kind="BLE", when=NOW + n) for n in range(3)])
    log(tmp_path, "imported/previous.csv", [
        row(name="Travel headphones", kind="BLE", when=NOW - 3600, lat=41, lon=-74),
        row(mac=OTHER, name="Travel headphones", kind="BLE", when=NOW - 3600),
        row(name="Travel headphones", kind="WIFI", when=NOW - 3600),
    ])
    store = DeviceHistory(tmp_path)
    assert not store.sync()["errors"]
    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=store)
    try:
        page.resize(480, 800)
        page.set_shape("narrow")
        page.show()
        page._sources_ready(store.sources())
        page._started = True
        page.source.setCurrentIndex(page.source.findData(store._path(selected)))
        wait_for(app, lambda: page.device_model.rows and not page._busy["devices"])
        assert len(page.device_model.rows) == 1
        assert page.device_model.rows[0]["name"] == "Travel headphones"
        page.search.setText(page.device_model.rows[0]["name"])
        QTest.keyClick(page.search, Qt.Key.Key_Return)
        wait_for(app, lambda: page.device_model.rows and not page._busy["devices"])
        assert [(item["kind"], item["address"]) for item in page.device_model.rows] == [("BLE", MAC)]
        assert "another indexed log" in page.device_model.data(page.device_model.index(0, 0), Qt.ItemDataRole.ToolTipRole)
        assert "same protocol and address" in page.search.toolTip()
        assert "observed there" in page.scope_note.toolTip()
        page.devices.setCurrentIndex(page.device_model.index(0, 0))
        wait_for(app, lambda: page._record_total == 4)
        assert {item["name"] for item in page.record_model.rows} == {"", "Travel headphones"}
        assert "2 logs" in page.summary.text()
        page.back_to_devices()
        page.b_trail.click()
        wait_for(app, lambda: page.trail_point.count() == 4)
        page.trail_point.setCurrentIndex(1)
        wait_for(app, lambda: page.device_model.rows and "context_records" in page.device_model.rows[0])
        assert len(page.device_model.rows) == 1
        assert page.device_model.rows[0]["context_records"] == 3
        assert page.device_model.rows[0]["earlier_other_records"] == 1
        app.processEvents()
        QTest.mouseClick(page.devices.viewport(), Qt.MouseButton.LeftButton,
                         pos=page.devices.visualRect(page.device_model.index(0, 0)).center())
        wait_for(app, lambda: page._record_total == 4 and bool(page.record_model.rows) and page.detail_panel.isVisible())
        assert len(page.record_model.rows) == 4
        assert page._selected == ("BLE", MAC)
    finally:
        dispose(page)


@pytest.mark.parametrize("size,shape", [((480, 800), "narrow"), ((404, 698), "narrow"),
                                       ((800, 480), "short"), ((742, 378), "short"), ((668, 378), "short")])
def test_search_identity_and_selected_encounter_controls_fit_compact_screens(app, tmp_path, size, shape):
    fonts = Path(__file__).resolve().parents[1] / "engine" / "quartermaster" / "assets" / "fonts"
    font_ids = [QFontDatabase.addApplicationFont(str(path)) for path in fonts.glob("Inter-*.otf")] \
        if "Inter" not in QFontDatabase.families() else []
    page = DeviceHistoryPage(SimpleNamespace(root=tmp_path), store=Store())
    try:
        page.setFont(theme.ui_font(10))
        page.setStyleSheet(theme.STYLE)
        page.resize(*size)
        page.set_shape(shape)
        page.show()
        rows = [dict(kind="BLE", address=MAC, name="Same recorded name", observations=5, sources=2),
                dict(kind="BLE", address="02:11:22:33:44:66", name="Same recorded name", observations=7, sources=3)]
        page._devices_ready(dict(rows=rows, total=2))
        app.processEvents()
        assert page.size().width() <= size[0] and page.size().height() <= size[1]
        assert page.device_model.rowCount() == 2
        for index, row in enumerate(rows):
            text = page.device_model.data(page.device_model.index(index, 0))
            assert row["name"] in text and row["address"] in text and "BLE" in text
        assert not page.devices.isColumnHidden(0)
        assert not page.devices.isColumnHidden(1) and not page.devices.isColumnHidden(2)
        assert page.devices.horizontalScrollBar().maximum() == 0
        identity_line = page.device_model.data(page.device_model.index(0, 0)).splitlines()[1]
        assert page.devices.columnWidth(0) >= page.devices.fontMetrics().horizontalAdvance(identity_line) + 16
        for control in (page.search, page.b_search, page.source, page.b_all_logs, page.device_type):
            origin = control.mapTo(page, QPoint(0, 0))
            assert control.isVisible() and origin.x() >= 0 and origin.y() >= 0
            assert origin.x() + control.width() <= page.width()
        seed_detail(page)
        page.show_visits(False)
        page._layout_detail()
        app.processEvents()
        assert page.width() <= size[0] and page.height() <= size[1]
        for control in (page.encounter, page.records, page.record_page, page.b_record_first, page.b_record_last,
                        page.b_source, page.b_details, page.record_count):
            origin = control.mapTo(page, QPoint(0, 0))
            assert control.isVisible(), control.objectName() or type(control).__name__
            assert origin.x() >= 0 and origin.y() >= 0
            assert origin.x() + control.width() <= page.width()
            assert origin.y() + control.height() <= page.height(), (type(control).__name__, origin.y(), control.height(), page.height())
        if shape == "short":
            page.b_detail_map.click()
            assert page.map.isVisible() and not page.records.isVisible()
            page.b_detail_map.click()
            assert page.records.isVisible() and not page.map.isVisible()
        page.back_to_devices()
        assert page.source.isVisible() and page.device_type.isVisible()
        page._anchor = dict(source="synthetic/point.csv", id=1, epoch=1, lat=40, lon=-80)
        page._devices_ready(dict(rows=[dict(rows[0], earlier_other_sources=2, earlier_other_records=5,
                                           context_records=3)], total=1))
        app.processEvents()
        assert page.devices.horizontalScrollBar().maximum() == 0
        assert page.devices.columnWidth(0) >= page.devices.fontMetrics().horizontalAdvance(identity_line) + 16
        assert "2 logs\n5 records" == page.device_model.data(page.device_model.index(0, 1))
    finally:
        dispose(page)
        for font_id in font_ids:
            if font_id >= 0:
                QFontDatabase.removeApplicationFont(font_id)
