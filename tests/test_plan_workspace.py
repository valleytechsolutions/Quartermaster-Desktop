"""Plan documents, history and UI lifetimes. All map and file inputs are local fixtures."""

import json
import sqlite3
import threading
import time

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QObject, QThreadPool
from PySide6.QtWidgets import QApplication

from qmdesk import offline, planbook, plans
from qmdesk.widgets import BackgroundRead, WorkerInbox
from test_plan_refine import open_window, shut


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def page(app, tmp_path):
    ctl, window = open_window(tmp_path)
    window.timer.stop()
    window.open_page("Plan")
    try:
        yield window.pages["Plan"]
    finally:
        shut(window, ctl)
        window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def wait_for(app, condition):
    end = time.monotonic() + 8
    while not condition() and time.monotonic() < end:
        app.processEvents()
        time.sleep(.005)
    assert condition()


def trip(root, name="Sample", step=.01):
    points = [(1., 2.), (1., 2. + step), (1.01, 2. + step)]
    return plans.save_plan(root, name, points, plans.Plan(points, stops=[1]),
                           {"stops": [[points[1][1], points[1][0]]]})


def test_draft_is_recoverable_on_restart_without_a_completed_route(app, tmp_path):
    ctl, w = open_window(tmp_path)
    w.open_page("Plan")
    p = w.pages["Plan"]
    try:
        p.set_mode("stops")
        p._tap(1., 2.)
        p.style_buttons["detour"].click()
        p.cover_buttons["thorough"].click()
        p.workspace.notes.setPlainText("Bring lunch")
        p.workspace.stop_name.setText("Park")
        p.workspace.stop_name.textEdited.emit("Park")
        file = p.workspace.edits.file
    finally:
        shut(w, ctl)
    assert file.exists()
    ctl, w = open_window(tmp_path)
    try:
        w.open_page("Plan")
        p = w.pages["Plan"]
        panel = p.workspace
        assert panel.edits.pending and not p.stops
        panel.restore.click()
        assert not panel.edits.pending and p.stops == [(1., 2.)]
        assert p.route_style == "detour" and p.style_buttons["detour"].isChecked()
        assert p.coverage == "thorough" and p.cover_buttons["thorough"].isChecked()
        assert panel.stop_name.text() == "Park" and panel.notes.toPlainText() == "Bring lunch"
        p._clear()
        assert not p.stops and not panel.notes.toPlainText()
        p.b_undo.click()
        assert p.stops == [(1., 2.)] and panel.stop_name.text() == "Park"
        p.b_redo.click()
        assert not p.stops
        p._undo()
        p._tap(1., 2.01)
        assert not p.b_redo.isEnabled()
        p._soon.stop()
    finally:
        shut(w, ctl)


def test_replacing_pin_and_clearing_can_be_undone(page):
    page.set_mode("start")
    page._tap(1., 2.)
    page.set_mode("start")
    page._tap(3., 4.)
    page._undo()
    assert page.start == (1., 2.)
    page._redo()
    assert page.start == (3., 4.)
    for i in range(60):
        page.set_mode("start")
        page._tap(i, 1.)
    assert len(page.workspace.edits.back) == 50


def test_keeps_unknown_draft_and_rejects_paths_outside_library(tmp_path):
    file = tmp_path / ".draft.json"
    planbook.write_json(file, {"version": 1, "edit": {"name": "A", "source": "../a.geojson", "notes": "",
                                                   "mode": "stops", "rest_of": "", "finish": "end"}})
    with pytest.raises(ValueError):
        planbook.load_draft(file)
    assert file.exists()


def test_failed_document_write_preserves_previous_file(tmp_path, monkeypatch):
    path = trip(tmp_path)
    before = path.read_bytes()

    def fail(*_):
        raise OSError("disk full")

    monkeypatch.setattr(planbook.os, "replace", fail)
    with pytest.raises(OSError):
        trip(tmp_path, step=.5)
    assert path.read_bytes() == before
    assert not list(path.parent.glob(".plan-*"))


def test_review_compares_and_preserves_current_document(app, page, tmp_path):
    path = trip(tmp_path)
    other = trip(tmp_path, "Long", .09)
    page._fill()
    page._open_path(path)
    panel = page.workspace
    panel.view(2)
    panel.compare(panel.options.paths.index(other))
    wait_for(app, lambda: not panel._comparison.busy and not panel._map_check.busy)
    assert panel.columns[1][0].text() not in ("—", panel.columns[0][0].text())
    assert page.opened["path"] == str(path)
    assert panel.compare_note.text() == "1 stop changed"
    panel.use_other.click()
    assert page.opened["path"] == str(other) and panel._nav.checkedId() == 1
    panel.collapse()
    assert page.side.isHidden() and not panel.expand.isHidden()
    panel.show_panel()
    assert not page.side.isHidden()


def test_notes_and_printable_itinerary_round_trip(page, tmp_path):
    path = trip(tmp_path)
    page._fill()
    page._open_path(path)
    panel = page.workspace
    panel.stop_name.setText("Lunch <break>")
    panel.stop_name.textEdited.emit(panel.stop_name.text())
    panel.stop_note.setText("12 noon")
    panel.stop_note.textEdited.emit("12 noon")
    panel.notes.setPlainText("<b>Trip & notes</b>")
    panel.edits.flush()
    assert panel.edits.file.exists()
    assert page._save() == path
    assert not panel.edits.file.exists()
    assert json.loads(path.read_text(encoding="utf-8"))["properties"]["stop_notes"]["1"]["note"] == "12 noon"
    page._clear()
    page._open_path(path)
    doc = panel.document()
    assert "Lunch <break>" in doc.toPlainText() and "<b>Trip & notes</b>" in doc.toPlainText()
    pdf = tmp_path / "Trip.pdf"
    planbook.save_pdf(doc, pdf)
    assert pdf.read_bytes().startswith(b"%PDF-") and pdf.stat().st_size > 1000


