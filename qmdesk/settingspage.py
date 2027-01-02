"""Settings: built from Quartermaster's own settings list, so the sections, settings, choices and defaults are those
of the release the engine comes from."""

import time

from PySide6.QtCore import QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QFont
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QGridLayout, QHBoxLayout, QLineEdit,
                               QListWidget, QScrollArea, QSizePolicy, QToolButton, QVBoxLayout, QWidget)

from quartermaster import config, drive_watch, hardware, radio_helper, recon, tones

from . import WINDOWS, __version__, display, enginefit, popups, sensors, theme, wids
from .battery import LAST_STOP_AT
from .deskwatch import NEW_TYPES
from .mapsettings import MapsCard
from .themepicker import AppearanceCard
from .widgets import Page, Reflow, Regrid, button, card, ease, label

enginefit.apply()   # the desktop app's own alert kinds are in drive_watch.TYPES before anything reads them

UNITS = (("auto", "Automatic"), ("metric", "Kilometres"), ("imperial", "Miles"))
SIDEBAR = (("auto", "Automatic"), ("wide", "Wide"), ("narrow", "Compact"), ("icons", "Icons only"))
ROTATION = (("system", "Leave it to the system"), ("auto", "Automatic (sensor)")) + tuple(
    (str(a), "%s  %d°" % (display.NAMES[a], a)) for a in display.ANGLES)

# CardputerZero only: the Cap LoRa-1262 and the power of the Cap and Grove port.
DEVICE_ONLY = {"lora", "gps_power"}
WINDOWS_UNAVAILABLE = {"wifi_adapters", "power_guard"}
LOCKED_WHILE_SCANNING = {key for section, entries in config.SECTIONS
                         if section in ("SCANNING", "DEEP SCAN", "LOGGING", "GPS")
                         for key, _, _, _ in entries} - {"ignore"}
DESKTOP_HELP = {"gps_source": "Auto finds a USB receiver or uses gpsd. Meshtastic uses the selected node's own GPS; "
                              "enable its GPS with a 5-second update interval.",
                "auto_upload": "Automatic sends finished logs whenever this computer is online.",
                "check_updates": "Checks GitHub for a newer desktop release.",
                "alert_place": "Where wardrive and Recon alerts appear on the Wardrive page."}
LISTS = {"ignore": ("Ignored networks", "Names or addresses that are shown but never logged.", config.MAX_IGNORED, 64),
         "drive_watch": ("My alerts", "Names, patterns or addresses that always alert.", config.MAX_WATCH,
                         config.WATCH_LENGTH),
         "drive_alert_skip": ("No alerts for", "Devices silenced from alerts. They are still logged.",
                              config.MAX_SKIP, config.SKIP_LENGTH)}


def same(a, b):
    """Setting values compare by kind too: False is not 0 and True is not 1."""
    return isinstance(a, bool) == isinstance(b, bool) and a == b


OTHER_PORT = "other-port"     # the GPS choice that asks for a device path


def choices_for(key, choices, gps_ports=(), source="auto", adapters=None):
    if key == "gps_source":
        if WINDOWS:
            choices = [(v, n) for v, n in choices if not str(v).startswith("/dev/")]
            choices.extend((p["path"], p["path"]) for p in gps_ports)
            choices.extend(("meshtastic:" + p["path"], "Meshtastic GPS (%s)" % p["path"]) for p in gps_ports)
            choices.extend(("lg290p:" + p["path"], "Quectel LG290P (%s)" % p["path"]) for p in gps_ports)
            if isinstance(source, str) and hardware.COM_PORT.fullmatch(source) and all(v != source for v, _ in choices):
                choices.append((source, source + " (disconnected)"))
            if config.gps_port(source) and all(v != source for v, _ in choices):
                choices.append((source, source + " (disconnected)"))
            return choices
        found = [(v, n) for v, n in choices if v != "/dev/ttyS0"]
        for port in gps_ports:
            path = port.get("path", "")
            if config.gps_port(path) and all(v != path for v, _ in found):
                found.append((path, "%s (%s)" % (port.get("label") or "Serial", path.rsplit("/", 1)[-1])))
            if config.gps_port(path) and all(v != "meshtastic:" + path for v, _ in found):
                found.append(("meshtastic:" + path, "Meshtastic GPS (%s)" % path.rsplit("/", 1)[-1]))
            if config.gps_port(path) and all(v != "lg290p:" + path for v, _ in found):
                found.append(("lg290p:" + path, "Quectel LG290P (%s)" % path.rsplit("/", 1)[-1]))
        if config.gps_port(source) and all(v != source for v, _ in found):
            found.append((source, source))
        found.append((OTHER_PORT, "Other port..."))
        return found
    if key == "deep_scan_adapter":
        try:
            usb = [a for a in (hardware.wifi_adapters() if adapters is None else adapters) if a.get("external")]
        except OSError:
            usb = []
        found = list(choices)
        for a in usb:
            if a.get("type") != "803":          # one that listens now has another name, and is listed as the saved one
                bands = "/".join(a.get("bands") or ())
                found.append((a["interface"], "%s (%s%s)" % (a["interface"], a.get("label") or "USB Wi-Fi",
                                                             ", %s GHz" % bands if bands else "")))
        if source not in (None, "", "auto") and all(v != source for v, _ in found):
            found.append((source, "%s (in monitor mode or unplugged)" % source))
        return found
    return choices


MAXIMUM = {"wifi_adapters": "all", "wifi_bands": "all", "wifi_pause": 0.0, "min_rssi": -100, "ble": True,
           "ble_random": True, "ble_interval": 0.5, "adsb": "auto", "deep_scan": True, "deep_scan_plan": "balanced",
           "deep_scan_all": "auto", "deep_scan_adapter": "auto", "direct_scan": True, "radio_tuning": True,
           "log_hidden": True, "power_guard": True}
DEFAULTS = {key: config.DEFAULTS[key] for key in MAXIMUM if key in config.DEFAULTS}
SHARED_USB = {"wifi_adapters": "all", "wifi_bands": "all", "wifi_pause": 0.0,
              "deep_scan": False, "direct_scan": True}      # every adapter scans, none of them only listens
if WINDOWS:
    for profile in (MAXIMUM, DEFAULTS):
        profile.update(deep_scan=False, direct_scan=False, radio_tuning=False, power_guard=False)
