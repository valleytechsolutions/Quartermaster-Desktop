"""The Recon page: a radar of what is around you, the flagged devices beside it, and the same alerts and tones as
Quartermaster's Recon. Its History tab sums up every past Recon session and drive from the logs (reconhistory.py).

A Wi-Fi or Bluetooth radio cannot tell direction by itself. As you move, each device is heard from different places,
and qmdesk.locate works out where it most likely is: the radar then shows its true bearing and distance from you."""

import hashlib
import html
import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QConicalGradient, QFont, QPainter, QPainterPath, QPen, QPixmap,
                           QRadialGradient, QTextDocument)
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QStyle, QStyledItemDelegate, QTabWidget,
                               QToolTip, QVBoxLayout, QWidget)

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
PING_SHARE = 0.3        # the share of a turn over which a flagged device's ping fades
RANGE_HOLD_S = 4.0      # seconds everything must stay closer before the scope zooms back in
SWEEP_FRAME_MS = 33      # the radar's sweep turns a step this often while Recon scans
BAR_FRAME_MS = 40        # signal bars glide to a new level a step this often
SWEEP_SPAN = 37          # degrees of the sweep's glow drawn: its gradient fades out over the first 36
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


STALE_S = 15.0              # seconds unheard before a flagged row fades
SHORT_CONFIDENCE = {recon.LOW: "Weak", recon.MEDIUM: "Medium", recon.STRONG: "Strong"}


