"""The Recon page: a radar of what is around you, the flagged devices beside it, and the same alerts and tones as
Quartermaster's Recon. Its History tab sums up every past Recon session and drive from the logs (reconhistory.py).

A Wi-Fi or Bluetooth radio cannot tell direction by itself. As you move, each device is heard from different places,
and qmdesk.locate works out where it most likely is: the radar then shows its true bearing and distance from you."""

import hashlib
import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QConicalGradient, QFont, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import (QHBoxLayout, QListWidget, QListWidgetItem, QStyle, QStyledItemDelegate, QTabWidget,
                               QVBoxLayout, QWidget)

from quartermaster import recon

from . import theme
from .charts import category_color
from .locate import rssi_distance
from .reconhistory import HistoryView
from .widgets import EmptyHint, Page, Reflow, StatCard, button, card, fmt_time, label, stack



def place(address):
    """A steady angle for an address, in degrees."""
    return int(hashlib.sha1(address.encode()).hexdigest()[:6], 16) % 360


def threat_color(device):
    if device.get("follow") or (device.get("category") and device.get("confidence", 0) >= recon.STRONG):
        return theme.RED
    if device.get("category"):
        return theme.AMBER
    return theme.BLE_COLOR if device.get("transport") == "ble" else theme.WIFI_COLOR


RANGES = (25, 50, 100, 200, 400)
# What the radar can be kept to: everything, the flagged devices alone, or one radio.
FILTERS = (("all", "All"), ("flagged", "Flagged"), ("wifi", "Wi-Fi"), ("ble", "BT"))


def shown_on_radar(items, only="all"):
    """The radar items that pass the switch in its corner."""
    if only == "flagged":
        return [i for i in items if i["flagged"]]
    if only in ("wifi", "ble"):
        return [i for i in items if i["key"][0] == only]
    return list(items)
WEAKEST, STRONGEST = -100.0, -30.0   # dBm at the empty and the full end of a signal bar
DEVICE = Qt.ItemDataRole.UserRole + 1


def heading_of(readings, size=4, margin=3.0):
    """+1 when the newest readings are stronger than the ones before them (getting closer), -1 when weaker, 0 when
    steady or too few to tell. margin: dB of change that counts, so a jittery signal does not flicker the arrow."""
    if len(readings) < size * 2:
        return 0
    new = sum(readings[-size:]) / float(size)
    old = sum(readings[-size * 2:-size]) / float(size)
    if new - old >= margin:
        return 1
    if old - new >= margin:
        return -1
    return 0


def trend_of(device, points=24):
    """The device's last readings in dBm, oldest first."""
    return [v for _t, v in list(device.get("rssi_history") or [])[-points:] if isinstance(v, (int, float))]


def closeness(rssi):
    """How full a signal bar is, 0 to 1: it climbs as the device gets closer and falls as it gets farther."""
    if rssi is None:
        return 0.0
    return max(0.0, min(1.0, (rssi - WEAKEST) / (STRONGEST - WEAKEST)))


