"""Bookmarks: the signals the user kept, with every occasion each was heard before, when and where."""

import time

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                               QHBoxLayout, QHeaderView, QLineEdit, QPlainTextEdit, QSplitter, QVBoxLayout, QWidget)

from . import popups, signalmarks, theme, units
from .devicehistorypage import EncounterTimeline, HistoryMap, HistoryRows, VisitRows, plain, table, visit_rows, visit_table
from .historyindex import Lane
from .signalstrip import KINDS, SWAPS, day_time, swaps, times
from .widgets import ConfirmButton, ElideLabel, Page, button, label

NOW_S = 30                  # heard within this many seconds reads as now
SORTS = (("Last heard", "last"), ("Name", "name"), ("Times heard", "visits"), ("Newest bookmark", "at"))
EMPTY = ("No bookmarks yet.\n\nOn a wardrive, tap a Bluetooth or Wi-Fi signal in the live list and press ☆ Bookmark. "
         "You can also bookmark one in Device History, Logs, Analyze and Recon, or type an address with Add signal.")


def last_words(row):
    seen = row.get("live")
    if seen:
        signal = "" if seen["rssi"] is None else "\n%d dBm" % seen["rssi"]
        return ("Now" if seen["age"] < NOW_S else "Today " + time.strftime("%H:%M", time.localtime(seen["last"]))) + signal
    if not row["known"]:
        return "Not in your logs"
    return "Time not recorded" if row["last"] is None else time.strftime("%a %d %b %Y\n%H:%M", time.localtime(row["last"]))


COLUMNS = (("Signal", lambda r: "%s\n%s · %s" % (r["title"], r["kind"], r["address"])),
           ("Heard", lambda r: "—" if not r["known"] else format(r["visits"], ",") + "×" if r["visits"] else "Summary"),
           ("Last heard", last_words))


class MarkRows(HistoryRows):
    def replace(self, rows):
        self.beginResetModel()
        self.rows = list(rows)
        self.endResetModel()

    def touch(self):
        """The values changed, the rows did not."""
        if self.rows:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.rows) - 1, len(self.columns) - 1))

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.ForegroundRole and index.isValid() and index.row() < len(self.rows):
            seen = self.rows[index.row()].get("live")
            if seen and seen["age"] < NOW_S and index.column() == 2:
                return theme.qcolor(theme.GREEN)
        if role == Qt.ItemDataRole.ToolTipRole and index.isValid() and index.row() < len(self.rows):
            row = self.rows[index.row()]
            return "\n".join(x for x in ("%s  ·  %s" % (row["title"], row["address"]), row["note"]) if x)
        return super().data(index, role)


class MarkDialog(QDialog):
    """A bookmark's own name and note, or with no bookmark a new one from a typed address."""

    def __init__(self, parent, mark=None):
        super().__init__(parent)
        self.setWindowTitle("Edit bookmark" if mark else "Add a signal")
        self.setMinimumWidth(min(400, max(260, parent.window().width() - 60)))
        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        form = QFormLayout()
        form.setSpacing(8)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.kind = self.address = None
        if mark is None:
            self.kind = QComboBox()
            for key in ("BLE", "BT", "WIFI"):
                self.kind.addItem(KINDS[key], key)
            self.address = QLineEdit()
            self.address.setPlaceholderText("AA:BB:CC:DD:EE:FF")
            self.address.setMaxLength(40)
            self.address.textChanged.connect(self._check)
            form.addRow("Type", self.kind)
            form.addRow("Address", self.address)
        self.name = QLineEdit(mark["label"] if mark else "")
        self.name.setMaxLength(signalmarks.LABEL)
        self.name.setPlaceholderText((mark and mark["name"]) or "What you call it")
        self.note = QPlainTextEdit(mark["note"] if mark else "")
        self.note.setPlaceholderText("Anything to remember about it")
        self.note.setTabChangesFocus(True)
        self.note.setFixedHeight(84)
        form.addRow("Your name", self.name)
        form.addRow("Note", self.note)
        lay.addLayout(form)
        self.tell = QCheckBox("Tell me when it is heard again")
        self.tell.setChecked(mark["tell"] if mark else True)
        self.tell.setToolTip("A message on screen, once per drive, whatever page you are on")
        lay.addWidget(self.tell)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        self.b_save = box.button(QDialogButtonBox.StandardButton.Save)
        lay.addWidget(box)
        self._check()

    def _check(self, *_):
        self.b_save.setEnabled(self.address is None or bool(signalmarks.address(self.address.text())))

    def fields(self):
        return {"label": self.name.text(), "note": self.note.toPlainText(), "tell": self.tell.isChecked()}


