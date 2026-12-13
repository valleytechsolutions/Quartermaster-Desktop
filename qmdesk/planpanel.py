"""Plan library, editing controls and local trip review."""

from functools import partial
from pathlib import Path
import time

from PySide6.QtCore import QObject, QSize, Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QButtonGroup, QComboBox, QDialog, QGridLayout, QHBoxLayout,
                               QLineEdit, QPlainTextEdit, QTextBrowser, QVBoxLayout, QWidget)

from . import planbook, popups, theme, tilemap
from .planedits import PlanEdits
from .widgets import BackgroundRead, button, label


def _text(value="", style=None, size=9, bold=False):
    w = label(value, style, size, QFont.Weight.DemiBold if bold else None, wrap=True)
    w.setTextFormat(Qt.TextFormat.PlainText)
    w.setMinimumWidth(0)
    return w


def _row(*items):
    row = QHBoxLayout()
    row.setSpacing(6)
    for w in items:
        row.addWidget(w)
    return row


def _section():
    w = QWidget()
    layout = QVBoxLayout(w)
    layout.setSpacing(7)
    layout.setContentsMargins(0, 0, 0, 0)
    return w, layout


def _read_comparison(path, miles, speed):
    from .plans import load_plan_full
    try:
        full = load_plan_full(path)
        props = full["props"]

        def pin(key):
            value = props.get(key)
            return planbook.coordinates(value[::-1]) if value else None

        rows = planbook.stop_list(pin("start"), [planbook.coordinates(pt[::-1]) for pt in props.get("stops") or []],
                                  pin("end"))
        summary = planbook.overview(full["plan"], miles, speed, planbook.short_date(path), len(rows))
        return path, (summary, rows, planbook.annotations(props.get("stop_notes"), rows))
    except (OSError, ValueError, TypeError, IndexError, KeyError, AttributeError):
        return path, None


def _check_maps(points, folder):
    try:
        return planbook.offline_status(points, folder)
    except Exception:
        return "Could not check the installed maps"


class PlanDialog(QDialog):
    """The app's embedded sheet reads sizeHint on every window resize."""

    def __init__(self, page, title, width, height):
        super().__init__(page)
        self.setWindowTitle(title)
        self._host = page.window()
        self._preferred = QSize(width, height)

    def sizeHint(self):
        room = QSize(max(240, self._host.width() - 2 * popups.MARGIN - 4),
                     max(180, self._host.height() - 2 * popups.MARGIN - 48))
        return self._preferred.boundedTo(room)


