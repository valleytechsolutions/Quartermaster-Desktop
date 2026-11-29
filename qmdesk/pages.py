"""Logs, Uploads and keys, and About. Shared table helpers."""

import subprocess
import time

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (QAbstractItemView, QGridLayout, QHBoxLayout, QHeaderView, QLineEdit, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from quartermaster import accounts

from . import __version__, theme
from .widgets import Chip, Page, Reflow, StatCard, button, card, fmt_size, label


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
            QTimer.singleShot(0, self.fit)

    def fit(self):
        self._pending = False
        t = self.table
        room = t.viewport().width()
        if room <= 0:
            return
        header = t.horizontalHeader()
        need = {}
        for c in range(header.count()):
            need[c] = self.widths.get(c) or max(t.sizeHintForColumn(c), header.sectionSizeHint(c))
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


class LogsPage(Page):
    title = "Logs"

    def __init__(self, ctl, parent=None):
        super().__init__(ctl, parent)
        lay = page_layout(self)
        lay.addWidget(label("WigleWifi-1.6 CSV logs, ready for WiGLE, WDGWars and Wardrift. Aircraft and mesh logs go "
                            "to WDGWars and Wardrift only.", "help", 9.5, wrap=True))
        self.table = table(("Log", "Kind", "Size", "Saved", "WiGLE", "WDGWars", "Wardrift"))
        fit_columns(self.table, (0, 4, 5, 6, 3, 1, 2))
        self.table.cellDoubleClicked.connect(lambda row, col: self.analyze())
        lay.addWidget(self.table, 1)
        lay.addWidget(label("Double-click a Wi-Fi log to analyze it.", "muted", 8.5))
        self._sig = None
        self._paths = []

    def actions(self):
        return [button("Analyze", None, self.analyze), button("Open folder", None, self.open_folder)]

    def analyze(self):
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        files = [self._paths[r] for r in rows if r < len(self._paths) and self._paths[r]["kind"] == "Wi-Fi + BT"]
        if not files:
            wifi = [f for f in self._paths if f["kind"] == "Wi-Fi + BT"]
            files = wifi[:1]
        if files and hasattr(self.window(), "analyze"):
            self.window().analyze([f["path"] for f in files])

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
        self._sig = sig
        self._paths = files
        self.table.setRowCount(len(files))
        for i, f in enumerate(files):
            self.table.setItem(i, 0, cell(f["name"] + ("  (recording)" if f["active"] else ""),
                                          theme.GOLD if f["active"] else None, mono=True))
            self.table.setItem(i, 1, cell(f["kind"]))
            self.table.setItem(i, 2, cell(fmt_size(f["size"])))
            self.table.setItem(i, 3, cell(time.strftime("%Y-%m-%d %H:%M", time.localtime(f["mtime"]))))
            for col, service in ((4, "wigle"), (5, "wdgwars"), (6, "wardrift")):
                state = ledger.state(f["name"], service)
                color = {"done": theme.GREEN, "duplicate": theme.GREEN, "rejected": theme.RED}.get(state, theme.MUTED)
                self.table.setItem(i, col, cell(state or ("—" if f["active"] else "waiting"), color))


class UploadsPage(Page):
    title = "Uploads"

    def __init__(self, ctl, parent=None):
        super().__init__(ctl, parent)
        lay = page_layout(self)
        stats = self.counters = Reflow(min_width=112)
        self.cards = {}
        for service, name in accounts.SERVICE_NAMES.items():
            c = StatCard(name, theme.GOLD)
            self.cards[service] = c
            stats.add(c)
        lay.addWidget(stats)
        self.state = label("", "muted", 9.5, wrap=True)
        lay.addWidget(self.state)

        keys_card, kl = card(QGridLayout, spacing=10)
        kl.addWidget(label("KEYS", "section", 9.5), 0, 0, 1, 4)
        kl.setColumnStretch(1, 1)
        self.fields, self.tests = {}, {}
        saved = ctl.accounts()
        for row, (field, name, where) in enumerate(accounts.FIELDS, start=1):
            kl.addWidget(label(name, None, 10.5, QFont.Weight.DemiBold), row, 0)
            edit = QLineEdit()
            edit.setEchoMode(QLineEdit.EchoMode.Password)
            edit.setPlaceholderText("From %s" % where)
            if saved.get(field):
                edit.setPlaceholderText("Saved. Type to replace it.")
            self.fields[field] = edit
            kl.addWidget(edit, row, 1)
        row = len(accounts.FIELDS) + 1
        # Save, then a test for each site: one row on a laptop, the tests on rows of their own when narrow.
        buttons = QVBoxLayout()
        buttons.setSpacing(8)
        self.key_buttons = QHBoxLayout()
        self.key_buttons.addWidget(button("Save keys", "primary", self.save_keys))
        buttons.addLayout(self.key_buttons)
        self.test_rows = []
        for service, name in accounts.SERVICE_NAMES.items():
            test = QWidget()
            tl = QHBoxLayout(test)
            tl.setContentsMargins(0, 0, 0, 0)
            tl.addWidget(button("Test %s" % name, None, lambda _=False, s=service: self.test(s)))
            chip = Chip("")
            self.tests[service] = chip
            tl.addWidget(chip)
            tl.addStretch(1)
            self.test_rows.append(test)
            self.key_buttons.addWidget(test)
        self.key_buttons.addStretch(1)
        self.key_column = buttons
        kl.addLayout(buttons, row, 0, 1, 2)
        kl.addWidget(label("Keys are kept on this computer only, readable by your user alone.", "help", 9, wrap=True), row + 1,
                     0, 1, 2)
        lay.addWidget(keys_card)
        lay.addStretch(1)

    def fit(self, shape):
        super().fit(shape)
        narrow = shape == "narrow"
        if narrow == (self.key_buttons.indexOf(self.test_rows[0]) < 0):
            return
        for test in self.test_rows:
            (self.key_buttons if narrow else self.key_column).removeWidget(test)
            if narrow:
                self.key_column.addWidget(test)
            else:
                self.key_buttons.insertWidget(self.key_buttons.count() - 1, test)

    def actions(self):
        return [button("Upload now", "primary", self.upload)]

    def upload(self):
        self.ctl.upload_now()
        self.window().toast("Uploading every finished log")

    def save_keys(self):
        changes = {f: e.text().strip() for f, e in self.fields.items() if e.text().strip()}
        if not changes:
            return
        self.ctl.save_keys(changes)
        for e in self.fields.values():
            e.clear()
            e.setPlaceholderText("Saved. Type to replace it.")
        self.window().toast("Keys saved")

    def test(self, service):
        self.tests[service].set("Testing…")
        self.ctl.test_key(service, self._tested)

    def _tested(self, service, outcome):
        good = getattr(outcome, "state", "") == "done"
        text = "Works" if good else (getattr(outcome, "detail", "") or "Failed")[:40]
        self.window().later(lambda: self.tests[service].set(text, "ok" if good else "bad"))

    def refresh(self):
        st = self.ctl.upload_status()
        for service, c in self.cards.items():
            s = st["services"][service]
            c.set(s["sent"], ("%d waiting · %d refused" % (s["waiting"], s["refused"])) if s["configured"]
                  else "No key yet")
        if st["uploading"]:
            text = "Uploading %s" % st["current"]
        elif st["waiting"]:
            text = "%d upload%s waiting%s" % (st["waiting"], "" if st["waiting"] == 1 else "s",
                                              "" if st["auto"] else ". Send logs is set to Only when asked.")
        else:
            text = "Everything is sent." if st["keys"] else "Add a key below to start sending logs."
        self.state.setText(text)


class AboutPage(Page):
    title = "About"

    def __init__(self, ctl, parent=None):
        super().__init__(ctl, parent)
        lay = page_layout(self)
        c, cl = card()
        cl.addWidget(label("Quartermaster Desktop", None, 20, QFont.Weight.Bold))
        cl.addWidget(label("Version %s  ·  engine %s" % (__version__, engine_version()), "muted", 10))
        cl.addWidget(label("Wardriving and counter-surveillance for Linux laptops, cyberdecks and consoles. It only "
                           "listens: it never sends anything to the networks and devices it hears.", None, 10.5,
                           wrap=True))
        cl.addWidget(label("Made by Valleytech Solutions. GPL-3.0. Maps © OpenStreetMap contributors.", "help", 9.5,
                           wrap=True))
        lay.addWidget(c)
        lay.addStretch(1)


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


