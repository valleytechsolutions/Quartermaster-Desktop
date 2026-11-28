"""Logs, Uploads and keys, Hardware, Nodes, Aircraft and About."""

import subprocess
import time

from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (QAbstractItemView, QGridLayout, QHBoxLayout, QHeaderView, QLineEdit, QTableWidget,
                               QTableWidgetItem, QVBoxLayout)

from quartermaster import accounts, hardware

from . import __version__, theme
from .widgets import Chip, Page, StatCard, button, card, fmt_size, label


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
        lay.addWidget(self.table, 1)
        self._sig = None

    def actions(self):
        return [button("Open folder", None, self.open_folder)]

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
        stats = QHBoxLayout()
        self.cards = {}
        for service, name in accounts.SERVICE_NAMES.items():
            c = StatCard(name, theme.GOLD)
            self.cards[service] = c
            stats.addWidget(c, 1)
        lay.addLayout(stats)
        self.state = label("", "muted", 9.5)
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
        buttons = QHBoxLayout()
        buttons.addWidget(button("Save keys", "primary", self.save_keys))
        for service, name in accounts.SERVICE_NAMES.items():
            buttons.addWidget(button("Test %s" % name, None, lambda _=False, s=service: self.test(s)))
            chip = Chip("")
            self.tests[service] = chip
            buttons.addWidget(chip)
        buttons.addStretch(1)
        kl.addLayout(buttons, row, 0, 1, 2)
        kl.addWidget(label("Keys are kept on this computer only, readable by your user alone.", "help", 9), row + 1,
                     0, 1, 2)
        lay.addWidget(keys_card)
        lay.addStretch(1)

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


class HardwarePage(Page):
    title = "Hardware"

    def __init__(self, ctl, parent=None):
        super().__init__(ctl, parent)
        lay = page_layout(self)
        gps_card, gl = card()
        gl.addWidget(label("GPS", "section", 9.5))
        self.gps = label("", None, 10.5)
        gl.addWidget(self.gps)
        lay.addWidget(gps_card)
        lay.addWidget(label("RADIOS", "section", 9.5))
        self.table = table(("Radio", "Interface", "Bands", "Driver", "USB", "Monitor", "State"))
        lay.addWidget(self.table, 1)
        self._at = 0

    def refresh(self):
        fix = self.ctl.gps_fix()
        if fix.get("valid"):
            self.gps.setText("Fix from %s  ·  %.5f, %.5f  ·  %s satellites  ·  HDOP %s" % (
                fix.get("source"), fix["latitude"], fix["longitude"], fix.get("satellites", "?"), fix.get("hdop", "?")))
        else:
            self.gps.setText("No fix yet. Source: %s" % (fix.get("source") or "searching"))
        now = time.monotonic()
        if now - self._at < 5 and self.table.rowCount():
            return
        self._at = now
        running = {r.get("interface"): r for r in (self.ctl.drive.radio_status() if self.ctl.wardriving else [])}
        try:
            adapters = hardware.wifi_adapters() if not self.ctl.demo else __import__(
                "qmdesk.core", fromlist=["DEMO_ADAPTERS"]).DEMO_ADAPTERS
        except OSError:
            adapters = []
        self.table.setRowCount(len(adapters))
        for i, a in enumerate(adapters):
            r = running.get(a["interface"])
            state = ("Scanning · %s sweeps" % r.get("sweeps", 0)) if r and not r.get("error") else (
                r.get("error") if r else "Ready")
            self.table.setItem(i, 0, cell(a.get("label", "")))
            self.table.setItem(i, 1, cell(a["interface"], mono=True))
            self.table.setItem(i, 2, cell(" · ".join(a.get("bands", []))))
            self.table.setItem(i, 3, cell(a.get("driver", "")))
            self.table.setItem(i, 4, cell(a.get("usb_id") or "built-in", mono=True))
            self.table.setItem(i, 5, cell("yes" if a.get("monitor") else "no",
                                          theme.GREEN if a.get("monitor") else theme.MUTED))
            self.table.setItem(i, 6, cell(state, theme.GREEN if r and not r.get("error") else None))


class NodesPage(Page):
    title = "Nodes"

    def __init__(self, ctl, parent=None):
        super().__init__(ctl, parent)
        lay = page_layout(self)
        lay.addWidget(label("ESP32-C5, C3, C6 and S3 boards scan beside your adapters, on USB or wireless through one "
                            "hub node. Up to 20 nodes.", "help", 9.5, wrap=True))
        self.table = table(("Node", "Chip", "Link", "Bands", "Firmware", "State"))
        lay.addWidget(self.table, 1)
        lay.addWidget(label("Pairing, naming and flashing nodes from this page arrive in the next update. Nodes "
                            "already set up on this computer are used during a wardrive.", "help", 9, wrap=True))

    def refresh(self):
        nodes = self.ctl.nodes
        entries = []
        if nodes is not None:
            try:
                entries = nodes.adapters() if self.ctl.wardriving else []
            except Exception:
                entries = []
        self.table.setRowCount(len(entries))
        for i, n in enumerate(entries):
            self.table.setItem(i, 0, cell(n.get("label", "")))
            self.table.setItem(i, 1, cell(n.get("chip", "")))
            self.table.setItem(i, 2, cell(n.get("method", "")))
            self.table.setItem(i, 3, cell(" · ".join(n.get("bands", []))))
            self.table.setItem(i, 4, cell(n.get("version", "")))
            self.table.setItem(i, 5, cell(n.get("error") or "Scanning"))


class AircraftPage(Page):
    title = "Aircraft"

    def __init__(self, ctl, parent=None):
        super().__init__(ctl, parent)
        lay = page_layout(self)
        c, cl = card()
        cl.addWidget(label("ADS-B", "section", 9.5))
        self.state = label("", None, 11)
        cl.addWidget(self.state)
        cl.addWidget(label("With an RTL-SDR stick plugged in, aircraft are logged during a wardrive (Settings > "
                           "Aircraft). The live sky map with planes turning on their heading comes in the ADS-B "
                           "update.", "help", 9.5, wrap=True))
        lay.addWidget(c)
        lay.addStretch(1)

    def refresh(self):
        st = self.ctl.status()
        count = st.get("aircraft")
        self.state.setText("%d aircraft heard this drive" % count if count is not None else "Not listening")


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


