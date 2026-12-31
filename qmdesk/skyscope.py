"""The sky as a radar scope: you in the middle, north up, rings of distance, and every plane where it is from you.

Drawn two ways by the Aircraft tab. Small, in a corner of the map, it keeps the whole sky in sight while the map
follows one plane or is zoomed in: the frame on it is what the map shows, and a tap brings every plane back. Large,
over the map, it is the Radar view: the same planes with no streets, which also works with no map for where you are."""

import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (QColor, QConicalGradient, QFont, QPainter, QPainterPath, QPen, QPixmap, QPolygonF,
                           QRadialGradient)
from PySide6.QtWidgets import QWidget

from . import theme
from .locate import bearing_distance

RINGS = 4
STEPS = (1, 2, 5, 10, 15, 20, 25, 30, 40, 50, 75, 100, 150)     # one ring to the next, in miles or kilometres
NEAR_REACH = {True: 20, False: 40}      # the furthest ring of "Near me", in miles or kilometres
SWEEP_SECONDS = 6.0                     # one turn of the sweep
TAP_PX = 28


def unit_metres(miles):
    return 1609.344 if miles else 1000.0


def ring_step(furthest, miles):
    """The distance between two rings (in miles or kilometres) that keeps a plane this many metres away on the scope."""
    reach = max(0.0, furthest) / unit_metres(miles)
    return next((s for s in STEPS if s * RINGS >= reach), STEPS[-1])


