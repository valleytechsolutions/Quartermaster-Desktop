"""Hardware: everything plugged in, found by itself, and what to do about a dongle that cannot start.
Nodes: ESP32 boards scanning beside your adapters, on USB or wireless through a hub, and flashing the node firmware
onto a board from here. Also the two modes in which this computer is itself a 6 GHz node (nodemodecard.py)."""

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QGridLayout, QHBoxLayout, QLineEdit, QMessageBox,
                               QProgressBar, QScrollArea, QVBoxLayout, QWidget)

from quartermaster import config, hardware

from . import WINDOWS, distro, theme
import os

from .devices import (BOOT_HELP, CHIP_LABELS, FLASH_BOARDS, board_choices_for, board_name, bundled_firmware,
                      default_name, foreign, lights_of, node_state, old_firmware)
from .nodemodecard import NodeModeSection
from .pages import cell, filling, fit_columns, table
from .widgets import EmptyHint, Page, Reflow, StatCard, button, card, label, stack

TONE = {"ok": theme.GREEN, "warn": theme.AMBER, "bad": theme.RED, "": theme.MUTED}


def radio_address(node):
    """A node's radio address as AA:BB:CC:DD:EE:FF: its id is that address, twelve hex digits. "" when it is not."""
    text = str(node.get("id") or "")
    if len(text) != 12 or any(c not in "0123456789abcdefABCDEF" for c in text):
        return ""
    return ":".join(text[i:i + 2] for i in range(0, 12, 2)).upper()
BAND_TEXT = {"2.4": "2.4", "5": "5", "6": "6"}


SIX_OFF = ("This adapter has 6 GHz, but the computer's Wi-Fi country is not set, so Linux keeps 6 GHz off. "
           "Choose your country in Settings > Country; with the radio helper installed, 6 GHz turns on at once. "
           "Without it: sudo iw reg set US (with your country's code).")
SIX_BLOCKED = ("Your country is chosen in Settings, but Linux still keeps this adapter's 6 GHz channels off. The driver, "
               "the adapter's own region or the country rules in force can do that. \"iw reg get\" shows the rules.")
SIX_UNREPORTED = ("This model is sold as tri-band, but its driver lists no 6 GHz channels here. That usually needs a newer "
                  "Linux kernel or firmware; the country setting does not change it.")


def six_ghz_note(adapter, country_set):
    """(words, what to do) when an adapter's 6 GHz is missing, or None. The country is blamed only when it is unset."""
    if adapter.get("six_off"):
        if country_set:
            return "6 GHz off", SIX_BLOCKED
        return "6 GHz off", SIX_OFF
    if adapter.get("six_ghz") == "unreported" and "tri-band" in str(adapter.get("label", "")).lower():
        return "6 GHz not reported", SIX_UNREPORTED
    return None


def bands_text(bands):
    return " / ".join(BAND_TEXT.get(b, b) for b in bands) + " GHz" if bands else "?"


def scroll_body(page):
    outer = QVBoxLayout(page)
    outer.setContentsMargins(0, 0, 0, 0)
    area = QScrollArea()
    area.setWidgetResizable(True)
    outer.addWidget(area)
    body = QWidget()
    area.setWidget(body)
    lay = QVBoxLayout(body)
    lay.setContentsMargins(16, 14, 16, 24)
    lay.setSpacing(12)
    return lay


def fix_command(item):
    """A command that fixes a dongle that cannot start, or ""."""
    if item.get("package"):
        return distro.install(item["package"])
    if item.get("why") == hardware.SETUP:
        return "sudo usb_modeswitch -KW -v %s -p %s" % tuple(item["usb_id"].split(":"))
    return ""


def gps_ports_words(likely, gps, valid=False):
    """The receivers seen, and while there is no fix, why the GPS is not reading each one and what gpsd said: the
    port can be busy, closed to your user, or quiet at every speed."""
    why = dict(getattr(gps, "why", None) or {})
    lines = []
    for g in likely:
        line = "%s on %s" % (g["label"], g["path"])
        reason = why.get(g["path"])
        if not valid and reason and reason != "reading":
            line += ": " + reason
        lines.append(line)
    words = ("Receivers: " + ", ".join(lines)) if lines else "No USB GPS seen. gpsd is used if it runs."
    if not lines and str(getattr(gps, "mode", "")).startswith("lg290p:"):
        path = hardware.gps_device(gps.mode)
        words = "Selected LG290P port: %s" % path
        if why.get(path) and not valid:
            words += ": " + why[path]
    state = getattr(gps, "gpsd_state", "")
    if not valid and state and state not in ("not running", "reading"):
        words += "\ngpsd: %s." % state
        if likely and state.startswith("running"):
            words += " gpsd may be holding the receiver. Set GPS source to gpsd in Settings."
            if not WINDOWS:
                words += " To stop gpsd, run sudo systemctl disable --now gpsd.socket gpsd."
    return words


