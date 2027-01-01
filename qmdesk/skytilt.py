"""The sky in 3D: the map laid flat like a table, seen from the side, and every plane standing over it as high as it
flies. A line drops from each plane to the place on the map it is over, its shadow lies there, and the way it came is
a ribbon that climbs and falls with it. The heights have a scale of their own, up to 45,000 feet.

It is drawn with QPainter from the same tiles as the flat map, so it needs no graphics card, works with either map
engine and works with no internet. The range, the middle and the taps are the radar's (skyscope.SkyScope)."""

import math
import time

import numpy as np
from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (QBrush, QColor, QEventPoint, QFont, QImage, QInputDevice, QLinearGradient, QPainter,
                           QPainterPath, QPen, QPixmap, QPolygonF, QRadialGradient, QTransform)

from . import theme
from .skyscope import RINGS, TAP_PX, SkyScope, ring_plate
from .tilemap import DRAG_SLOP, mercator, metres_per_world_px, world_px

TOP_FEET = 45000            # the top of the height scale
LEVELS = (10000, 20000, 30000, 40000)
HIGH = 0.62                 # how high that is, as a share of the map's radius
AWAY = 3.0                  # how far away the eye is, in radii of the map: closer bends the map more
TURN, TILT = 0.0, 34.0      # the view at first: north up, seen from 34 degrees above the ground
LOW_TILT = 24.0             # the same on a map much wider than it is high, where it makes the most of the room
LOWEST, STEEPEST = 12.0, 85.0
FADE = 0.93                 # the map fades out from here to its rim
WAIT_S = (0.2, 3.0)         # while tiles are missing, the ground is drawn again after this; after a while, less often


class View:
    """The eye: turns a place (east, north and up from the middle, in radii of the map) into a point on the screen."""

    def __init__(self, area, turn=TURN, tilt=TILT):
        self.turn, self.tilt = turn, tilt
        a, e = math.radians(turn), math.radians(tilt)
        self.sa, self.ca, self.se, self.ce = math.sin(a), math.cos(a), math.sin(e), math.cos(e)
        self.r, self.cx, self.cy = 1.0, 0.0, 0.0
        # As large as the area takes, with the whole map and the top of the height scale in it.
        pts = [self.at(math.sin(math.radians(b)), math.cos(math.radians(b)), up)
               for b in range(0, 360, 10) for up in (0.0, HIGH)]
        left, right = min(p.x() for p in pts), max(p.x() for p in pts)
        top, bottom = min(p.y() for p in pts), max(p.y() for p in pts)
        self.r = max(20.0, min(area.width() / (right - left), area.height() / (bottom - top)))
        self.cx = area.center().x() - (left + right) / 2 * self.r
        self.cy = area.center().y() - (top + bottom) / 2 * self.r

    def depth(self, x, y, up=0.0):
        return AWAY + (x * self.sa + y * self.ca) * self.ce - up * self.se

    def at(self, x, y, up=0.0):
        right, far = x * self.ca - y * self.sa, x * self.sa + y * self.ca
        k = AWAY / max(0.05, AWAY + far * self.ce - up * self.se)
        return QPointF(self.cx + right * k * self.r, self.cy - (far * self.se + up * self.ce) * k * self.r)

    def many(self, x, y, up):
        """at() for numpy arrays: (screen x, screen y)."""
        right, far = x * self.ca - y * self.sa, x * self.sa + y * self.ca
        k = AWAY / np.maximum(0.05, AWAY + far * self.ce - up * self.se) * self.r
        return self.cx + right * k, self.cy - (far * self.se + up * self.ce) * k

    def flat(self, size, up=0.0):
        """The transform that lays a square picture of size pixels (north up, the map's radius to each side) down at
        a height."""
        s = 2.0 / size
        # x = u s - 1, y = 1 - v s: right, far and the depth are all linear in u and v.
        right = (s * self.ca, s * self.sa, -self.ca - self.sa)
        far = (s * self.sa, -s * self.ca, self.ca - self.sa)
        w = [c * self.ce for c in far]
        w[2] += AWAY - up * self.se
        rise = [c * self.se for c in far]
        rise[2] += up * self.ce
        k = AWAY * self.r
        x = [self.cx * w[i] + k * right[i] for i in range(3)]
        y = [self.cy * w[i] - k * rise[i] for i in range(3)]
        return QTransform(x[0], y[0], w[0], x[1], y[1], w[1], x[2], y[2], w[2])


