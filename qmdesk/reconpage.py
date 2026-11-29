"""The Recon page: a radar of what is around you, the flagged devices beside it, and the same alerts and tones as
Quartermaster's Recon.

A Wi-Fi or Bluetooth radio cannot tell direction by itself. As you move, each device is heard from different places,
and qmdesk.locate works out where it most likely is: the radar then shows its true bearing and distance from you."""

import hashlib
import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QConicalGradient, QFont, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import (QHBoxLayout, QListWidget, QListWidgetItem, QStyle, QStyledItemDelegate, QVBoxLayout,
                               QWidget)

from quartermaster import recon

from . import theme
from .locate import rssi_distance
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
WEAKEST, STRONGEST = -100.0, -30.0   # dBm at the empty and the full end of a signal bar
DEVICE = Qt.ItemDataRole.UserRole + 1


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
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._glide)
        self.timer.start(40)

    def set_level(self, key, level):
        self.target[key] = level
        self.shown.setdefault(key, 0.0)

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
        if moved and self.isVisible():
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
        p.drawText(QRectF(rect.right() - 62, rect.y(), 62, 17), Qt.AlignmentFlag.AlignRight,
                   "%d dBm" % row["signal"] if row["signal"] is not None else "?")
        p.setPen(QColor(theme.MUTED))
        p.setFont(theme.ui_font(8))
        p.drawText(QRectF(rect.x(), rect.y() + 17, rect.width(), 15), Qt.AlignmentFlag.AlignLeft,
                   p.fontMetrics().elidedText(row["detail"], Qt.TextElideMode.ElideRight, int(rect.width())))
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

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(320, 320)
        self.items = []
        self.heading = None
        self.range_m = 100
        self.angle = 0.0
        self.running = False
        self.target = None
        self._hits = []
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._turn)
        self.timer.start(33)

    def _turn(self):
        if self.running and self.isVisible():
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
        near = min(self._hits, key=lambda h: (h[0].x() - pos.x()) ** 2 + (h[0].y() - pos.y()) ** 2, default=None)
        if near is not None and (near[0].x() - pos.x()) ** 2 + (near[0].y() - pos.y()) ** 2 < 18 ** 2:
            self.picked.emit(near[1])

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
        p.setFont(theme.ui_font(8))
        p.setPen(theme.qcolor(theme.MUTED, 200))
        p.drawText(QRectF(8, 6, w - 16, 16), Qt.AlignmentFlag.AlignLeft,
                   "Heading up" if self.heading is not None else "North up (start moving to turn with you)")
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
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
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
        sl.addWidget(label("FLAGGED DEVICES", "section", 9))
        self.flagged = SignalList()
        sl.addWidget(self.flagged, 2)
        sl.addWidget(label("ALERTS", "section", 9))
        self.alerts = QListWidget()
        self.alerts_hint = EmptyHint(self.alerts, "Alerts of this Recon session show here.")
        sl.addWidget(self.alerts, 1)
        body.addWidget(side, 3)
        root.addLayout(body, 1)


    def set_shape(self, shape):
        super().set_shape(shape)
        narrow = shape == "narrow"
        stack(self.body, narrow)
        self.side.setMinimumWidth(0 if narrow else 320)
        small = shape != "wide"
        self.radar.setMinimumSize(220 if small else 320, 200 if small else 320)
        self.body.setStretch(0, 6 if narrow else 5)
        self.body.setStretch(1, 4 if narrow else 3)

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
        self.radar.set_items(radar_items(ctl, devices), ctl.heading())
        flagged = [d for d in devices if d.get("category")]
        self.flagged.clear()
        keep = set()
        for d in flagged[:200]:
            key = (d["transport"], d["address"])
            steady = ctl.signal(key, d.get("rssi")) if d.get("rssi") is not None else None
            keep.add(key)
            self.flagged.set_level(key, closeness(steady))
            title = "%s%s" % ("FOLLOWING?  " if d.get("follow") else "",
                              d.get("label") or recon.CATEGORY_LABELS.get(d["category"]))
            detail = "%s  ·  %s" % (d.get("name") or d["address"], recon.CONFIDENCE_NAMES.get(d.get("confidence"), ""))
            if steady is not None:
                detail += "  ·  about %d m" % round(rssi_distance(steady, d["transport"]))
            item = QListWidgetItem("%s\n%s  ·  %s dBm" % (title, detail, steady if steady is not None else "?"))
            item.setData(DEVICE, {"key": key, "title": title, "detail": detail, "signal": steady,
                                  "color": threat_color(d)})
            item.setForeground(QColor(threat_color(d)))
            self.flagged.addItem(item)
        self.flagged.forget(keep)
        if not flagged:
            self.flagged.addItem(QListWidgetItem("Nothing flagged yet." if running else "Start Recon to watch."))
        alerts = list(r.alerts)
        self.alerts.clear()
        for a in alerts[:50]:
            item = QListWidgetItem("%s  %s  ·  %s" % (time.strftime("%H:%M:%S", time.localtime(a["time"])),
                                                     a["label"], a.get("name") or a["address"]))
            strong = a["confidence"] >= recon.STRONG or a.get("follow")
            item.setForeground(QColor(theme.RED if strong else theme.AMBER))
            self.alerts.addItem(item)