class BookmarksPage(Page):
    title = "Bookmarks"

    def __init__(self, ctl, parent=None):
        super().__init__(ctl, parent)
        self._selected = None           # (protocol, address)
        self._glances, self._last_sync = {}, None
        self._heard = {}
        self._back = False              # the list is on screen although a bookmark is picked, where only one fits
        self._result = None
        self.totals, self.detail = Lane(self), Lane(self)
        self.totals.ready.connect(self._totals_ready)
        self.detail.ready.connect(self._detail_ready)
        self._build()

    @property
    def index(self):
        return getattr(self.window(), "history_index", None)

    # Build
    def _build(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(8)
        self.tools = QWidget()
        bar = QHBoxLayout(self.tools)
        bar.setContentsMargins(0, 0, 0, 0)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find a bookmark (Ctrl+F)")
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(110)
        self.search.setMaximumWidth(340)
        self.search.textChanged.connect(lambda _: self._fill())
        self.sort = QComboBox()
        self.sort.setAccessibleName("Order of the bookmarks")
        for text, key in SORTS:
            self.sort.addItem(text, key)
        self.sort.currentIndexChanged.connect(lambda _: self._fill())
        self.status = ElideLabel()
        self.status.setObjectName("muted")
        self.status.setFont(theme.ui_font(8.5))
        bar.addWidget(self.search, 2)
        bar.addWidget(self.sort)
        bar.addWidget(self.status, 2)
        lay.addWidget(self.tools)
        find = QShortcut(QKeySequence.StandardKey.Find, self, activated=self._find)
        find.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)

        self.empty = label(EMPTY, "muted", 11, wrap=True)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.empty, 1)

        self.body = QSplitter(Qt.Orientation.Horizontal)
        self.body.setChildrenCollapsible(False)
        self.model = MarkRows(COLUMNS, self)
        self.list = table(self.model)
        self.list.setWordWrap(False)
        self.list.verticalHeader().setDefaultSectionSize(48)
        header = self.list.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.list.setColumnWidth(1, 76)
        self.list.setColumnWidth(2, 122)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.selectionModel().currentRowChanged.connect(self._row_picked)
        self.list.clicked.connect(self._row_clicked)
        self.list.activated.connect(self._row_clicked)
        self.list.viewport().installEventFilter(self)
        self.body.addWidget(self.list)
        self._build_detail()
        self.body.setStretchFactor(0, 2)
        self.body.setStretchFactor(1, 3)
        self.body.setSizes([360, 560])
        lay.addWidget(self.body, 1)

    def _build_detail(self):
        self.panel = QWidget()
        lay = QVBoxLayout(self.panel)
        lay.setContentsMargins(6, 0, 0, 0)
        lay.setSpacing(6)
        head = QHBoxLayout()
        self.b_back = button("‹ Bookmarks", None, self.back)
        self.name = ElideLabel()
        self.name.setFont(theme.ui_font(13, QFont.Weight.Bold))
        self.b_edit = button("Edit", None, self.edit)
        self.b_edit.setToolTip("Your own name for it, a note, and whether to be told when it is heard")
        self.b_remove = ConfirmButton("Remove", "Remove it?", self.remove)
        self.b_remove.setToolTip("Take it out of Bookmarks. Its history in your logs stays")
        head.addWidget(self.b_back)
        head.addWidget(self.name, 1)
        head.addWidget(self.b_edit)
        head.addWidget(self.b_remove)
        lay.addLayout(head)
        self.what = ElideLabel()
        self.what.setObjectName("muted")
        lay.addWidget(self.what)
        self.live = ElideLabel()
        self.live.setFont(theme.ui_font(10, QFont.Weight.Bold))
        lay.addWidget(self.live)
        self.words = plain("", role=None, size=10)
        lay.addWidget(self.words)
        self.note = plain("", size=9)
        lay.addWidget(self.note)
        self.views = QSplitter(Qt.Orientation.Vertical)
        self.views.setChildrenCollapsible(False)
        self.map_panel = QWidget()
        pictures = QVBoxLayout(self.map_panel)
        pictures.setContentsMargins(0, 0, 0, 0)
        pictures.setSpacing(2)
        self.map = HistoryMap()
        self.map.setMinimumHeight(90)
        self.map.setToolTip("Where you were when you heard it, not where the device was")
        self.map.picked.connect(self._point_picked)
        self.timeline = EncounterTimeline()
        self.timeline.picked.connect(self._visit_on_line)
        pictures.addWidget(self.map, 1)
        pictures.addWidget(self.timeline)
        self.views.addWidget(self.map_panel)
        self.visit_model = VisitRows(self)
        self.visits = visit_table(self.visit_model)
        self.visits.setMinimumHeight(80)
        self.visits.selectionModel().currentRowChanged.connect(self._visit_picked)
        self.views.addWidget(self.visits)
        self.views.setStretchFactor(0, 3)
        self.views.setStretchFactor(1, 2)
        lay.addWidget(self.views, 1)
        self.foot = QHBoxLayout()
        self.b_history = button("Full history", None, self.history)
        self.b_history.setToolTip("Every record in Device History, with the log each came from")
        self.b_hunt = button("Foxhunt", None, self.hunt)
        self.b_hunt.setToolTip("Find it now by its signal")
        self.b_copy = button("Copy address", None, lambda: self._selected and
                             QApplication.clipboard().setText(self._selected[1]))
        for b in (self.b_history, self.b_hunt, self.b_copy):
            self.foot.addWidget(b)
        self.foot.addStretch(1)
        lay.addLayout(self.foot)
        self.body.addWidget(self.panel)

    def actions(self):
        self.b_add = button("Add signal", None, self.add)
        self.b_add.setToolTip("Bookmark a signal by its address")
        self.b_update = button("Update history", None, self.update_history)
        self.b_update.setToolTip("Look through the logs saved since the last update")
        return [self.b_add, self.b_update]

    # What is on screen
    def shown(self):
        if self.index is not None:
            self.index.ensure()
        self.refresh()
        self._fill()          # at once; what the index says follows
        self._ask()

    def refresh(self):
        """Once a second: what is heard now."""
        heard = self.ctl.heard_marks()
        for row in self.model.rows:
            row["live"] = heard.get((row["kind"], row["address"]))
        ended = set(self._heard) - set(heard)
        self._heard = heard
        self.model.touch()
        if ended or self.sort.currentData() == "last" and [r["address"] for r in self.model.rows] != \
                [r["address"] for r in self._sorted(self.model.rows)]:
            self._fill()
        self._say_live()
        self._say_status()

    def marks_changed(self):
        if self._selected and self._selected not in self.ctl.marks:
            self._selected, self._back = None, False
        self._fill()
        self._ask()

    def history_updated(self):
        if self.isVisible():
            self._ask()
        self._say_status()

    def update_history(self):
        if self.index is None:
            return
        if self.index.busy:
            self.index.stop()
        else:
            self.index.ensure(force=True)
        self._say_status()

    def _ask(self):
        if self.index is None:
            return
        self.totals.ask(self.index.store.glances, list(self.ctl.marks.items))
        if self._selected:
            self.detail.ask(self.index.store.history, *self._selected)

    def _totals_ready(self, result, error):
        if error:
            self.status.setText("The history could not be read: " + error)
            return
        self._glances, self._last_sync = result["devices"], result["last_sync"]
        self._fill()
        self._say_status()

    def _say_status(self):
        index = self.index
        count = len(self.ctl.marks)
        words = "%s bookmark%s" % (format(count, ","), "" if count == 1 else "s")
        if self.ctl.marks.error:
            words = self.ctl.marks.error
        elif index is not None and index.busy:
            words += "  ·  looking through new logs…"
        elif index is not None and index.error:
            words += "  ·  the logs could not be read: " + index.error
        elif self._last_sync is None:
            words += "  ·  your logs are not indexed yet"
        elif index is not None and not index.current:
            words += "  ·  logs up to " + day_time(self._last_sync)
        self.status.setText(words)
        self.status.setToolTip(words)
        if hasattr(self, "b_update"):
            self.b_update.setText("Stop" if index is not None and index.busy else "Update history")

    def _sorted(self, rows):
        key = self.sort.currentData()
        if key == "name":
            return sorted(rows, key=lambda r: (r["title"].lower(), r["address"]))
        if key == "last":
            # What is heard now stays put among itself, or the list would jump every second.
            return sorted(rows, key=lambda r: (not r.get("live"), -(0 if r.get("live") else r["last"] or 0),
                                               r["title"].lower(), r["address"]))
        return sorted(rows, key=lambda r: (-(r[key] or 0), r["title"].lower(), r["address"]))

    def _fill(self):
        rows, wanted = [], self.search.text().lower().split()
        for key, mark in self.ctl.marks.items.items():
            seen = self._glances.get(key)
            row = dict(mark, title=signalmarks.title(mark), known=seen is not None, live=self._heard.get(key),
                       visits=seen["visits"] if seen else 0, last=seen["last"] if seen else None)
            text = " ".join((row["title"], mark["name"], mark["note"], mark["address"], KINDS[key[0]],
                             seen["name"] if seen else "")).lower()
            if all(word in text for word in wanted):
                rows.append(row)
        self.list.selectionModel().blockSignals(True)
        self.model.replace(self._sorted(rows))
        self.list.selectionModel().blockSignals(False)
        self.empty.setVisible(not len(self.ctl.marks))
        self.tools.setVisible(bool(len(self.ctl.marks)))
        self.body.setVisible(bool(len(self.ctl.marks)))
        at = next((i for i, r in enumerate(self.model.rows) if (r["kind"], r["address"]) == self._selected), -1)
        if at >= 0:
            self.list.selectionModel().blockSignals(True)
            self.list.setCurrentIndex(self.model.index(at, 0))
            self.list.selectionModel().blockSignals(False)
        self._pick_first()
        self._say()
        self._arrange()

    def _pick_first(self):
        """With room for both, the space beside the list is never left empty."""
        if self._selected is None and self.model.rows and not self._single():
            self.select(*(self.model.rows[0][k] for k in ("kind", "address")))

    def _find(self):
        self.back()
        self.search.setFocus()
        self.search.selectAll()

    # One bookmark
    def _row_picked(self, current, _previous=None):
        if current.isValid() and current.row() < len(self.model.rows):
            row = self.model.rows[current.row()]
            self.select(row["kind"], row["address"])

    def _row_clicked(self, index):
        self._back = False
        self._row_picked(index)
        self._arrange()

    def select(self, kind, mac):
        key = signalmarks.key_of(kind, mac)
        if key not in self.ctl.marks:
            return
        self._back = False
        if key != self._selected:
            self._selected, self._result = key, None
            self.b_remove.disarm()
            self.visit_model.replace([])
            self.map.show_records([])
            self.map.select(None)
            self.timeline.set_visits([])
            if self.index is not None:
                self.detail.ask(self.index.store.history, *key)
            at = next((i for i, r in enumerate(self.model.rows) if (r["kind"], r["address"]) == key), -1)
            if at >= 0 and self.list.currentIndex().row() != at:
                self.list.selectionModel().blockSignals(True)
                self.list.setCurrentIndex(self.model.index(at, 0))
                self.list.selectionModel().blockSignals(False)
        self._say()
        self._arrange()

    def _detail_ready(self, result, error):
        if error:
            self.words.setText("Its history could not be read: " + error)
            return
        first = self._result is None
        self._result = result
        picked = self.visits.currentIndex()
        picked = self.visit_model.rows[picked.row()]["first"] if picked.isValid() else None
        self.visit_model.replace(visit_rows(result))
        self.map.show_records(result["points"], fit=first)
        if first and not result["points"]:
            self._show_kept_place()
        self.timeline.set_visits(result["visits"])
        if picked is not None:
            self._choose(self.visit_model.at(picked, None))
        self._say()

    def _show_kept_place(self):
        """Nothing in the logs has a position: the place it was bookmarked at, if that is known."""
        mark = self.ctl.marks.items[self._selected]
        if mark["lat"] is not None:
            self.map.markers = [(mark["lat"], mark["lon"], theme.GOLD, "Bookmarked here")]
            self.map.center, self.map.zoom = (mark["lat"], mark["lon"]), max(15, self.map.zoom)
            self.map.update()

    def _say(self):
        mark = self.ctl.marks.items.get(self._selected)
        if mark is None:
            return
        kind, mac = self._selected
        self.name.setText("★ " + signalmarks.title(mark))
        self.name.setToolTip(signalmarks.title(mark))
        names = ((self._result or {}).get("device") or {}).get("names") or ([mark["name"]] if mark["name"] else [])
        what = "%s  ·  %s" % (KINDS[kind], mac)
        if names:
            what += "  ·  recorded as " + ", ".join(names[:3]) + (" and %d more" % (len(names) - 3) if len(names) > 3 else "")
        self.what.setText(what)
        self.what.setToolTip(what)
        self.words.setText(self._history_words())
        lines = []
        if mark["note"]:
            lines.append(mark["note"])
        if mark["at"] is not None:
            where = "" if mark["lat"] is None else " at %.5f, %.5f" % (mark["lat"], mark["lon"])
            lines.append("Bookmarked %s%s." % (day_time(mark["at"]), where))
        if swaps(kind, mac):
            lines.append(SWAPS)
        self.note.setText("\n".join(lines[:1] if self._short() else lines))
        self.note.setToolTip("\n".join(lines))
        self._say_live()

    def _history_words(self):
        result = self._result
        if result is None:
            return "Looking through your logs…"
        device = result.get("device")
        if not device:
            return "Not in your saved logs yet. A drive that is still running is added when it ends."
        logs = "%s log%s" % (format(device["sources"], ","), "" if device["sources"] == 1 else "s")
        if not result["visits_total"]:
            return "In %s, without the time of each single observation. Last %s." % (logs, day_time(device["last"]))
        words = "Heard %s, in %s. First %s, last %s." % (times(result["visits_total"]), logs, day_time(device["first"]),
                                                      day_time(device["last"]))
        if result["visits_total"] > len(result["visits"]):
            words += " The latest %s are listed." % format(len(result["visits"]), ",")
        if result["unknown_time"]:
            words += " %s more record%s no time." % (format(result["unknown_time"], ","),
                                                     " has" if result["unknown_time"] == 1 else "s have")
        if not result["points_total"]:
            words += " No position was recorded."
        return words

    def _say_live(self):
        seen = self._heard.get(self._selected)
        self.live.setVisible(seen is not None)
        if seen is None:
            return
        now = seen["age"] < NOW_S
        words = "● Heard now" if now else "Heard on this drive, last %s" % day_time(seen["last"])
        if seen["rssi"] is not None:
            words += "  ·  %d dBm" % seen["rssi"]
        words += "  ·  %s so far" % times(seen["sightings"])
        fix = self.ctl.gps_fix()
        if seen["lat"] is not None and fix.get("valid"):
            from .core import distance_m
            words += "  ·  strongest %s from here" % units.distance(
                distance_m((fix["latitude"], fix["longitude"]), (seen["lat"], seen["lon"])),
                units.imperial(self.ctl.cfg, self.ctl.prefs))
        self.live.setText(words)
        self.live.setStyleSheet("color: %s;" % (theme.GREEN if now else theme.GOLD))

    # Visits, on the list, the map and the line of time
    def _choose(self, row):
        self.visits.selectionModel().blockSignals(True)
        self.visits.setCurrentIndex(self.visit_model.index(row, 0))
        self.visits.selectionModel().blockSignals(False)
        self.visits.viewport().update()
        if row >= 0:
            self.visits.scrollTo(self.visit_model.index(row, 0))

    def _visit_picked(self, current, _previous=None):
        if current.isValid() and current.row() < len(self.visit_model.rows):
            visit = self.visit_model.rows[current.row()]
            self.map.select(visit)
            if visit.get("lat") is not None:
                self.map.zoom = max(15, self.map.zoom)
                self.map.update()

    def _visit_on_line(self, visit):
        row = self.visit_model.at(visit.get("first"), visit.get("last"))
        if row >= 0:
            self._choose(row)
            self._visit_picked(self.visit_model.index(row, 0))

    def _point_picked(self, point):
        self.map.select(point, center=False)
        self._choose(self.visit_model.at(point.get("last"), point.get("last")))

    # What the buttons do
    def add(self):
        dialog = MarkDialog(self)
        if not popups.run_ok(dialog):
            return
        kind, mac, fields = dialog.kind.currentData(), dialog.address.text(), dialog.fields()
        key = signalmarks.key_of(kind, mac)
        try:
            if key in self.ctl.marks:
                self.window().toast("That signal is bookmarked already", theme.AMBER, 4)
            else:
                self.ctl.marks.add(kind, mac, **fields)
        except (OSError, ValueError) as exc:
            self.window().toast("The bookmark could not be saved: %s" % exc, theme.RED, 6)
            return
        self.window().marks_changed()
        self.select(*key)

    def edit(self):
        if not self._selected:
            return
        key = self._selected
        dialog = MarkDialog(self, self.ctl.marks.items[key])
        if popups.run_ok(dialog):
            try:
                self.ctl.marks.change(*key, **dialog.fields())
            except OSError as exc:
                self.window().toast("The bookmark could not be saved: %s" % exc, theme.RED, 6)
                return
            self.window().marks_changed()

    def remove(self):
        if self._selected:
            try:
                self.ctl.marks.remove(*self._selected)
            except OSError as exc:
                self.window().toast("The bookmark could not be removed: %s" % exc, theme.RED, 6)
                return
            self.window().marks_changed()

    def history(self):
        if self._selected:
            self.window().device_history((), *self._selected)

    def hunt(self):
        if self._selected:
            kind, mac = self._selected
            window = self.window()
            # Recon and a wardrive name the same signal differently (core.hunt_candidates).
            key = (kind, mac) if self.ctl.wardriving else ("wifi" if kind == "WIFI" else "ble", mac)
            window.pages["Foxhunt"].hunt(key, signalmarks.title(self.ctl.marks.items[self._selected]))
            window.open_page("Foxhunt")

    def back(self):
        self._back = True
        self._arrange()

    # Shape
    def _short(self):
        return self.height() < 560

    def _single(self):
        """The list and a bookmark beside each other do not fit: one at a time."""
        return self.narrow or self._short() or self.width() < 760

    def _arrange(self):
        single, detail = self._single(), self._selected is not None
        one = single and detail and not self._back
        self.list.setVisible(not one)
        self.panel.setVisible(detail and (not single or one))
        self.b_back.setVisible(single)
        self.tools.setVisible(bool(len(self.ctl.marks)) and not one)
        self.timeline.setVisible(not self._short())
        self.b_back.setText("‹" if self.narrow else "‹ Bookmarks")
        across = single and not self.narrow
        self.views.setOrientation(Qt.Orientation.Horizontal if across else Qt.Orientation.Vertical)

    def set_shape(self, shape):
        super().set_shape(shape)
        self._arrange()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.oldSize() != event.size():
            self._pick_first()
            self._say()
            self._arrange()

    def eventFilter(self, watched, event):
        if watched is self.list.viewport() and event.type() == QEvent.Type.Resize:
            self.list.setColumnHidden(1, watched.width() < 330)
        return super().eventFilter(watched, event)