class SignalList(QListWidget):
    """The flagged devices, each with a bar under its name that fills left to right the closer it is. The bars glide
    to each new reading instead of jumping, so a walk towards a device reads as a steady climb."""

    ROW = 58

    def __init__(self, parent=None):
        super().__init__(parent)
        self.target, self.shown = {}, {}
        self.setItemDelegate(SignalRow(self))
        self.setUniformItemSizes(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setResizeMode(QListWidget.ResizeMode.Adjust)
        # The glide runs only while a bar still has somewhere to go and the list is in view: nothing ticks at rest.
        self.timer = QTimer(self)
        self.timer.setInterval(40)
        self.timer.timeout.connect(self._glide)

    def set_level(self, key, level):
        self.target[key] = level
        if abs(level - self.shown.setdefault(key, 0.0)) > 0.002 and self.isVisible() and not self.timer.isActive():
            self.timer.start()

    def showEvent(self, event):
        super().showEvent(event)
        if any(abs(goal - self.shown.get(key, 0.0)) > 0.002 for key, goal in self.target.items()):
            self.timer.start()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.timer.stop()

    def level(self, key):
        return self.shown.get(key, 0.0)

    def forget(self, keep):
        for d in (self.target, self.shown):
            for key in [k for k in d if k not in keep]:
                del d[key]

    def _glide(self):
        moved = False
        for key, goal in self.target.items():
            now = self.shown.get(key, 0.0)
            if abs(goal - now) > 0.002:
                self.shown[key] = now + (goal - now) * 0.18
                moved = True
            else:
                self.shown[key] = goal
        if not moved:
            self.timer.stop()
        elif self.isVisible():
            self.viewport().update()


class SignalRow(QStyledItemDelegate):
    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        if index.data(DEVICE) is None:
            return size
        # As wide as the list shows, so the bar and the reading are never cut off.
        size.setWidth(self.parent().viewport().width())
        size.setHeight(SignalList.ROW)
        return size

    def paint(self, p, option, index):
        row = index.data(DEVICE)
        if row is None:
            return super().paint(p, option, index)
        owner = self.parent()
        rect = option.rect.adjusted(8, 5, -8, -5)
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if option.state & QStyle.StateFlag.State_Selected:
            p.fillRect(option.rect, theme.qcolor(theme.GOLD, 40))
        p.setPen(QColor(row["color"]))
        p.setFont(theme.ui_font(9.5, QFont.Weight.DemiBold))
        metrics = p.fontMetrics()
        p.drawText(QRectF(rect.x(), rect.y(), rect.width() - 64, 17), Qt.AlignmentFlag.AlignLeft,
                   metrics.elidedText(row["title"], Qt.TextElideMode.ElideRight, int(rect.width() - 64)))
        p.setPen(QColor(theme.TEXT))
        reading = "%d dBm" % row["signal"] if row["signal"] is not None else "?"
        p.drawText(QRectF(rect.right() - 62, rect.y(), 62, 17), Qt.AlignmentFlag.AlignRight, reading)
        # Which way it is going: an arrow up when the last readings are stronger (closer), down when weaker.
        trend = row.get("trend") or []
        way = heading_of(trend)
        if way:
            p.setPen(QColor(theme.GREEN if way > 0 else theme.ORANGE))
            arrow_x = rect.right() - metrics.horizontalAdvance(reading) - 14
            p.drawText(QRectF(arrow_x, rect.y(), 12, 17), Qt.AlignmentFlag.AlignCenter, "▲" if way > 0 else "▼")
        p.setFont(theme.ui_font(8))
        spark_w = 64 if len(trend) >= 3 and rect.width() > 220 else 0
        p.setPen(QColor(theme.MUTED))
        room = int(rect.width() - (spark_w + 8 if spark_w else 0))
        p.drawText(QRectF(rect.x(), rect.y() + 17, room, 15), Qt.AlignmentFlag.AlignLeft,
                   p.fontMetrics().elidedText(row["detail"], Qt.TextElideMode.ElideRight, room))
        if spark_w:
            # The last minute or so of readings, so a steady climb towards a device shows at a glance.
            box = QRectF(rect.right() - spark_w, rect.y() + 19, spark_w, 11)
            lo, hi = min(trend + [-95]), max(trend + [-45])
            step = box.width() / (len(trend) - 1)
            path = QPainterPath(QPointF(box.left(), box.bottom() - box.height() * (trend[0] - lo) / (hi - lo)))
            for i, v in enumerate(trend[1:], 1):
                path.lineTo(QPointF(box.left() + i * step, box.bottom() - box.height() * (v - lo) / (hi - lo)))
            p.setPen(QPen(theme.qcolor(theme.rssi_color(trend[-1]), 230), 1.4))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)
        bar = QRectF(rect.x(), rect.bottom() - 9, rect.width(), 8)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.qcolor(theme.FAINT, 90))
        p.drawRoundedRect(bar, 4, 4)
        level = owner.level(row["key"])
        if level > 0:
            fill = QRectF(bar.x(), bar.y(), max(bar.height(), bar.width() * level), bar.height())
            p.setBrush(QColor(theme.rssi_color(WEAKEST + level * (STRONGEST - WEAKEST))))
            p.drawRoundedRect(fill, 4, 4)
        p.setPen(QPen(QColor(0, 0, 0, 120), 1))
        for k in (0.25, 0.5, 0.75):
            x = bar.x() + bar.width() * k
            p.drawLine(QPointF(x, bar.y() + 1), QPointF(x, bar.bottom() - 1))
        p.restore()