class SkyScope(QWidget):
    picked = Signal(str)
    opened = Signal()                   # the small one was tapped: show every plane

    def __init__(self, sky, large=False):
        super().__init__(sky)
        self.sky, self.large = sky, large
        self.setProperty("map_tap", True)       # a finger on it is a tap on it, not a drag of the map under it
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.miles = False
        self.step = None                # a distance between rings chosen by hand; None: as far as the furthest plane
        self._auto = STEPS[3]
        self._face = self._face_key = None
        self._wheel = 0
        if not large:
            self.setToolTip("Every plane around you. The frame is what the map shows. Tap to show them all.")
        self.hide()

    # What is on it
    def centre(self):
        """The place in the middle: you, or with no GPS fix the middle of the planes."""
        if self.sky.position:
            return self.sky.now_shown()[:2]
        spots = [(p[1], p[2]) for p in self.sky.planes]
        if not spots:
            return None
        return sum(s[0] for s in spots) / len(spots), sum(s[1] for s in spots) / len(spots)

    def rows(self):
        """[(plane, bearing, metres)] from the middle, each where the map would draw it now."""
        middle = self.centre()
        if middle is None:
            return []
        now, out = self.sky.clock(), []
        for plane in self.sky.planes:
            try:
                bearing, metres = bearing_distance(middle, self.sky.spot(plane[0], plane[1], plane[2], now))
            except Exception:
                continue                # a garbled position: left out, never the whole sky with it
            if math.isfinite(bearing) and math.isfinite(metres):
                out.append((plane, bearing, metres))
        return out

    def fit(self, rows):
        """The rings grow as soon as a plane is past the last one, and close in only once there is room to spare."""
        far = max((metres for _p, _b, metres in rows), default=0.0)
        need = ring_step(far, self.miles)
        if need > self._auto or ring_step(far * 1.2, self.miles) < self._auto:
            self._auto = need if rows else STEPS[3]
        return self.ring()

    def ring(self):
        return self.step or self._auto

    def reach(self):
        """Metres from the middle to the last ring."""
        return self.ring() * RINGS * unit_metres(self.miles)

    def zoom_by(self, by):
        """By hand: closer (1) or further (-1)."""
        now = self.ring()
        at = STEPS.index(now) if now in STEPS else 3
        self.step = STEPS[max(0, min(len(STEPS) - 1, at - by))]
        self.update()

    def near(self, on):
        self.step = NEAR_REACH[bool(self.miles)] // RINGS if on else None
        self.update()

    # Drawing
    def frame(self):
        w, h = self.width(), self.height()
        if not self.large:
            return QPointF(w / 2, h / 2), min(w, h) / 2 - 3
        top, bottom, side = 60, 24, 24  # the letters around it clear of the buttons over it
        r = max(30.0, min((w - 2 * side) / 2, (h - top - bottom) / 2))
        return QPointF(w / 2, top + (h - top - bottom) / 2), r

    def place(self, c, r, bearing, metres):
        """(point, whether it is past the last ring: then it waits on the rim)."""
        k = metres / self.reach()
        a = math.radians(bearing)
        d = r * min(1.0, k)
        return QPointF(c.x() + d * math.sin(a), c.y() - d * math.cos(a)), k > 1.0

    def face(self):
        """Its face, rings, spokes and the ring distances: drawn once for a size and a range."""
        key = (self.width(), self.height(), self.devicePixelRatioF(), self.ring(), self.miles, theme.NAME)
        if key == self._face_key:
            return self._face
        dpr = self.devicePixelRatioF()
        pix = QPixmap(max(1, round(self.width() * dpr)), max(1, round(self.height() * dpr)))
        pix.setDevicePixelRatio(dpr)
        pix.fill(QColor(theme.PANEL) if self.large else Qt.GlobalColor.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c, r = self.frame()
        back = QRadialGradient(c, r)
        back.setColorAt(0, QColor(theme.RADAR_IN))
        back.setColorAt(1, QColor(theme.RADAR_OUT))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(back)
        p.drawEllipse(c, r, r)
        p.setBrush(Qt.BrushStyle.NoBrush)
        if self.large:
            p.setPen(QPen(theme.qcolor(theme.GOLD, 22), 9))
            p.drawEllipse(c, r + 5, r + 5)
        p.setPen(QPen(theme.qcolor(theme.GOLD, 30), 1))
        for a in range(0, 360, 30 if self.large else 90):
            s, k = math.sin(math.radians(a)), math.cos(math.radians(a))
            p.drawLine(QPointF(c.x() + s * r * 0.06, c.y() - k * r * 0.06), QPointF(c.x() + s * r, c.y() - k * r))
        rings = range(1, RINGS + 1) if self.large else (RINGS // 2, RINGS)
        for i in rings:
            p.setPen(QPen(theme.qcolor(theme.GOLD, 95 if i == RINGS else 48), 1))
            p.drawEllipse(c, r * i / RINGS, r * i / RINGS)
        unit = "mi" if self.miles else "km"
        if self.large:
            for a in range(0, 360, 10):
                s, k = math.sin(math.radians(a)), math.cos(math.radians(a))
                inner = r - (7 if a % 30 == 0 else 3)
                p.setPen(QPen(theme.qcolor(theme.GOLD, 90 if a % 30 == 0 else 50), 1))
                p.drawLine(QPointF(c.x() + s * inner, c.y() - k * inner), QPointF(c.x() + s * r, c.y() - k * r))
            p.setFont(theme.ui_font(7.5, QFont.Weight.DemiBold))
            for i in rings if r >= 130 else (RINGS // 2, RINGS):      # a small one has no room for every distance
                ring_plate(p, QPointF(c.x() + r * i / RINGS * 0.7071, c.y() - r * i / RINGS * 0.7071),
                           "%d %s" % (self.ring() * i, unit), theme.RADAR_OUT)
            p.setPen(QColor(theme.GOLD))
            p.setFont(theme.ui_font(9, QFont.Weight.Bold))
            for a, letter in ((0, "N"), (90, "E"), (180, "S"), (270, "W")):
                s, k = math.sin(math.radians(a)), math.cos(math.radians(a))
                p.setPen(theme.qcolor(theme.GOLD, 255 if letter == "N" else 150))
                p.drawText(QRectF(c.x() + s * (r + 13) - 10, c.y() - k * (r + 13) - 9, 20, 18),
                           Qt.AlignmentFlag.AlignCenter, letter)
        else:
            p.setFont(theme.ui_font(7, QFont.Weight.Bold))
            p.setPen(QColor(theme.GOLD))
            p.drawText(QRectF(c.x() - 10, c.y() - r + 2, 20, 12), Qt.AlignmentFlag.AlignCenter, "N")
            ring_plate(p, QPointF(c.x(), c.y() + r - 11), "%d %s" % (self.ring() * RINGS, unit), theme.RADAR_OUT)
        p.end()
        self._face, self._face_key = pix, key
        return pix

    def paintEvent(self, _event):
        rows = self.rows()
        self.fit(rows)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        try:
            p.drawPixmap(0, 0, self.face())
            c, r = self.frame()
            if self.large:
                self._paint_large(p, c, r, rows)
            else:
                self._paint_small(p, c, r, rows)
        finally:
            p.end()

    def _paint_small(self, p, c, r, rows):
        self._paint_view(p, c, r)
        for plane, bearing, metres in reversed(rows):
            pt, _past = self.place(c, r, bearing, metres)
            chosen = plane[0] == self.sky.selected
            p.setPen(QPen(QColor(0, 0, 0, 190), 1))
            p.setBrush(self.sky.color_of(plane))
            p.drawEllipse(pt, 3.6 if chosen else 2.7, 3.6 if chosen else 2.7)
            if chosen:
                p.setPen(QPen(QColor(theme.TEXT), 1.4))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(pt, 7, 7)
        self._paint_you(p, c, 4.5)

    def _paint_view(self, p, c, r):
        """The part of the sky the map shows, as a frame."""
        middle = self.centre()
        if middle is None:
            return
        south, west, north, east = self.sky.geo_bounds()
        corners = []
        for lat, lon in ((north, west), (north, east), (south, east), (south, west)):
            bearing, metres = bearing_distance(middle, (lat, lon))
            k = metres / self.reach() * r
            a = math.radians(bearing)
            corners.append(QPointF(c.x() + k * math.sin(a), c.y() - k * math.cos(a)))
        p.save()
        clip = QPainterPath()
        clip.addEllipse(c, r, r)
        p.setClipPath(clip)
        p.setPen(QPen(theme.qcolor(theme.TEXT, 200), 1.2))
        p.setBrush(theme.qcolor(theme.TEXT, 22))
        p.drawPolygon(QPolygonF(corners))
        p.restore()

    def _paint_you(self, p, c, size):
        if not self.sky.position:
            return
        heading = self.sky.position[2] if len(self.sky.position) > 2 else None
        arrow = QPainterPath(QPointF(0, -size * 1.5))
        arrow.lineTo(size, size)
        arrow.lineTo(0, size * 0.45)
        arrow.lineTo(-size, size)
        arrow.closeSubpath()
        p.save()
        p.translate(c)
        p.rotate(heading or 0)
        p.setPen(QPen(QColor(theme.MARK_EDGE), 1))
        p.setBrush(QColor(theme.GOLD))
        p.drawPath(arrow)
        p.restore()

    def _paint_large(self, p, c, r, rows):
        if self.sky.motion:
            turn = (time.monotonic() / SWEEP_SECONDS % 1.0) * 360.0
            wedge = QConicalGradient(c, 90 - turn)      # it fades behind the line, anticlockwise
            wedge.setColorAt(0.0, theme.qcolor(theme.GOLD, 46))
            wedge.setColorAt(0.13, theme.qcolor(theme.GOLD, 0))
            wedge.setColorAt(1.0, theme.qcolor(theme.GOLD, 0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(wedge)
            p.drawEllipse(c, r, r)
        self._paint_you(p, c, 7)
        labels, room = [], []
        for plane, bearing, metres in reversed(rows):
            pt, past = self.place(c, r, bearing, metres)
            self.sky.draw_icon(p, plane, pt, small=past)
            room.append(QRectF(pt.x() - 10, pt.y() - 10, 20, 20))
            labels.append((plane, pt))
        self.sky.draw_labels(p, [self.sky.label_of(plane, pt) for plane, pt in reversed(labels)], room, self.rect(),
                             self.sky.controls_over(self))
        if not self.sky.position and rows:
            p.setFont(theme.ui_font(8))
            p.setPen(QColor(theme.MUTED))
            p.drawText(QRectF(8, self.height() - 18, self.width() - 16, 16), Qt.AlignmentFlag.AlignLeft,
                       "No GPS fix: centred on the planes")
        self.sky.draw_hint(p)

    # Taps
    def mousePressEvent(self, event):
        event.accept()

    def mouseReleaseEvent(self, event):
        event.accept()
        if event.button() != Qt.MouseButton.LeftButton or not self.rect().contains(event.position().toPoint()):
            return
        if not self.large:
            self.opened.emit()
            return
        code = self.plane_at(event.position())
        if code is not None:
            self.picked.emit(code)

    def mouseDoubleClickEvent(self, event):
        event.accept()

    def plane_at(self, point):
        c, r = self.frame()
        best, code = TAP_PX * TAP_PX, None
        for plane, bearing, metres in self.rows():
            pt, _past = self.place(c, r, bearing, metres)
            far = (pt.x() - point.x()) ** 2 + (pt.y() - point.y()) ** 2
            if far <= best:
                best, code = far, plane[0]
        return code

    def wheelEvent(self, event):
        event.accept()
        if not self.large:
            return
        self._wheel += event.angleDelta().y()
        while abs(self._wheel) >= 120:
            by = 1 if self._wheel > 0 else -1
            self._wheel -= 120 * by
            self.zoom_by(by)


def ring_plate(p, at, text, back):
    """A ring's distance on a small plate, so what is under it never hides it."""
    wide = p.fontMetrics().horizontalAdvance(text) + 9
    plate = QRectF(at.x() - wide / 2, at.y() - 7, wide, 14)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(theme.qcolor(back, 205))
    p.drawRoundedRect(plate, 7, 7)
    p.setPen(theme.qcolor(theme.GOLD, 200))
    p.drawText(plate, Qt.AlignmentFlag.AlignCenter, text)