# Every kind Recon knows, and every Drive Alert, each with its own tone.
# Every detection, each with its sound: the desktop app's defaults, and what "Watch for everything" brings back.
# Kinds that are never switched on for you, not by the defaults and not by "Watch for everything": only by ticking
# them in Recon's or Drive Alerts' list. ADULT DEVICE is one (as in the Dragon Detector firmware's adult mode).
OPT_IN = ("adult",)
EVERYTHING = {"recon_categories": [c for c in recon.CATEGORIES if c not in OPT_IN],
              "drive_alert_types": [k for k in drive_watch.TYPES if k not in OPT_IN],
              "drive_alerts": True, "drive_alert_tones": True, "recon_sound": True}


def everything(cfg):
    """EVERYTHING, with a tone for every kind that was set to silent. An opt-in kind already ticked stays ticked."""
    sounds = dict(cfg.get("drive_alert_sounds") or {})
    for kind, tone in drive_watch.DEFAULT_TONES.items():
        if sounds.get(kind) in (None, "silent"):
            sounds[kind] = tone if tone != "silent" else "blip"
    kept_recon = set(cfg.get("recon_categories") or ()) & set(OPT_IN)
    kept_drive = set(cfg.get("drive_alert_types") or ()) & set(OPT_IN)
    return dict(EVERYTHING, drive_alert_sounds=sounds,
                recon_categories=[c for c in recon.CATEGORIES if c not in OPT_IN or c in kept_recon],
                drive_alert_types=[k for k in drive_watch.TYPES if k not in OPT_IN or k in kept_drive])


def with_new_kinds(cfg):
    """The desktop app's own alert kinds added to the ones chosen, each with its tone; nothing else changes."""
    chosen = list(cfg.get("drive_alert_types") or ())
    sounds = dict(cfg.get("drive_alert_sounds") or {})
    for kind in NEW_TYPES:
        if kind not in chosen:
            chosen.append(kind)
        if sounds.get(kind) in (None, "silent"):
            sounds[kind] = drive_watch.DEFAULT_TONES.get(kind, "blip")
    return {"drive_alert_types": [k for k in drive_watch.TYPES if k in chosen], "drive_alert_sounds": sounds}


# Scanning that never stops: what defaults version 4 puts back on an install that had changed it.
CONTINUOUS = ("wifi_adapters", "wifi_bands", "wifi_pause", "min_rssi", "ble", "ble_random", "ble_interval")


def upgrade(cfg, applied):
    """The desktop defaults an install has not had yet, as the settings to change. applied: the defaults version
    it last took (0 for a new install)."""
    if applied < 2:
        changes = dict(MAXIMUM)
        changes.update(everything(dict(cfg, **changes)))
    else:
        changes = {}
        if applied < 3:
            # Version 3 brought new Drive Alert kinds: they are added, and the kinds you chose stay as they are.
            changes.update(with_new_kinds(cfg))
        if applied < 4:
            # Version 4: Wi-Fi and Bluetooth scan without a pause on every adapter.
            changes.update({key: MAXIMUM[key] for key in CONTINUOUS})
    if applied < 5:
        changes.update(flock_everywhere(dict(cfg, **changes)))
    if applied < 7:
        changes.update(adult_off(dict(cfg, **changes)))
    if applied < 8:
        changes.update(shared_channels(dict(cfg, **changes)))
    return changes


def shared_channels(cfg):
    """Version 8: channels are shared out a slice at a time through the radio helper, which Direct scans turns on.
    The Shared USB coverage of before kept it off. Windows picks its own channels."""
    return {} if WINDOWS or cfg.get("direct_scan") else {"direct_scan": True}


def adult_off(cfg):
    """Version 7: ADULT DEVICE (the old 18+ kind, which version 6 had switched on) is off until you tick it, in a
    wardrive and in Recon, and its sound is the Oo la la unless you had picked another one. Every other kind you
    chose stays as it is."""
    from . import sounds
    from .adult import CATEGORY
    changes = {"drive_alert_types": [k for k in drive_watch.TYPES if k in (cfg.get("drive_alert_types") or ())
                                     and k != CATEGORY],
               "recon_categories": [c for c in recon.CATEGORIES if c in (cfg.get("recon_categories") or ())
                                    and c != CATEGORY]}
    tones_now = dict(cfg.get("drive_alert_sounds") or {})
    if tones_now.get(CATEGORY) == sounds.SCREAM:        # the old default; a sound left unset is the new one already
        tones_now[CATEGORY] = sounds.OOLALA
        changes["drive_alert_sounds"] = tones_now
    return changes


def flock_everywhere(cfg):
    """Version 5 (and 4 before it for the siren): Flock cameras are watched for every way there is, in a wardrive and
    in Recon, Deep scan listens for their probes when a spare adapter can, a Flock camera caws like a crow and an Axon
    body camera gets the siren. A sound turned off on purpose stays off."""
    from . import sounds
    types = list(cfg.get("drive_alert_types") or ())
    if "flock" not in types:
        types.insert(0, "flock")
    categories = list(cfg.get("recon_categories") or ())
    if "flock" not in categories:
        categories.insert(0, "flock")
    tones_now = dict(cfg.get("drive_alert_sounds") or {})
    if tones_now.get("flock") != "silent":
        tones_now["flock"] = sounds.CROW
    if tones_now.get("axon") != "silent":
        tones_now["axon"] = "siren"
    return {"drive_alert_types": types, "recon_categories": categories, "drive_alerts": True, "deep_scan": True,
            "drive_alert_sounds": tones_now}


def watching_everything(cfg):
    sounds = cfg.get("drive_alert_sounds") or {}
    return set(cfg.get("recon_categories") or ()) >= set(EVERYTHING["recon_categories"]) and \
        set(cfg.get("drive_alert_types") or ()) >= set(EVERYTHING["drive_alert_types"]) and \
        cfg.get("drive_alerts") is True and cfg.get("drive_alert_tones") is True and cfg.get("recon_sound") is True \
        and all(sounds.get(kind, "blip") != "silent" for kind in EVERYTHING["drive_alert_types"])