def aircraft_radio_words(sticks, decoder, windows):
    """What the Hardware page says about the RTL-SDR sticks. On Windows a stick also needs the right USB driver."""
    if not sticks:
        return "No RTL-SDR stick. Plug one in for the RTL-SDR page."
    names = ", ".join(s["label"] for s in sticks)
    if windows:
        from quartermaster.winsdr import problem_words
        waiting = ["%s: %s" % (s["label"], problem_words(s)) for s in sticks if not s.get("ready")]
        return "\n".join(waiting) or "%s plugged in. Use it on the RTL-SDR page." % names
    if decoder:
        return "%s, heard with %s. Planes show on Aircraft." % (names, decoder)
    return "%s plugged in, but no ADS-B decoder is installed: %s." % (names, distro.install("readsb"))


class HardwarePage(Page):
    title = "Hardware"

    def __init__(self, ctl, parent=None):
        super().__init__(ctl, parent)
        lay = scroll_body(self)
        supported = ("Windows Wi-Fi adapters, Bluetooth LE radios, serial GPS receivers, RTL-SDR sticks and ESP32 nodes."
                     if WINDOWS else "Everything you plug in is found by itself within a few seconds and used at once, also "
                            "in the middle of a wardrive: every Wi-Fi adapter Linux has a driver for, Bluetooth, USB "
                            "GPS receivers, RTL-SDR sticks, LoRa radios and ESP32 nodes.")
        lay.addWidget(label(supported, "help", 9.5, wrap=True))
        stats = self.counters = Reflow(min_width=112)
        self.s_wifi = StatCard("Wi-Fi adapters", theme.GOLD)
        self.s_bt = StatCard("Bluetooth", theme.BLUE)
        self.s_gps = StatCard("GPS", theme.GREEN)
        self.s_sdr = StatCard("Aircraft radio", theme.GOLD)
        self.s_nodes = StatCard("ESP32 nodes", theme.GOLD)
        for s in (self.s_wifi, self.s_bt, self.s_gps, self.s_sdr, self.s_nodes):
            stats.add(s)
        lay.addWidget(stats)

        self.attention, al = card()
        al.addWidget(label("NEEDS ATTENTION", "section", 9.5))
        self.attention_rows = QVBoxLayout()
        al.addLayout(self.attention_rows)
        lay.addWidget(self.attention)

        wifi, wl = card()
        wl.addWidget(label("WI-FI ADAPTERS", "section", 9.5))
        self.wifi = table(("Adapter", "Interface", "Bands", "Chipset", "USB", "Deep scan", "State"))
        self.wifi_hint = EmptyHint(self.wifi, "No Wi-Fi adapter yet. Plug one in: it is found within a few seconds and used at once.")
        self.wifi.setMinimumHeight(110)
        fit_columns(self.wifi, (0, 6, 2, 1, 5, 3, 4))
        wl.addWidget(self.wifi)
        help_text = ("Windows location access may be required to scan Wi-Fi. Deep scan is available on Linux."
                     if WINDOWS else "Deep scan needs an adapter that can listen (monitor mode) and is not your only "
                     "one: it hears deauth floods, evil twins and Flock probes.")
        wl.addWidget(label(help_text, "help", 9, wrap=True))
        lay.addWidget(wifi)

        row = QHBoxLayout()
        self.radio_row = row
        gps, gl = card()
        gl.addWidget(label("GPS", "section", 9.5))
        self.gps = label("", None, 10.5, wrap=True)
        self.gps_ports = label("", "muted", 9.5, wrap=True)
        gl.addWidget(self.gps)
        gl.addWidget(self.gps_ports)
        gl.addStretch(1)
        row.addWidget(gps, 1)
        radios, rl = card()
        rl.addWidget(label("BLUETOOTH, AIRCRAFT AND LORA RADIOS", "section", 9.5, wrap=True))   # two lines on a 480 px screen
        self.bt = label("", None, 10, wrap=True)
        self.sdr = label("", None, 10, wrap=True)
        rl.addWidget(self.bt)
        rl.addWidget(self.sdr)
        self.lora = label("", None, 10, wrap=True)
        rl.addWidget(self.lora)
        rl.addStretch(1)
        row.addWidget(radios, 1)
        lay.addLayout(row)

        boards, bl = card(QHBoxLayout)
        text = QVBoxLayout()
        text.addWidget(label("ESP32 BOARDS", "section", 9.5))
        self.boards = label("", None, 10, wrap=True)
        text.addWidget(self.boards)
        bl.addLayout(text, 1)
        bl.addWidget(button("Open Nodes", None, lambda: self.window().open_page("Nodes")))
        lay.addWidget(boards)
        lay.addStretch(1)
        self._shown = None

    def set_shape(self, shape):
        super().set_shape(shape)
        stack(self.radio_row, shape == "narrow")

    def _attention(self, items):
        key = [(i["usb_id"], i.get("why"), i.get("package")) for i in items]
        if key == self._shown:
            return
        self._shown = key
        while self.attention_rows.count():
            w = self.attention_rows.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        for item in items:
            name, words = hardware.stall_words(item)
            w = QWidget()
            h = QHBoxLayout(w)
            h.setContentsMargins(0, 0, 0, 0)
            t = QVBoxLayout()
            t.addWidget(label(name, None, 10.5, QFont.Weight.DemiBold))
            t.addWidget(label("%s  (USB %s)" % (words, item["usb_id"]), "muted", 9.5, wrap=True))
            h.addLayout(t, 1)
            command = fix_command(item)
            if command:
                h.addWidget(label(command, None, 9.5))
                h.addWidget(button("Copy", None, lambda _=False, c=command: self._copy(c)))
            self.attention_rows.addWidget(w)
        self.attention.setVisible(bool(items))

    def _copy(self, text):
        QApplication.clipboard().setText(text)
        self.window().toast("Copied. Paste it in a terminal, then replug the adapter.")

    def refresh(self):
        ctl, hw = self.ctl, self.ctl.hw
        adapters = hw.adapters
        running = {r.get("interface"): r for r in (ctl.drive.radio_status() if ctl.wardriving else [])}
        bands = sorted({b for a in adapters for b in a["bands"]}, key=["2.4", "5", "6"].index)
        self.s_wifi.set(str(len(adapters)), bands_text(bands) if adapters else "None found")
        self.wifi.setRowCount(len(adapters))
        with filling(self.wifi):
            for i, a in enumerate(adapters):
                r = running.get(a["interface"])
                if r and r.get("error"):
                    state, color = r["error"], theme.AMBER
                elif r:
                    state, color = "Scanning · %s sweeps" % r.get("sweeps", 0), theme.GREEN
                else:
                    state, color = "Ready", theme.MUTED
                deep = "Yes" if a["monitor"] and len(adapters) > 1 else ("Can listen" if a["monitor"] else "No")
                self.wifi.setItem(i, 0, cell(a.get("label", ""), theme.TEXT))
                self.wifi.setItem(i, 1, cell(a["interface"], mono=True))
                note = six_ghz_note(a, bool(self.ctl.cfg.get("country_set")))
                if note:
                    band_cell = cell(bands_text(a["bands"]) + "  ·  " + note[0], theme.AMBER)
                    band_cell.setToolTip(note[1])
                else:
                    band_cell = cell(bands_text(a["bands"]), theme.BAND_COLORS.get(a["bands"][-1]) if a["bands"] else None)
                self.wifi.setItem(i, 2, band_cell)
                self.wifi.setItem(i, 3, cell(a.get("chipset") or a.get("driver", "")))
                usb = a.get("usb_id") or "built-in"
                self.wifi.setItem(i, 4, cell(usb, mono=True))
                self.wifi.setItem(i, 5, cell(deep, theme.GREEN if deep == "Yes" else None))
                self.wifi.setItem(i, 6, cell(state, color))
        self._attention(hw.stalled)

        fix = ctl.gps_fix()
        from .rtkgps import description
        likely = [g for g in hw.gps_ports if g.get("likely")]
        if fix.get("valid"):
            state = {4: "RTK fixed", 5: "RTK float", 2: "DGNSS"}.get(fix.get("quality"), "Fix")
            self.s_gps.set(state, "%s satellites" % fix.get("satellites", "?"))
        else:
            self.s_gps.set("No fix", "%d receiver%s" % (len(likely), "" if len(likely) == 1 else "s"))
        self.gps.setText(description(fix))
        self.gps_ports.setText(gps_ports_words(likely, ctl.gps, fix.get("valid")))

        bt = hw.bluetooth
        self.s_bt.set(str(len(bt)), "radio" if len(bt) == 1 else "radios" if bt else "None found")
        missing_bt = ("Bluetooth: turn on Bluetooth in Windows Settings." if WINDOWS else
                      "Bluetooth: none found. Is it switched on? sudo systemctl enable --now bluetooth")
        self.bt.setText("Bluetooth: " + ", ".join("%s (%s)" % (b["label"], b["name"]) for b in bt) if bt else missing_bt)
        sdr = hw.sdr
        self.s_sdr.set(str(len(sdr)), "RTL-SDR" if sdr else "None found")
        self.sdr.setText("Aircraft radio: " + aircraft_radio_words(sdr, hw.decoder, WINDOWS and not ctl.demo))
        hub = getattr(ctl, "lora", None)
        st = hub.status() if hub is not None else None
        if st is None:
            words = "not available."
        elif not st["enabled"]:
            words = "off. Press Listen on the LoRa page to use one."
        elif st["radios"]:
            words = "; ".join("%s (%s) on %s%s" % (r["label"], r["network"], r["port"],
                                                  ", " + r["settings"] if r["settings"] else "") for r in st["radios"])
            words += ". %d node%s heard, shown on LoRa." % (st["live"], "" if st["live"] == 1 else "s")
        elif st["sticks"]:
            words = "%s plugged in. It runs through meshtasticd: set it up on LoRa › Radio." % st["sticks"][0]["label"]
        elif WINDOWS and not ctl.demo:
            words = "Configure a Meshtastic network connection on the LoRa page. USB LoRa discovery uses Linux."
        else:
            words = "none. Plug in a Meshtastic or MeshCore radio, or a USB LoRa stick, for the LoRa page."
        self.lora.setText("LoRa: " + words)

        nodes = ctl.nodes
        known = nodes.known() if nodes is not None else []
        found = nodes.found() if nodes is not None else []
        live = [n for n in known if n["connected"]]
        self.s_nodes.set(str(len(live)), "of %d added" % len(known) if known else "None added")
        parts = []
        if found:
            parts.append("%d new node%s to add." % (len(found), "" if len(found) == 1 else "s"))
        bare = [t for t in ctl.flash_targets() if t["node"] is None]
        if bare:
            parts.append("%d board%s without node firmware: flash %s on Nodes." % (
                len(bare), "" if len(bare) == 1 else "s", "it" if len(bare) == 1 else "them"))
        if live:
            parts.append("Scanning beside your adapters: " + ", ".join(n["name"] for n in live) + ".")
        self.boards.setText(" ".join(parts) or "No ESP32 boards. Plug in an ESP32-C5, C3, C6 or S3 board to add "
                                                "it as a node.")


