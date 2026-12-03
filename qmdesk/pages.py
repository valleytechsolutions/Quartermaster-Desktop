"""Logs, the API keys card of Settings, and About. Shared table helpers."""

import subprocess
import threading
import time

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMenu,
                               QMessageBox, QStackedWidget, QTableWidget, QTableWidgetItem,
                               QTableWidgetSelectionRange, QVBoxLayout, QWidget)

from quartermaster import accounts

from . import __version__, logbook, sightings, theme
from .logview import LogAnalyzer
from .widgets import Chip, ElideLabel, EmptyHint, FitLabel, Page, button, card, filling, fmt_size, label


def table(columns, stretch=0):
    t = QTableWidget(0, len(columns))
    t.setHorizontalHeaderLabels(columns)
    t.verticalHeader().hide()
    t.verticalHeader().setDefaultSectionSize(28)
    t.setShowGrid(False)
    t.setAlternatingRowColors(True)
    t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    t.horizontalHeader().setSectionResizeMode(stretch, QHeaderView.ResizeMode.Stretch)
    return t


class ColumnFitter(QObject):
    """Keeps a table from scrolling sideways: when its columns do not fit, the least useful ones step aside, and
    come back when there is room. `order` lists the columns from most to least useful; columns not in it stay."""

    def __init__(self, table, order, widths=None):
        super().__init__(table)
        self.table, self.order, self.widths = table, list(order), dict(widths or {})
        self.user_hidden = set()
        self.heads = {}         # each header's width, from when it was shown: Qt gives 0 for a hidden one
        table.viewport().installEventFilter(self)
        model = table.model()
        for signal in (model.rowsInserted, model.modelReset, model.layoutChanged):
            signal.connect(self._soon)
        self._pending = False

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Resize:
            self._soon()
        return False

    def _soon(self, *_):
        if not self._pending:
            self._pending = True
            QTimer.singleShot(0, self, self.fit)      # with the fitter as context: dropped if its table goes first

    def fit(self):
        self._pending = False
        t = self.table
        room = t.viewport().width()
        if room <= 0:
            return
        header = t.horizontalHeader()
        need = {}
        for c in range(header.count()):
            if not t.isColumnHidden(c):
                self.heads[c] = header.sectionSizeHint(c)
            need[c] = self.widths.get(c) or max(t.sizeHintForColumn(c), self.heads.get(c, 0))
        count = header.count()
        keep = [c for c in range(count) if c not in self.order]
        used = sum(need[c] for c in keep)
        shown = set(keep)
        for c in self.order:
            if c in self.user_hidden:
                continue
            if used + need[c] <= room or c == self.order[0]:
                shown.add(c)
                used += need[c]
        for c in range(count):
            hide = c not in shown
            if t.isColumnHidden(c) != hide:
                t.setColumnHidden(c, hide)


def fit_columns(table, order, widths=None):
    """See ColumnFitter."""
    table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    table._fitter = ColumnFitter(table, order, widths)
    return table._fitter


def cell(text, color=None, mono=False):
    item = QTableWidgetItem(str(text))
    if color:
        item.setForeground(QColor(color))
    if mono:
        item.setFont(theme.mono_font(9.5))
    return item


def page_layout(page):
    lay = QVBoxLayout(page)
    lay.setContentsMargins(16, 14, 16, 14)
    lay.setSpacing(12)
    return lay


KIND_COLORS = {"Wi-Fi + BT": theme.WIFI_COLOR, "Aircraft": theme.CYAN, "Mesh": theme.GREEN, "LoRa packets": theme.GREEN}