class SkyTilt(SkyScope):
    """Drag to turn it and tilt it, the wheel or two fingers for the range, a double tap to put it straight."""

    def __init__(self, sky):
        super().__init__(sky, large=True)
        self.turn, self.tilt = TURN, None           # tilt: None until it is tilted by hand
        self._drag = None
        self._pinch = None
        self._ground = self._ground_key = None      # the flat map, a picture
        self._laid_count = 0
        self._laid = self._laid_key = None          # the same laid down, with its rings and its scale
        self._ways_shown = self._ways_key = self._ways_of = None
        self._short, self._try_at, self._waits = False, 0.0, 0
        self._again = QTimer(self)
        self._again.setSingleShot(True)
        self._again.timeout.connect(self.update)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_AcceptTouchEvents)
        self.setAccessibleName("The sky in 3D")

    # Where things are
    def view(self):
        area = QRectF(26, 50, max(80, self.width() - 78), max(60, self.height() - 84))
        tilt = self.tilt if self.tilt is not None else LOW_TILT if area.width() > area.height() * 1.9 else TILT
        return View(area, self.turn, tilt)

    def zoom_level(self, middle, radius):
        """The map zoom, whole or not, at which the rim is radius pixels from the middle."""
        return math.log2(metres_per_world_px(middle[0], 0) * radius / self.reach())

    def spots(self, v):
        """[(plane, point in the air, point on the ground under it, east, north, up, in range)], the furthest from
        the eye first."""
        middle = self.centre()
        if middle is None:
            return []
        now, out = self.sky.clock(), []
        zoom = self.zoom_level(middle, 1.0)
        cx, cy = world_px(middle[0], middle[1], zoom)
        for plane in self.sky.planes:
            try:
                lat, lon = self.sky.spot(plane[0], plane[1], plane[2], now)
                x, y = world_px(lat, lon, zoom)
                x, y, up = x - cx, cy - y, self.up(plane[4])
                if not (math.isfinite(x) and math.isfinite(y)):
                    continue
            except Exception:
                continue                # a garbled position: left out, never the whole sky with it
            away = math.hypot(x, y)
            if away > 1.0:              # past the rim: it waits there
                x, y = x / away, y / away
            out.append((plane, v.at(x, y, up), v.at(x, y), x, y, up, away <= 1.0))
        out.sort(key=lambda s: -v.depth(s[3], s[4]))
        return out

    @staticmethod
    def up(feet):
        """A height in feet as a share of the map's radius. A height not sent, or a garbled one, stays in the scale."""
        if not isinstance(feet, (int, float)) or feet != feet:
            return 0.0
        return max(0.0, min(1.0, feet / TOP_FEET)) * HIGH

    def times(self):
        """How many times taller the heights are drawn than the distances."""
        return HIGH * self.reach() / (TOP_FEET * 0.3048)

    # The ground
    def _draw_ground(self, middle, radius):
        """The map around the middle as a round picture, from the tiles the flat map has. Drawn again only when it
        moves, its range changes or tiles were still on their way."""
        size = int(math.ceil(radius * 2))
        dpr = self.devicePixelRatioF()
        zoom = self.zoom_level(middle, radius)
        x, y = world_px(middle[0], middle[1], zoom)
        key = (round(x * 2), round(y * 2), round(zoom, 4), size, dpr, theme.NAME, self.sky.tiles_changed())
        now = time.monotonic()
        if key == self._ground_key and (not self._short or now < self._try_at):
            return self._ground
        self._waits = self._waits + 1 if key == self._ground_key else 0
        image = QImage(max(1, round(size * dpr)), max(1, round(size * dpr)), QImage.Format.Format_ARGB32_Premultiplied)
        image.setDevicePixelRatio(dpr)
        image.fill(QColor(theme.MAP_BG))
        p = QPainter(image)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self._short = self.sky.draw_ground(p, middle, zoom, size, size)
        fade = QRadialGradient(size / 2, size / 2, size / 2)
        fade.setColorAt(0, QColor(0, 0, 0, 255))
        fade.setColorAt(FADE, QColor(0, 0, 0, 255))
        fade.setColorAt(1, QColor(0, 0, 0, 0))
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
        p.fillRect(QRectF(0, 0, size, size), QBrush(fade))
        p.end()
        if self._short:
            wait = WAIT_S[self._waits > 40]
            self._try_at = now + wait
            self._again.start(int(wait * 1000) + 5)
        self._ground, self._ground_key = image, key
        self._laid = None
        return image

    def _lay(self, v, middle):
        """The map laid down with its rings, its compass and the scale of heights: the same picture until the view
        or the map moves."""
        ground = self._draw_ground(middle, v.r) if middle is not None else None
        dpr = self.devicePixelRatioF()
        key = (self.width(), self.height(), dpr, v.turn, v.tilt, self.ring(), self.miles, theme.NAME,
               self.sky.rings, middle is None)
        if self._laid is not None and key == self._laid_key:
            return self._laid
        pix = QPixmap(max(1, round(self.width() * dpr)), max(1, round(self.height() * dpr)))
        pix.setDevicePixelRatio(dpr)
        p = QPainter(pix)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        sky = QLinearGradient(0, 0, 0, self.height())
        sky.setColorAt(0, QColor(theme.PANEL))
        sky.setColorAt(1, QColor(theme.BG))
        p.fillRect(self.rect(), sky)
        if ground is not None:
            size = ground.deviceIndependentSize().width()
            p.save()
            p.setTransform(v.flat(size), True)
            p.drawImage(QRectF(0, 0, size, size), ground, QRectF(ground.rect()))
            p.restore()
        p.setBrush(Qt.BrushStyle.NoBrush)
        plates = []
        unit = "mi" if self.miles else "km"
        for i in range(1, RINGS + 1):
            if i < RINGS and not self.sky.rings:
                continue
            p.setPen(QPen(theme.qcolor(theme.GOLD, 150 if i == RINGS else 70), 1.4 if i == RINGS else 1))
            p.drawPolygon(self._circle(v, i / RINGS))
            if v.r >= 150 or i in (RINGS // 2, RINGS):
                a = math.radians(self.turn + 135)           # towards the eye, on the right
                plates.append((v.at(math.sin(a) * i / RINGS, math.cos(a) * i / RINGS),
                               "%d %s" % (self.ring() * i, unit)))
        self._draw_levels(p, v)
        p.setFont(theme.ui_font(7.5, QFont.Weight.DemiBold))
        for pt, words in plates:
            ring_plate(p, pt, words, theme.BG)
        p.setFont(theme.ui_font(9, QFont.Weight.Bold))
        for bearing, letter in ((0, "N"), (90, "E"), (180, "S"), (270, "W")):
            a = math.radians(bearing)
            pt = v.at(math.sin(a) * 1.07, math.cos(a) * 1.07)
            p.setPen(theme.qcolor(theme.GOLD, 255 if letter == "N" else 170))
            p.drawText(QRectF(pt.x() - 10, pt.y() - 9, 20, 18), Qt.AlignmentFlag.AlignCenter, letter)
        p.end()
        self._laid, self._laid_key = pix, key
        self._laid_count += 1
        return pix

    @staticmethod
    def _circle(v, radius, up=0.0, start=0, end=360, step=4):
        return QPolygonF([v.at(math.sin(math.radians(b)) * radius, math.cos(math.radians(b)) * radius, up)
                          for b in range(int(start), int(end) + 1, step)])

    def _draw_levels(self, p, v):
        """The heights: a curved line around the back of the map at every 10,000 feet, on a post at the left."""
        if v.ce < 0.25:
            return                      # seen from above there is no height to read
        left, right = self.turn - 90, self.turn + 90
        x, y = math.sin(math.radians(left)), math.cos(math.radians(left))
        p.setPen(QPen(theme.qcolor(theme.MUTED, 150), 1.4))
        p.drawLine(v.at(x, y), v.at(x, y, HIGH * LEVELS[-1] / TOP_FEET))
        p.setFont(theme.ui_font(7.5, QFont.Weight.DemiBold))
        for feet in LEVELS:
            up = self.up(feet)
            p.setPen(QPen(theme.qcolor(theme.MUTED, 62), 1, Qt.PenStyle.DashLine))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPolyline(self._circle(v, 1.0, up, left, right))
            pt = v.at(x, y, up)
            if v.r < 150 and feet % 20000:
                continue                # no room for every one
            p.setPen(QPen(theme.qcolor(theme.MUTED, 200), 1.4))
            p.drawLine(QPointF(pt.x() - 3, pt.y()), QPointF(pt.x() + 3, pt.y()))
            words = "%dk ft" % (feet // 1000)
            wide = p.fontMetrics().horizontalAdvance(words)
            p.setPen(QColor(theme.MUTED))
            p.drawText(QPointF(max(3.0, pt.x() + 6 if pt.x() - 6 - wide < 3 else pt.x() - 6 - wide), pt.y() - 2),
                       words)

    # The planes
    def paintEvent(self, _event):
        self.fit(self.rows())
        v, middle = self.view(), self.centre()
        p = QPainter(self)
        try:
            p.drawPixmap(0, 0, self._lay(v, middle))
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            spots = self.spots(v)
            if middle is not None and spots:
                ways, ends = self._ways(v, middle)
                p.drawPixmap(0, 0, ways)
                for spot in spots:
                    end = ends.get(spot[0][0]) if spot[6] else None
                    if end is not None:         # on to where the plane is drawn now
                        p.setPen(QPen(end[1], 1.4))
                        p.drawLine(end[0], spot[1])
            for spot in spots:
                self._draw_shadow(p, v, spot)
            self._draw_you(p, v)
            labels, room = [], []
            for spot in spots:
                self._draw_plane(p, v, spot)
                pt = spot[1]
                room.append(QRectF(pt.x() - 10, pt.y() - 8, 20, 16))
                labels.append(self.sky.label_of(spot[0], pt))
            self.sky.draw_labels(p, list(reversed(labels)), room, self.rect(), self.sky.controls_over(self))
            self._draw_foot(p, bool(spots), v)
            self.sky.draw_hint(p)
            self.sky.round_corners(p)
        finally:
            p.end()

    def _ways(self, v, middle):
        """How each plane came, as a ribbon from its height down to the ground: one picture, the same until a new
        position or another view. Also where each ribbon ends, as the plane has flown on since."""
        dpr = self.devicePixelRatioF()
        key = (id(self.sky.motion), self._laid_count, self.sky.selected, dpr, middle)
        if key == self._ways_key:
            return self._ways_shown
        pix = QPixmap(max(1, round(self.width() * dpr)), max(1, round(self.height() * dpr)))
        pix.setDevicePixelRatio(dpr)
        pix.fill(Qt.GlobalColor.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        ends = {}
        for plane in self.sky.planes:
            try:
                end = self._draw_way(p, v, middle, plane)
            except Exception:
                continue                # a garbled position: no ribbon
            if end is not None:
                ends[plane[0]] = end
        p.end()
        self._ways_shown, self._ways_key, self._ways_of = (pix, ends), key, self.sky.motion
        return self._ways_shown

    def _draw_way(self, p, v, middle, plane):
        row = self.sky.motion.get(plane[0]) or {}
        trail, heights = row.get("trail") or [], row.get("heights") or []
        if len(trail) < 2:
            return None
        pick = list(range(0, len(trail), max(1, len(trail) // 48)))
        if pick[-1] != len(trail) - 1:
            pick.append(len(trail) - 1)
        ups, last = [], None
        for i in pick:
            feet = heights[i] if i < len(heights) else None
            last = self.up(feet) if isinstance(feet, (int, float)) else 0.0 if feet == "ground" else last
            ups.append(last)
        now = self.up(plane[4])
        up = np.array([now if u is None else u for u in ups])
        x, y = mercator([trail[i][0] for i in pick], [trail[i][1] for i in pick])
        (cx,), (cy,) = mercator([middle[0]], [middle[1]])
        size = 256 * 2 ** self.zoom_level(middle, 1.0)
        x, y = (x - cx) * size, (cy - y) * size
        out = np.nonzero(~(np.hypot(x, y) <= 1.0))[0]
        start = out[-1] + 1 if len(out) else 0          # it came in over the rim: the ribbon starts there
        if start >= len(pick):
            return None
        x, y, up = x[start:], y[start:], up[start:]
        top = [QPointF(a, b) for a, b in zip(*(c.tolist() for c in v.many(x, y, up)))]
        foot = [QPointF(a, b) for a, b in zip(*(c.tolist() for c in v.many(x, y, up * 0.0)))]
        color, chosen = self.sky.color_of(plane), plane[0] == self.sky.selected
        fill = QColor(color)
        fill.setAlpha(62 if chosen else 26)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(fill)
        p.drawPolygon(QPolygonF(top + foot[::-1]), Qt.FillRule.WindingFill)
        color.setAlpha(230 if chosen else 130)
        p.setPen(QPen(color, 2.2 if chosen else 1.4))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPolyline(QPolygonF(top))
        return top[-1], color

    def _shape(self, v, spot, up):
        """The plane's outline lying flat at a height, turned the way it flies."""
        plane, _high, _low, x, y = spot[:5]
        k = AWAY / max(0.05, v.depth(x, y, up))
        size = (1.25 if plane[0] == self.sky.selected else 1.05 if len(self.sky.planes) <= 25 and v.r > 110 else 0.8)
        size /= v.r * k                 # the same size near and far
        a = math.radians(plane[3] or 0)
        s, c = math.sin(a), math.cos(a)
        lean = 0.9 * v.ce if up else 0.0        # nosed up towards the eye a little, or from the side it is only a line

        def place(q):
            dx, dy = (q.x() * c - q.y() * s) * size, -(q.x() * s + q.y() * c) * size
            return v.at(x + dx, y + dy, up + (dx * v.sa + dy * v.ca) * lean)
        path = QPainterPath()
        for polygon in self.sky.icon.toSubpathPolygons():
            path.addPolygon(QPolygonF([place(q) for q in polygon]))
            path.closeSubpath()
        return path

    def _draw_shadow(self, p, v, spot):
        plane, high, low = spot[:3]
        color, chosen = self.sky.color_of(plane), plane[0] == self.sky.selected
        if spot[5] > 0:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, 105))
            p.drawPath(self._shape(v, spot, 0.0))
            post = QLinearGradient(low, high)
            dim = QColor(color)
            dim.setAlpha(90)
            post.setColorAt(0, dim)
            post.setColorAt(1, color)
            p.setPen(QPen(QBrush(post), 2.2 if chosen else 1.4))
            p.drawLine(low, high)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawEllipse(low, 2.6, 1.8)

    def _draw_plane(self, p, v, spot):
        from .drivefeeds import draw_military_mark
        plane, pt = spot[0], spot[1]
        color = self.sky.color_of(plane)
        if not spot[6]:
            color.setAlpha(150)         # out of range: at the rim, on the side it is
        elif self.sky.estimated(plane[0]):
            color.setAlpha(140)
        p.setPen(QPen(QColor(0, 0, 0, 220), 1.2))
        p.setBrush(color)
        p.drawPath(self._shape(v, spot, spot[5]))
        if len(plane) > 7 and plane[7]:
            draw_military_mark(p, pt)
        if plane[0] == self.sky.selected:
            p.setPen(QPen(QColor(theme.TEXT), 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(pt, 21, 21 * max(0.55, v.se))

    def _draw_you(self, p, v):
        if not self.sky.position:
            return
        a = math.radians((self.sky.position[2] if len(self.sky.position) > 2 else None) or 0)
        s, c = math.sin(a), math.cos(a)
        size = 9 / v.r
        glow = QRadialGradient(v.at(0, 0), 26)
        glow.setColorAt(0, theme.qcolor(theme.GOLD, 90))
        glow.setColorAt(1, theme.qcolor(theme.GOLD, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(glow)
        p.drawEllipse(v.at(0, 0), 26, 26 * max(0.4, v.se))
        p.setPen(QPen(QColor(theme.MARK_EDGE), 1))
        p.setBrush(QColor(theme.GOLD))
        p.drawPolygon(QPolygonF([v.at((x * c + y * s) * size, (y * c - x * s) * size)
                                 for x, y in ((0, 1.5), (1, -1), (0, -0.45), (-1, -1))]))

    def _draw_foot(self, p, planes, v):
        """What the heights are to scale, and the map's credit."""
        p.setFont(theme.ui_font(8))
        fm = p.fontMetrics()
        credit = self.sky.credit_words()
        box = QRectF(self.width() - fm.horizontalAdvance(credit) - 14, self.height() - fm.height() - 8,
                     fm.horizontalAdvance(credit) + 10, fm.height() + 4)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.qcolor(theme.BG, 170))
        p.drawRoundedRect(box, 4, 4)
        p.setPen(QColor(theme.MUTED))
        p.drawText(box, Qt.AlignmentFlag.AlignCenter, credit)
        words = "Heights ×%s" % ("%.0f" % self.times() if self.times() >= 3 else "%.1f" % self.times())
        if self.sky.position is None and planes:
            words = "No GPS fix: centred on the planes  ·  " + words
        if fm.horizontalAdvance(words) + 24 < box.left():
            p.drawText(QPointF(12, box.bottom() - 5), words)

    # Turning it
    def plane_at(self, point):
        best, code = TAP_PX * TAP_PX, None
        for spot in self.spots(self.view()):
            far = (spot[1].x() - point.x()) ** 2 + (spot[1].y() - point.y()) ** 2
            if far <= best:
                best, code = far, spot[0][0]
        return code

    def look(self, turn, tilt):
        self.turn = turn % 360.0
        self.tilt = max(LOWEST, min(STEEPEST, tilt)) if tilt is not None else None
        self.update()

    def _press(self, at):
        self._drag = [at, self.turn, self.view().tilt, False]

    def _move(self, at):
        if self._drag is None:
            return
        start, turn, tilt, moved = self._drag
        delta = at - start
        if not moved and abs(delta.x()) + abs(delta.y()) < DRAG_SLOP:
            return
        self._drag[3] = True
        self.look(turn + delta.x() * 0.45, tilt + delta.y() * 0.3)

    def _lift(self, at):
        drag, self._drag = self._drag, None
        if drag is not None and not drag[3]:
            code = self.plane_at(at)
            if code is not None:
                self.picked.emit(code)

    def mousePressEvent(self, event):
        event.accept()
        if event.button() == Qt.MouseButton.LeftButton:
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            self._press(event.position())

    def mouseMoveEvent(self, event):
        event.accept()
        self._move(event.position())

    def mouseReleaseEvent(self, event):
        event.accept()
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        if event.button() == Qt.MouseButton.LeftButton:
            self._lift(event.position())

    def mouseDoubleClickEvent(self, event):
        event.accept()
        if self.plane_at(event.position()) is None:
            self.look(TURN, None)

    def event(self, event):
        kind = event.type()
        if kind in (QEvent.Type.TouchBegin, QEvent.Type.TouchUpdate, QEvent.Type.TouchEnd, QEvent.Type.TouchCancel):
            device = event.device()
            if device is not None and device.type() != QInputDevice.DeviceType.TouchScreen:
                return super().event(event)     # a touchpad moves the pointer: the mouse code has it
            self.touch([QPointF(pt.position()) for pt in event.points() if pt.state() != QEventPoint.State.Released],
                       event.points()[0].position() if event.points() else None,
                       kind == QEvent.Type.TouchCancel)
            event.accept()
            return True
        return super().event(event)

    def touch(self, points, lifted=None, cancel=False):
        """The fingers on it now: one turns and tilts it, two change the range, a short touch picks a plane."""
        if cancel:
            self._drag = self._pinch = None
        elif len(points) > 1:
            self._drag = None
            gap = max(8.0, math.hypot(*(points[1] - points[0]).toTuple()))
            if self._pinch is None:
                self._pinch = gap
            elif gap > self._pinch * 1.35 or gap < self._pinch / 1.35:
                self.zoom_by(1 if gap > self._pinch else -1)
                self._pinch = gap
        elif points:
            if self._pinch is not None:
                return                  # one of two fingers lifted: nothing until the other does too
            if self._drag is None:
                from .touch import hold_page
                hold_page(self)
                self._press(points[0])
            else:
                self._move(points[0])
        else:
            pinched, self._pinch = self._pinch, None
            if pinched is None and lifted is not None:
                self._lift(lifted)