class NodesPage(Page):
    title = "Nodes"

    def __init__(self, ctl, parent=None):
        super().__init__(ctl, parent)
        lay = scroll_body(self)
        self.scroll_area = self.findChild(QScrollArea)
        lay.addWidget(label("ESP32-C5, C3, C6 and S3 boards scan beside your adapters and share the channels with "
                            "them. Up to %d on USB, and up to %d wireless through one hub node, %d in all."
                            % (config.MAX_NODES, config.MAX_WIRELESS, config.MAX_TOTAL), "help", 9.5, wrap=True))
        top = QHBoxLayout()
        self.top_row = top
        listing, ll = card()
        ll.addWidget(label("YOUR NODES", "section", 9.5))
        self.table = table(("Node", "Board", "Link", "Firmware", "State", "Channels", "Found"), stretch=0)
        self.table.setMinimumHeight(220)
        fit_columns(self.table, (0, 4, 2, 6, 1, 3, 5))
        self.table.itemSelectionChanged.connect(self._picked)
        ll.addWidget(self.table, 1)
        self.note = label("", "muted", 9, wrap=True)
        ll.addWidget(self.note)
        top.addWidget(listing, 3)

        detail, dl = card(QGridLayout, spacing=8)
        detail.setMinimumWidth(340)
        self.detail = detail
        dl.setColumnStretch(1, 1)
        self.d_title = label("Pick a node", None, 13, QFont.Weight.Bold)
        self.d_facts = label("", "muted", 9, wrap=True)
        dl.addWidget(self.d_title, 0, 0, 1, 3)
        dl.addWidget(self.d_facts, 1, 0, 1, 3)
        self.b_add = button("Add this node", "primary", self._add)
        dl.addWidget(self.b_add, 2, 0, 1, 3)
        dl.addWidget(label("Name", None, 10), 3, 0)
        self.name = QLineEdit()
        self.name.setMaxLength(config.NODE_NAME_MAX)
        self.name.editingFinished.connect(self._rename)
        dl.addWidget(self.name, 3, 1, 1, 2)
        self.ble = QCheckBox("Bluetooth too (halves its Wi-Fi time)")
        self.ble.toggled.connect(self._ble)
        dl.addWidget(self.ble, 4, 0, 1, 3)
        dl.addWidget(label("Its light", None, 10), 5, 0)
        self.light = QComboBox()
        self.light.activated.connect(self._light)
        dl.addWidget(self.light, 5, 1)
        self.b_ident = button("Identify", None, self._identify)
        dl.addWidget(self.b_ident, 5, 2)
        self.hub = QCheckBox("Hub for wireless nodes (it then does not scan)")
        self.hub.toggled.connect(self._hub)
        dl.addWidget(self.hub, 6, 0, 1, 3)
        # The hub's own radio address: a C5 Wardriver node set to talk to one Core only is given this one.
        self.hub_address = label("", "muted", 9.5)
        self.hub_address.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.hub_address.setToolTip("The hub's radio address. On a C5 Wardriver node with firmware 2.4 or later, "
                                    "enter it as the Core MAC to bind that node to this hub.")
        self.b_copy = button("Copy", None, self._copy_address)
        dl.addWidget(self.hub_address, 7, 0, 1, 2)
        dl.addWidget(self.b_copy, 7, 2)
        self.b_update = button("Update", None, self._update)
        self.b_remove = button("Remove", "danger", self._remove)
        dl.addWidget(self.b_update, 8, 0, 1, 2)
        dl.addWidget(self.b_remove, 8, 2)
        dl.setRowStretch(9, 1)
        top.addWidget(detail, 2)
        lay.addLayout(top)

        self.node_modes = NodeModeSection(self)
        lay.addWidget(self.node_modes)

        pairing, pl = card()
        head = QHBoxLayout()
        head.addWidget(label("ADD A WIRELESS NODE", "section", 9.5))
        head.addStretch(1)
        self.b_pair = button("Open pairing", "primary", self._pair)
        head.addWidget(self.b_pair)
        pl.addLayout(head)
        self.pair_words = label("", None, 10, wrap=True)
        pl.addWidget(self.pair_words)
        self.joins = table(("New wireless node", "Board", ""))
        self.joins_hint = EmptyHint(self.joins, "Press Open pairing, then switch on the new node near the hub.")
        self.joins.setMaximumHeight(120)
        self.joins.cellDoubleClicked.connect(lambda row, _c: self._admit(row))
        pl.addWidget(self.joins)
        lay.addWidget(pairing)

        flash, fl = card()
        fl.addWidget(label("FLASH A BOARD", "section", 9.5))
        fl.addWidget(label("Puts the Quartermaster node firmware %s on an ESP32-C5, C3, C6 or S3 board over USB. A "
                           "first install erases the board; an update keeps its settings. It takes about a minute."
                           % (bundled_firmware() or ""), "help", 9, wrap=True))
        steps = QGridLayout()
        steps.setHorizontalSpacing(12)
        steps.setVerticalSpacing(6)
        steps.setColumnStretch(1, 1)
        steps.addWidget(label("1", "stepNumber", 13, QFont.Weight.Bold), 0, 0)
        steps.addWidget(label("Pick the board you plugged in", None, 10.5, QFont.Weight.DemiBold), 0, 1)
        self.targets = table(("Board", "Port", "Now", ""))
        self.targets.setMaximumHeight(140)
        self.targets.itemSelectionChanged.connect(self._target_picked)
        steps.addWidget(self.targets, 1, 1)
        steps.addWidget(label("2", "stepNumber", 13, QFont.Weight.Bold), 2, 0)
        steps.addWidget(label("Say which ESP32 board it is", None, 10.5, QFont.Weight.DemiBold), 2, 1)
        self.board = QComboBox()
        self.board.addItem("Choose your board…", None)
        for i, (name, chip, _light, _boot) in enumerate(FLASH_BOARDS):
            self.board.addItem("%s   (%s)" % (name, CHIP_LABELS[chip]), i)
        self.board.currentIndexChanged.connect(self._board_picked)
        steps.addWidget(self.board, 3, 1)
        self.board_help = label("", "help", 9, wrap=True)
        steps.addWidget(self.board_help, 4, 1)
        steps.addWidget(label("3", "stepNumber", 13, QFont.Weight.Bold), 5, 0)
        row = QHBoxLayout()
        self.b_flash = button("Flash", "primary", self._flash_selected)
        self.b_flash.setMinimumWidth(160)
        row.addWidget(self.b_flash)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(8)
        self.progress.hide()
        row.addWidget(self.progress, 1)
        self.flash_words = label("", "muted", 9.5, wrap=True)
        row.addWidget(self.flash_words, 2)
        steps.addLayout(row, 5, 1)
        fl.addLayout(steps)
        self.boot = label("If a board does not show up or does not answer: " + "  ·  ".join(BOOT_HELP), "help", 9,
                          wrap=True)
        fl.addWidget(self.boot)
        self._picked_boards, self._pending_lights, self._target_path = {}, {}, None
        lay.addWidget(flash)
        lay.addStretch(1)
        self.rows, self.selected, self._targets, self._joins = [], None, [], []
        self._loading = False

    # Asking first
    def set_shape(self, shape):
        """Portrait: the node's details under the list instead of beside it."""
        super().set_shape(shape)
        narrow = shape == "narrow"
        stack(self.top_row, narrow)
        self.node_modes.set_narrow(narrow)
        self.detail.setMinimumWidth(0 if narrow else 340)

    def confirm(self, title, text, yes):
        """Ask before a step that erases or removes. Tests replace it."""
        box = QMessageBox(QMessageBox.Icon.Question, title, text, parent=self)
        ok = box.addButton(yes, QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        from . import popups
        popups.run(box)
        return box.clickedButton() is ok

    def show_node_modes(self):
        """Scroll to the two 6 GHz node modes, once the page has its height."""
        for ms in (0, 120):
            QTimer.singleShot(ms, self, lambda: self.scroll_area.ensureWidgetVisible(self.node_modes, 0, 0))

    def _toast(self, text, color=theme.GOLD):
        window = self.window()
        if hasattr(window, "toast"):
            window.toast(text, color)

    # The list
    def _node(self):
        if self.selected is None or self.ctl.nodes is None:
            return None
        try:
            return self.ctl.nodes.node(self.selected)
        except KeyError:
            return None

    def _picked(self):
        row = self.table.currentRow()
        if 0 <= row < len(self.rows):
            self.selected = self.rows[row]["id"]
            self._detail()

    def _detail(self):
        node = self._node()
        self._loading = True
        has = node is not None
        for w in (self.name, self.ble, self.light, self.b_ident, self.hub, self.b_update, self.b_remove):
            w.setEnabled(has and node["configured"])
        self.b_add.setVisible(has and not node["configured"])
        address = radio_address(node) if has and node["hub"] else ""
        self.hub_address.setText("Hub address  %s" % address if address else "")
        self.hub_address.setVisible(bool(address))
        self.b_copy.setVisible(bool(address))
        if not has:
            self.d_title.setText("Pick a node")
            self.d_facts.setText("New boards plugged in show here by themselves.")
            self._loading = False
            return
        air = node["wireless"] and not node["port"]
        self.d_title.setText(node["name"] if node["configured"] else "New: " + default_name(node))
        if node["firmware"]:
            kind = ("wireless via %s" % node["via"][-4:].upper() if node.get("via") else "wireless") if air else \
                "hub" if node["hub"] else "%s, %d MB flash, on %s" % (node["chip"], node["flash_mb"] or 0,
                                                                     node["port"])
            facts = "%s  ·  firmware %s  ·  %s" % (board_name(node), node["firmware"], kind)
        else:
            facts = "Not heard since the app started"
        if foreign(node):
            facts += "\nIt reports Wi-Fi networks, and of Bluetooth at most addresses: no names or services, so " \
                     "no Bluetooth alerts come from it, but for an address in My alerts. Its link is not encrypted."
        if node["error"]:
            facts += "\n" + node["error"]
        self.d_facts.setText(facts)
        if not self.name.hasFocus():
            self.name.setText(node["name"])
        self.ble.setChecked(node["ble"])
        self.ble.setVisible(not node["hub"])
        lights = [] if foreign(node) else lights_of(node)
        self.light.clear()
        for value, text in lights:
            self.light.addItem(text, value)
        index = next((i for i, (value, _) in enumerate(lights) if value == node["led"]), -1)
        if index < 0 and lights:
            self.light.insertItem(0, "Not set", "")
            index = 0
        self.light.setCurrentIndex(index)
        self.light.setEnabled(bool(lights) and node["configured"])
        self.b_ident.setEnabled(bool(lights) and node["configured"])
        can_hub = not node["wireless"] and (node["hub"] or "espnow" in node["capabilities"])
        self.hub.setVisible(can_hub)
        self.hub.setChecked(node["hub"])
        update = old_firmware(node) and not air and node["connected"]
        self.b_update.setVisible(update)
        self.b_update.setText("Update to %s" % bundled_firmware())
        self.b_update.setToolTip("Update this node's firmware from %s to %s" % (node["firmware"], bundled_firmware()))
        self._loading = False

    def _fill(self):
        nodes = self.ctl.nodes
        if nodes is None:
            self.rows = []
            self.table.setRowCount(0)
            self.note.setText("Nodes need python3-serial. Run ./install.sh again.")
            return
        self.rows = nodes.found() + nodes.known()
        self.table.setRowCount(len(self.rows))
        with filling(self.table):
            for i, n in enumerate(self.rows):
                word, tone = node_state(n) if n["configured"] else ("New", "warn")
                link = "hub" if n["hub"] else ("wireless %s dBm" % n["link_rssi"] if n["link_rssi"] is not None
                                               else "wireless") if n["wireless"] else "USB"
                self.table.setItem(i, 0, cell(n["name"] if n["configured"] else default_name(n),
                                              theme.GOLD if not n["configured"] else theme.TEXT))
                self.table.setItem(i, 1, cell(board_name(n) if n["board"] else ""))
                self.table.setItem(i, 2, cell(link))
                self.table.setItem(i, 3, cell(n["firmware"] or "", theme.AMBER if old_firmware(n) else None, mono=True))
                self.table.setItem(i, 4, cell(word, TONE[tone]))
                channels = [str(c) for c in n["plan_channels"]]
                shown = cell(" ".join(channels[:3]) + (" +%d" % (len(channels) - 3) if len(channels) > 3 else ""), mono=True)
                shown.setToolTip("Channels: " + ", ".join(channels) if channels else "No channels yet")
                self.table.setItem(i, 5, shown)
                self.table.setItem(i, 6, cell("{:,}".format(n["networks"]) if n["networks"] else ""))
                if n["id"] == self.selected and self.table.currentRow() != i:
                    self.table.blockSignals(True)
                    self.table.selectRow(i)
                    self.table.blockSignals(False)
        if self.selected is None and self.rows:
            self.selected = self.rows[0]["id"]
            self.table.selectRow(0)
        self.note.setText(nodes.error or ("" if self.rows else "No nodes yet. Plug in an ESP32 board that runs the "
                                                               "node firmware, or flash one below."))

    # Node actions
    def _add(self):
        node = self._node()
        if node is None:
            return
        try:
            self.ctl.nodes.add(node["id"], default_name(node))
        except ValueError as exc:
            return self._toast(str(exc), theme.AMBER)
        self._apply_light(node)
        self._toast("%s added. It scans in the next wardrive or Recon." % default_name(node))
        self.refresh()

    def _rename(self):
        node = self._node()
        if node is None or not node["configured"] or self._loading:
            return
        text = " ".join(self.name.text().split())
        if text and text != node["name"]:
            self.ctl.nodes.rename(node["id"], text)
            self.refresh()

    def _ble(self, on):
        node = self._node()
        if node is not None and not self._loading:
            self.ctl.nodes.set_ble(node["id"], on)

    def _light(self, index):
        node = self._node()
        value = self.light.itemData(index)
        if node is None or not value:
            return
        if value == "gpio,28" and not self.confirm("Use G28 as its light?", "Only on a Stamp-C5. Its BOOT button "
                                                   "then stops working, so holding it cannot pair it again.",
                                                   "Use G28"):
            return self._detail()
        try:
            self.ctl.nodes.set_led(node["id"], value)
        except ValueError as exc:
            self._toast(str(exc), theme.AMBER)

    def _identify(self):
        node = self._node()
        if node is None:
            return
        if not node["led"] or node["led"] == "none":
            return self._toast("Pick its light first", theme.AMBER)
        if self.ctl.nodes.identify(node["id"]):
            self._toast("Its light blinks for 5 seconds")
        else:
            self._toast("It is not plugged in or heard right now", theme.AMBER)

    def _copy_address(self):
        node = self._node()
        address = radio_address(node) if node is not None else ""
        if address:
            QApplication.clipboard().setText(address)
            self._toast("Hub address copied")

    def _hub(self, on):
        node = self._node()
        if node is None or self._loading or node["hub"] == on:
            return
        stranded = 0 if node["hub"] else self.ctl.nodes.stranded(node["id"])
        waiting = self.ctl.nodes.wireless() if node["hub"] else 0
        if stranded and not self.confirm("Move the hub here?", "Your %d wireless nodes must be paired again: hold "
                                         "BOOT on each for 2 seconds." % stranded, "Move the hub"):
            return self._detail()
        if waiting and not self.confirm("Stop the hub?", "Your %d wireless nodes stop until a node is the hub again."
                                        % waiting, "Stop the hub"):
            return self._detail()
        try:
            self.ctl.nodes.set_hub(node["id"], on)
        except ValueError as exc:
            self._toast(str(exc), theme.AMBER)
        else:
            self._toast("It is the hub now. It does not scan." if on else "It scans again")
        self.refresh()

    def _remove(self):
        node = self._node()
        if node is None:
            return
        words = ("The hub forgets %s. Hold BOOT on it for 2 seconds to pair it again." if node["wireless"] else
                 "%s is no longer used. Select it here to add it back.") % node["name"]
        if not self.confirm("Remove this node?", words, "Remove"):
            return
        self.ctl.nodes.remove(node["id"])
        self.selected = None
        self._toast("%s removed" % node["name"])
        self.refresh()

    def _update(self):
        node = self._node()
        target = next((t for t in self.ctl.flash_targets() if t["node"] == (node or {}).get("id")), None)
        if target is None:
            return self._toast("Plug it in first", theme.AMBER)
        self._start_flash(target, "update")

    # Pairing
    def _pair(self):
        nodes = self.ctl.nodes
        hub = nodes.hub() if nodes is not None else None
        if hub is None:
            return self._toast("Make one USB node the hub first", theme.AMBER)
        if hub["pairing"]:
            nodes.pair(0)
        elif not nodes.pair():
            self._toast("The hub is not ready yet", theme.AMBER)
        self.refresh()

    def _admit(self, row):
        if not 0 <= row < len(self._joins):
            return
        join = self._joins[row]
        try:
            sent = self.ctl.nodes.admit(join["id"], default_name(join))
        except ValueError as exc:
            return self._toast(str(exc), theme.AMBER)
        if not sent:
            return self._toast("The hub is not ready yet", theme.AMBER)
        self._toast("Adding %s…" % default_name(join))
        self.refresh()

    def _pairing(self):
        nodes = self.ctl.nodes
        hub = nodes.hub() if nodes is not None else None
        if hub is None:
            self.pair_words.setText("Make one node on USB the hub (pick it above, then Hub for wireless nodes). "
                                    "Wireless nodes then join it by radio, up to %d." % config.MAX_WIRELESS)
            self.b_pair.setEnabled(False)
            self._joins = []
        elif not hub["ready"]:
            self.pair_words.setText("Waiting for the hub %s to answer. %s" % (hub["name"], hub["error"] or ""))
            self.b_pair.setEnabled(False)
            self._joins = []
        else:
            left = hub["pairing"]
            self.b_pair.setEnabled(True)
            self.b_pair.setText("Close pairing" if left else "Open pairing")
            self.pair_words.setText("Pairing is open for %d:%02d. Hold BOOT on the new node for 2 seconds, then "
                                    "double-click it below." % divmod(left, 60) if left else
                                    "The hub %s hears %d wireless node%s. Open pairing to add another." % (
                                        hub["name"], hub["nodes"], "" if hub["nodes"] == 1 else "s"))
            self._joins = nodes.joining() if left else []
        self.joins.setRowCount(len(self._joins))
        for i, j in enumerate(self._joins):
            self.joins.setItem(i, 0, cell(default_name(j), theme.GOLD))
            self.joins.setItem(i, 1, cell(board_name(j)))
            self.joins.setItem(i, 2, cell("Adding…" if j.get("adding") else "Double-click to add"))

    # Flashing
    def _target(self):
        row = self.targets.currentRow()
        if 0 <= row < len(self._targets):
            return self._targets[row]
        return self._targets[0] if len(self._targets) == 1 else None

    def _board(self):
        index = self.board.currentData()
        return FLASH_BOARDS[index] if index is not None else None

    def _target_picked(self):
        """A board picked in step 1: step 2 shows the board it was told it is, or what a known node is."""
        target = self._target()
        path = target["path"] if target else None
        if path == self._target_path:
            return
        self._target_path = path
        choice = self._picked_boards.get(path) if path else None
        if choice is None and target is not None and target["node"] is not None:
            try:
                choice = board_choices_for(self.ctl.nodes.node(target["node"]))
            except KeyError:
                choice = None
        self.board.blockSignals(True)
        self.board.setCurrentIndex(0 if choice is None else choice + 1)
        self.board.blockSignals(False)
        self._board_picked()

    def _board_picked(self, *_):
        board = self._board()
        if self._target_path and board is not None:
            self._picked_boards[self._target_path] = self.board.currentData()
        self.board_help.setText("If it does not answer, put it in download mode: %s" % board[3] if board else
                                "The firmware is made for each chip, so pick the board first. Flashing stops "
                                "before writing anything if the board turns out to be another chip.")
        self._flash_state()

    def _flash_selected(self):
        target = self._target()
        if target is None:
            return self._toast("Pick the board in step 1 first", theme.AMBER)
        board = self._board()
        if board is None:
            return self._toast("Say which ESP32 board it is in step 2 first", theme.AMBER)
        self._start_flash(target, target["mode"], board)

    def _start_flash(self, target, mode, board=None):
        name = board[0] if board else target["title"]
        if mode == "first" and not self.confirm("Install the node firmware?", "This erases the %s on %s and makes "
                                                "it a Quartermaster Node. It takes about a minute. Do not unplug it."
                                                % (name, target["path"].rsplit("/", 1)[-1]), "Install"):
            return
        job = self.ctl.flash(target, mode, chip=board[1] if board else None)
        if isinstance(job, str):
            return self._toast(job, theme.AMBER)
        if board is not None and board[2]:
            self._pending_lights[os.path.realpath(target["path"])] = board[2]
        self.refresh()

    def _apply_light(self, node):
        """The status light of the board picked when it was flashed, once it is a node of yours."""
        led = self._pending_lights.pop(os.path.realpath(node.get("port") or "/nonexistent"), None)
        if led:
            try:
                self.ctl.nodes.set_led(node["id"], led)
            except (ValueError, KeyError):
                pass

    def _flash_state(self):
        job = self.ctl.flash_job
        blocked = self.ctl.flash_blocked()
        busy = self.ctl.flashing()
        self.b_flash.setEnabled(not blocked and not busy and self._target() is not None and
                                self._board() is not None)
        if job is None:
            self.progress.hide()
            self.flash_words.setText(blocked + ". Flashing restarts the board." if blocked else
                                     "" if self._targets else "No board found. Plug in an ESP32 board.")
            return
        self.progress.setVisible(job.state in ("starting", "writing"))
        self.progress.setRange(0, 1000)
        self.progress.setValue(int(job.fraction * 1000))
        if job.state == "writing":
            words, color = "Writing %s: %d %%. Do not unplug it." % (job.target["title"], job.fraction * 100), \
                theme.GOLD
        elif job.state == "starting":
            words, color = ("Waiting for the port…" if job.waiting else "Getting %s ready…" % job.target["title"]), \
                theme.MUTED
        elif job.state == "done":
            words, color = "Done. %s starts again as a node by itself.%s" % (
                job.target["title"], "" if job.target["configured"] else " Add it above."), theme.GREEN
            if job.target["configured"] and job.target["node"]:
                try:
                    self._apply_light(self.ctl.nodes.node(job.target["node"]))
                except KeyError:
                    pass
        else:
            words, color = "It did not work: %s" % job.error, theme.RED
        self.flash_words.setText(words)
        self.flash_words.setStyleSheet("color: %s;" % color)
        self.boot.setStyleSheet("color: %s;" % (theme.AMBER if job.needs_boot else theme.MUTED))

    def _fill_targets(self):
        self._targets = self.ctl.flash_targets() if self.ctl.nodes is not None else []
        self.targets.setRowCount(len(self._targets))
        for i, t in enumerate(self._targets):
            self.targets.setItem(i, 0, cell(t["title"], theme.TEXT))
            self.targets.setItem(i, 1, cell(t["path"].rsplit("/", 1)[-1], mono=True))
            self.targets.setItem(i, 2, cell(t["detail"], theme.AMBER if "can update" in t["detail"] or
                                            "No node" in t["detail"] else theme.MUTED))
            self.targets.setItem(i, 3, cell("First install" if t["mode"] == "first" else "Update"))
        if self.targets.currentRow() < 0 and len(self._targets) == 1:
            self.targets.selectRow(0)
        self._target_picked()

    def refresh(self):
        self._fill()
        self._detail()
        self._pairing()
        self._fill_targets()
        self._flash_state()
        self.node_modes.refresh()

