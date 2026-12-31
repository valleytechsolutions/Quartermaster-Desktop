"""Real Qt file-drop events use the local, asynchronous import pipeline."""

import os
from pathlib import Path
import threading
import time

from PySide6.QtCore import QCoreApplication, QEvent, QMimeData, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDragLeaveEvent, QDropEvent
from PySide6.QtWidgets import QApplication
import pytest

import importfixture as fixtures
from quartermaster import config
from qmdesk import importlogs
from qmdesk.core import Controller
from qmdesk.devicehistory import DeviceHistory
from qmdesk.pages import LogsPage


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def page(app, tmp_path):
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path / "library", demo=True)
    view = LogsPage(ctl)
    view.resize(1000, 700)
    view.show()
    app.processEvents()
    try:
        yield view
    finally:
        view.stop_import()
        if view._importing is not None:
            finish(app, view)
        view.close()
        ctl.close()
        view.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def mime_for(paths):
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(path)) for path in paths])
    return mime


def enter(target, mime, actions=Qt.DropAction.CopyAction | Qt.DropAction.MoveAction):
    event = QDragEnterEvent(QPoint(5, 5), actions, mime, Qt.MouseButton.LeftButton,
                            Qt.KeyboardModifier.ShiftModifier)
    QApplication.sendEvent(target, event)
    return event


def drop(target, mime):
    arrived = enter(target, mime)
    event = QDropEvent(QPointF(5, 5), Qt.DropAction.CopyAction | Qt.DropAction.MoveAction,
                      mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier)
    QApplication.sendEvent(target, event)
    return arrived, event


def finish(app, page, seconds=5):
    deadline = time.monotonic() + seconds
    while page._importing is not None and time.monotonic() < deadline:
        app.processEvents()
        page._import_tick()
        time.sleep(.005)
    assert page._importing is None, "Background import did not finish"
    return page.last_import


@pytest.mark.parametrize("target", ["page", "hint", "table", "button"])
def test_drop_routes_local_files_folders_and_archives_without_gui_file_io(page, tmp_path, monkeypatch, target):
    paths = [tmp_path / "huge.biscuitbackup", tmp_path / "Biscuit.zip", tmp_path / "SD card"]
    mime = mime_for(paths + paths[:1])
    calls = []
    monkeypatch.setattr(page, "import_paths", lambda picked: calls.append(picked))
    widget = {"page": page, "hint": page.drop_hint, "table": page.table.viewport(), "button": page.b_import}[target]

    def io_forbidden(*args, **kwargs):
        pytest.fail("Drag/drop validation must not read files or enumerate folders on the GUI thread")

    with monkeypatch.context() as guard:
        guard.setattr(Path, "stat", io_forbidden)
        guard.setattr(Path, "iterdir", io_forbidden)
        guard.setattr(importlogs, "sniff", io_forbidden)
        arrived, dropped = drop(widget, mime)
    assert arrived.isAccepted() and dropped.isAccepted()
    assert arrived.dropAction() == dropped.dropAction() == Qt.DropAction.CopyAction
    assert [[Path(path) for path in batch] for batch in calls] == [paths]
    assert "Drop log files" in page.drop_hint.text()


@pytest.mark.parametrize("urls", [
    [QUrl("https://example.test/log.zip")],
    [QUrl("file://fileserver/shared/log.csv")],
    [QUrl("file:relative.csv")],
])
def test_remote_and_relative_urls_are_not_imported(page, tmp_path, monkeypatch, urls):
    calls = []
    monkeypatch.setattr(page, "import_paths", lambda picked: calls.append(picked))
    mime = QMimeData()
    # Reject the complete mixed drop instead of silently processing a subset.
    mime.setUrls([QUrl.fromLocalFile(str(tmp_path / "local.csv")), *urls])
    assert not enter(page.drop_hint, mime).isAccepted()
    assert not calls


def test_text_moves_and_unbounded_file_lists_are_not_imported(page, tmp_path):
    text = QMimeData()
    text.setText(str(tmp_path / "log.csv"))
    assert not enter(page.drop_hint, text).isAccepted()
    mime = mime_for([tmp_path / "log.csv"])
    assert not enter(page.drop_hint, mime, Qt.DropAction.MoveAction).isAccepted()
    mime.setUrls([QUrl.fromLocalFile(str(tmp_path / ("%d.csv" % n))) for n in range(2049)])
    assert not enter(page.drop_hint, mime).isAccepted()


def test_drag_feedback_clears_and_analyzer_view_does_not_import(page, tmp_path):
    mime = mime_for([tmp_path / "log.csv"])
    assert enter(page.drop_hint, mime).isAccepted()
    assert "Drop to import" in page.drop_hint.text()
    QApplication.sendEvent(page.drop_hint, QDragLeaveEvent())
    assert "Drop log files" in page.drop_hint.text()
    page.stack.setCurrentIndex(1)
    assert not enter(page, mime).isAccepted()


@pytest.mark.parametrize("width,height,shape", [(1100, 650, "wide"), (800, 420, "short"),
                                                (480, 480, "narrow")])