class ListEditor(QDialog):
    """Add and remove the entries of a list setting."""

    def __init__(self, title, help_text, items, limit, length, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumSize(460, 420)
        self.limit = limit
        lay = QVBoxLayout(self)
        lay.addWidget(label(help_text, "help", 9.5, wrap=True))
        self.list = QListWidget()
        self.list.addItems(list(items))
        lay.addWidget(self.list, 1)
        row = QHBoxLayout()
        self.entry = QLineEdit()
        self.entry.setMaxLength(length)
        self.entry.setPlaceholderText("Name or address")
        self.entry.returnPressed.connect(self._add)
        row.addWidget(self.entry, 1)
        row.addWidget(button("Add", None, self._add))
        row.addWidget(button("Remove", "danger", self._remove))
        lay.addLayout(row)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        lay.addWidget(box)

    def _add(self):
        text = self.entry.text().strip()
        if text and text not in self.items() and self.list.count() < self.limit:
            self.list.addItem(text)
        self.entry.clear()

    def _remove(self):
        for item in self.list.selectedItems():
            self.list.takeItem(self.list.row(item))

    def items(self):
        return [self.list.item(i).text() for i in range(self.list.count())]


class MyNetworksEditor(ListEditor):
    """Your own networks, each with the addresses of your access points, for the Spoofed network alert."""

    def __init__(self, items, parent=None):
        super().__init__("My networks", "Your own Wi-Fi networks, as Name = address, address. A network with your "
                         "name from any other address raises a Spoofed network alert. An address may be cut short "
                         "(AA:BB:CC:DD) to cover a mesh of one maker. Radios of the same router, a few numbers "
                         "apart, count as yours.", items, 16, 200, parent)
        self.entry.setPlaceholderText("HomeNet = AA:BB:CC:DD:EE:F0, AA:BB:CC:DD:EE:F1")
        here = button("Add the network I'm on", None, self._add_connected)
        self.layout().insertWidget(2, here)

    def _add(self):
        text = self.entry.text().strip()
        if text and wids.parse_my_network(text) is None:
            self.entry.setStyleSheet("color: %s;" % theme.RED)
            self.entry.setToolTip("Write it as Name = AA:BB:CC:DD:EE:FF")
            return
        self.entry.setStyleSheet("")
        super()._add()

    def _add_connected(self):
        found = wids.connected_networks()
        if not found:
            self.entry.setPlaceholderText("Not connected to Wi-Fi. Type it in instead.")
            return
        entries = self.items()
        for ssid, bssid in found:
            merged = False
            for i, entry in enumerate(entries):
                parsed = wids.parse_my_network(entry)
                if parsed and parsed[0] == ssid:
                    if bssid not in parsed[1]:
                        self.list.item(i).setText(entry + ", " + bssid)
                    merged = True
                    break
            if not merged and self.list.count() < self.limit:
                self.list.addItem(wids.my_network_entry(ssid, [bssid]))


class CheckEditor(QDialog):
    """Turn kinds on or off, with a tone each for Drive Alerts."""

    def __init__(self, title, kinds, chosen, parent=None, sounds=None, muted=None, player=None, volume="medium"):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumSize(560, 520)
        self.player, self.volume = player, volume
        lay = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner = QWidget()
        grid = QGridLayout(inner)
        grid.setColumnStretch(0, 1)
        self.checks, self.tones, self.tone_on = {}, {}, {}
        choices = tones.choices() if sounds is not None else ()
        for i, (kind, name) in enumerate(kinds):
            check = QCheckBox(name)
            check.setChecked(kind in chosen)
            self.checks[kind] = check
            grid.addWidget(check, i, 0)
            if sounds is not None:
                on = QCheckBox("Tone")
                on.setChecked(kind not in (muted or ()))
                self.tone_on[kind] = on
                grid.addWidget(on, i, 1)
                combo = QComboBox()
                for tone in choices:
                    combo.addItem(tones.name(tone), tone)
                now = sounds.get(kind, drive_watch.DEFAULT_TONES.get(kind, "blip"))
                if tones.valid_selection(now) and combo.findData(now) < 0:
                    combo.addItem(tones.name(now) + " (unavailable; uses Beep)", now)
                combo.setCurrentIndex(max(0, combo.findData(now if tones.valid_selection(now) else "blip")))
                combo.setMaxVisibleItems(min(20, len(choices)))
                self.tones[kind] = combo
                grid.addWidget(combo, i, 2)
                play = button("▶", None, lambda _=False, c=combo: self._preview(c.currentData()))
                play.setToolTip("Hear this tone")
                grid.addWidget(play, i, 3)
        scroll.setWidget(inner)
        lay.addWidget(scroll, 1)
        if sounds is not None:
            custom = QHBoxLayout()
            self.sound_folder = button("Open sound folder", None, self._sound_folder)
            self.sound_folder.setEnabled(tones.folder() is not None)
            custom.addWidget(self.sound_folder)
            custom.addWidget(button("Refresh sounds", None, self._refresh_sounds))
            custom.addStretch(1)
            lay.addLayout(custom)
            help_text = label("Add WAV files up to 4 MB. The first 6 seconds play. MP3 is available when ffmpeg is installed.", "muted")
            help_text.setWordWrap(True)
            lay.addWidget(help_text)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        lay.addWidget(box)

    def _preview(self, tone):
        if self.player is not None:
            self.player.play(tone, self.volume, preview=True)

    def _sound_folder(self):
        folder = tones.folder()
        if folder is not None:
            try:
                folder.mkdir(parents=True, exist_ok=True, mode=0o700)
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))
            except OSError:
                popups.tell(self, "Custom sounds", "The sound folder could not be opened.")

    def _refresh_sounds(self):
        choices = tones.choices()
        for combo in self.tones.values():
            selected = combo.currentData()
            combo.clear()
            for tone in choices:
                combo.addItem(tones.name(tone), tone)
            if tones.valid_selection(selected) and combo.findData(selected) < 0:
                combo.addItem(tones.name(selected) + " (unavailable; uses Beep)", selected)
            combo.setCurrentIndex(max(0, combo.findData(selected)))

    def chosen(self):
        return [k for k, c in self.checks.items() if c.isChecked()]


