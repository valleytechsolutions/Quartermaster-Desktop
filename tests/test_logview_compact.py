"""Compact log controls keep their actions and leave room for the map."""

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtWidgets import QApplication

from qmdesk import theme
from qmdesk.logview import LogAnalyzer
from test_logs import write_drive
from test_rotation import overflow


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.mark.parametrize("width,narrow", [(710, False), (631, False), (372, True)])
def test_hidden_analyzer_releases_header_minimum_for_its_next_width(app, width, narrow):
    app.setStyleSheet(theme.STYLE)
    analyzer = LogAnalyzer()
    try:
        # A hidden stacked page has not received its future resize event yet.
        analyzer.set_narrow(narrow, width=width)
        assert analyzer.minimumSizeHint().width() <= width
        assert all(not b.isHidden() for b in (analyzer.b_back, analyzer.b_upload, analyzer.b_report,
                                              analyzer.b_history, analyzer.b_export))
        # It restores full action names when the parent becomes wide again.
        analyzer.set_narrow(False, width=1600)
        assert analyzer.b_history.text() == "Device history"
        assert analyzer.head.indexOf(analyzer.b_history) >= 0
    finally:
        analyzer.close()
        app.setStyleSheet("")


def test_short_landscape_analyzer_keeps_map_and_controls_inside(app, tmp_path):
    app.setStyleSheet(theme.STYLE)
    analyzer = LogAnalyzer(root=tmp_path)
    try:
        log = write_drive(tmp_path)
        analyzer.setFixedSize(631, 388)
        analyzer.show()
        analyzer.open([log], wait=True)
        for section in ("alerted", "wifi", "bluetooth"):
            analyzer.open_section(section)
            for view in ("list", "both", "map"):
                analyzer.set_view(view)
                for _ in range(4):
                    app.processEvents()
                assert analyzer.minimumSizeHint().width() <= analyzer.width(), (section, view)
                assert not overflow(analyzer), (section, view, overflow(analyzer))
                if view == "both":
                    assert analyzer.body.orientation() == Qt.Orientation.Horizontal
                    assert analyzer.map.height() >= 160
                assert analyzer.b_history.isVisible()
    finally:
        analyzer.close()
        app.setStyleSheet("")


def test_pending_analyzer_fit_is_cancelled_when_map_is_deleted(app, monkeypatch):
    analyzer = LogAnalyzer()
    calls = []
    monkeypatch.setattr(analyzer.map, "fit_rows", lambda rows: calls.append(rows))
    analyzer._refit()
    analyzer.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()
    assert not calls
