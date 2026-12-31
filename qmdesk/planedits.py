"""Undo history and recovery for editable trip inputs. No map layers or calculated routes are copied."""

from collections import deque
from pathlib import Path
import time

from PySide6.QtCore import QObject, QTimer
from PySide6.QtWidgets import QMessageBox

from . import planbook, popups, theme


class PlanEdits(QObject):
    def __init__(self, page, panel, folder):
        super().__init__(page)
        self.page, self.panel = page, panel
        self.file = folder / ".draft.json"
        self.back, self.forward = deque(maxlen=50), deque(maxlen=50)
        self.applying = False
        self.labels = {}
        self._rows = []
        self._group = None
        self._flush = QTimer(self)
        self._flush.setSingleShot(True)
        self._flush.setInterval(650)
        self._flush.timeout.connect(self.flush)
        self.pending = self.file.exists()
        self._dirty = False
        self._owned = False
        self._baseline = self.current = self.capture()
        panel.recovery.setVisible(self.pending)
        panel.stop_box.hide()           # until there is a stop to name, and a plan to write notes on
        panel.notes.hide()
        panel.restore.clicked.connect(self.restore)
        panel.discard.clicked.connect(self.discard)
        panel.where.currentIndexChanged.connect(self.select_stop)
        panel.stop_name.textEdited.connect(self._annotation)
        panel.stop_note.textEdited.connect(self._annotation)
        panel.notes.textChanged.connect(lambda: self.record("notes"))
        page.name.textEdited.connect(lambda _: self.record("name"))
        page.b_undo.clicked.connect(self.undo)
        page.b_redo.clicked.connect(self.redo)
        self._controls()

    def capture(self):
        p = self.page
        return dict(name=p.name.text(), mode=p.mode, finish=p.finish.currentData(), sweep=p.sweep.currentData(),
                    coverage=p.coverage, route_style=p.route_style,
                    squares=list(p.squares), start=p.start, end=p.end, stops=list(p.stops),
                    rest_of=p.rest_of or "", corridor=p.corridor, labels=dict(self.labels),
                    notes=self.panel.notes.toPlainText(),
                    source=Path(p.opened["path"]).name if p.opened else "")

    def _controls(self):
        self.page.b_undo.setEnabled(bool(self.back))
        self.page.b_redo.setEnabled(bool(self.forward))

    def rebuild_stops(self):
        p, box = self.page, self.panel.where
        rows = planbook.stop_list(p.start, p.stops, p.end)
        old = box.currentData()
        old_points = {k: point for k, _, point in self._rows}
        if not self.applying:
            self.labels = {k: self.labels[k] for k, _, pt in rows if k in self.labels and old_points.get(k) == pt}
        self._rows = rows
        box.blockSignals(True)
        box.clear()
        for key, caption, _ in rows:
            box.addItem(caption, key)
        box.setCurrentIndex(max(0, box.findData(old)) if rows else -1)
        box.blockSignals(False)
        self.panel.stop_box.setVisible(bool(rows))
        self.panel.notes.setVisible(bool(rows or p.squares or self.panel.notes.toPlainText()))
        self.select_stop()

    def keep_labels(self):
        """A stop was dragged: its name and note go with it."""
        p = self.page
        self._rows = planbook.stop_list(p.start, p.stops, p.end)

    def reorder(self, order):
        """The stops are in a new order (each one's old index): their names and notes go with them. One step."""
        moved = {str(new + 1): self.labels[str(old + 1)] for new, old in enumerate(order)
                 if str(old + 1) in self.labels}
        self.labels = {k: v for k, v in self.labels.items() if k in ("start", "end")}
        self.labels.update(moved)
        self.keep_labels()
        self.record()

    def select_stop(self, *_):
        panel = self.panel
        item = self.labels.get(panel.where.currentData(), {})
        panel.stop_name.setText(item.get("name", ""))
        panel.stop_note.setText(item.get("note", ""))

    def _annotation(self, *_):
        panel = self.panel
        key = panel.where.currentData()
        if key is not None:
            self.labels[key] = dict(name=panel.stop_name.text(), note=panel.stop_note.text())
            self.record(("stop", key))

    def record(self, group=None):
        if self.applying:
            return
        if group is None:
            self.rebuild_stops()
        state = self.capture()
        if state == self.current:
            return
        if group is None or group != self._group or not self._flush.isActive():
            self.back.append(self.current)
        self._group = group
        self.forward.clear()
        self.current = state
        self._schedule()

    def _schedule(self):
        self._controls()
        self._dirty = True
        self.panel._modified = time.strftime("%d %b %Y, %H:%M")
        self._flush.start()
        self.panel.draft_status.setText("Earlier draft available" if self.pending else "Unsaved changes")

    def flush(self):
        self._flush.stop()
        if self.pending or not self._dirty:
            return
        contents = self.current
        try:
            if contents == self._baseline or not any(contents[k] for k in
                    ("source", "name", "notes", "start", "end", "stops", "squares")):
                self._remove()
                self.panel.draft_status.clear()
            else:
                planbook.write_json(self.file, {"version": 1, "edit": contents})
                self._owned = True
                self.panel.draft_status.setText("Draft saved locally")
            self._dirty = False
        except (OSError, ValueError) as exc:
            self.panel.draft_status.setText("Draft could not be saved")
            self.page._toast("Could not save draft · %s" % exc, theme.RED)

    def _remove(self):
        if self._owned:
            self.file.unlink(missing_ok=True)
            self._owned = False

    def discard(self):
        if popups.ask(self.page, "Discard draft?", "Remove the earlier local draft?",
                      default=QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        try:
            self.file.unlink(missing_ok=True)
        except OSError as exc:
            self.page._toast(str(exc), theme.RED)
            return
        self.pending = False
        self.panel.recovery.hide()
        self.flush()

    def saved(self, reset=False):
        if self.applying:
            return
        self._flush.stop()
        try:
            self._remove()
        except OSError as exc:
            self.page._toast("Could not clear the draft · %s" % exc, theme.AMBER)
        self._baseline = self.current = self.capture()
        self._dirty = False
        if reset:
            self.back.clear()
            self.forward.clear()
        self._controls()
        self.panel.draft_status.setText("Saved locally")

    def opened(self, props):
        if self.applying:
            return
        self.applying = True
        try:
            self.rebuild_stops()
            self.labels = planbook.annotations(props.get("stop_notes"), self._rows)
            self.select_stop()
            self.panel.notes.setPlainText(str(props.get("trip_notes") or ""))
        finally:
            self.applying = False
        self.saved(reset=True)

    def clear_text(self):
        self.labels = {}
        self.panel.notes.blockSignals(True)
        self.panel.notes.clear()
        self.panel.notes.blockSignals(False)

    def allow_open(self):
        if self.current == self._baseline or not any(self.current[k] for k in
                ("name", "start", "end", "squares", "stops", "notes", "source")):
            return True
        return popups.ask(self.page, "Open another plan?", "Discard the current unsaved edits and open this plan?",
                          default=QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes

    def restore(self):
        try:
            state = planbook.load_draft(self.file)
            if not state or state["mode"] not in self.page.modes or self.page.finish.findData(state["finish"]) < 0:
                raise ValueError("This draft cannot be opened")
            if self.page.sweep.findData(state["sweep"]) < 0:
                raise ValueError("Invalid draft setting")
            if state["source"] and not (self.file.parent / state["source"]).is_file():
                raise ValueError("Restore the original plan file first")
            if not self.allow_open():
                return
            self.back.append(self.current)
            self._apply(state)
        except (ValueError, KeyError, OSError, TypeError, OverflowError) as exc:
            self.page._toast("Could not restore draft · %s" % exc, theme.RED)
            return
        self.forward.clear()
        self.pending, self._owned = False, True
        self.panel.recovery.hide()
        self._schedule()
        self.panel.view(1)

    def undo(self):
        self._move(self.back, self.forward)

    def redo(self):
        self._move(self.forward, self.back)

    def _move(self, source, target):
        if not source:
            return
        previous = self.current
        try:
            self._apply(source[-1])
        except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
            self.page._toast(str(exc), theme.RED)
            return
        source.pop()
        target.append(previous)
        self._schedule()

    def _apply(self, state):
        p = self.page
        self.applying = True
        self._group = None
        try:
            # Editing a title or a note must not reload the trip or restart the planner.
            geometry = ("mode", "finish", "sweep", "squares", "start", "end", "stops", "rest_of", "corridor", "source",
                        "coverage", "route_style")
            changed = any(state[key] != self.current[key] for key in geometry)
            if changed and state["source"]:
                if not p._open_path(self.file.parent / state["source"]):
                    raise ValueError("The saved plan is unavailable")
            elif changed:
                todo = None
                if state["rest_of"]:
                    from .plans import load_plan_full, root_of
                    path = self.file.parent / state["rest_of"]
                    full = load_plan_full(path)
                    progress = root_of(p._progress_for(str(path), full))
                    todo = progress.todo() if progress is not None else None
                p._drop_rest()
                p._pick = p._ground = None
                p.squares, p.stops = list(state["squares"]), list(state["stops"])
                p.start, p.end = state["start"], state["end"]
                p.rest_of, p.corridor = state["rest_of"] or None, state["corridor"]
                p.todo = todo
            p.name.setText(state["name"])
            p._set_choice(p.cover_buttons, state["coverage"], p._coverage_changed)
            p._set_choice(p.style_buttons, state["route_style"], p._style_changed)
            for choice, field in ((p.finish, "finish"), (p.sweep, "sweep")):
                choice.blockSignals(True)
                choice.setCurrentIndex(choice.findData(state[field]))
                choice.blockSignals(False)
            mode = state["mode"]
            p.set_mode("squares" if mode == "territory" and not p.map.show_wars else mode)
            self.rebuild_stops()
            self.labels = planbook.annotations(state["labels"], self._rows)
            self.select_stop()
            self.panel.notes.setPlainText(state["notes"])
            if changed and not state["source"]:
                p._changed()
            self.current = self.capture()
            if self.panel._nav.checkedId() == 2:
                self.panel.review()
        finally:
            self.applying = False
