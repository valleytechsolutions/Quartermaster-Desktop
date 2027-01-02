"""Foxhunt: pick one device and walk or drive to it.

The signal meter, its trend and the clicks lead you by strength. As you move, every reading is put on the map and the
place that fits them all is drawn with a circle for how sure it is, with its bearing and distance from you."""

from collections import deque
import time

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QSplitter, QVBoxLayout, QWidget)

from . import theme
from .geiger import Geiger
from .locate import rssi_distance
from .tilemap import TileMap
from .widgets import EmptyHint, Chip, Page, button, card, label, side_by_side

HISTORY_S = 90
COMPASS = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")


def compass(bearing):
    return COMPASS[int((bearing + 22.5) // 45) % 8]


class SignalGraph(QWidget):
    """The last minute and a half of the signal, strongest at the top."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(120)
        self.points = deque()

    def add(self, when, rssi):
        self.points.append((when, rssi))
        while self.points and when - self.points[0][0] > HISTORY_S:
            self.points.popleft()
        self.update()

    def clear(self):
        self.points.clear()
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), QColor(theme.PANEL))
        p.setFont(theme.ui_font(7.5))
        pad = 8.0                       # room for the top and bottom labels
        span = max(1.0, h - 2 * pad)
        for dbm in (-40, -60, -80, -100):
            y = pad + span * (-40 - dbm) / 60.0
            p.setPen(QPen(QColor(theme.LINE), 1))
            p.drawLine(QPointF(34, y), QPointF(w, y))
            p.setPen(QColor(theme.FAINT))
            p.drawText(QRectF(0, y - 7, 30, 14), Qt.AlignmentFlag.AlignRight, str(dbm))
        if len(self.points) < 2:
            p.setPen(QColor(theme.MUTED))
            p.setFont(theme.ui_font(9))
            p.drawText(QRectF(34, 0, w - 34, h), Qt.AlignmentFlag.AlignCenter,
                       "The signal of the device you hunt draws here, strongest at the top.")
            p.end()
            return
        now = self.points[-1][0]
        path = QPainterPath()
        for i, (when, rssi) in enumerate(self.points):
            x = 34 + (w - 34) * (1 - (now - when) / HISTORY_S)
            y = pad + span * (-40 - max(-100, min(-40, rssi))) / 60.0
            path.moveTo(x, y) if i == 0 else path.lineTo(x, y)
        p.setPen(QPen(QColor(theme.GOLD), 2.2))
        p.drawPath(path)
        p.end()


class Note(QLabel):
    """A line of guidance that wraps rather than being cut short, coloured like the chips."""

    COLORS = {"ok": "GREEN", "warn": "AMBER", "bad": "RED"}

    def __init__(self):
        super().__init__()
        self.setWordWrap(True)
        self.set("")

    def set(self, text, state=""):
        self.setText(text or "")
        color = getattr(theme, self.COLORS.get(state, ""), None) or theme.TEXT
        self.setStyleSheet("color: %s; font-weight: 600;" % color)


class FoxhuntPage(Page):
    title = "Foxhunt"

    def __init__(self, ctl, parent=None):
        super().__init__(ctl, parent)
        self.target = None
        self.geiger = Geiger()
        self.best = None
        root = QHBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(12)
        self.root = root

        # Picker
        pick, pl = card()
        pick.setFixedWidth(290)
        self.pick = pick
        pl.addWidget(label("PICK A DEVICE", "section", 9))
        self.search = QLineEdit()
        self.search.setPlaceholderText("Name, address or kind")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _t: self._fill(force=True))
        pl.addWidget(self.search)
        self.list = QListWidget()
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)   # long names end in …
        self.list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.list_hint = EmptyHint(self.list, "Start a wardrive or Recon: what they hear can be hunted here.")
        self.list.itemDoubleClicked.connect(self._chosen)
        pl.addWidget(self.list, 1)
        self.b_hunt = button("Hunt this one", "primary", lambda: self._chosen(self.list.currentItem()))
        pl.addWidget(self.b_hunt)
        self.hint = label("", "help", 9, wrap=True)
        pl.addWidget(self.hint)
        root.addWidget(pick)

        # Hunt
        body = QVBoxLayout()
        body.setSpacing(10)
        head, hv = card()
        hl = QHBoxLayout()
        hl.setSpacing(10)
        hv.addLayout(hl)
        names = QVBoxLayout()
        self.t_name = label("No target", None, 16, QFont.Weight.Bold)
        self.t_detail = label("Pick a device on the left, or tap one on the Recon radar.", "muted", 9.5, wrap=True)
        names.addWidget(self.t_name)
        names.addWidget(self.t_detail)
        chips = QHBoxLayout()
        self.trend = Chip("")
        chips.addWidget(self.trend)
        self.trend.hide()
        chips.addStretch(1)
        names.addLayout(chips)
        hl.addLayout(names, 1)
        self.signal = label("—", None, 30, QFont.Weight.Bold)
        self.signal.setFont(theme.mono_font(24, True))
        self.signal.setMinimumWidth(170)
        hl.addWidget(self.signal)
        self.b_sound = button("Sound on", "filter", self._sound, checkable=True)
        self.b_sound.setChecked(True)
        hl.addWidget(self.b_sound)
        self.b_stop = button("Stop", "danger", self.stop_hunt)
        self.b_stop.hide()             # only while there is something to stop
        hl.addWidget(self.b_stop)
        # Where the device is, in a whole sentence on its own line, so it is never cut short.
        self.away = Note()
        self.away.hide()
        hv.addWidget(self.away)
        body.addWidget(head)
        split = QSplitter(Qt.Orientation.Vertical)
        self.map = TileMap()
        self.map.zoom = 18
        split.addWidget(self.map)
        graph_box, gl = card()
        gl.addWidget(label("SIGNAL", "section", 9))
        self.graph = SignalGraph()
        gl.addWidget(self.graph)
        split.addWidget(graph_box)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 1)
        body.addWidget(split, 1)
        root.addLayout(body, 1)
        self._filled = 0.0
        if not self.geiger.available:
            self.b_sound.setText("No sound")
            self.b_sound.setToolTip("Install alsa-utils for the Foxhunt clicks")
            self.b_sound.setEnabled(False)

    def set_shape(self, shape):
        """Portrait: the hunt on top, where the eye goes, and the list of devices under it."""
        super().set_shape(shape)
        narrow = shape == "narrow"
        side_by_side(self.root, self.pick, shape, 290, 330)
        small = shape != "wide"
        self.signal.setMinimumWidth(0 if small else 170)
        self.signal.setFont(theme.mono_font(19 if small else 24, True))
        self.graph.setMinimumHeight(64 if shape == "short" else 120)
        self.t_detail.setText(self.t_detail.text().replace("on the left", "below") if narrow
                              else self.t_detail.text().replace("below", "on the left"))

    def actions(self):
        self.b_scan = button("Start Recon", "primary", self._scan)
        return [self.b_scan]

    def _scan(self):
        if self.ctl.recon_running:
            self.ctl.stop_recon()
        elif not self.ctl.wardriving:
            try:
                self.ctl.start_recon()
            except Exception as exc:
                self.window().toast(str(exc), theme.RED)
        self.refresh()

    def _sound(self, on):
        self.geiger.muted = not on
        self.b_sound.setText("Sound on" if on else "Sound off")

    def hunt(self, key, name=""):
        """Start hunting a device, by its (kind, address)."""
        self.target = {"key": key, "name": name}
        self.best = None
        self.graph.clear()
        self.map.follow(True)
        self.geiger.rssi = None
        self.geiger.start()
        self.refresh()

    def stop_hunt(self):
        self.target = None
        self.geiger.rssi = None
        self.geiger.stop()
        self.map.set_markers([])
        self.map.set_points([])
        self.map.circle = None
        self.refresh()

    def _chosen(self, item):
        if item is None:
            return
        d = item.data(Qt.ItemDataRole.UserRole)
        self.hunt(d["key"], d["name"] or d["label"] or d["address"])

    def _fill(self, force=False):
        now = time.monotonic()
        if not force and now - self._filled < 3:
            return
        self._filled = now
        text = self.search.text().strip().lower()
        current = self.list.currentItem()
        keep = current.data(Qt.ItemDataRole.UserRole)["key"] if current is not None else None
        self.list.clear()
        for d in self.ctl.hunt_candidates():
            line = "%s  %s" % (d["type"] + (" %s GHz" % d["band"] if d["band"] else ""), d["label"])
            words = "%s %s %s %s" % (d["name"], d["address"], d["type"], d["label"])
            if text and text not in words.lower():
                continue
            item = QListWidgetItem("%s   %s dBm\n%s  ·  %s" % (
                d["name"] or "(no name)", d["rssi"] if d["rssi"] is not None else "?", d["address"], line.strip()))
            item.setData(Qt.ItemDataRole.UserRole, d)
            color = theme.AMBER if d["label"] else theme.device_color(
                {"wifi": "WIFI", "ble": "BLE"}.get(d["kind"], d["kind"]), d["band"])
            item.setForeground(QColor(color))
            self.list.addItem(item)
            if d["key"] == keep:
                self.list.setCurrentItem(item)

    def refresh(self):
        ctl = self.ctl
        scanning = ctl.recon_running or ctl.wardriving
        if hasattr(self, "b_scan"):
            self.b_scan.setVisible(not ctl.wardriving)
            self.b_scan.setText("Stop Recon" if ctl.recon_running else "Start Recon")
        self.hint.setText("" if scanning else "Start Recon (or a wardrive) so there is something to hunt.")
        self._fill()
        ctl.tick()
        fix = ctl.gps_fix()
        spot = ctl.where(self.target["key"], urgent=True) if self.target is not None else None
        located = spot is not None and spot.get("fixed") and "bearing" in spot
        if fix.get("valid"):
            self.map.set_position(fix["latitude"], fix["longitude"], ctl.heading(), center=not located)
            if located and self.map.following:
                # Keep both you and the likely place of the device in view.
                from .locate import to_latlon
                r = spot["radius"]
                corners = [to_latlon(dx, dy, spot["lat"], spot["lon"]) for dx, dy in ((-r, -r), (r, r))]
                self.map.fit([(fix["latitude"], fix["longitude"])] + corners)
        if self.target is None:
            self.t_name.setText("No target")
            self.signal.setText("")
            self.trend.set("")
            self.away.set("")
            self._tidy()
            return
        key = self.target["key"]
        rssi, age = ctl.hunt_reading(key)
        self.t_name.setText(self.target["name"] or key[1])
        self.t_detail.setText("%s  ·  %s" % (key[1], ("heard just now" if age < 2 else "heard %ds ago" % age) if age is not None else "not heard yet"))
        fresh = rssi is not None and age is not None and age < 10
        self.geiger.rssi = rssi if fresh else None
        if rssi is not None:
            self.signal.setText("%d dBm" % rssi)
            self.signal.setStyleSheet("color: %s;" % theme.rssi_color(rssi))
            if fresh:
                self.graph.add(time.monotonic(), rssi)
            if self.best is None or rssi > self.best:
                self.best = rssi
        else:
            self.signal.setText("—")
        self.trend.set(*self._trend())
        samples = ctl.locator.samples(key)
        self.map.set_points([(lat, lon, QColor(theme.rssi_color(r)), 5.0) for lat, lon, r, _ in samples])
        if located:
            self.map.circle = (spot["lat"], spot["lon"], spot["radius"])
            self.map.set_markers([(spot["lat"], spot["lon"], theme.RED, self.target["name"])])
            self.away.set("About %d m %s (± %d m)" % (spot["distance"], compass(spot["bearing"]), spot["radius"]),
                          "ok" if spot["radius"] < 40 else "warn")
        elif spot is not None and len([s for s in spot.get("sides") or [] if "bearing" in s]) == 2:
            a, b = sorted(spot["sides"], key=lambda side: side["share"], reverse=True)
            self.map.circle = None
            self.map.set_markers([(a["lat"], a["lon"], theme.AMBER, "Here"), (b["lat"], b["lon"], theme.AMBER, "or here")])
            self.away.set("About %d m %s, or %d m %s. Turn off your straight line to tell which."
                          % (a["distance"], compass(a["bearing"]), b["distance"], compass(b["bearing"])), "warn")
        elif rssi is not None:
            self.map.circle = None
            self.map.set_markers([])
            steady = ctl.signal(key, rssi)
            self.away.set("About %d m away. Move around to find which way."
                          % rssi_distance(rssi if steady is None else steady, key[0]), "warn")
        else:
            self.away.set("")
        self._tidy()

    def _tidy(self):
        """No empty chips and no Stop button while nothing is being hunted."""
        self.trend.setVisible(bool(self.trend.text()))
        self.away.setVisible(bool(self.away.text()))
        self.b_stop.setVisible(self.target is not None)

    def _trend(self):
        pts = list(self.graph.points)
        if len(pts) < 6:
            return ("Listening…", "")
        now = pts[-1][0]
        recent = [r for t, r in pts if now - t <= 6]
        before = [r for t, r in pts if 6 < now - t <= 18]
        if not recent or not before:
            return ("Listening…", "")
        delta = sum(recent) / len(recent) - sum(before) / len(before)
        if delta > 2.5:
            return ("Warmer ▲ %+.0f dB" % delta, "ok")
        if delta < -2.5:
            return ("Colder ▼ %+.0f dB" % delta, "bad")
        return ("Steady", "")

    def hideEvent(self, event):
        # The clicks belong to this page; the hunt itself goes on.
        self.geiger.muted = True
        super().hideEvent(event)

    def showEvent(self, event):
        self.geiger.muted = not self.b_sound.isChecked()
        super().showEvent(event)
