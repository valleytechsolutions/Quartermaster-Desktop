"""Logs, the API keys card of Settings, and About. Shared table helpers."""

import subprocess
import time

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (QAbstractItemView, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLineEdit, QTableWidget,
                               QTableWidgetItem, QVBoxLayout)

from quartermaster import accounts

from . import __version__, theme
from .widgets import Chip, FitLabel, Page, button, card, fmt_size, label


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


class ApiKeysCard(QFrame):
    """Settings > API Keys: the WiGLE, WDGWars and Wardrift keys that send logs and read your Stats, what each site
    has been sent, and Upload now."""

    def __init__(self, ctl, parent=None):
        super().__init__(parent)
        self.ctl = ctl
        self.setObjectName("card")
        kl = QGridLayout(self)
        kl.setContentsMargins(14, 12, 14, 12)
        kl.setHorizontalSpacing(10)
        kl.setVerticalSpacing(8)
        kl.setColumnStretch(1, 1)
        head = QHBoxLayout()
        head.addWidget(label("API KEYS", "section", 9.5))
        self.state = label("", "muted", 9, wrap=True)      # wraps on a narrow screen rather than pushing it wide
        self.state.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        head.addWidget(self.state, 1)
        self.b_upload = button("Upload now", "primary", self.upload)
        self.b_upload.setToolTip("Send every finished log to the sites with a key")
        head.addWidget(self.b_upload)
        kl.addLayout(head, 0, 0, 1, 3)
        kl.addWidget(label("One key per site sends your finished logs there and reads your numbers on the Stats "
                           "page.", "help", 9, wrap=True), 1, 0, 1, 3)
        self.fields, self.tests, self.sent = {}, {}, {}
        saved = ctl.accounts()
        row = 2
        for field, name, where in accounts.FIELDS:
            kl.addWidget(label(name, None, 10.5, QFont.Weight.DemiBold), row, 0)
            edit = QLineEdit()
            edit.setEchoMode(QLineEdit.EchoMode.Password)
            edit.setPlaceholderText("From %s" % where)
            if saved.get(field):
                edit.setPlaceholderText("Saved. Type to replace it.")
            edit.returnPressed.connect(self.save_keys)
            self.fields[field] = edit
            kl.addWidget(edit, row, 1, 1, 2)
            row += 1
        # Each site: what it has been sent, and a test of its key.
        for service, name in accounts.SERVICE_NAMES.items():
            line = QHBoxLayout()
            line.setSpacing(8)
            line.addWidget(label(name, None, 10, QFont.Weight.DemiBold))
            sent = label("", "muted", 9)
            self.sent[service] = sent
            line.addWidget(sent, 1)
            chip = Chip("")
            chip.hide()
            self.tests[service] = chip
            line.addWidget(chip)
            line.addWidget(button("Test", None, lambda _=False, s=service: self.test(s)))
            kl.addLayout(line, row, 0, 1, 3)
            row += 1
        bottom = QHBoxLayout()
        bottom.setSpacing(12)
        bottom.addWidget(button("Save keys", "primary", self.save_keys))
        bottom.addWidget(label("Kept on this computer only, readable by your user alone.", "help", 9, wrap=True), 1)
        kl.addLayout(bottom, row, 0, 1, 3)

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
        self.window().toast("Keys saved", theme.GREEN)

    def test(self, service):
        self.tests[service].set("Testing…")
        self.tests[service].show()
        self.ctl.test_key(service, self._tested)

    def _tested(self, service, outcome):
        good = getattr(outcome, "state", "") == "done"
        text = "Works" if good else (getattr(outcome, "detail", "") or "Failed")[:40]
        self.window().later(lambda: self.tests[service].set(text, "ok" if good else "bad"))

    def refresh(self):
        st = self.ctl.upload_status()
        for service, line in self.sent.items():
            s = st["services"][service]
            line.setText(("{:,} sent  ·  {:,} waiting  ·  {:,} refused".format(s["sent"], s["waiting"], s["refused"]))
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


class AboutPage(Page):
    title = "About"

    def __init__(self, ctl, parent=None):
        super().__init__(ctl, parent)
        lay = page_layout(self)
        c, cl = card()
        cl.addWidget(FitLabel("Quartermaster Desktop", 20))      # shrinks on a narrow screen rather than being cut
        cl.addWidget(label("Version %s  ·  engine %s" % (__version__, engine_version()), "muted", 10, wrap=True))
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