def ago(seconds):
    seconds = int(max(0, seconds))
    if seconds < 60:
        return "%d s" % seconds
    if seconds < 3600:
        return "%d min" % (seconds // 60)
    return "%d h" % (seconds // 3600)


def display_name(device):
    if device.get("name"):
        return device["name"]
    if device.get("previous_name"):
        return "%s (remembered)" % device["previous_name"]
    return device["address"]


def device_tip(d, steady, now):
    """Everything known of a flagged device, for its row's tooltip."""
    lines = [d.get("label") or recon.CATEGORY_LABELS.get(d.get("category"), "")]
    lines.append("  ·  ".join(b for b in (d.get("name"), d["address"],
                                           "Wi-Fi" if d["transport"] == "wifi" else "Bluetooth") if b))
    if not d.get("name") and d.get("previous_name"):
        lines.append("Remembered name: %s (not advertised now; not detection evidence)." % d["previous_name"])
    why = recon.CONFIDENCE_NAMES.get(d.get("confidence"), "")
    if d.get("evidence"):
        why += ": " + d["evidence"]
    lines.append(why)
    if d.get("vendor"):
        lines.append("Maker: %s" % d["vendor"])
    radio = []
    if d.get("channel"):
        radio.append("channel %s" % d["channel"])
    if d.get("band"):
        radio.append(str(d["band"]))
    if d.get("security"):
        radio.append(str(d["security"]))
    if radio:
        lines.append(", ".join(radio).capitalize())
    heard = "Heard %d time%s, first %s ago, last %s ago" % (
        d.get("count", 0), "" if d.get("count", 0) == 1 else "s", ago(now - d.get("first_seen", now)),
        ago(now - d.get("last_seen", now)))
    lines.append(heard)
    if steady is not None:
        lines.append("Signal now %d dBm, best %s dBm, about %d m away" % (
            steady, d.get("best_rssi") if d.get("best_rssi") is not None else "?",
            round(rssi_distance(steady, d["transport"]))))
    if d.get("follow"):
        lines.append("Heard in several places far apart: it may be following you.")
    lines.append("Tap to point it out on the radar. Double-tap to hunt it down.")
    return "\n".join(line for line in lines if line)


class WrapLabel(QLabel):
    """A line of coloured rich text that wraps onto as many lines as its width needs and asks for exactly their
    height. A plain wrapped label leaves its height to the layouts, which on a portrait screen gave it less than it
    drew, and the radar ended up under its key."""

    def __init__(self, size, parent=None):
        super().__init__(parent)
        self.setObjectName("muted")
        self.setFont(theme.ui_font(size))
        self.setTextFormat(Qt.TextFormat.RichText)
        self.setWordWrap(True)
        self.setMinimumWidth(40)

    def hasHeightForWidth(self):
        return False

    def heightForWidth(self, width):
        return -1

    def sizeHint(self):
        hint = super().sizeHint()
        hint.setHeight(max(self.minimumHeight(), 16))
        return hint

    def setText(self, text):
        super().setText(text)
        self._fit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def _fit(self):
        doc = QTextDocument()
        doc.setDefaultFont(self.font())
        doc.setDocumentMargin(0)
        doc.setHtml(self.text())
        doc.setTextWidth(max(40, self.width()))
        need = int(math.ceil(doc.size().height())) + 2
        if need != self.minimumHeight():
            self.setMinimumHeight(need)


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
        self.timer.setInterval(BAR_FRAME_MS)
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
            p.fillRect(QRectF(option.rect.x(), option.rect.y() + 4, 3, option.rect.height() - 8), QColor(theme.GOLD))
        if row.get("stale"):
            p.setOpacity(0.55)          # not heard for a while: still listed, but plainly not here right now
        # Right: which way it is going, and its signal; under them the last minute of readings.
        trend = row.get("trend") or []
        way = heading_of(trend)
        p.setFont(theme.ui_font(9.5, QFont.Weight.DemiBold))
        metrics = p.fontMetrics()
        reading = "%d dBm" % row["signal"] if row["signal"] is not None else "? dBm"
        right_w = metrics.horizontalAdvance(reading) + (16 if way else 0)
        p.setPen(QColor(theme.TEXT))
        p.drawText(QRectF(rect.right() - 90, rect.y(), 90, 17), Qt.AlignmentFlag.AlignRight, reading)
        if way:
            p.setPen(QColor(theme.GREEN if way > 0 else theme.ORANGE))
            arrow_x = rect.right() - metrics.horizontalAdvance(reading) - 14
            p.drawText(QRectF(arrow_x, rect.y(), 12, 17), Qt.AlignmentFlag.AlignCenter, "▲" if way > 0 else "▼")
        room = int(rect.width() - right_w - 10)
        p.setPen(QColor(row["color"]))
        p.drawText(QRectF(rect.x(), rect.y(), room, 17), Qt.AlignmentFlag.AlignLeft,
                   metrics.elidedText(row["title"], Qt.TextElideMode.ElideRight, room))
        p.setFont(theme.ui_font(8))
        spark_w = 64 if len(trend) >= 3 and rect.width() > 220 else 0
        room = int(rect.width() - (spark_w + 8 if spark_w else 0))
        p.setPen(QColor(theme.MUTED))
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
    signal sits on its distance ring as a hollow mark, its angle only keeping it apart from the others.

    Drawn in three layers so the sweep stays smooth with thousands of devices around: the scope itself (rings,
    spokes, north) and the devices that are not flagged are pictures, drawn again only when something they show
    changes (new readings once a second, the range, the size, the theme). Each frame only lays those pictures down,
    turns the sweep and draws the few flagged devices, which light up as the sweep passes over them."""

    picked = Signal(object)
    filtered = Signal(str)          # the user picked what the scope shows: one of FILTERS

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(320, 320)
        self.setMouseTracking(True)
        self.show_only = "all"
        self._buttons = []
        self.items = []
        self.heading = None
        self.range_m = 100
        self._shrink_at = None
        self.angle = 0.0
        self._running = False
        self.target = None              # the key of the device picked in the list beside the scope
        self._hits = []
        self._live = []
        self._pings = []
        self._sprites = {}
        self._static = self._static_key = None
        self._marks = self._marks_key = None
        self._items_gen = 0
        # The sweep turns only while Recon scans and the scope is in view: nothing ticks at rest.
        self.timer = QTimer(self)
        self.timer.setInterval(SWEEP_FRAME_MS)
        self.timer.timeout.connect(self._turn)

    @property
    def running(self):
        return self._running

    @running.setter
    def running(self, on):
        on = bool(on)
        if on != self._running:
            self._running = on
            self.update()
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

    def set_target(self, key):
        if key != self.target:
            self.target = key
            self._marks_key = None
            self.update()

    def set_items(self, items, heading=None):
        self.items = items
        self.heading = heading
        self._items_gen += 1
        far = sorted(i["distance"] for i in items if i.get("distance") is not None)
        reach = far[int(len(far) * 0.85)] if far else 50
        # Every flagged device fits on the scope, as far as the widest range allows.
        reach = max([reach] + [i["distance"] for i in items if i["flagged"] and i.get("distance") is not None])
        want = next((r for r in RANGES if r >= reach), RANGES[-1])
        # Out at once to take in what came into view; back in only once it has stayed closer for a few seconds,
        # so a device at the edge of a range does not make the whole scope jump in and out every second.
        now = time.monotonic()
        if want >= self.range_m or not self.isVisible():
            self.range_m, self._shrink_at = want, None
        elif self._shrink_at is None:
            self._shrink_at = now
        elif now - self._shrink_at >= RANGE_HOLD_S:
            self.range_m, self._shrink_at = want, None
        self.update()

    # Where things are
    def _frame(self):
        w, h = self.width(), self.height()
        r = max(10.0, min(w, h) / 2 - 22)
        return QPointF(w / 2, h / 2), r

    def _spot(self, c, r, bearing, dist):
        a = math.radians(bearing - (self.heading or 0.0) - 90)
        scale = r / float(self.range_m)
        # Past the range: on the rim, in the band just outside the scope.
        d = dist * scale if dist <= self.range_m else r + 5
        return QPointF(c.x() + math.cos(a) * d, c.y() + math.sin(a) * d)

    def item_at(self, pos, reach=18):
        near = min(self._hits, key=lambda h: (h[0].x() - pos.x()) ** 2 + (h[0].y() - pos.y()) ** 2, default=None)
        if near is not None and (near[0].x() - pos.x()) ** 2 + (near[0].y() - pos.y()) ** 2 < reach ** 2:
            return near[1]
        return None

    def mousePressEvent(self, event):
        pos = event.position()
        for rect, key in self._buttons:
            if rect.adjusted(-2, -6, 2, 6).contains(pos):
                if key != self.show_only:
                    self.show_only = key
                    self._static_key = None
                    self.update()
                    self.filtered.emit(key)
                return
        found = self.item_at(pos)
        if found is not None:
            self.picked.emit(found)

    def mouseMoveEvent(self, event):
        found = self.item_at(event.position(), 12)
        if found is None:
            QToolTip.hideText()
            return
        d = found["device"]
        where = {"fixed": "about %d m away, place worked out (± %d m)" % (found["distance"], found["radius"] or 0),
                 "sides": "about %d m away, on one side of your path or the other" % found["distance"],
                 "ring": "about %d m away, by its signal alone" % found["distance"]}[found["kind"]]
        lines = ["<b>%s</b>" % html.escape(found["label"]),
                 html.escape("%s  ·  %s" % (d.get("name") or found["address"], "Wi-Fi" if found["key"][0] == "wifi"
                                            else "Bluetooth")),
                 "%s dBm  ·  %s" % (found["signal"] if found["signal"] is not None else "?", where)]
        if found["flagged"]:
            lines.append(html.escape(recon.CONFIDENCE_NAMES.get(d.get("confidence"), "")) +
                         (html.escape(": " + d["evidence"]) if d.get("evidence") else ""))
        lines.append("<i>Click to hunt it down on Foxhunt</i>")
        QToolTip.showText(event.globalPosition().toPoint(), "<br>".join(lines), self)

    def leaveEvent(self, event):
        QToolTip.hideText()
        super().leaveEvent(event)

    # The layers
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

    def _canvas(self):
        dpr = self.devicePixelRatioF()
        pix = QPixmap(int(math.ceil(self.width() * dpr)), int(math.ceil(self.height() * dpr)))
        pix.setDevicePixelRatio(dpr)
        pix.fill(Qt.GlobalColor.transparent)
        return pix

    def _paint_static(self):
        """The scope: its face, range rings, spokes, north, the switch and the line saying which way is up."""
        key = (self.width(), self.height(), self.devicePixelRatioF(), self.range_m, self.heading, self.show_only,
               theme.NAME, theme.RADAR_IN, self._running)
        if key == self._static_key and self._static is not None:
            return self._static
        pix = self._canvas()
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        c, r = self._frame()
        back = QRadialGradient(c, r)
        back.setColorAt(0, QColor(theme.RADAR_IN))
        back.setColorAt(1, QColor(theme.RADAR_OUT))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(back)
        p.drawEllipse(c, r, r)
        # The band just outside the scope, where what is past the range waits.
        p.setPen(QPen(theme.qcolor(theme.GOLD, 22), 9))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(c, r + 5, r + 5)
        p.setPen(QPen(theme.qcolor(theme.GOLD, 30), 1))
        for a in range(0, 360, 30):
            rad = math.radians(a)
            p.drawLine(QPointF(c.x() + math.cos(rad) * r * 0.08, c.y() + math.sin(rad) * r * 0.08),
                       QPointF(c.x() + math.cos(rad) * r, c.y() + math.sin(rad) * r))
        for k in (0.25, 0.5, 0.75, 1.0):
            p.setPen(QPen(theme.qcolor(theme.GOLD, 70 if k == 1.0 else 45), 1))
            p.drawEllipse(c, r * k, r * k)
        # Every 10° a short tick on the rim, longer every 30°: a bearing can be read off the scope.
        up = self.heading or 0.0
        for a in range(0, 360, 10):
            rad = math.radians(a - up - 90)
            inner = r - (7 if a % 30 == 0 else 3)
            p.setPen(QPen(theme.qcolor(theme.GOLD, 90 if a % 30 == 0 else 50), 1))
            p.drawLine(QPointF(c.x() + math.cos(rad) * inner, c.y() + math.sin(rad) * inner),
                       QPointF(c.x() + math.cos(rad) * r, c.y() + math.sin(rad) * r))
        # The range of each ring, on a small plate so the dots under it never hide it.
        p.setFont(theme.ui_font(7.5, QFont.Weight.DemiBold))
        fm = p.fontMetrics()
        for k in (0.25, 0.5, 0.75, 1.0):
            text = "%d m" % round(self.range_m * k)
            tw = fm.horizontalAdvance(text) + 8
            pt = QPointF(c.x() + r * k * 0.7071, c.y() - r * k * 0.7071)
            plate = QRectF(pt.x() - tw / 2, pt.y() - 7, tw, 14)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.qcolor(theme.RADAR_OUT, 200))
            p.drawRoundedRect(plate, 7, 7)
            p.setPen(theme.qcolor(theme.GOLD, 190))
            p.drawText(plate, Qt.AlignmentFlag.AlignCenter, text)
        north = math.radians(-up - 90)
        p.setPen(QColor(theme.GOLD))
        p.setFont(theme.ui_font(9, QFont.Weight.Bold))
        p.drawText(QRectF(c.x() + math.cos(north) * (r + 13) - 10, c.y() + math.sin(north) * (r + 13) - 9, 20, 18),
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
        if not self._running:
            p.setPen(QColor(theme.MUTED))
            p.setFont(theme.ui_font(11, QFont.Weight.DemiBold))
            p.drawText(QRectF(0, c.y() + 20, self.width(), 30), Qt.AlignmentFlag.AlignHCenter, "Recon is off")
        p.end()
        self._static, self._static_key = pix, key
        return pix

    def _sprite(self, shape, color, alpha, size):
        """A small picture of one mark, drawn once and then only laid down: thousands of marks cost little."""
        dpr = self.devicePixelRatioF()
        key = (shape, color, alpha, size, dpr)
        pix = self._sprites.get(key)
        if pix is None:
            side = int(math.ceil((size * 2 + 4) * dpr))
            pix = QPixmap(side, side)
            pix.setDevicePixelRatio(dpr)
            pix.fill(Qt.GlobalColor.transparent)
            sp = QPainter(pix)
            sp.setRenderHint(QPainter.RenderHint.Antialiasing)
            mid = QPointF(side / dpr / 2, side / dpr / 2)
            if shape == "dot":
                sp.setPen(Qt.PenStyle.NoPen)
                sp.setBrush(theme.qcolor(color, alpha))
                sp.drawEllipse(mid, size, size)
            elif shape == "ring":
                sp.setPen(QPen(theme.qcolor(color, alpha), 1.3))
                sp.setBrush(Qt.BrushStyle.NoBrush)
                sp.drawEllipse(mid, size - 0.7, size - 0.7)
            else:                   # a glow, bright in the middle
                glow = QRadialGradient(mid, size)
                glow.setColorAt(0, theme.qcolor(color, alpha))
                glow.setColorAt(1, theme.qcolor(color, 0))
                sp.setPen(Qt.PenStyle.NoPen)
                sp.setBrush(glow)
                sp.drawEllipse(mid, size, size)
            sp.end()
            if len(self._sprites) > 64:
                self._sprites.clear()
            self._sprites[key] = pix
        return pix

    def _stamp(self, p, pix, pt):
        side = pix.width() / pix.devicePixelRatio()
        p.drawPixmap(QPointF(pt.x() - side / 2, pt.y() - side / 2), pix)

    def _paint_marks(self):
        """Every device and its name, drawn once per new set of readings: each frame only lays this picture down."""
        key = (self.width(), self.height(), self.devicePixelRatioF(), self.range_m, self._items_gen, self.target,
               theme.NAME, self._running)
        if key == self._marks_key and self._marks is not None:
            return self._marks
        c, r = self._frame()
        hits, live, plain = [], [], []
        for item in self.items:
            kind = item.get("kind", "fixed" if item.get("bearing") is not None else "ring")
            if kind == "fixed":
                pt = self._spot(c, r, item["bearing"], item["distance"])
                others = []
            elif kind == "sides":
                marks = sorted(item["sides"], key=lambda side: side["share"], reverse=True)
                pts = [self._spot(c, r, side["bearing"], side["distance"]) for side in marks]
                pt, others = pts[0], pts[1:]
            else:
                # Only the distance is known: its angle on the scope keeps devices apart and means nothing more.
                pt = self._spot(c, r, place(item["address"]), item["distance"])
                others = []
            hits.append((pt, item))
            for other in others:
                hits.append((other, item))
            entry = (pt, others, kind, item)
            (live if item["flagged"] or item["key"] == self.target else plain).append(entry)
        pix = self._canvas()
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        # What is not flagged: hollow marks first, then the found ones as round dots on top.
        for pt, others, kind, item in sorted(plain, key=lambda e: e[2] == "fixed"):
            alpha = 255 if item["fresh"] else 110
            sprite = self._sprite("dot" if kind == "fixed" else "ring", item["color"], alpha, 4 if kind == "fixed"
                                  else 3.5)
            for spot in [pt] + others:
                self._stamp(p, sprite, spot)
        # The flagged devices, most worrying last so they are drawn on top.
        live.sort(key=lambda entry: (entry[3]["strong"], entry[3]["key"] == self.target))
        self._paint_flagged(p, c, r, live)
        p.end()
        self._hits = hits
        self._pings = [(pt, item["color"], (math.degrees(math.atan2(pt.y() - c.y(), pt.x() - c.x())) + 360) % 360)
                       for pt, _o, _k, item in live if item["flagged"] and item["fresh"]]
        self._live = live
        self._marks, self._marks_key = pix, key
        return pix

    def _named(self, live):
        """The flagged devices that get a name beside them: the strongest and closest few, and the picked one."""
        flagged = sorted((entry for entry in live if entry[3]["flagged"]),
                         key=lambda e: (e[3]["strong"], -(e[3].get("distance") or 999)), reverse=True)
        named = {id(e[3]) for e in flagged[:8]}
        named.update(id(e[3]) for e in live if e[3]["key"] == self.target)
        return named

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c, r = self._frame()
        p.drawPixmap(0, 0, self._paint_static())
        if self._running:
            cone = QConicalGradient(c, -self.angle)
            cone.setColorAt(0.0, theme.qcolor(theme.GOLD, 110))
            cone.setColorAt(0.10, theme.qcolor(theme.GOLD, 0))
            cone.setColorAt(1.0, theme.qcolor(theme.GOLD, 0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(cone)
            # Only the slice the glow is in: the rest of the cone is clear, and filling the whole scope with it on
            # every frame cost more than everything else on the scope together.
            p.drawPie(QRectF(c.x() - r, c.y() - r, 2 * r, 2 * r), int(round(-self.angle * 16)), SWEEP_SPAN * 16)
        p.drawPixmap(0, 0, self._paint_marks())
        if self._running:
            # Each flagged device pings as the sweep passes over it, and fades until the sweep comes round again.
            for pt, color, bearing in self._pings:
                since = (self.angle - bearing) % 360 / 360.0
                if since < PING_SHARE:
                    p.setOpacity(1.0 - since / PING_SHARE)
                    self._stamp(p, self._sprite("glow", color, 230, 22), pt)
            p.setOpacity(1.0)
        p.setPen(QPen(QColor(theme.MARK_EDGE), 2))
        p.setBrush(QColor(theme.GOLD))
        me = QPainterPath(QPointF(c.x(), c.y() - 9))
        me.lineTo(c.x() + 6, c.y() + 6)
        me.lineTo(c.x(), c.y() + 2)
        me.lineTo(c.x() - 6, c.y() + 6)
        me.closeSubpath()
        p.drawPath(me)
        p.end()

    def _paint_flagged(self, p, c, r, live):
        """The flagged devices, with their halos, glows and names."""
        named = self._named(live)
        north = math.radians(-(self.heading or 0.0) - 90)
        placed = [QRectF(c.x() - 12, c.y() - 12, 24, 24),       # never over you, nor over north
                  QRectF(c.x() + math.cos(north) * (r + 13) - 10, c.y() + math.sin(north) * (r + 13) - 9, 20, 18)]
        labels = []
        for pt, others, kind, item in live:
            color = item["color"]
            alpha = 255 if item["fresh"] else 110
            size = 7.0
            picked = item["key"] == self.target
            shown = id(item) in named
            if kind == "sides" and others:
                p.setPen(QPen(theme.qcolor(color, int(alpha * 0.6)), 1.2, Qt.PenStyle.DashLine))
                p.drawLine(pt, others[0])
                for other in others:
                    p.setPen(QPen(theme.qcolor(color, alpha), 1.6))
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.drawEllipse(other, size, size)
            elif kind == "ring" and (shown or picked):
                ring = min(item["distance"], self.range_m) * r / float(self.range_m)
                p.setPen(QPen(theme.qcolor(color, 70), 1, Qt.PenStyle.DotLine))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(c, ring, ring)
            if kind == "fixed" and (shown or picked) and item.get("radius") and \
                    item["radius"] < self.range_m * 0.35:
                halo = min(r, item["radius"] * r / float(self.range_m))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(theme.qcolor(color, 40))
                p.drawEllipse(pt, halo, halo)
            if item["flagged"]:
                self._stamp(p, self._sprite("glow", color, 120, size * 3), pt)
            if kind == "fixed":
                p.setPen(QPen(QColor(0, 0, 0, 200), 1.5) if item["flagged"] else Qt.PenStyle.NoPen)
                p.setBrush(theme.qcolor(color, alpha))
            else:
                p.setPen(QPen(theme.qcolor(color, alpha), 1.8))
                p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(pt, size if item["flagged"] else 4, size if item["flagged"] else 4)
            if picked:
                p.setPen(QPen(QColor(theme.TEXT), 2))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(pt, size + 6, size + 6)
            if shown:
                where = {"fixed": "%d m", "sides": "%d m, either side", "ring": "≈ %d m"}[kind] % \
                    round(item["distance"])
                labels.append((pt, "%s · %s" % (item["label"], where), alpha, picked))
        # Names last, on small plates, each where it hides neither you nor another name.
        p.setFont(theme.ui_font(8.5, QFont.Weight.DemiBold))
        fm = p.fontMetrics()
        bounds = QRectF(2, 2, self.width() - 4, self.height() - 4)
        for pt, text, alpha, picked in sorted(labels, key=lambda entry: not entry[3]):
            text = fm.elidedText(text, Qt.TextElideMode.ElideRight, int(max(60, self.width() * 0.45)))
            tw, th = fm.horizontalAdvance(text) + 10, 17
            for dx, dy in ((11, -th / 2), (-11 - tw, -th / 2), (-tw / 2, 10), (-tw / 2, -10 - th)):
                rect = QRectF(pt.x() + dx, pt.y() + dy, tw, th)
                if bounds.contains(rect) and not any(rect.intersects(q) for q in placed):
                    break
            else:
                continue
            placed.append(rect)
            p.setPen(QPen(theme.qcolor(theme.TEXT if picked else theme.LINE, 160 if picked else 255), 1))
            p.setBrush(theme.qcolor(theme.PANEL, 215))
            p.drawRoundedRect(rect, th / 2, th / 2)
            p.setPen(theme.qcolor(theme.TEXT, alpha))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)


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
                "label": d.get("label") or recon.CATEGORY_LABELS.get(d.get("category"), "") or display_name(d)}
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
        legend = WrapLabel(8.5)
        legend.setText(" &nbsp;&nbsp; ".join(
            '<span style="white-space:nowrap"><span style="color:%s">%s</span> %s</span>' % (color, mark, text)
            for color, mark, text in ((theme.RED, "●", "Strong / following"), (theme.AMBER, "●", "Flagged"),
                                      (theme.WIFI_COLOR, "●", "Wi-Fi"), (theme.BLE_COLOR, "●", "Bluetooth"),
                                      (theme.MUTED, "●", "Placed"), (theme.MUTED, "○ ○", "Either side"),
                                      (theme.MUTED, "○", "Distance only"))))
        legend.setToolTip("Placed: where it is was worked out from readings taken as you moved, with a halo as "
                          "wide as the doubt.\nEither side: your path was straight, so it is one of two mirror "
                          "places.\nDistance only: its signal tells how far, not which way.\nThe band round the "
                          "edge holds what is past the range.")
        rl.addWidget(legend)
        self.legend = legend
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
        self.kinds = WrapLabel(8.5)
        self.kinds.hide()
        sl.addWidget(self.kinds)
        self.flagged = SignalList()
        # Tap a device to point it out on the radar; double-tap, or the menu, to hunt it down on Foxhunt.
        self.flagged.itemDoubleClicked.connect(self._hunt_row)
        self.flagged.currentItemChanged.connect(self._row_picked)
        self.flagged.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.flagged.customContextMenuRequested.connect(self._row_menu)
        self.flagged.setMinimumHeight(SignalList.ROW + 6)
        sl.addWidget(self.flagged, 3)
        alerts_head = QHBoxLayout()
        alerts_head.setSpacing(8)
        alerts_head.addWidget(label("ALERTS", "section", 9))
        alerts_head.addStretch(1)
        self.alerts_count = label("", "muted", 8.5)
        alerts_head.addWidget(self.alerts_count)
        sl.addLayout(alerts_head)
        self.alerts = QListWidget()
        self.alerts.setMinimumHeight(48)
        self.alerts.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.alerts.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.alerts.itemClicked.connect(lambda item: self._pick_key(item.data(DEVICE)))
        self.alerts.setMaximumHeight(76)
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
        self._arrange()
        self.history.set_shape(shape)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._arrange()

    def _upright(self):
        """The radar above the lists: on a portrait screen. A square one (the HackberryPi's 720 x 720) keeps them
        side by side, where a round scope fills its half far better than a strip across the top."""
        # The window's size, not the page's: a page out of sight keeps its old size until it is shown again.
        win = self.window()
        width, height = win.width(), win.height()
        return self.shape == "narrow" and (height > width * 1.12 or width < 640)

    def _arrange(self):
        upright = self._upright()
        if upright != self._stacked:
            self._stacked = upright
            stack(self.body, upright)
            self.body.setStretch(0, 6 if upright else 5)
            self.body.setStretch(1, 4 if upright else 3)
        square = self.shape == "narrow" and not upright
        self.side.setMinimumWidth(0 if upright else (250 if square or self.width() < 900 else 320))
        self._fit_radar()

    _stacked = None

    def _fit_radar(self):
        # A laptop with a short screen (960 x 600) gives the tabs their line by letting the radar be a little smaller.
        if self._upright():
            # A portrait screen: the radar keeps about a third of the height, above the lists.
            h = self.window().height()
            self.radar.setMinimumSize(200, int(max(150, min(320, h * (0.3 if h >= 900 else 0.2)))))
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

    def _row_picked(self, item, _old=None):
        row = item.data(DEVICE) if item is not None else None
        self.picked_key = row["key"] if row else None
        self.radar.set_target(self.picked_key)

    def _pick_key(self, key):
        """Point a device out: its row in the list is picked, and it is ringed on the radar."""
        key = tuple(key) if key else None
        self.picked_key = key
        self.radar.set_target(key)
        for i in range(self.flagged.count()):
            row = self.flagged.item(i).data(DEVICE)
            if row and row["key"] == key:
                self.flagged.setCurrentRow(i)
                self.flagged.scrollToItem(self.flagged.item(i))
                return

    def _row_menu(self, pos):
        item = self.flagged.itemAt(pos)
        row = item.data(DEVICE) if item is not None else None
        if not row:
            return
        from PySide6.QtGui import QGuiApplication
        from PySide6.QtWidgets import QMenu
        menu = QMenu(self)
        menu.addAction("Hunt it down on Foxhunt", lambda: self._hunt_row(item))
        menu.addAction("Copy address", lambda: QGuiApplication.clipboard().setText(row["key"][1]))
        if row.get("name"):
            menu.addAction("Copy name", lambda: QGuiApplication.clipboard().setText(row["name"]))
        window, (transport, address) = self.window(), row["key"]
        if hasattr(window, "mark_action"):
            found = next((i for i in self._all_items if i["key"] == row["key"]), {})
            window.mark_action(menu, transport, address, row.get("name") or "", rssi=found.get("rssi"))
            menu.addAction("Every time it was heard before", lambda: window.device_history((), transport, address))
        menu.addAction("See it in History", self.show_history)
        menu.exec(self.flagged.viewport().mapToGlobal(pos))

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
        if hasattr(self, "b_start") and self._button_state != running:
            self._button_state = running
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
        if running or r.devices:
            try:
                devices = r.device_list(show_all=True, histories=False)
            except TypeError:           # an engine Recon without the lighter copy
                devices = r.device_list(show_all=True)
        else:
            devices = []
        ctl.tick()
        self._all_items = radar_items(ctl, devices)
        self.radar.set_items(shown_on_radar(self._all_items, self.radar.show_only), ctl.heading())
        flagged = [d for d in devices if d.get("category")]
        now = time.time()
        # Kept in a steady order while it is read: what is still around first, then what may be following, then the
        # surest finds, then the newest. The signal moves every second and would shuffle the rows if it counted.
        flagged.sort(key=lambda d: (now - d["last_seen"] < STALE_S * 4, bool(d.get("follow")),
                                    d.get("confidence", 0), recon.PRIORITY.get(d.get("category"), 0),
                                    d.get("first_seen", 0), d["address"]), reverse=True)
        self._fill_kinds(flagged)
        rows = []
        for d in flagged[:200]:
            key = (d["transport"], d["address"])
            steady = ctl.signal(key, d.get("rssi")) if d.get("rssi") is not None else None
            self.flagged.set_level(key, closeness(steady))
            title = "%s%s" % ("FOLLOWING?  " if d.get("follow") else "",
                              d.get("label") or recon.CATEGORY_LABELS.get(d["category"]))
            away = now - d.get("last_seen", now)
            stale = away >= STALE_S
            bits = [display_name(d), SHORT_CONFIDENCE.get(d.get("confidence"), "")]
            if steady is not None and not stale:
                bits.append("≈ %d m" % round(rssi_distance(steady, d["transport"])))
            if stale:
                bits.append("unheard %s" % ago(away))
            rows.append({"key": key, "title": title, "detail": "  ·  ".join(b for b in bits if b),
                         "signal": steady, "color": threat_color(d), "trend": trend_of(d), "stale": stale,
                         "name": d.get("name") or "", "tip": device_tip(d, steady, now)})
        self.flagged.forget({row["key"] for row in rows})
        self._fill_flagged(rows, "Nothing flagged yet." if running else "Start Recon to watch.")
        alerts = list(r.alerts)[:50]
        lines = []
        for a in alerts:
            strong = a["confidence"] >= recon.STRONG or a.get("follow")
            lines.append(("%s  %s%s  ·  %s" % (time.strftime("%H:%M:%S", time.localtime(a["time"])),
                                               "FOLLOWING?  " if a.get("follow") else "", a["label"],
                                               a.get("name") or a["address"]),
                          theme.RED if strong else theme.AMBER, (a["transport"], a["address"]),
                          "%s\n%s%s" % (recon.CONFIDENCE_NAMES.get(a["confidence"], ""), a.get("evidence") or "",
                                         "\n%s dBm when it went off" % a["rssi"] if a.get("rssi") is not None
                                         else "")))
        if lines != self._alert_lines:
            self._alert_lines = lines
            self.alerts.clear()
            for text, color, key, tip in lines:
                item = QListWidgetItem(text)
                item.setForeground(QColor(color))
                item.setData(DEVICE, key)
                item.setToolTip(tip.strip())
                self.alerts.addItem(item)
            n = len(r.alerts)
            self.alerts_count.setText("%d" % n if n else "")
            # Empty, the alerts box keeps to a line or two and leaves the room to the flagged devices.
            self.alerts.setMaximumHeight(16777215 if lines else 76)

    _all_items = ()
    _alert_lines = None
    _button_state = None
    picked_key = None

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
        lst.blockSignals(True)
        try:
            while lst.count() > len(rows):
                lst.takeItem(lst.count() - 1)
            picked = None
            for i, row in enumerate(rows):
                item = lst.item(i)
                if item is None:
                    item = QListWidgetItem()
                    lst.addItem(item)
                item.setText("%s\n%s  ·  %s dBm" % (row["title"], row["detail"],
                                                     row["signal"] if row["signal"] is not None else "?"))
                item.setData(DEVICE, row)
                item.setToolTip(row["tip"])
                item.setForeground(QColor(row["color"]))
                if row["key"] == self.picked_key:
                    picked = i
            # The pick stays on its device, wherever that device's row now is.
            if picked is not None:
                if lst.currentRow() != picked:
                    lst.setCurrentRow(picked)
            elif lst.currentRow() >= 0:
                lst.setCurrentRow(-1)
        finally:
            lst.blockSignals(False)
        if self.picked_key is not None and picked is None and not any(
                i["key"] == self.picked_key for i in self._all_items):
            self.picked_key = None      # gone from Recon altogether
        self.radar.set_target(self.picked_key)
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
