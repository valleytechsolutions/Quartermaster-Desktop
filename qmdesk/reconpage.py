"""The Recon page: a radar of what is around you, the flagged devices beside it, and the same alerts and tones as
Quartermaster's Recon.

A Wi-Fi or Bluetooth radio cannot tell direction, so a device's place round the scope only keeps it apart from the
others. Its distance from the middle is its signal: the stronger, the closer."""

import hashlib
import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QConicalGradient, QFont, QPainter, QPen, QRadialGradient
from PySide6.QtWidgets import QHBoxLayout, QListWidget, QListWidgetItem, QVBoxLayout, QWidget

from quartermaster import recon

from . import theme
from .widgets import Banner, Page, StatCard, button, card, fmt_time, label

STRONGEST, WEAKEST = -35, -100


def place(address):
    """A steady angle for an address, in degrees."""
    return int(hashlib.sha1(address.encode()).hexdigest()[:6], 16) % 360


def threat_color(device):
    if device.get("follow") or (device.get("category") and device.get("confidence", 0) >= recon.STRONG):
        return theme.RED
    if device.get("category"):
        return theme.AMBER
    return theme.BLE_COLOR if device.get("transport") == "ble" else theme.WIFI_COLOR


class Radar(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(320, 320)
        self.devices = []
        self.angle = 0.0
        self.running = False
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._turn)
        self.timer.start(33)

    def _turn(self):
        if self.running and self.isVisible():
            self.angle = (self.angle + 3.0) % 360
            self.update()

    def set_devices(self, devices):
        self.devices = devices
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        r = min(w, h) / 2 - 18
        c = QPointF(w / 2, h / 2)
        back = QRadialGradient(c, r)
        back.setColorAt(0, QColor("#141a12"))
        back.setColorAt(1, QColor("#0b0d0b"))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(back)
        p.drawEllipse(c, r, r)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setFont(theme.ui_font(7.5))
        for k, dbm in ((0.25, -50), (0.5, -65), (0.75, -80), (1.0, -100)):
            p.setPen(QPen(theme.qcolor(theme.GOLD, 45), 1))
            p.drawEllipse(c, r * k, r * k)
            p.setPen(theme.qcolor(theme.GOLD, 110))
            p.drawText(QPointF(c.x() + 4, c.y() - r * k + 12), "%d dBm" % dbm)
        p.setPen(QPen(theme.qcolor(theme.GOLD, 30), 1))
        for a in range(0, 360, 30):
            rad = math.radians(a)
            p.drawLine(c, QPointF(c.x() + math.cos(rad) * r, c.y() + math.sin(rad) * r))
        if self.running:
            cone = QConicalGradient(c, -self.angle)
            cone.setColorAt(0.0, theme.qcolor(theme.GOLD, 110))
            cone.setColorAt(0.10, theme.qcolor(theme.GOLD, 0))
            cone.setColorAt(1.0, theme.qcolor(theme.GOLD, 0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(cone)
            p.drawEllipse(c, r, r)
        now = time.time()
        # Name only the most pressing flagged devices, so the labels stay readable.
        named = {id(d) for d in sorted((d for d in self.devices if d.get("category") and d.get("rssi") is not None),
                                       key=lambda d: (d.get("follow", False), d.get("confidence", 0), d["rssi"]),
                                       reverse=True)[:8]}
        for d in sorted(self.devices, key=lambda d: bool(d.get("category"))):
            rssi = d.get("rssi")
            if rssi is None:
                continue
            k = (STRONGEST - max(WEAKEST, min(STRONGEST, rssi))) / (STRONGEST - WEAKEST)
            a = math.radians(place(d["address"]))
            pt = QPointF(c.x() + math.cos(a) * r * (0.06 + 0.94 * k), c.y() + math.sin(a) * r * (0.06 + 0.94 * k))
            color = threat_color(d)
            age = now - d.get("last_seen", now)
            alpha = 255 if age < 15 else 110
            flagged = bool(d.get("category"))
            size = 7 if flagged else 3.5
            if flagged:
                glow = QRadialGradient(pt, size * 3)
                glow.setColorAt(0, theme.qcolor(color, 120))
                glow.setColorAt(1, theme.qcolor(color, 0))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(glow)
                p.drawEllipse(pt, size * 3, size * 3)
            p.setPen(QPen(QColor(0, 0, 0, 200), 1.5) if flagged else Qt.PenStyle.NoPen)
            p.setBrush(theme.qcolor(color, alpha))
            p.drawEllipse(pt, size, size)
            if id(d) in named:
                p.setPen(theme.qcolor(theme.TEXT, alpha))
                p.setFont(theme.ui_font(8.5, QFont.Weight.DemiBold))
                p.drawText(QPointF(pt.x() + 10, pt.y() + 4), d.get("label") or recon.CATEGORY_LABELS.get(
                    d["category"], d["category"]))
        p.setPen(QPen(QColor(theme.GOLD), 2))
        p.setBrush(QColor(theme.GOLD))
        p.drawEllipse(c, 4, 4)
        if not self.running:
            p.setPen(QColor(theme.MUTED))
            p.setFont(theme.ui_font(11, QFont.Weight.DemiBold))
            p.drawText(QRectF(0, c.y() + 20, w, 30), Qt.AlignmentFlag.AlignHCenter, "Recon is off")
        p.end()


class ReconPage(Page):
    title = "Recon"

    def __init__(self, ctl, parent=None):
        super().__init__(ctl, parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)
        stats = QHBoxLayout()
        self.s_flag = StatCard("Flagged now", theme.AMBER)
        self.s_strong = StatCard("Strong signatures", theme.RED)
        self.s_follow = StatCard("Following you?", theme.RED)
        self.s_wifi = StatCard("Wi-Fi around", theme.WIFI_COLOR)
        self.s_ble = StatCard("Bluetooth around", theme.BLE_COLOR)
        self.s_time = StatCard("Watching for", theme.TEXT)
        for s in (self.s_flag, self.s_strong, self.s_follow, self.s_wifi, self.s_ble, self.s_time):
            stats.addWidget(s, 1)
        root.addLayout(stats)
        self.banner = Banner(quiet_button=False)
        root.addWidget(self.banner)
        body = QHBoxLayout()
        body.setSpacing(12)
        radar_card, rl = card()
        self.radar = Radar()
        rl.addWidget(self.radar, 1)
        legend = QHBoxLayout()
        for color, text in ((theme.RED, "Strong / following"), (theme.AMBER, "Flagged"),
                            (theme.WIFI_COLOR, "Wi-Fi"), (theme.BLE_COLOR, "Bluetooth")):
            dot = label("●")
            dot.setStyleSheet("color: %s;" % color)
            legend.addWidget(dot)
            legend.addWidget(label(text, "muted", 8.5))
            legend.addSpacing(8)
        legend.addStretch(1)
        rl.addLayout(legend)
        body.addWidget(radar_card, 3)
        side, sl = card()
        sl.addWidget(label("FLAGGED DEVICES", "section", 9))
        self.flagged = QListWidget()
        sl.addWidget(self.flagged, 2)
        sl.addWidget(label("ALERTS", "section", 9))
        self.alerts = QListWidget()
        sl.addWidget(self.alerts, 1)
        body.addWidget(side, 2)
        root.addLayout(body, 1)
        self._hidden = None
        self.banner.hidden_by_user.connect(self._hide_alert)

    def _hide_alert(self):
        alerts = self.ctl.recon.alerts
        self._hidden = alerts[0] if alerts else None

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
        self.radar.set_devices(devices)
        flagged = [d for d in devices if d.get("category")]
        self.flagged.clear()
        for d in flagged[:200]:
            text = "%s%s\n%s  ·  %s  ·  %s dBm" % (
                "FOLLOWING?  " if d.get("follow") else "", d.get("label") or recon.CATEGORY_LABELS.get(d["category"]),
                d.get("name") or d["address"], recon.CONFIDENCE_NAMES.get(d.get("confidence"), ""),
                d.get("rssi") if d.get("rssi") is not None else "?")
            item = QListWidgetItem(text)
            item.setForeground(QColor(threat_color(d)))
            self.flagged.addItem(item)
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
        fresh = alerts[0] if running and alerts and r.clock() - alerts[0]["time"] <= 10 else None
        if fresh is not None and fresh is not self._hidden:
            strong = fresh["confidence"] >= recon.STRONG or fresh.get("follow")
            self.banner.show_alert(("FOLLOWING?  " if fresh.get("follow") else "") + fresh["label"],
                                   "%s  ·  %s" % (fresh.get("name") or fresh["address"],
                                                  recon.CONFIDENCE_NAMES[fresh["confidence"]]),
                                   fresh.get("rssi"), strong)
        else:
            self.banner.hide()
