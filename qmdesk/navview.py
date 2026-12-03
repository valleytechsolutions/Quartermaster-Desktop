"""What turn-by-turn guidance looks like: turn arrows, and the banner over the Wardrive map with the next turn,
how far it is, the street, the turn after it, and how much of the drive is left."""

import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QProgressBar, QVBoxLayout

from . import theme
from .guidance import fmt_distance, fmt_duration, turn_angle
from .widgets import button, label

# The banner keeps its own bright colours on its dark glass, the same in every theme.
GO, DONE, OFF = "#f5b301", "#3ddc84", "#ffb02e"
ANGLES = {"straight": 0, "continue": 0, "depart": 0, "slight": 35, "turn": 90, "sharp": 140}


def draw_turn(p, rect, kind, side, color, angle=None):
    """A road-sign arrow for one maneuver, drawn into rect."""
    w, h = rect.width(), rect.height()
    s = min(w, h)
    cx, cy = rect.center().x(), rect.center().y()
    pen = QPen(QColor(color), s * 0.12, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    if kind in ("arrive", "stop"):
        p.setBrush(QColor(color))
        p.setPen(Qt.PenStyle.NoPen)
        pin = QPainterPath()
        r = s * 0.24
        top = QPointF(cx, cy - s * 0.12)
        pin.addEllipse(top, r, r)
        tail = QPainterPath(QPointF(cx - r * 0.8, top.y() + r * 0.55))
        tail.lineTo(cx, cy + s * 0.4)
        tail.lineTo(cx + r * 0.8, top.y() + r * 0.55)
        tail.closeSubpath()
        p.drawPath(pin.united(tail))
        p.setBrush(QColor(theme.BG))
        p.drawEllipse(top, r * 0.42, r * 0.42)
        p.restore()
        return
    if kind == "uturn":
        sign = -1 if side == "left" else 1
        path = QPainterPath(QPointF(cx - sign * s * 0.2, cy + s * 0.38))
        path.lineTo(cx - sign * s * 0.2, cy - s * 0.05)
        path.arcTo(QRectF(cx - s * 0.2, cy - s * 0.25, s * 0.4, s * 0.4), 180 if sign > 0 else 0,
                   -180 if sign > 0 else 180)
        path.lineTo(cx + sign * s * 0.2, cy + s * 0.12)
        p.drawPath(path)
        tip = QPointF(cx + sign * s * 0.2, cy + s * 0.3)
        _head(p, tip, 180, s, color)
        p.restore()
        return
    a = ANGLES.get(kind, 0) if angle is None else max(-150, min(150, angle))
    if angle is None and side == "left":
        a = -a
    # Stem up from the bottom, then bend toward the new direction.
    stem = QPointF(cx, cy + s * 0.42)
    knee = QPointF(cx, cy + s * 0.02)
    rad = math.radians(a)
    reach = s * 0.36
    tip = QPointF(knee.x() + math.sin(rad) * reach, knee.y() - math.cos(rad) * reach)
    path = QPainterPath(stem)
    path.lineTo(knee)
    path.lineTo(tip)
    p.drawPath(path)
    _head(p, tip, a, s, color)
    p.restore()


def _head(p, tip, angle, s, color):
    p.save()
    p.translate(tip)
    p.rotate(angle)
    head = QPainterPath(QPointF(0, -s * 0.13))
    head.lineTo(s * 0.15, s * 0.08)
    head.lineTo(-s * 0.15, s * 0.08)
    head.closeSubpath()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(color))
    p.drawPath(head)
    p.restore()


def turn_pixmap(kind, side, size=28, color=theme.TEXT, angle=None):
    ratio = 2.0
    pm = QPixmap(int(size * ratio), int(size * ratio))
    pm.setDevicePixelRatio(ratio)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    draw_turn(p, QRectF(0, 0, size, size), kind, side, color, angle)
    p.end()
    return pm