def test_drop_affordance_leaves_the_list_usable_on_compact_pages(app, page, width, height, shape):
    from qmdesk.window import MainWindow
    MainWindow._shape_page(page, shape)  # Includes the app's hidden-layout invalidation.
    app.processEvents()
    page.resize(width, height)
    app.processEvents()
    assert page.width() == width and page.height() == height
    assert page.drop_hint.isVisible() and page.table.isVisible()
    assert page.drop_hint.width() <= width
    assert page.table.viewport().height() >= page.table.verticalHeader().defaultSectionSize()
    assert page.drop_hint.mapTo(page, page.drop_hint.rect().bottomRight()).y() < height


def test_drop_runs_off_thread_rejects_second_batch_and_can_stop(app, page, tmp_path, monkeypatch):
    entered = threading.Event()
    threads = []

    def blocked_import(paths, progress, cancel):
        threads.append(threading.get_ident())
        entered.set()
        assert cancel.wait(5), "The import must be cancelable"
        raise importlogs.Cancelled()

    monkeypatch.setattr(page.ctl, "import_logs", blocked_import)
    mime = mime_for([tmp_path / "large.biscuitbackup"])
    arrived, dropped = drop(page.table.viewport(), mime)
    assert arrived.isAccepted() and dropped.isAccepted() and entered.wait(1)
    assert len(threads) == 1 and threads[0] != threading.get_ident()
    assert not page.b_import.isEnabled() and "Import in progress" in page.drop_hint.text()
    assert not enter(page.drop_hint, mime).isAccepted()
    page.stop_import()
    state = finish(app, page)
    assert state["error"] == "stopped"
    assert page.b_import.isEnabled() and "Drop log files" in page.drop_hint.text()
    assert enter(page.drop_hint, mime).isAccepted()


def test_drop_imports_biscuit_zip_csv_and_folder_into_local_history(app, page, tmp_path):
    source = tmp_path / "sources"
    source.mkdir()
    backup = source / "Biscuit.biscuitbackup"
    fixtures.biscuit(backup, drives=2, per_drive=8, bluetooth=2, cells=0)
    csv = source / "phone.csv"
    fixtures.wigle_csv(csv, n=5)
    original = backup.read_bytes(), csv.read_bytes()
    mime = mime_for([backup, csv])
    assert drop(page.drop_hint, mime)[1].isAccepted()
    state = finish(app, page)
    assert state["error"] is None and len(state["result"].logs) == 3
    page.refresh()
    assert len(page._paths) == 3 and all(f.get("imported") for f in page._paths)
    assert not page._sendable and not page.b_upload.isEnabled()
    index = DeviceHistory(page.ctl.root)
    assert not index.sync()["errors"]
    assert index.devices()["total"] > 0

    archive = source / "Biscuit-Backup.zip"
    fixtures.zipped(archive, {backup.name: original[0]})
    # A repeated ZIP and whole-folder drop retain duplicate detection.
    assert drop(page.table.viewport(), mime_for([archive, source]))[1].isAccepted()
    repeated = finish(app, page)
    assert repeated["error"] is None and not repeated["result"].logs
    assert repeated["result"].already
    assert (backup.read_bytes(), csv.read_bytes()) == original
    assert len(importlogs.log_paths(page.ctl.root)) == 3


@pytest.mark.parametrize("error", [RuntimeError("cannot start a new thread"), OSError("worker unavailable")])
def test_worker_start_failure_restores_import_controls_and_allows_retry(app, page, tmp_path, monkeypatch, error):
    messages = []
    monkeypatch.setattr(page, "toast", lambda *args: messages.append(args), raising=False)

    class BrokenThread:
        def __init__(self, **kwargs):
            pass

        def start(self):
            raise error

    path = tmp_path / "phone.csv"
    fixtures.wigle_csv(path, n=2)
    with monkeypatch.context() as blocked:
        blocked.setattr(threading, "Thread", BrokenThread)
        assert drop(page.drop_hint, mime_for([path]))[1].isAccepted()
    assert page._importing is None and not page.import_bar.isVisible()
    assert page.b_import.isEnabled() and "Drop log files" in page.drop_hint.text()
    assert "Could not start import worker" in page.last_import["error"]
    assert messages and "Import failed: Could not start import worker" in messages[-1][0]
    assert not importlogs.log_paths(page.ctl.root)

    assert drop(page.table.viewport(), mime_for([path]))[1].isAccepted()
    result = finish(app, page)
    assert result["error"] is None and len(result["result"].logs) == 1


def test_bad_archive_drop_reports_failure_without_sticking_import_busy(app, page, tmp_path):
    path = tmp_path / "damaged.zip"
    path.write_bytes(b"PK\x03\x04not-an-archive")
    assert drop(page.drop_hint, mime_for([path]))[1].isAccepted()
    result = finish(app, page)
    assert result["error"] is None and result["result"].skipped
    assert page.b_import.isEnabled() and "Drop log files" in page.drop_hint.text()