class LogsPage(Page):
    """Every log on this computer. Open one (or pick several to merge them) to analyze everything in it, one kind of
    radio at a time; delete the ones you no longer want."""

    title = "Logs"

    def __init__(self, ctl, parent=None):
        super().__init__(ctl, parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.stack = QStackedWidget()
        outer.addWidget(self.stack)

        lst = QWidget()
        lay = page_layout(lst)
        lay.addWidget(label("Open a log to see everything in it: Wi-Fi, Bluetooth, cell towers, LoRa, aircraft and "
                            "every alert, each with its own list, filters and map. Pick several to merge them. "
                            "WiGLE logs upload to WiGLE, WDGWars and Wardrift; aircraft and mesh logs to WDGWars "
                            "and Wardrift.", "help", 9.5, wrap=True))
        self.table = table(("Log", "Kind", "Size", "Saved", "WiGLE", "WDGWars", "Wardrift"))
        fit_columns(self.table, (0, 4, 5, 6, 3, 1, 2))
        self.table_hint = EmptyHint(self.table, "No logs yet. Every wardrive writes one here, and so do Aircraft and "
                                                "LoRa while they listen.")
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setTextElideMode(Qt.TextElideMode.ElideMiddle)     # keep .wigle / .aircraft / .mesh in view
        self.table.cellDoubleClicked.connect(lambda row, col: self.open_logs())
        self.table.itemSelectionChanged.connect(self._selection_changed)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._menu)
        tools = self.tools = QHBoxLayout()
        tools.setSpacing(8)
        self.b_open = button("Open", "primary", lambda: self.open_logs())
        self.b_report = button("Drive report", None, self.analyze)
        self.b_report.setToolTip("The Analyze page's full report of the picked Wi-Fi logs")
        self.b_delete = button("Delete…", "danger", lambda: self.delete())
        self.b_export = button("Export", None, self.export)
        self.b_export.setToolTip("Save the picked Wi-Fi logs for Google Earth (KML), GPS tools (GPX) or web maps "
                                 "(GeoJSON)")
        self.b_folder = button("Open folder", None, self.open_folder)
        for b in (self.b_open, self.b_report, self.b_export, self.b_delete):
            tools.addWidget(b)
        tools.addStretch(1)
        tools.addWidget(self.b_folder)
        lay.addLayout(tools)
        lay.addWidget(self.table, 1)
        self.hint = label("Double-click a log to open it. Ctrl or Shift + click picks several. Delete removes the "
                          "picked logs. Export saves Wi-Fi logs for Google Earth (KML), GPS tools (GPX) or web maps "
                          "(GeoJSON).", "muted", 8.5, wrap=True)
        lay.addWidget(self.hint)
        self.stack.addWidget(lst)

        self.analyzer = LogAnalyzer(root=ctl.root, toast=lambda *a, **k: self.window().toast(*a, **k))
        self.analyzer.back.connect(self.show_list)
        self.analyzer.report.connect(self._drive_report)
        holder = QWidget()
        hl = QVBoxLayout(holder)
        hl.setContentsMargins(16, 12, 16, 12)
        hl.addWidget(self.analyzer)
        self.stack.addWidget(holder)

        QShortcut(QKeySequence(QKeySequence.StandardKey.Delete), self.table, activated=self.delete,
                  context=Qt.ShortcutContext.WidgetShortcut)
        QShortcut(QKeySequence(Qt.Key.Key_Return), self.table, activated=self.open_logs,
                  context=Qt.ShortcutContext.WidgetShortcut)
        QShortcut(QKeySequence(Qt.Key.Key_Escape), self, activated=self.show_list)
        self._sig = None
        self._paths = []
        self._selection_changed()

    def _selected(self):
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        return [self._paths[r] for r in rows if r < len(self._paths)]

    def _selection_changed(self):
        picked = self._selected()
        self.b_open.setEnabled(bool(picked) or bool(self._paths))
        self.b_open.setText("Open %d merged" % len(picked) if len(picked) > 1 else "Open")
        self.b_delete.setEnabled(bool(picked) and not all(f["active"] for f in picked))
        self.b_report.setEnabled(any(f["kind"] == "Wi-Fi + BT" for f in (picked or self._paths)))
        self.b_export.setEnabled(any(f["kind"] == "Wi-Fi + BT" for f in (picked or self._paths)))

    # Opening
    def open_logs(self, files=None):
        files = files or self._selected() or self._paths[:1]
        if not files:
            return
        self.open_paths([f["path"] for f in files])

    def open_paths(self, paths):
        self.analyzer.open(paths)
        self.stack.setCurrentIndex(1)

    def set_shape(self, shape):
        """A narrow screen gets short button names, so the tools stay on one line."""
        super().set_shape(shape)
        narrow = shape == "narrow"
        self.b_report.setText("Report" if narrow else "Drive report")
        self.b_folder.setText("Folder" if narrow else "Open folder")
        self.b_folder.setToolTip("Open the logs folder" if narrow else "")
        self.tools.setSpacing(4 if narrow else 8)
        self.b_delete.setText("Delete" if narrow else "Delete…")
        self.analyzer.set_narrow(narrow)

    def show_list(self):
        if self.stack.currentIndex() != 0:
            self.stack.setCurrentIndex(0)
            self.table.setFocus()

    def export(self):
        """The selected Wi-Fi logs, as one drive, to KML, GPX or GeoJSON for other mapping tools."""
        from . import exports
        picked = [f for f in self._selected() if f["kind"] == "Wi-Fi + BT"]
        paths = [f["path"] for f in picked] or [f["path"] for f in self._paths if f["kind"] == "Wi-Fi + BT"][:1]
        if not paths:
            self.window().toast("There is no Wi-Fi log to export yet", theme.AMBER)
            return
        filters = {"KML for Google Earth (*.kml)": "kml", "GPX track (*.gpx)": "gpx",
                   "GeoJSON for web maps and QGIS (*.geojson)": "geojson"}
        start = str(self.ctl.root / "exports" / exports.default_name(paths, "kml"))
        from . import popups
        target, chosen = popups.save_file(self, "Export the drive", start, ";;".join(filters))
        if not target:
            return
        fmt = filters.get(chosen, "kml")
        target = exports.with_suffix(target, fmt)
        window = self.window()
        window.toast("Exporting %d log%s..." % (len(paths), "" if len(paths) == 1 else "s"))

        def work():
            try:
                done = self.ctl.export(paths, fmt, target)
                words = "Saved %s: %d networks, %d Bluetooth, %d alerts" % (done["path"].name, done["wifi"],
                                                                            done["bluetooth"], done["alerts"])
                window.later(lambda: window.toast(words, theme.GREEN, 5))
            except Exception as exc:
                failed = "Export failed: %s" % exc
                window.later(lambda: window.toast(failed, theme.RED, 6))
        threading.Thread(target=work, daemon=True, name="export").start()

    def analyze(self):
        files = [f for f in self._selected() if f["kind"] == "Wi-Fi + BT"]
        if not files:
            files = [f for f in self._paths if f["kind"] == "Wi-Fi + BT"][:1]
        if files:
            self._drive_report([f["path"] for f in files])

    def _drive_report(self, paths):
        if paths and hasattr(self.window(), "analyze"):
            self.window().analyze(paths)

    # Deleting
    def delete(self, files=None, confirm=True):
        files = [f for f in (files or self._selected()) if not f["active"]]
        if not files:
            return []
        if confirm:
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle("Delete logs")
            names = [f["name"] for f in files]
            box.setText("Delete %s?" % (names[0] if len(names) == 1 else "%d logs" % len(names)))
            pending = [f["name"] for f in files if f["kind"] != "LoRa packets" and
                       any(self.ctl.uploader.ledger.state(f["name"], s) not in ("done", "duplicate")
                           for s in ("wigle", "wdgwars", "wardrift"))]
            more = "This can't be undone. Alerts found in them stay on the Sightings map."
            if pending:
                more = ("%d of them %s not uploaded everywhere yet. " % (len(pending), "is" if len(pending) == 1
                                                                          else "are")) + more
            box.setInformativeText(more)
            if len(names) > 1:
                box.setDetailedText("\n".join(names))
            yes = box.addButton("Delete", QMessageBox.ButtonRole.DestructiveRole)
            box.addButton(QMessageBox.StandardButton.Cancel)
            box.setDefaultButton(QMessageBox.StandardButton.Cancel)
            from . import popups
            popups.run(box)
            if box.clickedButton() is not yes:
                return []
        try:
            # Their alerts stay on the Sightings map: what each log gave goes into the history first.
            active = self.ctl.active_log()
            sightings.keep(self.ctl.root, [f["path"] for f in files if not active or str(f["path"]) != str(active)])
        except Exception:
            pass
        deleted, failed = logbook.delete_logs([f["path"] for f in files], active=self.ctl.active_log())
        self._sig = None
        self.refresh()
        if failed:
            self.window().toast("Could not delete %s: %s" % (failed[0][0].name, failed[0][1]), theme.RED, 6)
        else:
            n = len(files)
            self.window().toast("Deleted %d log%s" % (n, "" if n == 1 else "s"), theme.GREEN)
        return deleted

    def _menu(self, pos):
        row = self.table.rowAt(pos.y())
        if row < 0:
            return
        if row not in {i.row() for i in self.table.selectedIndexes()}:
            self.table.selectRow(row)
        picked = self._selected()
        m = QMenu(self)
        m.addAction("Open merged" if len(picked) > 1 else "Open", self.open_logs)
        if any(f["kind"] == "Wi-Fi + BT" for f in picked):
            m.addAction("Drive report", self.analyze)
            m.addAction("Export…", self.export)
        m.addAction("Copy file path", lambda: QGuiApplication.clipboard().setText(
            "\n".join(str(f["path"]) for f in picked)))
        m.addSeparator()
        d = m.addAction("Delete…", self.delete)
        d.setEnabled(not all(f["active"] for f in picked))
        m.exec(self.table.viewport().mapToGlobal(pos))

    def open_folder(self):
        self.ctl.logs_dir.mkdir(parents=True, exist_ok=True)
        try:
            subprocess.Popen(["xdg-open", str(self.ctl.logs_dir)], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
        except OSError:
            self.window().toast(str(self.ctl.logs_dir))

    def refresh(self):
        files = self.ctl.log_files()
        ledger = self.ctl.uploader.ledger
        sig = [(f["name"], f["size"], f["active"]) for f in files]
        if sig == self._sig:
            return
        picked = {f["name"] for f in self._selected()}
        self._sig = sig
        self._paths = files
        self.table.setRowCount(len(files))
        with filling(self.table):       # the log being written grows every second: see filling
            for i, f in enumerate(files):
                self.table.setItem(i, 0, cell(f["name"] + ("  (recording)" if f["active"] else ""),
                                              theme.GOLD if f["active"] else None, mono=True))
                self.table.setItem(i, 1, cell(f["kind"], KIND_COLORS.get(f["kind"])))
                self.table.setItem(i, 2, cell(fmt_size(f["size"])))
                self.table.setItem(i, 3, cell(time.strftime("%Y-%m-%d %H:%M", time.localtime(f["mtime"]))))
                for col, service in ((4, "wigle"), (5, "wdgwars"), (6, "wardrift")):
                    if f["kind"] == "LoRa packets" or (service == "wigle" and f["kind"] != "Wi-Fi + BT"):
                        self.table.setItem(i, col, cell("—", theme.FAINT))
                        continue
                    state = ledger.state(f["name"], service)
                    color = {"done": theme.GREEN, "duplicate": theme.GREEN,
                             "rejected": theme.RED}.get(state, theme.MUTED)
                    self.table.setItem(i, col, cell(state or ("—" if f["active"] else "waiting"), color))
        if picked:
            self.table.blockSignals(True)
            for i, f in enumerate(files):
                if f["name"] in picked:
                    self.table.setRangeSelected(QTableWidgetSelectionRange(i, 0, i, self.table.columnCount() - 1),
                                                True)
            self.table.blockSignals(False)
        self._selection_changed()


# Each site's keys: (site, [(field, what it is, where to find it)]), from the engine's list.
SITE_FIELDS = [(service, [f for f in accounts.FIELDS if f[0] in accounts.SERVICES[service]])
               for service in accounts.SERVICE_NAMES]
CONFIRM_SECONDS = 4


class SiteKeys(QFrame):
    """One site on the API Keys card. With no key it shows boxes to paste one into. Once a key is saved the boxes
    go away: the key shows only as its last four characters beside Test, and it can be replaced only with Change
    or taken off with Remove (pressed twice), so it is never typed over by accident."""

    def __init__(self, card, service, fields, parent=None):
        super().__init__(parent)
        self.card, self.ctl, self.service, self.field_list = card, card.ctl, service, fields
        self.name = accounts.SERVICE_NAMES[service]
        self.setObjectName("siteKeys")
        self.saved = False
        self.changing = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        # The saved key: name, last four, test result; then what was sent, and Test, Change, Remove.
        self.locked = QWidget()
        ll = QVBoxLayout(self.locked)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(6)
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(label(self.name, None, 10.5, QFont.Weight.DemiBold))
        self.mask = Chip("", "ok")
        top.addWidget(self.mask)
        top.addStretch(1)
        self.result = Chip("")
        self.result.hide()
        top.addWidget(self.result)
        ll.addLayout(top)
        low = QHBoxLayout()
        low.setSpacing(8)
        self.sent = ElideLabel("")
        self.sent.setObjectName("muted")
        self.sent.setFont(theme.ui_font(9))
        low.addWidget(self.sent, 1)
        self.b_test = button("Test key", "primary", self.test)
        self.b_test.setToolTip("Ask %s whether this key works. Nothing is uploaded." % self.name)
        low.addWidget(self.b_test)
        self.b_change = button("Change", None, self.change)
        self.b_change.setToolTip("Paste a new %s key in place of this one" % self.name)
        low.addWidget(self.b_change)
        self.b_remove = button("Remove", None, self.remove)
        self.b_remove.setToolTip("Take the %s key off this computer" % self.name)
        low.addWidget(self.b_remove)
        ll.addLayout(low)
        lay.addWidget(self.locked)
        self._confirm = QTimer(self)
        self._confirm.setSingleShot(True)
        self._confirm.timeout.connect(self._unarm)

        # No key yet, or Change pressed: a box for each part of the key, then Save (and Cancel when changing).
        self.editor = QWidget()
        el = QGridLayout(self.editor)
        el.setContentsMargins(0, 0, 0, 0)
        el.setHorizontalSpacing(8)
        el.setVerticalSpacing(6)
        el.setColumnStretch(0, 1)
        self.title = label(self.name, None, 10.5, QFont.Weight.DemiBold)
        el.addWidget(self.title, 0, 0, 1, 3)
        self.edits = {}
        row = 1
        for field, what, where in fields:
            edit = QLineEdit()
            edit.setEchoMode(QLineEdit.EchoMode.Password)
            edit.setPlaceholderText("%s, from %s" % (what, where))
            if field == "wigle_name":
                edit.setToolTip("Or paste WiGLE's \"Encoded for use\" text here: it fills in both")
            edit.setClearButtonEnabled(True)
            edit.returnPressed.connect(self.save)
            edit.textChanged.connect(self._typed)
            self.edits[field] = edit
            el.addWidget(edit, row, 0)
            row += 1
        self.b_save = button("Save", "primary", self.save)
        self.b_save.setEnabled(False)
        self.b_cancel = button("Cancel", None, self.cancel)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addWidget(self.b_save)
        buttons.addWidget(self.b_cancel)
        el.addLayout(buttons, row - 1, 1, 1, 2, Qt.AlignmentFlag.AlignBottom)
        lay.addWidget(self.editor)
        self.show_state(card.saved)

    # What shows

    def show_state(self, saved_keys):
        self.saved = accounts.configured(saved_keys, self.service)
        if self.saved:
            last = saved_keys[self.field_list[-1][0]]
            self.mask.set("Key saved  %s" % accounts.masked(last), "ok")
            self.mask.setToolTip("Only the last four characters are shown")
        editing = self.changing or not self.saved
        self.locked.setVisible(not editing)
        self.editor.setVisible(editing)
        self.b_cancel.setVisible(self.changing and self.saved)
        self.title.setText(("New %s key" if self.changing and self.saved else "%s") % self.name)
        if not editing:
            for edit in self.edits.values():
                edit.clear()

    def _typed(self, _text=""):
        # Save lights up once every part is filled in. WiGLE's "Encoded for use" text in the first box is enough.
        texts = [e.text().strip() for e in self.edits.values()]
        whole = all(texts) or (self.service == "wigle" and texts and accounts.split_encoded(texts[0]) is not None)
        self.b_save.setEnabled(bool(whole))

    def first_edit(self):
        return next(iter(self.edits.values())) if self.editor.isVisible() else None

    # What the buttons do

    def save(self):
        if not self.b_save.isEnabled():
            return
        changes = {f: e.text().strip() for f, e in self.edits.items() if e.text().strip()}
        if self.service == "wigle" and "wigle_token" not in changes:
            pair = accounts.split_encoded(changes.pop("wigle_name", ""))
            if not pair:
                return
            changes = {"wigle_name": pair[0], "wigle_token": pair[1]}
        self.ctl.save_keys(changes)
        self.changing = False
        self.card.reload()
        win = self.window()
        if self.saved:
            if hasattr(win, "toast"):
                win.toast("%s key saved. Testing it now." % self.name, theme.GREEN)
            self.test()
        elif hasattr(win, "toast"):
            win.toast("That did not look like a %s key" % self.name, theme.AMBER)

    def change(self):
        self._unarm()
        self.changing = True
        self.result.hide()
        self.show_state(self.card.saved)
        edit = self.first_edit()
        if edit is not None:
            edit.setFocus()

    def cancel(self):
        self.changing = False
        self.show_state(self.card.saved)

    def remove(self):
        if not self._confirm.isActive():
            # Pressed once: ask again on the button itself, which needs no pop-up and works with a finger.
            self.b_remove.setText("Press again to remove")
            self.b_remove.setObjectName("danger")
            self.b_remove.style().unpolish(self.b_remove)
            self.b_remove.style().polish(self.b_remove)
            self._confirm.start(CONFIRM_SECONDS * 1000)
            return
        self._unarm()
        self.ctl.save_keys({field: "" for field, _w, _h in self.field_list})
        self.result.hide()
        self.card.reload()
        win = self.window()
        if hasattr(win, "toast"):
            win.toast("%s key removed from this computer" % self.name)

    def _unarm(self):
        self._confirm.stop()
        if self.b_remove.objectName() == "danger":
            self.b_remove.setText("Remove")
            self.b_remove.setObjectName("")
            self.b_remove.style().unpolish(self.b_remove)
            self.b_remove.style().polish(self.b_remove)

    def test(self):
        self.result.set("Testing…")
        self.result.show()
        self.b_test.setEnabled(False)
        self.ctl.test_key(self.service, self._tested)

    def _tested(self, service, outcome):
        good = getattr(outcome, "state", "") == "done"
        text = "Works" if good else (getattr(outcome, "detail", "") or "Failed")

        def show():
            self.result.set(text, "ok" if good else "bad")
            self.result.show()
            self.b_test.setEnabled(True)
        win = self.window()
        if hasattr(win, "later"):
            win.later(show)
        else:
            QTimer.singleShot(0, self, show)

    def set_sent(self, text):
        self.sent.setText(text)


class ApiKeysCard(QFrame):
    """Settings > API Keys: the WiGLE, WDGWars and Wardrift keys that send logs and read your Stats, what each site
    has been sent, and Upload now. A saved key is locked behind Test, Change and Remove."""

    def __init__(self, ctl, parent=None):
        super().__init__(parent)
        self.ctl = ctl
        self.setObjectName("card")
        kl = QVBoxLayout(self)          # not a grid, so Settings' narrow-screen restacking leaves it be
        kl.setContentsMargins(14, 12, 14, 12)
        kl.setSpacing(10)
        head = QHBoxLayout()
        head.addWidget(label("API KEYS", "section", 9.5))
        self.state = label("", "muted", 9, wrap=True)      # wraps on a narrow screen rather than pushing it wide
        self.state.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        head.addWidget(self.state, 1)
        self.b_upload = button("Upload now", "primary", self.upload)
        self.b_upload.setToolTip("Send every finished log to the sites with a key")
        head.addWidget(self.b_upload)
        kl.addLayout(head)
        kl.addWidget(label("One key per site sends your finished logs there and reads your numbers on the Stats "
                           "page. Once saved, a key is locked: test it, or press Change to paste a new one.", "help",
                           9, wrap=True))
        self.saved = ctl.accounts()
        self.sites = {}
        self.fields = {}            # every key box, by field
        for i, (service, fields) in enumerate(SITE_FIELDS):
            if i:
                rule = QFrame()
                rule.setObjectName("rule")
                rule.setFixedHeight(1)
                rule.setStyleSheet("background: %s;" % theme.LINE)
                kl.addWidget(rule)
            site = SiteKeys(self, service, fields)
            self.sites[service] = site
            self.fields.update(site.edits)
            kl.addWidget(site)
        kl.addWidget(label("Kept on this computer only, readable by your user alone.", "help", 9, wrap=True))

    @property
    def tests(self):
        return {service: site.result for service, site in self.sites.items()}

    def reload(self):
        """Read the saved keys again and show each site locked or open to match."""
        self.saved = self.ctl.accounts()
        for site in self.sites.values():
            site.show_state(self.saved)
        self.refresh()

    def first_focus(self):
        """Where the cursor goes when the card is opened: the first site still without a key, else Test."""
        for site in self.sites.values():
            edit = site.first_edit()
            if edit is not None:
                return edit
        return next(iter(self.sites.values())).b_test

    def upload(self):
        self.ctl.upload_now()
        self.window().toast("Uploading every finished log")

    def test(self, service):
        self.sites[service].test()

    def refresh(self):
        st = self.ctl.upload_status()
        for service, site in self.sites.items():
            s = st["services"][service]
            site.set_sent(("{:,} sent  ·  {:,} waiting  ·  {:,} refused".format(s["sent"], s["waiting"], s["refused"]))
                          if s["configured"] else "No key yet")
        if st["uploading"]:
            text = "Uploading %s" % st["current"]
        elif st["waiting"]:
            text = "%d upload%s waiting%s" % (st["waiting"], "" if st["waiting"] == 1 else "s",
                                              "" if st["auto"] else " (Send logs: Only when asked)")
        else:
            text = "Everything is sent." if st["keys"] else "Add a key to start sending logs."
        self.state.setText(text)
        self.b_upload.setEnabled(bool(st["keys"]))


REPO = "https://github.com/valleytechsolutions/Quartermaster-Desktop"
FEATURES = (
    ("Wardrive", "Every Wi-Fi network and Bluetooth device you pass, logged in WiGLE format on a live heat map."),
    ("Recon and Foxhunt", "Devices that follow you, cameras and trackers, and a meter to walk to any of them."),
    ("Aircraft, LoRa and Sensors", "Planes, Meshtastic and MeshCore nodes, tyre sensors and weather stations."),
    ("Analyze, Sightings and Logs", "Reports of a drive, every alert of every drive on one map, every log opened."),
    ("Stats and uploads", "Your WiGLE, WDGWars and Wardrift numbers, and your logs sent to them."),
    ("Offline maps and plans", "Maps that work with no signal, and drives planned along the streets."),
)


class AboutPage(Page):
    """Who made it, what it does, where to get help, and what it runs on."""

    title = "About"

    def __init__(self, ctl, parent=None):
        super().__init__(ctl, parent)
        from PySide6.QtCore import QSize
        from PySide6.QtGui import QPixmap
        from PySide6.QtWidgets import QScrollArea, QWidget
        from .boot import ASSETS
        from .widgets import Reflow
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(scroll)
        body = QWidget()
        scroll.setWidget(body)
        lay = page_layout(body)

        # Name, version and the one-line promise
        c, cl = card(QHBoxLayout, spacing=14)
        logo = QLabel()
        logo.setPixmap(QPixmap(str(ASSETS / "icon.png")).scaled(QSize(64, 64), Qt.AspectRatioMode.KeepAspectRatio,
                                                                  Qt.TransformationMode.SmoothTransformation))
        logo.setFixedSize(68, 68)
        cl.addWidget(logo, 0, Qt.AlignmentFlag.AlignTop)
        names = QVBoxLayout()
        names.setSpacing(2)
        names.addWidget(FitLabel("Quartermaster Desktop", 20))      # shrinks on a narrow screen rather than being cut
        names.addWidget(label("Version %s  ·  engine %s" % (__version__, engine_version()), "muted", 10, wrap=True))
        names.addWidget(label("Wardriving and counter-surveillance for Linux laptops, cyberdecks and consoles. It only "
                              "listens: it never sends anything to the networks and devices it hears.", None, 10.5,
                              wrap=True))
        cl.addLayout(names, 1)
        lay.addWidget(c)

        # Help and updates
        actions = Reflow(min_width=170)
        for text, name, call in (("Check for updates", "primary", self._updates),
                                 ("Keyboard shortcuts (F1)", None, self._keys),
                                 ("Read the guide", None, lambda: self._open(REPO + "/tree/main/docs")),
                                 ("Report a problem", None, lambda: self._open(REPO + "/issues")),
                                 ("Release notes", None, lambda: self._open(REPO + "/releases"))):
            actions.add(button(text, name, call))
        lay.addWidget(actions)

        # What it does
        f, fl = card(spacing=6)
        fl.addWidget(label("WHAT IT DOES", "section", 9))
        for name, what in FEATURES:
            line = label("<b>%s</b>  <span style='color:%s'>%s</span>" % (name, theme.MUTED, what), None, 9.5,
                         wrap=True)
            line.setTextFormat(Qt.TextFormat.RichText)
            fl.addWidget(line)
        lay.addWidget(f)

        # What it runs on, for a bug report
        sysc, sl = card(spacing=6)
        sl.addWidget(label("THIS COMPUTER", "section", 9))
        self.system = label(system_text(ctl), None, 9.5, wrap=True)
        self.system.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        sl.addWidget(self.system)
        sl.addWidget(button("Copy for a bug report", None, self._copy))
        lay.addWidget(sysc)

        # Credits
        cr, crl = card(QHBoxLayout, spacing=14)
        for name in ("vts-logo.png", "bwm-logo.png"):
            pic = QLabel()
            pix = QPixmap(str(ASSETS / name))
            if not pix.isNull():
                pic.setPixmap(pix.scaledToHeight(40, Qt.TransformationMode.SmoothTransformation))
                crl.addWidget(pic, 0, Qt.AlignmentFlag.AlignVCenter)
        crl.addWidget(label("Made by Valleytech Solutions. GPL-3.0. Maps © OpenStreetMap contributors, offline maps "
                            "from Protomaps. Maker names from the IEEE registry.", "help", 9.5, wrap=True), 1)
        lay.addWidget(cr)
        lay.addStretch(1)

    def _updates(self):
        win = self.window()
        if hasattr(win, "update_app"):
            win.update_app()

    def _keys(self):
        win = self.window()
        if hasattr(win, "show_keys"):
            win.show_keys()

    def _open(self, url):
        try:
            subprocess.Popen(["xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            from PySide6.QtWidgets import QApplication
            QApplication.clipboard().setText(url)
            self.window().toast("Link copied: %s" % url)

    def _copy(self):
        from PySide6.QtWidgets import QApplication
        QApplication.clipboard().setText(system_text(self.ctl, plain=True))
        self.window().toast("Copied. Paste it into the problem report.", theme.GREEN)


def system_text(ctl, plain=False):
    """Version, Linux, Python, Qt and theme in a few words."""
    import platform
    import PySide6
    from PySide6.QtCore import qVersion
    try:
        release = platform.freedesktop_os_release().get("PRETTY_NAME", "")
    except (OSError, AttributeError):
        release = ""
    parts = [("Quartermaster Desktop", __version__), ("Engine", engine_version()),
             ("System", release or platform.platform(terse=True)), ("Machine", platform.machine()),
             ("Python", platform.python_version()), ("Qt", "%s (PySide6 %s)" % (qVersion(), PySide6.__version__)),
             ("Theme", getattr(theme, "NAME", "default"))]
    from . import hackberry
    if hackberry.detect() or hackberry.is_cm5():
        parts.insert(3, ("Device", hackberry.NAME if hackberry.detect() else "Raspberry Pi Compute Module 5"))
    sep = "\n" if plain else "  ·  "
    return sep.join("%s %s" % (k, v) for k, v in parts if v)


def engine_version():
    from pathlib import Path
    path = Path(__file__).resolve().parent.parent / "engine" / "VERSION"
    try:
        return path.read_text().split()[0]
    except (OSError, IndexError):
        try:
            from quartermaster import __version__ as v
            return "v" + v
        except ImportError:
            return "unknown"


