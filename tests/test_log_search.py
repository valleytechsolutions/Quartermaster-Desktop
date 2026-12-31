"""Searching log metadata does not read recordings or submit uploads."""
import os
from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from quartermaster import config
from qmdesk import sendlogs
from qmdesk.core import Controller
from qmdesk.pages import LogsPage, matches_log_search


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def page(app, tmp_path):
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    page = LogsPage(ctl)
    page.resize(1000, 700)
    page.show()
    page.refresh()
    try:
        yield page
    finally:
        page.close()
        ctl.close()
        page.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def recording(name, imported=None, stamp=0):
    return dict(name=name, path=Path(name), kind="Wi-Fi + BT", mtime=stamp, size=100,
                active=False, imported=imported)


def populate(page, files):
    cells = {f["name"]: {site: (sendlogs.NO_KEY, "") for site in sendlogs.uploads.SERVICES} for f in files}
    page._display((files, {}, cells, set(), page.indicator, []))


@pytest.mark.parametrize("query,expected", [
    ("2026-10-08 biscuit", True), ("2026/10/08 PRO", True),
    ("airport loop", True), ("biscuit missing", False), ("2026-11-08", False),
    ("100%", False), ("", True), ("///", False),
])
def test_search_dates_and_imported_recorder_metadata(query, expected):
    row = recording("biscuit_20261008-120000.wigle.csv.gz",
                    {"device": "Biscuit Pro", "drive": "Airport morning loop", "format": "Biscuit backup"})
    assert bool(matches_log_search(row, query)) is expected


def test_typing_filters_cached_metadata_without_reopening_logs_or_uploading(page, monkeypatch):
    files = [recording("biscuit_20261008.wigle.csv", {"device": "Biscuit Pro"}),
             recording("quartermaster_20261009.wigle.csv")]
    populate(page, files)
    monkeypatch.setattr(page.ctl, "log_display", lambda *a: pytest.fail("Typing reread the disk"))
    monkeypatch.setattr(page.ctl, "upload_now", lambda *a, **k: pytest.fail("Typing uploaded a log"))
    page.log_search.setText("2026-10-08 biscuit")
    page._filter_logs()
    assert page._paths == files[:1] and page.log_count.text() == "1 / 2"
    page.log_search.clear()
    page._filter_logs()
    assert set(f["name"] for f in page._paths) == {f["name"] for f in files}


def test_hidden_selection_is_not_reused_after_search_and_enter_selects_current_match(page, monkeypatch):
    files = [recording("first.wigle.csv"), recording("second.wigle.csv")]
    populate(page, files)
    page.table.selectRow(0)
    page.log_search.setText("second")
    page._filter_logs()
    assert not page._selected()
    opened = []
    monkeypatch.setattr(page, "open_paths", lambda paths: opened.extend(paths))
    page._select_search_result()
    assert [r["name"] for r in page._selected()] == ["second.wigle.csv"]
    assert not opened
    page.open_logs()
    assert opened == [files[1]["path"]]
    page.log_search.setText("missing")
    page._filter_logs()
    assert not page.b_history.isEnabled() and not page.b_open.isEnabled()
    assert "No logs match" in page.table_hint.text()


def test_import_scope_and_new_background_snapshot_keep_the_active_query(page):
    own = recording("route-own.csv")
    imported = recording("route-import.csv", {"device": "Biscuit Pro"})
    populate(page, [own, imported])
    page.show_pick.blockSignals(True)
    page.show_pick.setCurrentIndex(page.show_pick.findData("imported"))
    page.show_pick.blockSignals(False)
    page.log_search.setText("route")
    page._filter_logs()
    assert page._paths == [imported]
    new = recording("route-new.csv", {"device": "Biscuit Pro"}, stamp=1)
    populate(page, [own, imported, new])
    assert page._paths == [imported, new] and page.log_count.text() == "2 / 3"


def test_find_shortcut_is_local_to_visible_log_list_and_cache_releases(page, app):
    populate(page, [recording("sample.csv")])
    page.activateWindow()
    page.table.setFocus()
    app.processEvents()
    QTest.keyClick(page.table, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
    assert page.log_search.hasFocus()
    page.hide()
    page._release_hidden()
    assert page._catalog_result is None and page.rows.rowCount() == 0
    assert not page._search_timer.isActive()