class PlanWorkspace(QObject):
    def __init__(self, page, outer, panels, tools):
        super().__init__(page)
        from .plans import plans_dir
        self.page = page
        self.folder = plans_dir(page.ctl.root)
        self.index = self.folder / ".library.json"
        self.panels = panels
        self._comparison = BackgroundRead(self)
        self._comparison.ready.connect(self._compared)
        self._map_check = BackgroundRead(self)
        self._map_check.ready.connect(self._checked)
        self._checked_result = None
        self._modified = ""
        self._target = None
        self._nav = QButtonGroup(self)
        bar = QHBoxLayout()
        bar.setContentsMargins(8, 8, 8, 0)
        bar.setSpacing(3)
        for i, title in enumerate(("Library", "Editor", "Review")):
            b = button(title, None, checkable=True)
            b.setStyleSheet("QPushButton {padding: 5px 3px; min-width: 0; font-size: 12px;}"
                            "QPushButton:checked {color: %s; border-bottom: 2px solid %s;}" % (theme.GOLD, theme.GOLD))
            b.setMinimumHeight(33)
            self._nav.addButton(b, i)
            bar.addWidget(b, 1)
        self._nav.idClicked.connect(self.view)
        collapse = button("−", None, self.collapse)
        collapse.setFixedSize(32, 33)
        collapse.setStyleSheet("padding: 0")
        collapse.setToolTip("Hide the panel and expand the map")
        bar.addWidget(collapse)
        outer.insertLayout(0, bar)
        self.expand = button("Show panel", None, self.show_panel)
        self.expand.hide()
        tools.addWidget(self.expand, 0, Qt.AlignmentFlag.AlignLeft)
        self._build_library(panels[0].layout())
        self._build_editor(panels[1].layout())
        self._build_review(panels[2].layout())
        self.edits = PlanEdits(page, self, self.folder)
        self.view(1)
        self.selection()

    def view(self, index):
        self._nav.button(index).setChecked(True)
        for i, panel in enumerate(self.panels):
            panel.setVisible(i == index)
        self.page.scroll.verticalScrollBar().setValue(0)
        if index == 2:
            self.review()

    def collapse(self):
        self.page.side.hide()
        self.expand.show()

    def show_panel(self):
        self.expand.hide()
        self.page.side.show()

    def _build_editor(self, box):
        self.recovery, recover = _section()
        self.restore = button("Restore draft", "primary")
        self.discard = button("Discard")
        recover.addWidget(_text("An earlier draft is available.", "muted"))
        recover.addLayout(_row(self.restore, self.discard))
        box.insertWidget(0, self.recovery)
        self.draft_status = _text("", "muted", 8.5)
        box.insertWidget(box.indexOf(self.page.name) + 1, self.draft_status)
        i = box.indexOf(self.page.turns_title)
        self.stop_box, stops = _section()
        self.where = QComboBox()
        self.stop_name = QLineEdit()
        self.stop_name.setPlaceholderText("Stop name")
        self.stop_name.setMaxLength(80)
        self.stop_note = QLineEdit()
        self.stop_note.setMaxLength(240)
        self.stop_note.setPlaceholderText("Note for this stop")
        stops.addWidget(label("STOP DETAILS", "section", 9))
        for w in (self.where, self.stop_name, self.stop_note):
            stops.addWidget(w)
        self.notes = QPlainTextEdit()
        self.notes.setPlaceholderText("Trip notes")
        self.notes.setFixedHeight(70)
        self.notes.setTabChangesFocus(True)
        box.insertWidget(i, self.stop_box)
        box.insertWidget(i + 1, self.notes)
        box.addStretch()

    def _build_library(self, box):
        p = self.page
        try:
            data = planbook.read_json(self.index)
            self.metadata = {k: v for k, v in data.items() if isinstance(v, dict)}
        except (OSError, ValueError):
            self.metadata = {}
            self.index = None
        p.library.metadata = self.metadata
        self.filter = QComboBox()
        self.filter.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._folders()
        self.filter.currentIndexChanged.connect(p._facts_ready)
        box.insertWidget(box.indexOf(p.plan_search) + 1, self.filter)
        self.star = button("Favorite", None, self.favorite)
        self.organize = button("Organize…", None, self.organize_current)
        box.insertLayout(box.indexOf(p.list) + 1, _row(self.star, self.organize))
        if self.index is None:
            box.addWidget(_text("Library labels unavailable. Check .library.json.", "muted"))
        p.list.clicked.connect(self.open_selected)
        p.list.activated.connect(self.open_selected)

    def _folders(self, select=None):
        old = select or self.filter.currentData()
        self.filter.blockSignals(True)
        self.filter.clear()
        self.filter.addItem("All plans", "")
        self.filter.addItem("★  Favorites", "*")
        self.filter.addItem("Unfiled", "-")
        for name in sorted({x.get("folder") for x in self.metadata.values()
                            if isinstance(x.get("folder"), str) and x["folder"]}, key=str.casefold):
            self.filter.addItem(name, "folder:" + name)
        self.filter.setCurrentIndex(max(0, self.filter.findData(old)))
        self.filter.blockSignals(False)

    def visible(self, path, query, mode):
        item = self.metadata.get(path.name, {})
        folder = item.get("folder") or ""
        if mode == "*" and not item.get("favorite"):
            return False
        if mode == "-" and folder:
            return False
        if mode and mode.startswith("folder:") and mode[7:] != folder:
            return False
        return not query or query in ("%s %s" % (path.stem, item.get("title", ""))).casefold()

    def selection(self):
        path = self.page._current_path()
        for w in (self.star, self.organize):
            w.setEnabled(bool(path and self.index))
        item = self.metadata.get(Path(path).name, {}) if path else {}
        self.star.setText("★  Unfavorite" if item.get("favorite") else "☆  Favorite")
        self.star.setToolTip("Remove from Favorites" if item.get("favorite") else "Add to Favorites")

    def open_selected(self, item):
        from .plans import PATH_ROLE
        path = item.data(PATH_ROLE)
        if path and self.page.opened and self.page.opened["path"] == path:
            return
        if path and self.edits.allow_open():
            self.page._open_path(path)

    def update_entry(self, name, entry):
        if self.index is None:
            return
        data = dict(self.metadata)
        if entry:
            data[name] = entry
        else:
            data.pop(name, None)
        try:
            planbook.write_json(self.index, data)
        except OSError as exc:
            self.page._toast("Could not update library · %s" % exc, theme.RED)
            return
        self.metadata.clear()
        self.metadata.update(data)
        self._folders()
        self.page._facts_ready()

    def favorite(self):
        current = self.page._current_path()
        if current:
            name = Path(current).name
            item = dict(self.metadata.get(name, {}))
            item["favorite"] = not item.get("favorite")
            self.update_entry(name, item)

    def organize_current(self):
        current = self.page._current_path()
        if not current:
            return
        path = Path(current)
        item = dict(self.metadata.get(path.name, {}))
        dialog = PlanDialog(self.page, "Organize plan", 410, 244)
        lay = QVBoxLayout(dialog)
        title = QLineEdit(str(item.get("title") or path.stem))
        title.setMaxLength(80)
        folder = QLineEdit(str(item.get("folder") or ""))
        folder.setMaxLength(48)
        folder.setPlaceholderText("Unfiled")
        lay.addWidget(_text("Library name", "muted"))
        lay.addWidget(title)
        lay.addWidget(_text("Folder", "muted"))
        lay.addWidget(folder)
        lay.addWidget(_text("The file and its progress keep their original names.", "muted"))
        lay.addLayout(_row(button("Cancel", None, dialog.reject), button("Save", "primary", dialog.accept)))
        if popups.run(dialog) == QDialog.DialogCode.Accepted:
            item.update(title=title.text().strip(), folder=folder.text().strip())
            self.update_entry(path.name, item)
        dialog.deleteLater()

    def _build_review(self, box):
        from .plans import SavedPlans
        self.heading = _text("", None, 13, True)
        box.addWidget(self.heading)
        self.caption = _text("", "muted")
        box.addWidget(self.caption)
        self.summary_box, info = _section()
        box.addWidget(self.summary_box)
        self.other = QComboBox()
        self.other.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.other.setPlaceholderText("Compare with a saved plan…")
        self.options = SavedPlans(self.page.facts_reader, self.other)
        self.options.metadata = self.metadata
        self.other.setModel(self.options)
        self.other.activated.connect(self.compare)
        info.addWidget(self.other)
        self.compare_note = _text("", "muted", 8.5)
        info.addWidget(self.compare_note)
        grid = QGridLayout()
        grid.setHorizontalSpacing(5)
        grid.setVerticalSpacing(8)
        self.columns = [[], []]
        grid.addWidget(_text("Current", "section", 8.5, True), 0, 1)
        grid.addWidget(_text("Saved", "section", 8.5, True), 0, 2)
        for i, title in enumerate(("Distance", "Est. time", "Stops", "Updated"), 1):
            grid.addWidget(_text(title, "muted", 8.5), i, 0)
            for col in (0, 1):
                item = _text("—", None, 9, True)
                grid.addWidget(item, i, col + 1)
                self.columns[col].append(item)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(2, 1)
        info.addLayout(grid)
        self.use_other = button("Open saved version", None, self.open_comparison)
        self.use_other.hide()
        info.addWidget(self.use_other)
        info.addWidget(button("Fit whole route", None, lambda: self.page._fit(self.page.points)))
        info.addSpacing(5)
        info.addWidget(label("OFFLINE MAPS", "section", 9))
        self.maps = _text("", None, 9.5, True)
        info.addWidget(self.maps)
        info.addWidget(_text("Checks samples at up to zoom 14. Gaps between samples are possible.", "muted", 8.5))
        info.addWidget(button("Check again", None, self.check_maps))
        self.stop_summary = _text()
        info.addWidget(self.stop_summary)
        self.preview = button("Preview itinerary", "primary", self.show_preview)
        self.pdf = button("Save PDF…", None, self.export_pdf)
        info.addWidget(self.preview)
        info.addWidget(self.pdf)
        box.addStretch()

    def result_changed(self):
        self._modified = time.strftime("%d %b %Y, %H:%M")
        if self.page.opened:
            self._modified = planbook.short_date(Path(self.page.opened["path"]))
        self._checked_result = None
        if self._nav.checkedId() == 2:
            self.review()

    def summary(self):
        from .plans import WARDRIVE_SPEED
        p = self.page
        return planbook.overview(p.result["plan"], p._miles(), WARDRIVE_SPEED,
                                 self._modified, len(self.edits._rows))

    def review(self):
        p = self.page
        ready = bool(p.result and not p.pending)
        self.summary_box.setVisible(ready)
        self.heading.setText(p.name.text().strip() or "Trip review")
        if not ready:
            self.caption.setText("Updating the preview…" if p.pending else "Open or create a plan to review it.")
            return
        self.caption.setText("%s  ·  about %s" % self.summary()[:2])
        for w, value in zip(self.columns[0], self.summary()):
            w.setText(value)
        self.options.replace(p._listed or [], None, p._miles())
        self.other.setCurrentIndex(-1)
        self._target = None
        self._show_other(None)
        self.compare_note.clear()
        self.use_other.hide()
        notes = []
        for key, role, _ in self.edits._rows:
            item = self.edits.labels.get(key, {})
            notes.append(" · ".join(filter(None, (role, item.get("name"), item.get("note")))))
        notes.append(self.notes.toPlainText())
        self.stop_summary.setText("\n".join(filter(None, notes)))
        if self._checked_result != id(p.result):
            self.check_maps()

    def compare(self, index):
        if not (0 <= index < len(self.options.paths)):
            return
        self._target = self.options.paths[index]
        self._show_other(None)
        self.compare_note.setText("Reading saved plan…")
        self.use_other.hide()
        self._read_target()

    def _read_target(self):
        from .plans import WARDRIVE_SPEED
        if self._target is not None:
            self._comparison.start(partial(_read_comparison, self._target, self.page._miles(), WARDRIVE_SPEED))

    def _compared(self, answer):
        path, data = answer
        if path != self._target:
            self._read_target()
            return
        if data is None:
            self.compare_note.setText("Could not open saved plan.")
            return
        values, rows, labels = data
        self._show_other(values)
        self.use_other.show()
        current = {key: (pt, self.edits.labels.get(key)) for key, _, pt in self.edits._rows}
        other = {key: (pt, labels.get(key)) for key, _, pt in rows}
        changes = sum(current.get(k) != other.get(k) for k in current.keys() | other.keys())
        self.compare_note.setText("%d stop%s changed" % (changes, "" if changes == 1 else "s")
                                  if changes else "Same stops and stop notes")

    def open_comparison(self):
        if self._target is not None and self.edits.allow_open():
            path = self._target
            if self.page._open_path(path):
                self.page._select(path)
                self.view(1)

    def _show_other(self, values):
        for i, w in enumerate(self.columns[1]):
            w.setText(values[i] if values else "—")
            changed = values and values[i] != self.columns[0][i].text()
            w.setStyleSheet("color: %s" % (theme.GOLD if changed else theme.MUTED))

    def check_maps(self):
        p = self.page
        if not p.result or p.pending or self._map_check.busy:
            return
        self.maps.setText("Checking installed map files…")
        self._checked_result = id(p.result)
        folder = tilemap.renderer().library.folder
        self._map_check.start(partial(_check_maps, p.points, folder))

    def _checked(self, status):
        if self._checked_result != id(self.page.result):
            if self._nav.checkedId() == 2:
                self.check_maps()
            return
        self.maps.setText(status)

    def document(self):
        p = self.page
        return planbook.itinerary(p.name.text().strip() or p._default_name(), self.summary(),
                                  p.result["plan"], p._miles(), self.edits._rows,
                                  self.edits.labels, self.notes.toPlainText())

    def show_preview(self):
        dialog = PlanDialog(self.page, "Itinerary preview", 620, 650)
        lay = QVBoxLayout(dialog)
        body = QTextBrowser()
        body.setStyleSheet("background:white; color:#1c2940; padding:8px")
        doc = self.document()
        doc.setParent(body)
        # Keep the route visible even if a wide preview is rotated to 480 px.
        image = doc.find("\ufffc")
        if not image.isNull():
            fmt = image.charFormat().toImageFormat()
            fmt.setWidth(360)
            fmt.setHeight(114)
            image.setCharFormat(fmt)
        body.setDocument(doc)
        lay.addWidget(body)
        lay.addLayout(_row(button("Close", None, dialog.reject), button("Save PDF…", "primary", dialog.accept)))
        save = popups.run(dialog) == QDialog.DialogCode.Accepted
        dialog.deleteLater()
        if save:
            self.export_pdf()

    def export_pdf(self):
        from .plans import safe_name
        p = self.page
        dest = self.folder / (safe_name(p.name.text().strip() or p._default_name()) + ".pdf")
        path, _ = popups.save_file(p, "Save itinerary", str(dest), "PDF documents (*.pdf)")
        if path:
            try:
                target = Path(path)
                if target.suffix.lower() != ".pdf":
                    p._toast("Choose a filename ending in .pdf", theme.AMBER)
                    return
                planbook.save_pdf(self.document(), target)
                p._toast("Itinerary saved")
            except (OSError, RuntimeError) as exc:
                p._toast("Could not save PDF · %s" % exc, theme.RED)