class SettingsPage(Page):
    title = "Settings"

    def __init__(self, ctl, parent=None):
        super().__init__(ctl, parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll = scroll
        outer.addWidget(scroll)
        body = QWidget()
        scroll.setWidget(body)
        lay = QVBoxLayout(body)
        lay.setContentsMargins(16, 14, 16, 24)
        lay.setSpacing(12)
        lock_words = ("Stop the wardrive to change scanning, logging and GPS settings." if WINDOWS else
                      "Stop the wardrive to change scanning, Deep scan, logging and GPS settings.")
        self.lock_note = label(lock_words, None, 9.5, wrap=True)
        self.lock_note.setStyleSheet("color: %s;" % theme.AMBER)
        lay.addWidget(self.lock_note)

        # Scan profiles: one click to the most thorough scanning the hardware can do.
        prof, pl = card(QGridLayout, spacing=10)
        pl.setColumnStretch(1, 1)
        pl.addWidget(label("SCAN PROFILE", "section", 9.5), 0, 0, 1, 3)
        pl.addWidget(label("Maximum coverage", None, 10.5, QFont.Weight.DemiBold), 1, 0)
        coverage = ("Scan on every Windows Wi-Fi adapter, keep weaker signals, and listen for Bluetooth LE."
                    if WINDOWS else "Every adapter on every band with no pause and no channel visited twice at once, the "
                    "weakest signals kept, Bluetooth checked twice a second, and Deep scan listening with one of "
                    "every three USB adapters. Nothing is filtered out.")
        pl.addWidget(label(coverage, "help", 9, wrap=True), 1, 1)
        self.b_max = button("Use Maximum coverage", "primary", lambda: self._profile(MAXIMUM))
        pl.addWidget(self.b_max, 1, 2)
        pl.addWidget(label("Quartermaster defaults", None, 10.5, QFont.Weight.DemiBold), 2, 0)
        pl.addWidget(label("The settings Quartermaster ships with: lighter on power and battery.", "help", 9,
                           wrap=True), 2, 1)
        pl.addWidget(button("Use defaults", None, lambda: self._profile(DEFAULTS)), 2, 2)
        pl.addWidget(label("Watch for everything", None, 10.5, QFont.Weight.DemiBold), 3, 0)
        kinds = ("Enable all Recon and Drive Alert categories that use Wi-Fi and Bluetooth LE observations."
                 if WINDOWS else "Recon and Drive Alerts look for every kind they know: Flock and other ALPR cameras, Axon "
                           "body cameras, Raven sensors, Ring cameras, drones, Meta glasses, card skimmers, AirTags, "
                           "Samsung, Google and Tile trackers, beacons, smart speakers, and hacker hardware "
                           "(WiFi Pineapple, Flipper Zero, Pwnagotchi, Biscuit and more), with deauth floods and evil "
                           "twins when Deep scan listens, networks that drop their security, spoofed copies of "
                           "your own networks, Karma access points, malformed network names and cars that follow "
                           "you. ADULT DEVICE stays off until you tick it in Recon's or Drive Alerts' list.")
        pl.addWidget(label(kinds, "help", 9, wrap=True), 3, 1)
        self.b_all = button("Watch for everything", "primary", self._everything)
        pl.addWidget(self.b_all, 3, 2)
        self.b_shared = None
        if not WINDOWS:
            pl.addWidget(label("Every adapter scans", None, 10.5, QFont.Weight.DemiBold), 12, 0)
            pl.addWidget(label("The most networks: as above, but no adapter is set aside to listen. Turns Deep scan "
                               "off, and with it deauth flood and evil twin alerts. Requires the updated radio "
                               "helper.", "help", 9, wrap=True), 12, 1)
            self.b_shared = button("Scan with all", "primary", lambda: self._profile(SHARED_USB))
            pl.addWidget(self.b_shared, 12, 2)
        # Which of the ways to hear a Flock camera can run here: each one that cannot is covered by the others.
        self.flock_ways = label("", "help", 9, wrap=True)
        self.flock_ways.setTextFormat(Qt.TextFormat.RichText)
        pl.addWidget(self.flock_ways, 9, 0, 1, 3)
        pl.addWidget(label("Keep the screen on", None, 10.5, QFont.Weight.DemiBold), 4, 0)
        awake_help = ("Ask Windows to keep the display on and prevent idle sleep while Quartermaster Desktop is open."
                      if WINDOWS else "While Quartermaster Desktop is open, no screensaver, no blank screen and no "
                      "sleep, so a drive is never cut short. Everything goes back to normal when you quit.")
        pl.addWidget(label(awake_help, "help", 9, wrap=True), 4, 1)
        self.awake_box = QCheckBox("On")
        self.awake_box.setChecked(ctl.prefs.get("keep_awake", True))
        self.awake_box.toggled.connect(self._keep_awake)
        pl.addWidget(self.awake_box, 4, 2)
        pl.addWidget(label("Distance units", None, 10.5, QFont.Weight.DemiBold), 5, 0)
        pl.addWidget(label("Distance and speed on the Wardrive page and the drive summary. Automatic uses miles "
                           "where the roads do (the Wi-Fi country, under Country).", "help", 9, wrap=True), 5, 1)
        self.units_box = QComboBox()
        for key, text in UNITS:
            self.units_box.addItem(text, key)
        units = ctl.prefs.get("units", "auto")
        self.units_box.setCurrentIndex([k for k, _t in UNITS].index(units) if units in dict(UNITS) else 0)
        self.units_box.currentIndexChanged.connect(
            lambda _i: self.ctl.prefs.set("units", self.units_box.currentData()))
        pl.addWidget(self.units_box, 5, 2)
        pl.addWidget(label("Side bar", None, 10.5, QFont.Weight.DemiBold), 6, 0)
        pl.addWidget(label("Wide shows big names, Compact smaller names beside the icons (under them on a portrait "
                           "screen), Icons only the most room. Automatic is compact under 1100 pixels wide. Drag the "
                           "side bar's right edge, Ctrl+B or the logo to switch at any time.", "help", 9, wrap=True),
                     6, 1)
        self.side_box = QComboBox()
        for key, text in SIDEBAR:
            self.side_box.addItem(text, key)
        choice = ctl.prefs.get("sidebar", "auto")
        self.side_box.setCurrentIndex([k for k, _t in SIDEBAR].index(choice) if choice in dict(SIDEBAR) else 0)
        self.side_box.currentIndexChanged.connect(self._sidebar)
        pl.addWidget(self.side_box, 6, 2)
        pl.addWidget(label("Drive summary", None, 10.5, QFont.Weight.DemiBold), 7, 0)
        pl.addWidget(label("When a wardrive stops, a card with what it found, how far it went, and buttons to "
                           "analyze or upload it.", "help", 9, wrap=True), 7, 1)
        self.summary_box = QCheckBox("On")
        self.summary_box.setChecked(ctl.prefs.get("drive_summary", True))
        self.summary_box.toggled.connect(lambda on: self.ctl.prefs.set("drive_summary", bool(on)))
        pl.addWidget(self.summary_box, 7, 2)
        pl.addWidget(label("WDGWars ground", None, 10.5, QFont.Weight.DemiBold), 10, 0)
        pl.addWidget(label("With the Wars layer on, a short note when you drive onto another team's ground, or "
                           "back onto your own when a cell of yours is about to be lost.", "help", 9, wrap=True),
                     10, 1)
        self.ground_box = QCheckBox("On")
        self.ground_box.setChecked(ctl.prefs.get("wars_ground_alerts", True))
        self.ground_box.toggled.connect(lambda on: self.ctl.prefs.set("wars_ground_alerts", bool(on)))
        pl.addWidget(self.ground_box, 10, 2)
        pl.addWidget(label("Low battery", None, 10.5, QFont.Weight.DemiBold), 11, 0)
        pl.addWidget(label("On battery at 10%% or less, the wardrive is saved and stopped before the battery runs "
                           "out, so nothing is lost. Started again, it is saved and stopped once more at %d%%."
                           % LAST_STOP_AT, "help", 9, wrap=True), 11, 1)
        self.low_battery_box = QCheckBox("On")
        self.low_battery_box.setChecked(ctl.prefs.get("low_battery_stop", True))
        self.low_battery_box.toggled.connect(lambda on: self.ctl.prefs.set("low_battery_stop", bool(on)))
        pl.addWidget(self.low_battery_box, 11, 2)
        self.helper = label("", "help", 9, wrap=True)
        pl.addWidget(self.helper, 8, 0, 1, 3)
        lay.addWidget(prof)
        lay.addWidget(self._display_card())
        self.appearance = AppearanceCard(ctl)
        lay.addWidget(self.appearance)
        self.maps = MapsCard(ctl)
        lay.addWidget(self.maps)
        lay.addWidget(self._watch_card())
        self._helper_at = 0.0
        self.combos, self.values, self.rows = {}, {}, {}
        for section, entries in config.SECTIONS:
            if WINDOWS and section == "DEEP SCAN":
                continue
            box, bl = card(QGridLayout, spacing=10)
            bl.setColumnStretch(1, 1)
            bl.addWidget(label(section, "section", 9.5), 0, 0, 1, 3)
            row = 1
            for key, name, choices, help_text in entries:
                if key in DEVICE_ONLY or WINDOWS and key in WINDOWS_UNAVAILABLE:
                    continue
                bl.addWidget(label(name, None, 10.5, QFont.Weight.DemiBold), row, 0)
                words = DESKTOP_HELP.get(key, help_text)
                if WINDOWS and key == "gps_source":
                    words = "Auto looks for NMEA receivers on Windows COM ports or uses gpsd if it is running."
                if WINDOWS and key == "country":
                    words = "Sets the country for connected Quartermaster Nodes. Windows manages its own Wi-Fi channels."
                bl.addWidget(label(words, "help", 9, wrap=True), row, 1)
                if choices is not None:
                    combo = QComboBox()
                    combo.setMinimumWidth(190)
                    found = choices_for(key, choices, ctl.hw.gps_ports, ctl.cfg.get(key, "auto"))
                    if key == "gps_source":
                        self._gps_choices = choices
                    elif key == "deep_scan_adapter":
                        self._monitor_choices = choices
                    for value, text in found:
                        combo.addItem(text)
                    combo.values = [value for value, _ in found]
                    combo.currentIndexChanged.connect(lambda _i, k=key, c=combo: self._changed(k, c))
                    self.combos[key] = combo
                    bl.addWidget(combo, row, 2)
                else:
                    holder = QHBoxLayout()
                    value = label("", "muted", 9.5)
                    self.values[key] = value
                    holder.addWidget(value)
                    holder.addWidget(button("Open", None, lambda _=False, k=key: self._open(k)))
                    w = QWidget()
                    w.setLayout(holder)
                    bl.addWidget(w, row, 2)
                self.rows[key] = row
                row += 1
            if section == "GPS":
                from . import rtksettings
                bl.addWidget(label("RTK corrections", None, 10.5, QFont.Weight.DemiBold), row, 0)
                bl.addWidget(label("LG290P rover corrections from an NTRIP service. Standalone GPS works without "
                                   "a service; RTK float and fixed status appear on Hardware.", "help", 9, wrap=True), row, 1)
                self.rtk_button = button("Configure", None, lambda: rtksettings.show(self.ctl, self))
                bl.addWidget(self.rtk_button, row, 2)
            lay.addWidget(box)
        # API keys, last: what used to be the Uploads page. Saved keys are locked behind Test, Change and Remove.
        from .pages import ApiKeysCard
        self.keys = ApiKeysCard(ctl)
        lay.addWidget(self.keys)
        lay.addStretch(1)
        self._loading = False
        # On a narrow screen each setting's help goes under its name and control instead of between them.
        self.grids = [Regrid(c.layout()) for c in body.findChildren(QWidget)
                      if c.objectName() == "card" and isinstance(c.layout(), QGridLayout)]
        self.body = body

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._restack(event.size().width())

    def _restack(self, width):
        """Name | help | control needs a wide page: anything under 860 pixels, or narrower than the wide layout
        turns out to need with this screen's fonts, gets the stacked settings."""
        narrow = width < max(860, getattr(self, "_wide_need", 0))
        if narrow != getattr(self, "_stacked", None):
            self._stacked = narrow
            for grid in self.grids:
                grid.set_narrow(narrow)
            ease(self.body, narrow)
            self.maps.fit(narrow)
        if not narrow:
            self.body.layout().activate()
            # The scroll bar takes its width beside the settings.
            need = self.body.minimumSizeHint().width() + self.scroll.verticalScrollBar().sizeHint().width() + \
                2 * self.scroll.frameWidth()
            if need > width:
                self._wide_need = need
                self._restack(width)

    # Display: turning the screen
    def _display_card(self):
        box, g = card(QGridLayout, spacing=10)
        g.setColumnStretch(1, 1)
        g.addWidget(label("DISPLAY", "section", 9.5), 0, 0, 1, 3)
        g.addWidget(label("Screen rotation", None, 10.5, QFont.Weight.DemiBold), 1, 0)
        rotation_help = ("Set screen orientation in Windows Settings. Quartermaster adjusts to the new layout."
                         if WINDOWS else "Turn the whole screen for a convertible, a tablet, or a screen mounted on "
                         "its side. Automatic follows the device's own tilt sensor. Every page fits itself to the "
                         "new shape, and Ctrl+Shift+R turns the screen a quarter at any time.")
        g.addWidget(label(rotation_help, "help", 9, wrap=True), 1, 1)
        self.rot_box = QComboBox()
        for key, text in ROTATION:
            self.rot_box.addItem(text, key)
        self.rot_box.activated.connect(lambda _i: self._rotate(self.rot_box.currentData()))
        g.addWidget(self.rot_box, 1, 2)
        # One press for each way up, each drawn as the screen will stand.
        tiles = Reflow(min_width=96)
        self.rot_tiles = {}
        for angle in display.ANGLES:
            b = QToolButton()
            b.setObjectName("rotTile")
            b.setCheckable(True)
            b.setText(display.NAMES[angle])
            b.setToolTip("%s: %s (%d°)" % (display.NAMES[angle], display.HINTS[angle].lower(), angle))
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            b.setIconSize(QSize(40, 40))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
            b.clicked.connect(lambda _=False, a=angle: self._rotate(str(a)))
            self.rot_tiles[angle] = b
            tiles.add(b)
        g.addWidget(tiles, 2, 1, 1, 2)
        state = QHBoxLayout()
        self.rot_state = label("", "muted", 9.5, wrap=True)
        state.addWidget(self.rot_state, 1)
        self.b_display = button("Open display settings", None, self._display_settings)
        state.addWidget(self.b_display, 0, Qt.AlignmentFlag.AlignTop)
        holder = QWidget()
        holder.setLayout(state)
        g.addWidget(holder, 3, 1, 1, 2)
        g.addWidget(label("Finger scrolling", None, 10.5, QFont.Weight.DemiBold), 4, 0)
        g.addWidget(label("Every list, table and page scrolls under a finger, as on a tablet, and a tap is a click. "
                          "If dragging with a finger selects instead of scrolling, choose Finger or mouse.",
                          "help", 9, wrap=True), 4, 1)
        self.touch_box = QComboBox()
        for key, text in (("touch", "Finger"), ("mouse", "Finger or mouse")):
            self.touch_box.addItem(text, key)
        self.touch_box.setCurrentIndex(max(0, self.touch_box.findData(self.ctl.prefs.get("touch_drag", "touch"))))
        self.touch_box.activated.connect(self._touch_drag)
        g.addWidget(self.touch_box, 4, 2)
        # The handheld edition (edition.py): on by itself on a HackberryPi CM5 or a uConsole.
        from . import edition
        g.addWidget(label("Handheld mode", None, 10.5, QFont.Weight.DemiBold), 5, 0)
        g.addWidget(label("Automatic reduces map redraws and animation rates on the HackberryPi CM5 and uConsole. "
                          "Choose On or Off to override it. Changes take effect at startup.",
                          "help", 9, wrap=True), 5, 1)
        self.handheld_box = QComboBox()
        for key, text in edition.CHOICES:
            self.handheld_box.addItem(text, key)
        self.handheld_box.setCurrentIndex(max(0, self.handheld_box.findData(self.ctl.prefs.get("handheld", "auto"))))
        self.handheld_box.activated.connect(self._handheld)
        g.addWidget(self.handheld_box, 5, 2)
        handheld_row = QHBoxLayout()
        self.handheld_state = label(edition.describe(), "muted", 9.5, wrap=True)
        handheld_row.addWidget(self.handheld_state, 1)
        self.b_handheld = button("Restart now", None, self._handheld_restart)
        self.b_handheld.hide()
        handheld_row.addWidget(self.b_handheld, 0, Qt.AlignmentFlag.AlignTop)
        holder = QWidget()
        holder.setLayout(handheld_row)
        g.addWidget(holder, 6, 1, 1, 2)
        self._rot_hooked = False
        return box

    def _handheld(self, _index):
        from . import edition
        choice = self.handheld_box.currentData()
        prefs = self.ctl.prefs
        previous = prefs.get("handheld", "auto")
        if not prefs.set("handheld", choice):
            prefs["handheld"] = previous
            self.handheld_box.setCurrentIndex(max(0, self.handheld_box.findData(previous)))
            self.handheld_state.setText("Could not save Handheld mode. Check your settings folder and try again.")
            return
        now = edition.wanted(edition.device_name(), choice)
        if now == edition.tuned():
            self.handheld_state.setText(edition.describe())
            self.b_handheld.hide()
        else:
            self.handheld_state.setText("Handheld mode turns %s when the app opens again." % ("on" if now else "off"))
            self.b_handheld.show()

    def _handheld_restart(self):
        window = self.window()
        if hasattr(window, "reopen"):
            window.reopen()

    def _touch_drag(self, _index):
        self.ctl.prefs.set("touch_drag", self.touch_box.currentData())
        touch = getattr(self.window(), "touch", None)
        if touch is not None:
            touch.redo()

    def _rotation(self):
        rotation = getattr(self.window(), "rotation", None)
        if rotation is not None and not self._rot_hooked:
            self._rot_hooked = True
            rotation.changed.connect(self._show_rotation)
        return rotation

    def _rotate(self, choice):
        rotation = self._rotation()
        if rotation is None:
            return
        if choice == "auto" and not rotation.has_sensor:
            self.window().toast("No tilt sensor was found on this computer, so Automatic cannot follow it.",
                                theme.AMBER, 6)
            self._show_rotation()
            return
        if choice not in ("system", "auto") and not rotation.display.can_rotate:
            self.window().toast(rotation.display.why_not(), theme.AMBER, 7)
            self._show_rotation()
            return
        rotation.choose(choice)
        self._show_rotation()

    def _display_settings(self):
        rotation = self._rotation()
        if rotation is None or not rotation.display.open_settings():
            self.window().toast("No display settings app was found on this desktop.", theme.AMBER)

    def _show_rotation(self):
        rotation = self._rotation()
        if rotation is None:
            return
        from .rotation import screen_icon
        choice = rotation.choice
        self.rot_box.setCurrentIndex(max(0, self.rot_box.findData(choice)))
        now = rotation.angle
        for angle, b in self.rot_tiles.items():
            on = now == angle if now is not None else choice == str(angle)
            b.setChecked(on)
            b.setIcon(screen_icon(angle, 40, lit=on))
            b.setEnabled(rotation.display.can_rotate)
        d = rotation.display
        if not d.can_rotate:
            words = d.why_not()
            self.rot_state.setStyleSheet("color: %s;" % theme.AMBER)
        else:
            tool = d.tool.name
            words = ("Now %s, turned with %s." % (display.describe(now), tool) if now is not None
                     else "Turned with %s." % tool)
            if choice == "auto":
                words += (" Following the tilt sensor." if rotation.sensor is not None or rotation.accel is not None
                          else " No tilt sensor found, so it stays as it is.")
            elif choice == "system":
                words += " The app leaves the screen as the desktop has it."
            if rotation.message:
                words += "  Last try: " + rotation.message
            self.rot_state.setStyleSheet("")
        self.rot_state.setText(words)

    def _watch_card(self):
        """Your own networks for the Spoofed network alert, and the sub-GHz sensors."""
        box, bl = card(QGridLayout, spacing=10)
        bl.setColumnStretch(1, 1)
        bl.addWidget(label("NETWORK WATCH AND SENSORS", "section", 9.5), 0, 0, 1, 3)
        bl.addWidget(label("My networks", None, 10.5, QFont.Weight.DemiBold), 1, 0)
        bl.addWidget(label("Your own Wi-Fi networks and their access points. The same name from any other "
                           "address raises a Spoofed network alert.", "help", 9, wrap=True), 1, 1)
        holder = QHBoxLayout()
        self.my_nets = label("", "muted", 9.5)
        holder.addWidget(self.my_nets)
        holder.addWidget(button("Open", None, self._my_networks))
        w = QWidget()
        w.setLayout(holder)
        bl.addWidget(w, 1, 2)
        bl.addWidget(label("Sensors", None, 10.5, QFont.Weight.DemiBold), 2, 0)
        bl.addWidget(label("Tyre sensors, weather stations and meters through rtl_433. Auto listens with every "
                           "wardrive when an RTL-SDR stick is free: a second stick, or the only one with Aircraft "
                           "off.", "help", 9, wrap=True), 2, 1)
        self.sensor_mode = QComboBox()
        self.sensor_mode.setMinimumWidth(190)
        self.sensor_mode.values = ["auto", "manual"]
        self.sensor_mode.addItems(["Auto, with every wardrive", "Only when I press Listen"])
        self.sensor_mode.currentIndexChanged.connect(
            lambda i: None if self._loading else self.ctl.prefs.set("sensors", self.sensor_mode.values[i]))
        bl.addWidget(self.sensor_mode, 2, 2)
        bl.addWidget(label("Sensor frequencies", None, 10.5, QFont.Weight.DemiBold), 3, 0)
        bl.addWidget(label("Tyre sensors send on 315 MHz in the Americas and Japan and on 433.92 MHz almost "
                           "everywhere else. Auto picks from your country.", "help", 9, wrap=True), 3, 1)
        self.sensor_plan = QComboBox()
        self.sensor_plan.setMinimumWidth(190)
        self.sensor_plan.values = list(sensors.PLAN_NAMES)
        self.sensor_plan.addItems(list(sensors.PLAN_NAMES.values()))
        self.sensor_plan.currentIndexChanged.connect(
            lambda i: None if self._loading else self.ctl.prefs.set("sensor_plan", self.sensor_plan.values[i]))
        bl.addWidget(self.sensor_plan, 3, 2)
        return box

    def _my_networks(self):
        dlg = MyNetworksEditor(self.ctl.my_networks(), self)
        if popups.run(dlg):
            self.ctl.set_my_networks(dlg.items())
        self.refresh()

    def _profile(self, values):
        if self.ctl.wardriving or self.ctl.recon_running:
            self.window().toast("Stop scanning first", theme.AMBER)
            return
        for key, value in values.items():
            self.ctl.change(key, value)
        self._helper_at = 0.0
        self.refresh()
        self.window().toast("Every adapter scans now" if values is SHARED_USB else
                            "Maximum coverage is on" if values is MAXIMUM else "Quartermaster defaults are back")

    def _show_flock_ways(self):
        try:
            ways = self.ctl.flock_ways()
        except Exception:
            ways = []
        if not ways:
            self.flock_ways.setText("")
            return
        parts = []
        for way, on, words in ways:
            parts.append('<span style="color:%s">%s %s</span>: %s' % (
                theme.GREEN if on else theme.AMBER, "●" if on else "○", way,
                words.replace("&", "&amp;").replace("<", "&lt;")))
        count = sum(1 for _, on, _ in ways if on)
        self.flock_ways.setText("<b>Flock detection</b>, %d of %d ways listening: %s" % (
            count, len(ways), " &nbsp;·&nbsp; ".join(parts)))

    def _sidebar(self, _index):
        self.ctl.prefs.set("sidebar", self.side_box.currentData())
        win = self.window()
        if hasattr(win, "_fit_sidebar"):
            win._fit_sidebar()

    def _keep_awake(self, on):
        self.ctl.prefs.set("keep_awake", bool(on))
        ways = self.window().keep_awake(bool(on))
        if on and not ways:
            self.window().toast("This desktop did not answer. Turn off its screensaver in its own settings.",
                                theme.AMBER, 6)

    def _everything(self):
        for key, value in everything(self.ctl.cfg).items():
            self.ctl.change(key, value)
        self._helper_at = 0.0
        self.refresh()
        self.window().toast("Recon and Drive Alerts now watch for every kind of device, with sound")

    def _changed(self, key, combo):
        if self._loading:
            return
        value = combo.values[combo.currentIndex()] if combo.currentIndex() >= 0 else None
        if self.ctl.wardriving and key in LOCKED_WHILE_SCANNING:
            self.refresh()
            return
        if value == OTHER_PORT:
            value = self._ask_gps_port()
            if value is None:
                self.refresh()
                return
        if not self.ctl.change(key, value):
            self.window().toast("The settings could not be saved", theme.RED)

    def _ask_gps_port(self):
        """Asks for the device path of a GPS on a port the list does not show, such as a pty that a bridge makes
        (with gpsd off) or /dev/serial/by-id/... Returns the path, or None when cancelled or not a device path."""
        dlg = QDialog(self)
        dlg.setWindowTitle("GPS port")
        lay = QVBoxLayout(dlg)
        lay.addWidget(label("The device the GPS sends NMEA on, such as /dev/ttyUSB1, /dev/rfcomm0 or a "
                            "/dev/serial/by-id/ name. For a Meshtastic node, use meshtastic:/dev/ttyACM0. "
                            "For a receiver that gpsd reads, choose gpsd instead.",
                            "help", 9.5, wrap=True))
        edit = QLineEdit(self.ctl.cfg.get("gps_source", "") if config.gps_port(self.ctl.cfg.get("gps_source"))
                         else "/dev/")
        lay.addWidget(edit)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        lay.addWidget(buttons)
        if not popups.run(dlg) == QDialog.DialogCode.Accepted.value:
            return None
        path = edit.text().strip()
        if not config.gps_port(path):
            self.window().toast("Use /dev/... or meshtastic:/dev/...", theme.RED)
            return None
        return path

    def _open(self, key):
        cfg = self.ctl.cfg
        if key in LISTS:
            title, help_text, limit, length = LISTS[key]
            dlg = ListEditor(title, help_text, cfg.get(key, []), limit, length, self)
            if popups.run(dlg):
                self.ctl.change(key, dlg.items())
        elif key == "recon_categories":
            dlg = CheckEditor("Watch list", list(recon.CATEGORY_LABELS.items()), cfg.get(key, []), self)
            if popups.run(dlg):
                self.ctl.change(key, dlg.chosen())
        elif key == "drive_alert_types":
            kinds = [(k, drive_watch.NAMES.get(k, k)) for k in drive_watch.TYPES]
            sounds = dict(cfg.get("drive_alert_sounds", {}))
            dlg = CheckEditor("Alert me about", kinds, cfg.get(key, []), self, sounds=sounds,
                              muted=cfg.get("drive_alert_mute", []), player=self.ctl.player,
                              volume=cfg.get("drive_alert_volume", "medium"))
            if popups.run(dlg):
                self.ctl.change(key, dlg.chosen())
                self.ctl.change("drive_alert_sounds", {k: c.currentData() for k, c in dlg.tones.items()})
                self.ctl.change("drive_alert_mute", [k for k, c in dlg.tone_on.items() if not c.isChecked()])
        elif key == "check_updates":
            self.window().update_app()
        else:
            self.window().open_page("Nodes" if key in ("nodes", "flash_node", "biscuit_node") else "Settings")
        self.refresh()

    def show_keys(self):
        """Scroll to API Keys, at the bottom, and put the cursor in the first key still to add (else on Test).
        The page may only just have been shown, and restacking for a narrow screen changes its height, so it scrolls
        again once the layout has settled."""
        self._scroll_to_keys()
        for ms in (0, 120, 400):
            QTimer.singleShot(ms, self, self._scroll_to_keys)

    def _scroll_to_keys(self):
        self.body.layout().activate()
        self.scroll.ensureWidgetVisible(self.keys, 0, 0)
        bar = self.scroll.verticalScrollBar()
        bar.setValue(min(bar.maximum(), self.keys.y() - 8))
        self.keys.first_focus().setFocus()

    def refresh(self, periodic=False):
        cfg = self.ctl.cfg
        self.keys.refresh(periodic=periodic)
        self.maps.refresh()
        self.appearance.refresh()
        now = time.monotonic()
        if now - self._helper_at > 5:
            self._helper_at = now
            maxed = all(config.shown(k, cfg.get(k)) == config.shown(k, v) for k, v in MAXIMUM.items())
            self.b_max.setText("Maximum coverage is on" if maxed else "Use Maximum coverage")
            if self.b_shared is not None:
                shared = all(cfg.get(k) == v for k, v in SHARED_USB.items())
                self.b_shared.setText("Scanning with all" if shared else "Scan with all")
            self.b_all.setText("Watching for everything" if watching_everything(cfg) else "Watch for everything")
            self._show_flock_ways()
            if not WINDOWS and radio_helper.wanted(cfg):
                state, words = radio_helper.state(cfg, diy=True)
                if state == "missing":
                    words = "Radio helper not installed. Run ./install.sh again to add it."
                self.helper.setText("Radio helper: " + words)
                self.helper.setStyleSheet("color: %s;" % (theme.GREEN if state == "ready" else theme.AMBER))
            else:
                self.helper.setText("")
        locked = self.ctl.wardriving
        self.lock_note.setVisible(locked)
        self._loading = True
        prefs = self.ctl.prefs
        count = len(prefs.get("my_networks", ()))
        self.my_nets.setText("%d network%s" % (count, "" if count == 1 else "s"))
        for combo, value in ((self.sensor_mode, prefs.get("sensors", "auto")),
                             (self.sensor_plan, prefs.get("sensor_plan", "auto"))):
            index = combo.values.index(value) if value in combo.values else 0
            if combo.currentIndex() != index:
                combo.setCurrentIndex(index)
        for key, combo in self.combos.items():
            if key in ("gps_source", "deep_scan_adapter"):
                found = choices_for(key, self._gps_choices if key == "gps_source" else self._monitor_choices,
                                    self.ctl.hw.gps_ports, cfg.get(key, "auto"), self.ctl.hw.adapters)
                if found != [(v, combo.itemText(i)) for i, v in enumerate(combo.values)]:
                    combo.clear()
                    combo.addItems([text for _, text in found])
                    combo.values = [value for value, _ in found]
            index = next((i for i, v in enumerate(combo.values) if same(v, cfg.get(key))), -1)
            if index < 0 and combo.count():
                index = 0
            if combo.currentIndex() != index:
                combo.setCurrentIndex(index)
            combo.setEnabled(not (locked and key in LOCKED_WHILE_SCANNING) and
                             not (WINDOWS and key == "adaptive_wardriving"))
        self._loading = False
        for key, value in self.values.items():
            if key in ("ignore", "drive_alert_skip"):
                text = "%d entries" % len(cfg.get(key, ()))
            elif key == "drive_watch":
                text = "%d of %d" % (len(cfg.get(key, ())), config.MAX_WATCH)
            elif key == "recon_categories":
                text = "%d of %d" % (len(cfg.get(key, ())), len(recon.CATEGORIES))
            elif key == "drive_alert_types":
                text = "%d of %d" % (len(cfg.get(key, ())), len(drive_watch.TYPES))
            elif key == "nodes":
                text = "%d node%s" % (len(cfg.get("nodes", ())), "" if len(cfg.get("nodes", ())) == 1 else "s")
            elif key == "check_updates":
                text = "v" + __version__
            else:
                text = ""
            value.setText(text)

    def shown(self):
        self._show_rotation()
        self.refresh()
        self._restack(self.width())         # the fonts and padding are only known once the page has been shown