def test_folders_and_favorites_are_independent_of_progress(tmp_path, page):
    path = trip(tmp_path)
    trip(tmp_path, "Elsewhere")
    plans.progress_path(path).write_text("unchanged")
    page._fill()
    panel = page.workspace
    page._select(path)
    panel.favorite()
    panel.filter.setCurrentIndex(panel.filter.findData("*"))
    assert page.library.paths == [path]
    panel.update_entry(path.name, dict(title="West park", folder="Weekends", favorite=True))
    panel.filter.setCurrentIndex(panel.filter.findData("folder:Weekends"))
    page.plan_search.setText("west")
    assert page.library.paths == [path] and "West park" in page.library.index(0).data()
    assert planbook.read_json(panel.index)[path.name]["favorite"]
    assert plans.progress_path(path).read_text() == "unchanged"


def test_readiness_uses_local_tiles_and_counts_gaps(tmp_path):
    points = [(1., 2.), (25., -73.)]
    assert "No offline" in planbook.offline_status(points, tmp_path)
    zoom = 14
    x, y, _, _ = offline.tile_range((2., 1., 2., 1.), zoom)
    db = sqlite3.connect(tmp_path / "local.mbtiles")
    try:
        db.execute("CREATE TABLE metadata (name, value)")
        db.execute("CREATE TABLE tiles (zoom_level, tile_column, tile_row, tile_data)")
        db.execute("INSERT INTO tiles VALUES (?, ?, ?, ?)", (zoom, x, (1 << zoom) - 1 - y, b"fixture"))
        db.commit()
    finally:
        db.close()
    assert planbook.offline_status(points, tmp_path).startswith("1 / 2")


def test_pending_read_cannot_signal_a_deleted_qobject(app):
    started, release = threading.Event(), threading.Event()
    events = []
    owner = QObject()
    reader = BackgroundRead(owner)
    reader.ready.connect(events.append)

    def read():
        started.set()
        release.wait(5)
        return "late"

    try:
        reader.start(read)
        assert started.wait(3)
        owner.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    finally:
        release.set()
    assert QThreadPool.globalInstance().waitForDone(5000)
    app.processEvents()
    assert events == []


def test_overlapping_results_arrive_on_ui_and_return_to_idle(app):
    owner = QObject()
    received = []
    inbox = WorkerInbox(owner, lambda x: received.append((x, threading.get_ident())))
    first, second = inbox.begin(), inbox.begin()
    worker = threading.Thread(target=lambda: (second("progress", final=False), second(2), first(1)))
    worker.start()
    worker.join()
    wait_for(app, lambda: len(received) == 3)
    assert received == [(x, threading.get_ident()) for x in ("progress", 2, 1)]
    assert not inbox._timer.isActive()


def test_note_undo_does_not_reopen_a_plan_or_restart_the_worker(tmp_path, page, monkeypatch):
    path = trip(tmp_path)
    page._open_path(path)
    panel = page.workspace
    plan = page.result["plan"]
    requested = page.planner.number
    monkeypatch.setattr(page, "_open_path", lambda *_: pytest.fail("unnecessary reload"))
    panel.notes.setPlainText("Draft notes")
    page._undo()
    assert panel.notes.toPlainText() == ""
    page._redo()
    assert panel.notes.toPlainText() == "Draft notes"
    assert page.result["plan"] is plan and requested == page.planner.number


def test_closed_inbox_drops_completions_before_widget_destruction(app):
    owner = QObject()
    seen = []
    inbox = WorkerInbox(owner, seen.append)
    send = inbox.begin()
    send(1, final=False)
    inbox.close()
    send(2)
    inbox._drain()
    assert not inbox._timer.isActive() and not seen


def test_plan_worker_can_finish_after_its_page_is_deleted(app, monkeypatch):
    from qmdesk import plans
    owner = QObject()
    planner = plans.Planner(object(), parent=owner)
    started, release = threading.Event(), threading.Event()
    events = []
    planner.done.connect(lambda *args: events.append(args))

    def slow(*args):
        started.set()
        release.wait(5)
        return {"ok": False}

    monkeypatch.setattr(plans, "run_job", slow)
    try:
        planner.ask({})
        assert started.wait(3)
        worker = planner._thread
        owner.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    finally:
        release.set()
    worker.join(3)
    app.processEvents()
    assert not worker.is_alive() and not events


def test_itinerary_sheet_fits_a_portrait_window(app, tmp_path, page):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QTextBrowser
    from qmdesk import popups
    page._open_path(trip(tmp_path))
    page.window().resize(480, 800)
    app.processEvents()
    measurements = []

    def inspect_preview():
        dialog = popups._modal[-1].dialog
        try:
            preview = dialog.findChild(QTextBrowser)
            measurements.append((preview.viewport().width(), preview.horizontalScrollBar().maximum()))
        finally:
            dialog.reject()

    QTimer.singleShot(150, inspect_preview)
    page.workspace.show_preview()
    assert measurements[0][0] >= 360 and measurements[0][1] == 0