class Radar(QWidget):
    """You are in the middle, facing up when your heading is known. A device whose place has been worked out from
    your readings sits at its bearing and distance, with a halo as wide as the doubt. A device known only by its
    signal sits on its distance ring as a hollow mark, its angle only keeping it apart from the others."""

    picked = Signal(object)
    filtered = Signal(str)          # the user picked what the scope shows: one of FILTERS

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(320, 320)
        self.show_only = "all"
        self._buttons = []
        self.items = []
        self.heading = None
        self.range_m = 100
        self.angle = 0.0
        self._running = False
        self.target = None
        self._hits = []
        # The sweep turns only while Recon scans and the scope is in view: nothing ticks at rest.
        self.timer = QTimer(self)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self._turn)

    @property
    def running(self):
        return self._running

    @running.setter
    def running(self, on):
        self._running = bool(on)
        self._sweep()

    def _sweep(self):
        turn = self._running and self.isVisible()
        if turn != self.timer.isActive():
            if turn:
                self.timer.start()
            else:
                self.timer.stop()

    def showEvent(self, event):
        super().showEvent(event)
        self._sweep()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._sweep()

    def _turn(self):
        self.angle = (self.angle + 3.0) % 360
        self.update()

    def set_items(self, items, heading=None):
        self.items = items
        self.heading = heading
        far = sorted(i["distance"] for i in items if i.get("distance") is not None)
        reach = far[int(len(far) * 0.85)] if far else 50
        # Every flagged device fits on the scope, as far as the widest range allows.
        reach = max([reach] + [i["distance"] for i in items if i["flagged"] and i.get("distance") is not None])
        self.range_m = next((r for r in RANGES if r >= reach), RANGES[-1])
        self.update()

    def mousePressEvent(self, event):
        pos = event.position()
        for rect, key in self._buttons:
            if rect.adjusted(-2, -6, 2, 6).contains(pos):
                if key != self.show_only:
                    self.show_only = key
                    self.update()
                    self.filtered.emit(key)
                return
        near = min(self._hits, key=lambda h: (h[0].x() - pos.x()) ** 2 + (h[0].y() - pos.y()) ** 2, default=None)
        if near is not None and (near[0].x() - pos.x()) ** 2 + (near[0].y() - pos.y()) ** 2 < 18 ** 2:
            self.picked.emit(near[1])

    def _paint_filter(self, p):
        """What the scope shows, as a small switch in the top right corner. Returns where it starts."""
        p.setFont(theme.ui_font(8, QFont.Weight.DemiBold))
        fm = p.fontMetrics()
        widths = [fm.horizontalAdvance(text) + 16 for _key, text in FILTERS]
        total = sum(widths)
        height = 22.0
        x = self.width() - 6 - total
        box = QRectF(x, 4, total, height)
        p.setPen(QPen(QColor(theme.LINE), 1))
        p.setBrush(theme.qcolor(theme.PANEL, 230))
        p.drawRoundedRect(box, height / 2, height / 2)
        self._buttons = []
        for (key, text), bw in zip(FILTERS, widths):
            rect = QRectF(x, 4, bw, height)
            if key == self.show_only:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(theme.qcolor(theme.GOLD, 60))
                p.drawRoundedRect(rect.adjusted(2, 2, -2, -2), (height - 4) / 2, (height - 4) / 2)
                p.setPen(QColor(theme.TEXT))
            else:
                p.setPen(QColor(theme.MUTED))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
            self._buttons.append((rect, key))
            x += bw
        return box.left()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        r = min(w, h) / 2 - 22
        c = QPointF(w / 2, h / 2)
        back = QRadialGradient(c, r)
        back.setColorAt(0, QColor(theme.RADAR_IN))
        back.setColorAt(1, QColor(theme.RADAR_OUT))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(back)
        p.drawEllipse(c, r, r)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setFont(theme.ui_font(7.5))
        for k in (0.25, 0.5, 0.75, 1.0):
            p.setPen(QPen(theme.qcolor(theme.GOLD, 45), 1))
            p.drawEllipse(c, r * k, r * k)
            p.setPen(theme.qcolor(theme.GOLD, 120))
            p.drawText(QPointF(c.x() + 4, c.y() - r * k + 12), "%d m" % round(self.range_m * k))
        p.setPen(QPen(theme.qcolor(theme.GOLD, 30), 1))
        for a in range(0, 360, 30):
            rad = math.radians(a)
            p.drawLine(c, QPointF(c.x() + math.cos(rad) * r, c.y() + math.sin(rad) * r))
        # Which way is north on the scope.
        up = self.heading or 0.0
        north = math.radians(-up - 90)
        p.setPen(QColor(theme.GOLD))
        p.setFont(theme.ui_font(9, QFont.Weight.Bold))
        p.drawText(QRectF(c.x() + math.cos(north) * (r + 11) - 10, c.y() + math.sin(north) * (r + 11) - 9, 20, 18),
                   Qt.AlignmentFlag.AlignCenter, "N")
        seg_left = self._paint_filter(p)
        p.setFont(theme.ui_font(8))
        p.setPen(theme.qcolor(theme.MUTED, 200))
        words = "Heading up" if self.heading is not None else "North up (start moving to turn with you)"
        room = max(0, int(seg_left - 16))
        if p.fontMetrics().horizontalAdvance(words) > room:
            words = "Heading up" if self.heading is not None else "North up"
        p.drawText(QRectF(8, 6, room, 16), Qt.AlignmentFlag.AlignLeft,
                   p.fontMetrics().elidedText(words, Qt.TextElideMode.ElideRight, room))
        if self.running:
            cone = QConicalGradient(c, -self.angle)
            cone.setColorAt(0.0, theme.qcolor(theme.GOLD, 110))
            cone.setColorAt(0.10, theme.qcolor(theme.GOLD, 0))
            cone.setColorAt(1.0, theme.qcolor(theme.GOLD, 0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(cone)
            p.drawEllipse(c, r, r)
        scale = r / float(self.range_m)
        self._hits = []
        placed = []
        named = {id(i) for i in sorted((i for i in self.items if i["flagged"]),
                                       key=lambda i: (i["strong"], -(i.get("distance") or 999)), reverse=True)[:8]}
        def spot(bearing, dist):
            a = math.radians(bearing - up - 90)
            dist = min(dist, self.range_m * 1.04)
            return QPointF(c.x() + math.cos(a) * dist * scale, c.y() + math.sin(a) * dist * scale)

        for item in sorted(self.items, key=lambda i: (i["flagged"], i is self.target)):
            color = item["color"]
            alpha = 255 if item["fresh"] else 110
            size = 7 if item["flagged"] else 4
            shown = id(item) in named or item is self.target
            kind = item.get("kind", "fixed" if item.get("bearing") is not None else "ring")
            if kind == "fixed":
                pt = spot(item["bearing"], item["distance"])
            elif kind == "sides":
                marks = sorted(item["sides"], key=lambda side: side["share"], reverse=True)
                pts = [spot(side["bearing"], side["distance"]) for side in marks]
                pt = pts[0]
                if item["flagged"] or item is self.target:
                    p.setPen(QPen(theme.qcolor(color, alpha * 0.6), 1.2, Qt.PenStyle.DashLine))
                    p.drawLine(pts[0], pts[1])
                for other in pts[1:]:
                    self._hits.append((other, item))
                    p.setPen(QPen(theme.qcolor(color, alpha), 1.6))
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.drawEllipse(other, size, size)
            else:
                # Only the distance is known: its angle on the scope keeps devices apart and means nothing more.
                pt = spot(place(item["address"]), item["distance"])
                if item["flagged"] and shown:
                    ring = min(item["distance"], self.range_m * 1.04) * scale
                    p.setPen(QPen(theme.qcolor(color, 70), 1, Qt.PenStyle.DotLine))
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.drawEllipse(c, ring, ring)
            self._hits.append((pt, item))
            if kind == "fixed" and shown and item.get("radius") and item["radius"] < self.range_m * 0.35:
                halo = min(r, item["radius"] * scale)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(theme.qcolor(color, 40))
                p.drawEllipse(pt, halo, halo)
            if item["flagged"]:
                glow = QRadialGradient(pt, size * 3)
                glow.setColorAt(0, theme.qcolor(color, 120))
                glow.setColorAt(1, theme.qcolor(color, 0))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(glow)
                p.drawEllipse(pt, size * 3, size * 3)
            if kind == "fixed":
                p.setPen(QPen(QColor(0, 0, 0, 200), 1.5) if item["flagged"] else Qt.PenStyle.NoPen)
                p.setBrush(theme.qcolor(color, alpha))
            else:
                p.setPen(QPen(theme.qcolor(color, alpha), 1.6))
                p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(pt, size, size)
            if item is self.target:
                p.setPen(QPen(QColor(theme.TEXT), 2))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(pt, size + 6, size + 6)
            if shown and not any(abs(pt.x() - q.x()) < 120 and abs(pt.y() - q.y()) < 15 for q in placed):
                placed.append(pt)
                p.setPen(theme.qcolor(theme.TEXT, alpha))
                p.setFont(theme.ui_font(8.5, QFont.Weight.DemiBold))
                where = {"fixed": "%d m", "sides": "%d m, this side or the other",
                         "ring": "about %d m"}[kind] % round(item["distance"])
                p.drawText(QPointF(pt.x() + 11, pt.y() + 4), "%s · %s" % (item["label"], where))
        p.setPen(QPen(QColor(theme.MARK_EDGE), 2))
        p.setBrush(QColor(theme.GOLD))
        me = QPainterPath(QPointF(c.x(), c.y() - 9))
        me.lineTo(c.x() + 6, c.y() + 6)
        me.lineTo(c.x(), c.y() + 2)
        me.lineTo(c.x() - 6, c.y() + 6)
        me.closeSubpath()
        p.drawPath(me)
        if not self.running:
            p.setPen(QColor(theme.MUTED))
            p.setFont(theme.ui_font(11, QFont.Weight.DemiBold))
            p.drawText(QRectF(0, c.y() + 20, w, 30), Qt.AlignmentFlag.AlignHCenter, "Recon is off")
        p.end()


def radar_items(ctl, devices):
    """What the radar shows of Recon's devices: where each one probably is from here.

    kind is "fixed" when the place is worked out (bearing, distance and a radius holding it about nine times in ten),
    "sides" when your path so far was straight, so the device is one of two mirror places either side of it, and
    "ring" when only its distance is known, from its signal steadied over the last readings."""
    now = time.time()
    items = []
    for d in devices:
        rssi = d.get("rssi")
        if rssi is None or now - d.get("last_seen", now) > 120:
            continue
        key = (d["transport"], d["address"])
        spot = ctl.where(key)
        steady = ctl.signal(key, rssi)
        steady = rssi if steady is None else steady
        flagged = bool(d.get("category"))
        item = {"key": key, "address": d["address"], "flagged": flagged, "color": threat_color(d),
                "strong": bool(d.get("follow") or d.get("confidence", 0) >= recon.STRONG),
                "fresh": now - d.get("last_seen", now) < 15, "rssi": rssi, "signal": steady, "device": d,
                "sides": None,
                "label": d.get("label") or recon.CATEGORY_LABELS.get(d.get("category"), "") or d.get("name") or
                d["address"]}
        sides = [side for side in (spot or {}).get("sides") or [] if "bearing" in side]
        if spot is not None and spot.get("fixed") and "bearing" in spot:
            item.update(kind="fixed", bearing=spot["bearing"], distance=spot["distance"], radius=spot["radius"])
        elif len(sides) == 2:
            best = max(sides, key=lambda side: side["share"])
            item.update(kind="sides", bearing=None, distance=best["distance"], radius=best["radius"], sides=sides)
        else:
            item.update(kind="ring", bearing=None, distance=rssi_distance(steady, d["transport"]), radius=None)
        items.append(item)
    return items


class ReconPage(Page):
    title = "Recon"

    def __init__(self, ctl, parent=None):
        super().__init__(ctl, parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 8, 16, 14)
        outer.setSpacing(0)
        # Live: the radar and what is flagged right now. History: every past session and drive, from the logs.
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().setDrawBase(False)
        live = QWidget()
        self.live = live
        root = QVBoxLayout(live)
        root.setContentsMargins(0, 8, 0, 0)
        root.setSpacing(10)
        stats = Reflow(min_width=112)
        self.s_flag = StatCard("Flagged now", theme.AMBER)
        self.s_strong = StatCard("Strong signatures", theme.RED)
        self.s_follow = StatCard("Following you?", theme.RED)
        self.s_wifi = StatCard("Wi-Fi around", theme.WIFI_COLOR)
        self.s_ble = StatCard("Bluetooth around", theme.BLE_COLOR)
        self.s_time = StatCard("Watching for", theme.TEXT)
        for s in (self.s_flag, self.s_strong, self.s_follow, self.s_wifi, self.s_ble, self.s_time):
            stats.add(s)
        self.counters = stats
        root.addWidget(stats)
        # Radar beside the lists on a laptop; radar above the lists on a portrait screen.
        body = QHBoxLayout()
        self.body = body
        body.setSpacing(12)
        radar_card, rl = card()
        self.radar = Radar()
        self.radar.show_only = ctl.prefs.get("recon_radar", "all") if hasattr(ctl, "prefs") else "all"
        self.radar.filtered.connect(self._radar_filter)
        rl.addWidget(self.radar, 1)
        # The key: one line on a laptop, wrapped onto two on a narrow screen, never cut off.
        legend = label("", "muted", 8.5, wrap=True)
        legend.setTextFormat(Qt.TextFormat.RichText)
        legend.setText(" &nbsp;&nbsp; ".join(
            '<span style="white-space:nowrap"><span style="color:%s">●</span> %s</span>' % (color, text)
            for color, text in ((theme.RED, "Strong / following"), (theme.AMBER, "Flagged"),
                                (theme.WIFI_COLOR, "Wi-Fi"), (theme.BLE_COLOR, "Bluetooth"),
                                (theme.MUTED, "Filled: found"), (theme.MUTED, "Pair: either side"),
                                (theme.MUTED, "Hollow: distance only"))))
        rl.addWidget(legend)
        body.addWidget(radar_card, 5)
        side, sl = card()
        side.setMinimumWidth(320)
        self.side = side
        head = QHBoxLayout()
        head.setSpacing(8)
        head.addWidget(label("FLAGGED DEVICES", "section", 9))
        head.addStretch(1)
        sl.addLayout(head)
        # What is flagged right now, by kind: one line of coloured counts.
        self.kinds = label("", "muted", 8.5, wrap=True)
        self.kinds.setTextFormat(Qt.TextFormat.RichText)
        self.kinds.hide()
        sl.addWidget(self.kinds)
        self.flagged = SignalList()
        self.flagged.setToolTip("Double-click a device to hunt it down on Foxhunt")
        self.flagged.itemDoubleClicked.connect(self._hunt_row)
        sl.addWidget(self.flagged, 2)
        sl.addWidget(label("ALERTS", "section", 9))
        self.alerts = QListWidget()
        self.alerts_hint = EmptyHint(self.alerts, "Alerts of this Recon session show here.")
        sl.addWidget(self.alerts, 1)
        body.addWidget(side, 3)
        root.addLayout(body, 1)
        self.tabs.addTab(live, "Live")
        self.history = HistoryView(ctl)
        self.tabs.addTab(self.history, "History")
        self.tabs.currentChanged.connect(self._tab_changed)
        outer.addWidget(self.tabs, 1)

    def set_shape(self, shape):
        super().set_shape(shape)
        narrow = shape == "narrow"
        stack(self.body, narrow)
        self.side.setMinimumWidth(0 if narrow else 320)
        self._fit_radar()
        self.body.setStretch(0, 6 if narrow else 5)
        self.body.setStretch(1, 4 if narrow else 3)
        self.history.set_shape(shape)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_radar()

    def _fit_radar(self):
        # A laptop with a short screen (960 x 600) gives the tabs their line by letting the radar be a little smaller.
        if self.shape == "narrow":
            # A portrait screen: the radar keeps about a third of the height, above the lists.
            self.radar.setMinimumSize(220, int(max(200, min(340, self.height() * 0.36))))
            return
        small = self.shape != "wide" or self.height() < 640
        self.radar.setMinimumSize(220 if small else 320, 200 if small else 320)

    def _tab_changed(self, index):
        if self.tabs.widget(index) is self.history:
            self.history.shown()
        else:
            self.refresh()

    def show_history(self):
        self.tabs.setCurrentWidget(self.history)

    def _radar_filter(self, choice):
        if hasattr(self.ctl, "prefs") and hasattr(self.ctl.prefs, "set"):
            self.ctl.prefs.set("recon_radar", choice)
        self.refresh()

    def _hunt_row(self, item):
        row = item.data(DEVICE)
        if not row:
            return
        found = next((i for i in self._all_items if i["key"] == row["key"]), None)
        if found is not None:
            self.radar.picked.emit(found)

    def actions(self):
        self.b_start = button("Start Recon", "primary", self.toggle)
        return [self.b_start]

    def toggle(self):
        try:
            self.ctl.stop_recon() if self.ctl.recon_running else self.ctl.start_recon()
        except Exception as exc:
            self.window().toast(str(exc), theme.RED)
        self.refresh()

    def refresh(self):
        ctl, r = self.ctl, self.ctl.recon
        running = ctl.recon_running
        if hasattr(self, "b_start"):
            self.b_start.setText("Stop Recon" if running else "Start Recon")
            self.b_start.setObjectName("danger" if running else "primary")
            self.b_start.style().unpolish(self.b_start)
            self.b_start.style().polish(self.b_start)
        self.radar.running = running
        if self.tabs.currentWidget() is self.history:
            # The live parts are out of sight: leave them be, and only look for new logs now and then.
            self.history.refresh()
            return
        st = r.summary() if running or r.devices else {}
        self.s_flag.set(st.get("flagged", 0), "%d this session" % st.get("flagged_total", 0))
        self.s_strong.set(st.get("strong", 0), "Strong signature")
        self.s_follow.set(st.get("following", 0), "Seen in several places")
        self.s_wifi.set(st.get("wifi", 0), "{:,} seen".format(st.get("wifi_total", 0)))
        self.s_ble.set(st.get("ble", 0), "{:,} seen".format(st.get("ble_total", 0)))
        self.s_time.set(fmt_time(r.elapsed() if running else 0), "%d radio%s" % (
            st.get("radios", 0), "" if st.get("radios") == 1 else "s"))
        devices = r.device_list(show_all=True) if running or r.devices else []
        ctl.tick()
        self._all_items = radar_items(ctl, devices)
        self.radar.set_items(shown_on_radar(self._all_items, self.radar.show_only), ctl.heading())
        flagged = [d for d in devices if d.get("category")]
        self._fill_kinds(flagged)
        rows = []
        for d in flagged[:200]:
            key = (d["transport"], d["address"])
            steady = ctl.signal(key, d.get("rssi")) if d.get("rssi") is not None else None
            self.flagged.set_level(key, closeness(steady))
            title = "%s%s" % ("FOLLOWING?  " if d.get("follow") else "",
                              d.get("label") or recon.CATEGORY_LABELS.get(d["category"]))
            detail = "%s  ·  %s" % (d.get("name") or d["address"], recon.CONFIDENCE_NAMES.get(d.get("confidence"), ""))
            if steady is not None:
                detail += "  ·  about %d m" % round(rssi_distance(steady, d["transport"]))
            rows.append({"key": key, "title": title, "detail": detail, "signal": steady, "color": threat_color(d),
                         "trend": trend_of(d)})
        self.flagged.forget({row["key"] for row in rows})
        self._fill_flagged(rows, "Nothing flagged yet." if running else "Start Recon to watch.")
        alerts = list(r.alerts)[:50]
        lines = []
        for a in alerts:
            strong = a["confidence"] >= recon.STRONG or a.get("follow")
            lines.append(("%s  %s  ·  %s" % (time.strftime("%H:%M:%S", time.localtime(a["time"])), a["label"],
                                             a.get("name") or a["address"]), theme.RED if strong else theme.AMBER))
        if lines != self._alert_lines:
            self._alert_lines = lines
            self.alerts.clear()
            for text, color in lines:
                item = QListWidgetItem(text)
                item.setForeground(QColor(color))
                self.alerts.addItem(item)

    _all_items = ()
    _alert_lines = None

    def _fill_flagged(self, rows, empty):
        """Updates the rows where they are, so the list keeps its place and its pick while it is read."""
        lst = self.flagged
        if not rows:
            if lst.count() != 1 or lst.item(0).data(DEVICE) is not None or lst.item(0).text() != empty:
                lst.clear()
                lst.addItem(QListWidgetItem(empty))
            return
        if lst.count() and lst.item(0).data(DEVICE) is None:
            lst.clear()
        while lst.count() > len(rows):
            lst.takeItem(lst.count() - 1)
        for i, row in enumerate(rows):
            item = lst.item(i)
            if item is None:
                item = QListWidgetItem()
                lst.addItem(item)
            item.setText("%s\n%s  ·  %s dBm" % (row["title"], row["detail"],
                                                 row["signal"] if row["signal"] is not None else "?"))
            item.setData(DEVICE, row)
            item.setForeground(QColor(row["color"]))
        lst.viewport().update()

    def _fill_kinds(self, flagged):
        counts = {}
        for d in flagged:
            counts[d["category"]] = counts.get(d["category"], 0) + 1
        if not counts:
            self.kinds.hide()
            return
        try:
            from .sightings import short_of
        except Exception:      # pragma: no cover
            def short_of(c):
                return recon.CATEGORY_LABELS.get(c, c)
        text = " &nbsp; ".join(
            '<span style="white-space:nowrap"><span style="color:%s">●</span> %s <b>%d</b></span>' % (
                category_color(c), short_of(c), n)
            for c, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))
        if text != self.kinds.text():
            self.kinds.setText(text)
        self.kinds.show()