class TurnIcon(QLabel):
    def __init__(self, size, parent=None):
        super().__init__(parent)
        self.size_px = size
        self.setFixedSize(size, size)
        self.kind = None

    def show_turn(self, kind, side, color=theme.TEXT, angle=None):
        key = (kind, side, color, angle)
        if key != self.kind:
            self.kind = key
            self.setPixmap(turn_pixmap(kind, side, self.size_px, color, angle))


class NavBanner(QFrame):
    """The next turn, big enough to read at a glance from the driver's seat of an 8" screen."""

    ended = Signal()
    voice_toggled = Signal(bool)
    rest = Signal()             # Drive the missed: at the end of a plan, its streets not driven yet

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("navBanner")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(14)
        self.icon = TurnIcon(64)
        lay.addWidget(self.icon, 0, Qt.AlignmentFlag.AlignVCenter)
        text = QVBoxLayout()
        text.setSpacing(0)
        self.distance = label("", None, 22, QFont.Weight.Bold)
        self.what = label("", None, 13, QFont.Weight.DemiBold)
        self.what.setWordWrap(True)
        self.then = QHBoxLayout()
        self.then.setSpacing(6)
        self.then_icon = TurnIcon(18)
        self.then_text = label("", "muted", 10)
        # At the end of a plan with streets missed, in the place of the turn after. (The Wardrive map puts it in its
        # own bottom row, where it has room however short the map is.)
        self.b_rest = button("Drive the missed", "primary", self.rest.emit)
        self.b_rest.setToolTip("Plan a drive over the streets of this plan not driven yet, and follow it")
        self.b_rest.setMinimumHeight(38)
        self.b_rest.hide()
        self.then.addWidget(self.b_rest)
        self.then.addWidget(self.then_icon)
        self.then.addWidget(self.then_text, 1)
        text.addWidget(self.distance)
        text.addWidget(self.what)
        text.addLayout(self.then)
        lay.addLayout(text, 1)
        side = QVBoxLayout()
        side.setSpacing(6)
        self.left = label("", None, 11, QFont.Weight.DemiBold)
        self.left.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.arrive = label("", "muted", 9.5)
        self.arrive.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(6)
        self.bar.setFixedWidth(170)
        buttons = QHBoxLayout()
        buttons.setSpacing(6)
        buttons.addStretch(1)
        self.b_voice = button("Voice", "filter", lambda on: self.voice_toggled.emit(on), checkable=True)
        self.b_voice.setToolTip("Speak the directions")
        self.b_end = button("End", "danger", self.ended.emit)
        buttons.addWidget(self.b_voice)
        buttons.addWidget(self.b_end)
        side.addWidget(self.left)
        side.addWidget(self.arrive)
        side.addWidget(self.bar, 0, Qt.AlignmentFlag.AlignRight)
        side.addLayout(buttons)
        lay.addLayout(side)
        self._tone(GO)

    def _tone(self, color):
        # Always dark, like a satnav screen, whatever the theme: it reads at a glance over any map.
        self.setStyleSheet("#navBanner { background: rgba(12, 14, 19, 240); border: 1px solid rgba(255,255,255,40); "
                           "border-left: 5px solid %s; border-radius: 12px; } #navBanner QLabel { color: #f1f3f7; "
                           "background: transparent; }" % color)
        for muted in (self.then_text, self.arrive):
            muted.setStyleSheet("color: #a7adbb;")
        self.distance.setStyleSheet("color: %s;" % color)

    def set_compact(self, compact):
        """A narrow map (a portrait screen): a smaller arrow and type, and the times under the turn."""
        if getattr(self, "_compact", None) == compact:
            return
        self._compact = compact
        self.icon.size_px = 44 if compact else 64
        self.icon.setFixedSize(self.icon.size_px, self.icon.size_px)
        self.icon.kind = None
        self.distance.setFont(theme.ui_font(17 if compact else 22, QFont.Weight.Bold))
        self.what.setFont(theme.ui_font(11 if compact else 13, QFont.Weight.DemiBold))
        self.bar.setFixedWidth(110 if compact else 170)

    def set_voice(self, on, available=True):
        self.b_voice.blockSignals(True)
        self.b_voice.setChecked(on)
        self.b_voice.blockSignals(False)
        self.b_voice.setEnabled(available)
        if not available:
            self.b_voice.setToolTip("Install speech-dispatcher or espeak-ng to hear the directions")

    def show_state(self, st, heading=None):
        imperial = st["imperial"]
        left, eta = st["remaining"], st["eta"]
        self.left.setText("%s left  ·  %s" % (fmt_distance(left, imperial), fmt_duration(eta)))
        self.arrive.setText("Arrive about %s  ·  %d%% done" % (time.strftime("%H:%M", time.localtime(time.time() + eta)),
                                                               round(st["done"] * 100)))
        self.bar.setValue(int(st["done"] * 1000))
        missed = st.get("missed") if st["arrived"] else None
        if missed:
            busy = bool(st.get("rest_busy"))
            self._offer("Planning the streets missed…" if busy else "Drive the %s missed" % fmt_distance(
                missed, imperial), not busy)
        else:
            self._offer(None)
        if st["arrived"]:
            self._tone(DONE)
            self.icon.show_turn("arrive", "", DONE)
            if missed:
                self.distance.setText("End of the plan")
                self.what.setText("About %s of its streets were missed (%d%% driven)." % (
                    fmt_distance(missed, imperial), int(st.get("share", 0.0) * 100)))
            else:
                self.distance.setText("Plan complete")
                self.what.setText("Every street of this plan is driven. End the directions, or keep driving.")
            self._then(None)
            self.left.setText("%s driven" % fmt_distance(st["length"], imperial))
            return
        if st["off_route"]:
            self._tone(OFF)
            back = st.get("back")
            if back:
                b, d = back
                rel = turn_angle(heading, b) if heading is not None else None
                self.icon.show_turn("turn", "", OFF, rel if rel is not None else 0)
                self.distance.setText("Off the plan")
                where = ""
                if rel is not None:
                    where = " ahead" if abs(rel) < 30 else (" behind you" if abs(rel) > 150 else
                                                            (" to your right" if rel > 0 else " to your left"))
                self.what.setText("The plan line is %s%s." % (fmt_distance(d, imperial), where))
            else:
                self.icon.show_turn("turn", "", OFF, 0)
                self.distance.setText("Off the plan")
                self.what.setText("Head back to the purple line.")
            self._then(None, "Finding the way back along the streets…" if st["rerouting"] else
                       "Turns come back when you rejoin the plan.")
            return
        self._tone(GO)
        m = st["next"]
        if m is None:
            self.icon.show_turn("straight", "", GO)
            self.distance.setText("")
            self.what.setText("Follow the plan")
            self._then(None)
            return
        self.icon.show_turn(m.kind, m.side, GO)
        self.distance.setText(fmt_distance(max(0.0, st["to_next"]), imperial))
        self.what.setText(m.instruction())
        self._then(st["then"])

    def _offer(self, text, enabled=True):
        """The Drive the missed button: shown with text, hidden with None. Changed only when it changes."""
        if text is None:
            if not self.b_rest.isHidden():
                self.b_rest.hide()
            return
        if self.b_rest.text() != text:
            self.b_rest.setText(text)
        self.b_rest.setEnabled(enabled)
        if self.b_rest.isHidden():
            self.b_rest.show()

    def _then(self, m, text=None):
        if m is None:
            self.then_icon.setVisible(False)
            self.then_text.setText(text or "")
            return
        self.then_icon.setVisible(True)
        self.then_icon.show_turn(m.kind, m.side, "#a7adbb")
        self.then_text.setText("Then " + m.short())
