"""Aircraft: a live map of the planes an RTL-SDR stick hears, each one pointing where it flies, with its trail, and
a list beside it with everything each plane says. Military and other state aircraft are drawn in a colour of their
own with a star, and the list can show only them. It shares the wardrive's receiver when a wardrive is listening, as
on the CardputerZero."""

import html
import math
import threading
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QComboBox, QFrame, QHBoxLayout, QScrollArea, QSplitter, QVBoxLayout

from . import distro, sdrtools, theme, units
from .pages import cell, filling, fit_columns, table
from .tilemap import TileMap
from .widgets import EmptyHint, Chip, ElideLabel, Page, button, card, label


def feet_words(feet):
    if feet == "ground":
        return "on the ground"
    if not isinstance(feet, (int, float)) or not math.isfinite(feet):
        return ""
    return "{:,} ft".format(int(feet))


def plane_detail(plane, miles, now=None):
    from .drivefeeds import plane_detail as detail
    return detail(plane, miles, now)

FEET_TOPS = (2000, 10000, 20000, 30000, 40000, 99999)


def feet_colors():
    """(top of the band in feet, colour) low to high, in the theme now in use."""
    return tuple(zip(FEET_TOPS, theme.ALTITUDE))


def altitude_color(feet):
    """The colour of a plane's height. A height no plane flies at (a garbled reply can say 120,000 ft) takes the
    highest band: a colour is always given, so one bad message never stops a map drawing its planes."""
    if not isinstance(feet, (int, float)) or feet != feet:
        return theme.MUTED
    bands = feet_colors()
    return next((color for top, color in bands if feet <= top), bands[-1][1])


# Planes coloured by what they are, as each says of itself (its emitter category) or the aircraft list knows it:
# (group, words for the legend, the theme colour's name). Military and emergency win over the rest.
TYPE_GROUPS = (
    ("airliner", "Airliner", "BLUE"),
    ("jet", "Business jet or small aircraft", "VIOLET"),
    ("light", "Light aircraft", "YELLOW"),
    ("heli", "Helicopter", "ORANGE"),
    ("other", "Glider, balloon or drone", "PINK"),
    ("unknown", "Type not sent", "CYAN"),
    ("military", "Military", "MILITARY"),
    ("emergency", "Emergency", "RED"),
)
FAMILY_GROUP = {"large": "airliner", "heavy": "airliner", "fast": "jet", "light": "light", "small": "jet",
                "heli": "heli", "glider": "other", "balloon": "other", "drone": "other", "other": "other",
                "ground": "other"}
HELI_WORDS = ("helicopter", "copter", "robinson r", "bell 2", "bell 4", "eurocopter", "airbus h", "sikorsky",
              "agusta", "md 500", "md 520", "md 530", "black hawk", "blackhawk", "chinook", "apache")


def type_group(info):
    """What a plane is, as one of TYPE_GROUPS: from its emergency, military, emitter category, exact type or
    airline, in that order."""
    info = info or {}
    if info.get("emergency"):
        return "emergency"
    if info.get("military"):
        return "military"
    group = FAMILY_GROUP.get(info.get("family") or "")
    if group:
        return group
    model = (info.get("model") or "").lower()
    if any(word in model for word in HELI_WORDS):
        return "heli"
    if info.get("operator"):
        return "airliner"           # an airline's callsign: a scheduled flight
    return "unknown"


def type_color(group):
    return getattr(theme, next((name for key, _w, name in TYPE_GROUPS if key == group), "CYAN"), theme.CYAN)


def plane_color(info, feet, by_altitude=False):
    """A plane's colour on the maps: by what it is (the default), or by its height. Emergency is red and
    military green either way."""
    info = info or {}
    if info.get("emergency"):
        return theme.RED
    if info.get("military"):
        return theme.MILITARY
    if by_altitude:
        return altitude_color(feet if feet != "ground" else 0)
    return type_color(type_group(info))


def tag_words(r, miles):
    """The second line under the followed plane on the map: altitude, speed and how far."""
    parts = []
    feet = r.get("feet")
    if feet == "ground":
        parts.append("on the ground")
    elif feet_words(feet):
        parts.append(feet_words(feet))
    if r.get("gs") is not None:
        parts.append("%d kt" % r["gs"])
    if r.get("km") is not None:
        parts.append(units.distance(r["km"] * 1000.0, miles))
    return "  ·  ".join(parts)


def legend_html(by_altitude=False):
    """The colours of the planes on the map, in a line."""
    item = '<span style="color:%s; white-space:nowrap">%s %s</span>'
    if by_altitude:
        parts = [item % (color, "▲", "{:,} ft".format(feet) if feet < 99999 else "higher")
                 for feet, color in feet_colors()]
        parts.append(item % (theme.MILITARY, "★", "military"))
        parts.append(item % (theme.RED, "▲", "emergency"))
    else:
        parts = [item % (type_color(key), "★" if key == "military" else "▲", words.lower() if key != "military"
                         else "military") for key, words, _c in TYPE_GROUPS]
    return " &nbsp; ".join(parts)


def plane_path(size):
    """A plane seen from above, nose up, centred on its middle."""
    s = size / 20.0
    pts = [(0, -10), (1.6, -7), (1.6, -2.5), (9, 2), (9, 3.8), (1.6, 1.8), (1.2, 6.5), (3.6, 8.6), (3.6, 9.8),
           (0, 8.8), (-3.6, 9.8), (-3.6, 8.6), (-1.2, 6.5), (-1.6, 1.8), (-9, 3.8), (-9, 2), (-1.6, -2.5),
           (-1.6, -7)]
    path = QPainterPath(QPointF(pts[0][0] * s, pts[0][1] * s))
    for x, y in pts[1:]:
        path.lineTo(x * s, y * s)
    path.closeSubpath()
    return path


FIT_AGAIN = 15              # seconds after the map was last dragged, pinched or zoomed before it shows every plane again
EDGE_PLANES = 6             # planes beyond the map shown at its edge, nearest first
TAP_PX = 28                 # how near a tap must land to a plane to pick it
PHOTO_WIDTH = 240           # the aircraft's photo in its details
REACH_BINS = 36             # the outline of how far the stick hears: the furthest plane in each 10° around you


class Reach:
    """How far the stick has heard planes, all the way around: the furthest position in each slice of the compass
    since listening began. Drawn on the map as the outline of the stick's reach, the way a receiver's coverage is
    shown, so an antenna's blind side or a hill in the way can be seen at a glance."""

    def __init__(self, bins=REACH_BINS):
        self.bins = bins
        self.far = {}               # slice -> (km, lat, lon)

    def add(self, bearing, km, lat, lon):
        if bearing is None or km is None or lat is None or lon is None:
            return
        key = int((bearing % 360.0) / (360.0 / self.bins))
        if key not in self.far or km > self.far[key][0]:
            self.far[key] = (km, lat, lon)

    def furthest(self):
        return max((v[0] for v in self.far.values()), default=None)

    def outline(self):
        """The furthest points around, clockwise from north: an outline needs at least three."""
        points = [self.far[key][1:] for key in sorted(self.far)]
        return points if len(points) >= 3 else []

    def clear(self):
        self.far.clear()


class SkyMap(TileMap):
    """The planes, fitted into view by itself. Dragged, pinched or zoomed by hand, it stays where it is put for
    FIT_AGAIN seconds and then shows every plane again; a plane beyond its edge is marked there, so none is lost
    from sight."""

    planePicked = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.zoom = 9
        # [(code, lat, lon, heading, feet, name, trail [(lat, lon)], military, ground, colour, tag)]: the last four
        # may be left out. tag: the line of altitude, speed and distance shown under the followed plane.
        self.planes = []
        self.selected = None
        self.chase = False          # the map keeps the selected plane in its middle as it flies
        self.icon = plane_path(26)
        self.edge_icon = plane_path(15)
        self.resume_after = FIT_AGAIN
        self.clicked.connect(self._tapped)
        # Planes glide between positions as on the Wardrive map (drivefeeds.Glide), at ten frames a second while one
        # moves on screen. motion holds each plane's row (code -> sky_planes row), clock the viewer's own.
        from .drivefeeds import FRAME_MS, Glide
        self.flights = Glide()
        self.motion = {}
        self.clock = time.monotonic
        self.reach = []             # the outline of the stick's reach, [(lat, lon)]
        self.hint = ""              # why no plane is on the map, shown at its foot while none is
        self._flying = QTimer(self)
        self._flying.setInterval(FRAME_MS)
        self._flying.timeout.connect(self._fly)

    def set_motion(self, rows, clock=None):
        """The rows the planes are drawn from, so each glides along its track between positions."""
        self.motion = {r["code"]: r for r in rows if r.get("lat") is not None}
        if clock is not None:
            self.clock = clock
        self.flights.keep(set(self.motion))
        self._fly_or_rest()

    def _fly_or_rest(self):
        moving = self.isVisible() and any(r.get("gs") for r in self.motion.values())
        if moving and not self._flying.isActive():
            self._flying.start()
        elif not moving:
            self._flying.stop()

    def _fly(self):
        if self.isVisible():
            self.chase_plane()
            self.update()

    def chase_plane(self):
        """The map's middle on the followed plane, where it is drawn now (it glides, so the map glides with it)."""
        if not self.chase or self.selected is None:
            return False
        for code, lat, lon, *_ in self.planes:
            if code == self.selected:
                spot = self.spot(code, lat, lon)
                if spot is not None and all(isinstance(v, (int, float)) and v == v for v in spot):
                    self.center = (spot[0], spot[1])
                    return True
        return False

    def showEvent(self, event):
        super().showEvent(event)
        self._fly_or_rest()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._flying.stop()

    def spot(self, code, lat, lon, now=None):
        """Where a plane is drawn now: carried along its track since its last position, never hopping."""
        row = self.motion.get(code)
        if row is None:
            return lat, lon
        return self.flights.spot(row, self.clock() if now is None else now) or (lat, lon)

    def user_moved(self):
        """Moved by hand: the map stops fitting itself, and fits every plane again FIT_AGAIN seconds after the last
        touch."""
        self.chase = False          # looking around: back on the followed plane FIT_AGAIN seconds later
        if self.following:
            self.following = False
            self.followChanged.emit(False)
        self.hold()

    def _come_back(self):
        # Unlike a map that follows you, this one comes back to its planes also without a GPS fix: to the plane
        # followed, or to every plane.
        if self.selected is not None:
            self.chase = True
            self.chase_plane()
            self.update()
            return
        if self.following:
            return
        self.follow(True)

    def _tapped(self, lat, lon):
        tap = self.to_screen(lat, lon)
        best, code = TAP_PX * TAP_PX, None
        for plane in self.planes:
            pt = self.to_screen(*self.spot(plane[0], plane[1], plane[2]))
            far = (pt.x() - tap.x()) ** 2 + (pt.y() - tap.y()) ** 2
            if far <= best:
                best, code = far, plane[0]
        if code is not None:
            self.planePicked.emit(code)

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        try:
            self._draw_planes(p)
        finally:
            p.end()

    def _draw_reach(self, p):
        if len(self.reach) < 3:
            return
        pts = [self.to_screen(lat, lon) for lat, lon in self.reach]
        path = QPainterPath(pts[0])
        for pt in pts[1:]:
            path.lineTo(pt)
        path.closeSubpath()
        p.setPen(QPen(theme.qcolor(theme.BLUE, 160), 1.4, Qt.PenStyle.DashLine))
        p.setBrush(theme.qcolor(theme.BLUE, 16))
        p.drawPath(path)

    def _draw_planes(self, p):
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        self._draw_reach(p)
        labels, off = [], []
        view = QRectF(self.rect()).adjusted(-14, -14, 14, 14)
        from .drivefeeds import draw_military_mark
        now = self.clock()
        for plane in self.planes:
            # One plane that cannot be drawn (a garbled number) is left out, never the whole sky with it.
            try:
                self._draw_plane(p, plane, now, view, labels, off, draw_military_mark)
            except Exception:
                self._bad_plane()
        self._draw_labels(p, labels)
        self._draw_edges(p, off)
        self._draw_hint(p)

    def _bad_plane(self):
        if not getattr(self, "_told_bad", False):
            self._told_bad = True
            from quartermaster import faults
            faults.note("Drawing an aircraft")

    def _draw_hint(self, p):
        """Why there is no plane to see, in words, at the foot of the map."""
        if not self.hint or any(True for _ in self.planes):
            return
        p.setFont(theme.ui_font(9))
        box = QRectF(16, 0, max(40, self.width() - 32), self.height() - 34)
        flags = int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom | Qt.TextFlag.TextWordWrap)
        need = p.fontMetrics().boundingRect(box.toRect(), flags, self.hint)
        back = QRectF(need).adjusted(-10, -6, 10, 6)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.qcolor(theme.PANEL, 225))
        p.drawRoundedRect(back, 6, 6)
        p.setPen(QColor(theme.TEXT))
        p.drawText(box, flags, self.hint)

    def _draw_plane(self, p, plane, now, view, labels, off, draw_military_mark):
        code, lat, lon, heading, feet, name, trail, *rest = plane
        military = bool(rest and rest[0])
        color = QColor(rest[2] if len(rest) > 2 and rest[2] else theme.MILITARY if military else altitude_color(feet))
        tag = rest[3] if len(rest) > 3 and code == self.selected else ""
        lat, lon = self.spot(code, lat, lon, now)
        if len(trail) > 1:
            pts = [self.to_screen(a, b) for a, b in trail]
            path = QPainterPath(pts[0])
            for pt in pts[1:]:
                path.lineTo(pt)
            path.lineTo(self.to_screen(lat, lon))    # the trail reaches the plane where it is drawn
            trail_color = QColor(color)
            trail_color.setAlpha(150 if code == self.selected else 90)
            p.setPen(QPen(trail_color, 2.5 if code == self.selected else 1.6))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)
        pt = self.to_screen(lat, lon)
        if not view.contains(pt):
            off.append((code, pt, heading, name, color))
            return
        p.save()
        p.translate(pt)
        p.rotate(heading or 0)
        p.setPen(QPen(QColor(0, 0, 0, 220), 1.4))
        p.setBrush(color)
        p.drawPath(self.icon)
        p.restore()
        if military:
            draw_military_mark(p, pt)
        if code == self.selected:
            p.setPen(QPen(QColor(theme.TEXT), 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(pt, 20, 20)
        labels.append((code == self.selected, pt, name, feet, color, len(rest) > 1 and bool(rest[1]), tag))

    def _draw_labels(self, p, labels):
        # Labels last, the chosen plane's first, and never one over another.
        drawn = []
        for chosen, pt, name, feet, color, ground, *more in sorted(labels, key=lambda item: not item[0]):
            tag = more[0] if more else ""
            if chosen and tag:
                drawn.append(self._draw_tag(p, pt, name, tag, color))
                continue
            p.setFont(theme.ui_font(8.5, QFont.Weight.Bold))
            wide = p.fontMetrics().horizontalAdvance(name)
            # To the right of the plane, or to its left when that would run off the map.
            x = pt.x() + 14 if pt.x() + 16 + wide <= self.width() or pt.x() - 14 - wide < 0 else pt.x() - 14 - wide
            box = p.fontMetrics().boundingRect(name).translated(int(x), int(pt.y() - 8))
            box = box.adjusted(-2, -1, 2, 15)
            if not chosen and any(box.intersects(other) for other in drawn):
                continue
            drawn.append(box)
            p.setPen(theme.qcolor(theme.MAP["halo"], 220))
            p.drawText(QPointF(x + 1, pt.y() - 7), name)
            p.setPen(QColor(theme.TEXT))
            p.drawText(QPointF(x, pt.y() - 8), name)
            if feet is not None:
                p.setFont(theme.ui_font(7.5))
                p.setPen(color)
                p.drawText(QPointF(x, pt.y() + 5), "on the ground" if ground else feet_words(feet))

    def _draw_tag(self, p, pt, name, tag, color):
        """The followed plane's card beside it on the map: its name, and its altitude, speed and distance, on a
        panel edged in its colour. Returns the card's rectangle, which other labels keep clear of."""
        bold, small = theme.ui_font(9, QFont.Weight.Bold), theme.ui_font(8)
        p.setFont(bold)
        top_fm = p.fontMetrics()
        p.setFont(small)
        low_fm = p.fontMetrics()
        wide = max(top_fm.horizontalAdvance(name), low_fm.horizontalAdvance(tag)) + 16
        high = top_fm.height() + low_fm.height() + 10
        x = pt.x() + 22 if pt.x() + 24 + wide <= self.width() or pt.x() - 22 - wide < 0 else pt.x() - 22 - wide
        card = QRectF(x, pt.y() - high / 2, wide, high)
        p.setPen(QPen(color, 1.5))
        p.setBrush(theme.qcolor(theme.PANEL, 235))
        p.drawRoundedRect(card, 6, 6)
        p.setFont(bold)
        p.setPen(QColor(theme.TEXT))
        p.drawText(QPointF(card.left() + 8, card.top() + 4 + top_fm.ascent()), name)
        p.setFont(small)
        p.setPen(color)
        p.drawText(QPointF(card.left() + 8, card.top() + 6 + top_fm.height() + low_fm.ascent()), tag)
        return card.toRect()

    def _draw_edges(self, p, off):
        """Planes beyond the map, at its edge where they are: a small plane pointing its way, and its name. The
        chosen one first, then the nearest to the middle of the map."""
        if not off:
            return
        safe = QRectF(self.rect()).adjusted(22, 22, -22, -22)
        if safe.width() < 120 or safe.height() < 120:
            return
        mid = safe.center()
        off.sort(key=lambda item: (item[0] != self.selected,
                                   (item[1].x() - mid.x()) ** 2 + (item[1].y() - mid.y()) ** 2))
        drawn = []
        p.setFont(theme.ui_font(8, QFont.Weight.Bold))
        for code, pt, heading, name, color in off[:EDGE_PLANES]:
            dx, dy = pt.x() - mid.x(), pt.y() - mid.y()
            if not dx and not dy:
                continue
            k = min(abs(safe.width() / 2 / dx) if dx else 1e9, abs(safe.height() / 2 / dy) if dy else 1e9)
            at = QPointF(mid.x() + dx * k, mid.y() + dy * k)
            angle = math.degrees(math.atan2(dx, -dy))
            p.save()
            p.translate(at)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.qcolor(theme.BG, 215))
            p.drawEllipse(QPointF(0, 0), 13, 13)
            p.rotate(angle)
            tip = QPainterPath(QPointF(0, -17))
            tip.lineTo(5, -11)
            tip.lineTo(-5, -11)
            tip.closeSubpath()
            p.setBrush(color)
            p.drawPath(tip)
            p.rotate(-angle + (heading or 0))
            p.setPen(QPen(QColor(0, 0, 0, 200), 1))
            p.drawPath(self.edge_icon)
            p.restore()
            if code == self.selected:
                p.setPen(QPen(QColor(theme.TEXT), 2))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(at, 16, 16)
            wide = p.fontMetrics().horizontalAdvance(name)
            x = at.x() + 17 if at.x() < mid.x() else at.x() - 17 - wide
            x = max(2.0, min(self.width() - wide - 2.0, x))
            y = at.y() + 4 if abs(dy * k) < safe.height() / 2 - 2 else (at.y() + 28 if at.y() < mid.y() else
                                                                         at.y() - 20)
            box = QRectF(x - 2, y - 12, wide + 4, 16)
            if code != self.selected and any(box.intersects(other) for other in drawn):
                continue
            drawn.append(box)
            p.setPen(theme.qcolor(theme.MAP["halo"], 220))
            p.drawText(QPointF(x + 1, y + 1), name)
            p.setPen(QColor(theme.TEXT))
            p.drawText(QPointF(x, y), name)


COLUMNS = ("Flight", "Type", "Operator", "Altitude", "Speed", "Climb", "Away", "Heading", "Squawk", "Reg", "Heard")
FILTERS = (("all", "All aircraft"), ("military", "Military only"), ("civil", "Civil only"))


QUIET_SECONDS = 20          # listening this long with no aircraft message heard: the map says what to check


class Pulse:
    """How many aircraft messages the stick heard lately, from the listen's running count, to tell an empty sky
    from a stick that hears nothing."""

    def __init__(self, window=QUIET_SECONDS):
        self.window, self.marks, self.of = window, [], None

    def add(self, sky, frames, now):
        if sky is not self.of:
            self.of, self.marks = sky, []      # a new listen counts from its own start
        self.marks.append((now, frames))
        while len(self.marks) > 2 and now - self.marks[1][0] >= self.window:
            self.marks.pop(0)

    def quiet(self):
        """True once a whole window has passed with no message heard."""
        if len(self.marks) < 2:
            return False
        (first, a), (last, b) = self.marks[0], self.marks[-1]
        return last - first >= self.window and b <= a

    def rate(self):
        """Messages a second over the last few seconds, or None before there are two looks to compare."""
        if len(self.marks) < 2:
            return None
        (first, a), (last, b) = self.marks[-min(len(self.marks), 6)], self.marks[-1]
        return max(0.0, (b - a) / (last - first)) if last > first else None


def listen_words(status, program, rate):
    """The state at the top of the Aircraft tab: "Listening with dump1090 · 23 messages a second"."""
    words = status.get("detail") or status.get("state", "")
    if status.get("listening") and status.get("raw", True):
        if program and not status.get("shared"):
            words += " with " + program
        if rate is not None:
            words += "  ·  %s message%s a second" % (("%.0f" % rate) if rate >= 1 or rate == 0 else "%.1f" % rate,
                                                     "" if round(rate, 1) == 1 else "s")
    return words


def empty_map_words(status, quiet, heard, placed, shown, here, program=""):
    """Why no plane is on the map, in a sentence, or "" when there is nothing to explain.
    heard: aircraft heard; placed: of them with a position; shown: placed planes the list's filter lets through."""
    if not status.get("listening") or shown:
        return ""
    if placed:
        return "%d aircraft on the map are hidden by the filter above the list." % placed
    if heard:
        words = "%d aircraft heard, none has sent its position yet. Each shows on the map as soon as it does: " \
                "a few seconds for a strong signal, longer for a weak or distant one." % heard
        if here is None:
            words += " The map centres on you once the GPS has a fix."
        return words
    if quiet and status.get("source") == "adsbee":
        return "No aircraft report heard yet. Check the ADSBee 1090 MHz antenna, USB connection and receiver status. " \
               "Host GPS stays separate; only freshly reported aircraft positions appear on the map."
    if quiet and status.get("raw", True):
        if status.get("source") == "hackrf":
            return "No aircraft message heard yet. Check the 1090 MHz antenna, a clear view of the sky and " \
                   "the HackRF USB connection. PortaPack must stay in HRF mode. Reception at 2.4 MS/s is experimental."
        words = "No aircraft message heard yet. Check the antenna is screwed onto the stick and stands upright " \
                "with a clear view of the sky: by a window, or outdoors. Gain is on the Stick tab (Max hears most)."
        if program == "rtl_adsb":
            words += " dump1090 hears far more than rtl_adsb: " + distro.dump1090_hint()
        return words
    return "Listening for aircraft. Planes show here as soon as they are heard."


def _ago(seconds):
    if seconds is None:
        return ""
    seconds = max(0, int(seconds))
    if seconds < 60:
        return "%d s ago" % seconds
    if seconds < 3600:
        return "%d min ago" % (seconds // 60)
    return "%d h %02d min ago" % (seconds // 3600, seconds % 3600 // 60)


def _knots(kt, miles):
    if kt is None:
        return ""
    return "%d kt (%s)" % (round(kt), units.speed(kt * 0.514444, miles))


def _rate(fpm):
    if fpm is None:
        return ""
    if abs(fpm) <= 64:
        return "level"
    return "%s %s ft/min" % ("climbing" if fpm > 0 else "descending", "{:,}".format(abs(int(fpm))))


def _heading(degrees):
    return "" if degrees is None else "%03d° %s" % (round(degrees) % 360, units.compass(degrees))


def elevation(feet, km):
    """Degrees above the horizon a plane is seen at, with the Earth's curve taken off. None when not known."""
    if km is None or not isinstance(feet, (int, float)):
        return None
    metres = feet * 0.3048 - (km * 1000.0) ** 2 / (2 * 6371000.0 * 4 / 3)   # 4/3 Earth: radio sees past the curve
    return math.degrees(math.atan2(metres, max(1.0, km * 1000.0)))


def with_online(info, aircraft):
    """The aircraft list's words for a plane, with the gaps filled from what was looked up online (airinfo.py)."""
    if not aircraft:
        return info
    info = dict(info)
    model = aircraft.get("type") or ""
    if model and aircraft.get("maker") and not model.upper().startswith(aircraft["maker"].upper().split()[0]):
        model = "%s %s" % (aircraft["maker"], model)
    for key, value in (("registration", aircraft.get("registration")), ("model", model),
                       ("type_code", aircraft.get("type_code")), ("owner", aircraft.get("owner")),
                       ("country", aircraft.get("country"))):
        if value and not info.get(key):
            info[key] = value
    return info


def plane_facts(r, miles, now=None, online=None):
    """Everything known of one aircraft, in groups: [(title, [(name, value, colour or None)])], empty ones left out.
    online: (route, aircraft, photo) looked up for it (airinfo.py), or None."""
    route, aircraft, _photo = online or (None, None, None)
    info = with_online(r["info"], aircraft)
    kind = info["kind"]
    if r.get("category"):
        kind = "%s (%s)" % (kind, r["category"]) if kind else r["category"]
    military = info["military"]
    if military and info.get("military_why"):
        military = "%s, from its %s" % (military, info["military_why"])
    who = [("Callsign", info["callsign"], None), ("ICAO address", r["code"].upper(), None),
           ("Registration", info["registration"], None), ("Registered in", info["country"], None),
           ("Military", military, theme.MILITARY), ("Type", info["model"], None), ("Type code", info["type_code"], None),
           ("Kind", kind, None), ("Operator", info["operator"], None), ("Owner", info["owner"], None),
           ("Built", str(info["year"] or ""), None)]
    squawk = r["squawk"]
    if squawk and info.get("squawk_words"):
        squawk = "%s, %s" % (squawk, info["squawk_words"].lower() if not info["emergency"] else
                              info["emergency"].upper())
    baro = r.get("baro_feet", r["feet"])
    flying = [("Altitude", feet_words(baro if baro is not None else r["feet"]), altitude_color(
                  r["feet"] if r["feet"] != "ground" else 0) if r["feet"] is not None else None),
              ("GPS altitude", feet_words(r.get("geo_feet")), None),
              ("Ground speed", _knots(r["gs"], miles), None),
              ("Indicated airspeed", _knots(r.get("ias"), miles), None),
              ("True airspeed", _knots(r.get("tas"), miles), None),
              ("Track", _heading(r.get("track", r["heading"])), None),
              ("Magnetic heading", _heading(r.get("mag_heading")), None),
              ("Vertical rate", _rate(r["rate"]), None),
              ("GPS vertical rate", _rate(r.get("geom_rate")) if r.get("baro_rate") is not None else "", None),
              ("Squawk", squawk, theme.RED if info["emergency"] else None)]
    where = []
    if r["lat"] is not None:
        where.append(("Position", "%.5f, %.5f" % (r["lat"], r["lon"]), None))
    elif r.get("at") is not None:
        # It was on the map, and has not said where it is for a while (the next line says how long).
        where.append(("Position", "not known now: its last one is too old to show", None))
    else:
        # It may have sent one that could not be placed yet: no word here says it never did.
        where.append(("Position", "not known yet. Many military and older aircraft never send one", None))
    if r["km"] is not None:
        where.append(("Distance", units.distance(r["km"] * 1000.0, miles), None))
    if r.get("bearing") is not None:
        where.append(("Bearing from you", _heading(r["bearing"]), None))
    up = elevation(r["feet"], r["km"])
    if up is not None:
        where.append(("Elevation", "%.1f° above the horizon" % up if up >= 0 else "below the horizon", None))
    if now is not None and r.get("at") is not None:
        where.append(("Position heard", _ago(now - r["at"]), None))
    heard = []
    if r.get("rssi") is not None:
        heard.append(("Signal", "%.1f dBFS" % r["rssi"], None))
    if r.get("messages"):
        heard.append(("Messages", "{:,}".format(r["messages"]), None))
    if now is not None and r.get("first") is not None:
        heard.append(("First heard", _ago(now - r["first"]), None))
    if now is not None and r.get("last") is not None:
        heard.append(("Last heard", _ago(now - r["last"]), None))
    flight = []
    if route:
        from .airinfo import route_words

        def place(item):
            if not item:
                return ""
            words = item.get("name") or ""
            if item.get("city") and item["city"].lower() not in words.lower():
                words += ", " + item["city"]
            if item.get("country"):
                words += ", " + item["country"]
            return ("%s  %s" % (item.get("code") or "", words)).strip()
        flight = [("Route", route_words(route), theme.GOLD), ("From", place(route.get("origin")), None),
                  ("Via", place(route.get("via")), None), ("To", place(route.get("destination")), None),
                  ("Airline", route.get("airline") or "", None)]
    groups = (("WHO", who), ("FLIGHT", flight), ("FLYING", flying), ("WHERE", where), ("HEARD", heard))
    return [(title, [row for row in rows if row[1]]) for title, rows in groups if any(row[1] for row in rows)]


def facts_html(r, miles, now=None, online=None):
    """plane_facts as a small two-column table per group, under the plane's photo when one was found."""
    info = with_online(r["info"], (online or (None, None, None))[1])
    photo = (online or (None, None, None))[2]
    title = html.escape(info["name"])
    if info["military"]:
        title = '<span style="color:%s">★ %s</span>' % (theme.MILITARY, title)
    if info["emergency"]:
        title = '<span style="color:%s">%s %s</span>' % (theme.RED, html.escape(info["emergency"].upper()), title)
    what = html.escape(info["what"] or "")
    out = ['<div style="font-size:11pt; font-weight:600">%s</div>' % title]
    if what:
        out.append('<div style="color:%s">%s</div>' % (theme.MUTED, what))
    if photo and photo.get("file"):
        from pathlib import Path
        out.append('<div style="margin-top:6px"><img src="%s" width="%d"></div>' % (
            html.escape(Path(photo["file"]).as_uri()), PHOTO_WIDTH))
        credit = "Photo: %s, planespotters.net" % (photo.get("by") or "planespotters.net")
        if photo.get("link", "").startswith("https://"):
            credit = '<a href="%s" style="color:%s">%s</a>' % (html.escape(photo["link"]), theme.MUTED,
                                                                html.escape(credit))
        else:
            credit = html.escape(credit)
        out.append('<div style="color:%s; font-size:7.5pt">%s</div>' % (theme.MUTED, credit))
    for group, rows in plane_facts(r, miles, now, online):
        out.append('<div style="color:%s; font-size:8pt; font-weight:700; margin-top:8px">%s</div>' % (
            theme.GOLD, group))
        out.append('<table cellspacing="0" cellpadding="1">')
        for name, value, color in rows:
            style = ' style="color:%s"' % color if color else ""
            out.append('<tr><td style="color:%s; padding-right:12px">%s</td><td%s>%s</td></tr>' % (
                theme.MUTED, html.escape(name), style, html.escape(str(value))))
        out.append("</table>")
    return "".join(out)


class AircraftPage(Page):
    title = "Aircraft"
    types_ready = Signal(str)

    def __init__(self, ctl, parent=None):
        super().__init__(ctl, parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)
        top = QHBoxLayout()
        self.state = Chip("Not listening")
        top.addWidget(self.state)
        self.count = ElideLabel("")
        self.count.setObjectName("muted")
        self.count.setFont(theme.ui_font(10))
        top.addWidget(self.count, 1)
        # All, only military, or only civil aircraft, in the list and on the map.
        self.filter = QComboBox()
        for key, text in FILTERS:
            self.filter.addItem(text, key)
        self.filter.setCurrentIndex(max(0, self.filter.findData(ctl.prefs.get("sky_filter", "all"))))
        self.filter.activated.connect(self._filtered)
        self.filter.setToolTip("Military and other state aircraft are known by their address block, their callsign "
                               "or their type, and drawn in their own colour with a star.")
        top.addWidget(self.filter)
        # The plane colours, by type (or by height, set on the Stick tab), on a line of their own under the state.
        self.legend = label("", None, 8.5, QFont.Weight.Bold, wrap=True)
        self.legend.setTextFormat(Qt.TextFormat.RichText)
        self._legend_of = None
        self._show_legend()
        root.addLayout(top)
        root.addWidget(self.legend)
        split = QSplitter(Qt.Orientation.Horizontal)
        self.split = split
        self.map = SkyMap()
        self.map.planePicked.connect(self._pick)
        split.addWidget(self.map)
        side, sl = card()
        sl.addWidget(label("IN VIEW", "section", 9))
        self.table = table(COLUMNS)
        self.table_hint = EmptyHint(self.table, self._hint)
        self.table.cellClicked.connect(self._picked)
        # Flight, type, how far, altitude first; the squawk code is the first to go when the list is narrow.
        fit_columns(self.table, (0, 1, 6, 3, 2, 4, 5, 9, 10, 7, 8))
        sl.addWidget(self.table, 3)
        # The plane being followed, and the way to let it go.
        follow_row = QHBoxLayout()
        follow_row.setSpacing(8)
        self.follow_title = ElideLabel("")
        self.follow_title.setFont(theme.ui_font(10, QFont.Weight.Bold))
        self.b_unfollow = button("Stop following", None, self._unpick)
        self.b_unfollow.setToolTip("Let the plane go: the map shows every plane again.")
        follow_row.addWidget(self.follow_title, 1)
        follow_row.addWidget(self.b_unfollow)
        self.follow_bar = QFrame()
        self.follow_bar.setLayout(follow_row)
        follow_row.setContentsMargins(0, 4, 0, 0)
        self.follow_bar.hide()
        sl.addWidget(self.follow_bar)
        # Everything the chosen plane says, in a box that scrolls by itself (and under a finger).
        self.detail = label("Tap a plane to follow it and see everything it says.", "help", 9.5, wrap=True)
        self.detail.setTextFormat(Qt.TextFormat.RichText)
        self.detail.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse |
                                            Qt.TextInteractionFlag.LinksAccessibleByMouse)
        self.detail.setOpenExternalLinks(True)     # the photo's credit links to its page
        self.detail_box = QScrollArea()
        self.detail_box.setWidgetResizable(True)
        self.detail_box.setFrameShape(QFrame.Shape.NoFrame)
        self.detail_box.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.detail_box.setWidget(self.detail)
        self.detail_box.setMinimumHeight(70)
        sl.addWidget(self.detail_box, 2)
        self.side_layout = sl
        # The exact type of each plane comes from a free list of registered aircraft, saved once.
        types = QHBoxLayout()
        self.types_note = ElideLabel("")
        self.types_note.setObjectName("muted")
        self.types_note.setFont(theme.ui_font(8.5))
        self.b_types = button("Get aircraft types", None, self.get_types)
        self.b_types.setToolTip("Download the free list of registered aircraft (about 10 MB), so each plane shows its "
                                "exact type, registration, owner and year. Works offline after.")
        types.addWidget(self.types_note, 1)
        types.addWidget(self.b_types)
        # What is kept of the planes heard: a wardrive logs them itself; without one, this tab does (airlog.py), and
        # the uploader sends the file to WDGWars and Wardrift as it does a wardrive's.
        self.log_note = ElideLabel("")
        self.log_note.setObjectName("muted")
        self.log_note.setFont(theme.ui_font(8.5))
        sl.addWidget(self.log_note)
        sl.addLayout(types)
        self.types_ready.connect(self._types_done)
        self._show_types()
        split.addWidget(side)
        side.setMinimumWidth(440)
        self.side = side
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        split.setSizes([760, 460])
        root.addWidget(split, 1)
        self.codes = []
        self._detail_code = None
        self._chosen_name = ""
        self._scroll_to = None
        self.reach = Reach()
        self._reach_of = None
        self.pulse = Pulse()

    def _hint(self):
        if self.ctl.sky is None:
            from . import hackrf_aircraft
            if hackrf_aircraft.enabled(self.ctl.prefs):
                return "Connect the selected HackRF in USB / HRF mode and press Listen."
            return "Plug in an RTL-SDR stick and press Listen to see the planes around you."
        if self.filter.currentData() == "military":
            return "No military aircraft heard right now. They show here, with a star, as soon as one is."
        return "Listening. Planes show here as soon as they are heard."

    _program_at, _program_was = -1e9, ""

    def _program(self):
        """dump1090 or rtl_adsb, looked for again every half minute (one may be installed while the app runs)."""
        from . import hackrf_aircraft
        if hackrf_aircraft.enabled(self.ctl.prefs):
            return ""  # The native receiver's detail already names HackRF and its current state.
        now = time.monotonic()
        if now - self._program_at >= 30:
            self._program_at = now
            try:
                from . import adsbfit
                self._program_was = adsbfit.program_words()
            except Exception:
                self._program_was = ""
        return self._program_was

    def _by_altitude(self):
        return bool(self.ctl.prefs.get("sky_by_altitude", False))

    def _show_legend(self):
        key = (self._by_altitude(), theme.NAME)
        if key != self._legend_of:
            self._legend_of = key
            self.legend.setText(legend_html(key[0]))

    def _filtered(self, _index):
        self.ctl.prefs.set("sky_filter", self.filter.currentData())
        self.refresh()

    def set_shape(self, shape):
        """Portrait: the sky map on top, the list of planes under it."""
        super().set_shape(shape)
        narrow = shape == "narrow"
        self.side.setMinimumWidth(0 if narrow else (300 if shape == "short" else 440))
        if (self.split.orientation() == Qt.Orientation.Vertical) == narrow:
            return
        self.split.setOrientation(Qt.Orientation.Vertical if narrow else Qt.Orientation.Horizontal)
        self.side.setMinimumWidth(0 if narrow else (300 if shape == "short" else 440))
        total = max(400, (self.split.height() if narrow else self.split.width()))
        self.split.setSizes([total * 3 // 5, total * 2 // 5])

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # A very short page (the tab on an 800 x 480 screen): the colour key and the room kept for a plane's
        # details go to the list of planes.
        tight = event.size().height() < 400
        self.legend.setVisible(not tight)
        self.detail_box.setMinimumHeight(44 if tight else 70)

    def actions(self):
        self.b_listen = button("Listen", "primary", self.toggle)
        return [self.b_listen]

    def toggle(self):
        if self.ctl.sky is None:
            # Aircraft are heard with the first stick: what has it now stops for them, unless a wardrive does.
            why = sdrtools.free_for_aircraft(self.ctl)
            if why:
                self.window().toast(why, theme.AMBER, 7)
                return
            self.stopped = False
            self.ctl.sky_open()
        else:
            self.ctl.sky_close(by_user=True)
            self.stopped = True
            self.map.planes = []
            self.map.set_motion([])
            self.map.update()
        self.refresh()

    stopped = False             # Stop listening was pressed: not started again by itself

    def showEvent(self, event):
        super().showEvent(event)
        self.listen_if_plugged()

    def listen_if_plugged(self):
        """Opening the page with an RTL-SDR stick plugged in starts listening by itself."""
        ctl = self.ctl
        # Aircraft turned Off in Settings stays off (the demo turns it off for its drives, but has its own sky).
        if ctl.sky is not None or self.stopped or (ctl.cfg.get("adsb", "auto") is False and not ctl.demo):
            return False
        # Only when nothing else has the first stick: Radio, Spectrum, Sensors and the stick's check keep it until
        # they are stopped, or until Listen is pressed here.
        if sdrtools.first_stick_free(ctl) or ctl.wardriving and ctl.drive is not None and \
                getattr(ctl.drive, "aircraft", None) is not None:
            ctl.sky_open()
            self.refresh()
            return True
        return False

    def _log_line(self):
        """Where the planes heard go: the wardrive's log, or this tab's own file for WDGWars and Wardrift."""
        ctl = self.ctl
        log = getattr(ctl, "airlog", None)
        st = log.status() if log is not None else {}
        if ctl.sky is not None and ctl.wardriving and getattr(ctl.drive, "aircraft", None) is not None:
            words = "Logged by the wardrive, for WDGWars and Wardrift"
        elif st.get("logging"):
            words = "Saving %d aircraft for WDGWars and Wardrift" % st["aircraft"]
            if st.get("saved"):
                words += "  ·  %d file%s saved" % (st["saved"], "" if st["saved"] == 1 else "s")
        elif st.get("saved"):
            words = "Saved for WDGWars and Wardrift: %s" % st["last"]
        elif ctl.sky is not None and log is not None:
            words = "Every plane heard is saved for WDGWars and Wardrift"
        else:
            words = ""
        if words != self.log_note.text():
            self.log_note.setText(words)
            self.log_note.setToolTip("Aircraft heard here are kept like a wardrive's and saved in the logs folder "
                                     "when you stop listening (and every hour while you listen). Uploads sends them "
                                     "to WDGWars and Wardrift. WiGLE takes no aircraft.")

    def _auto_types(self):
        """The aircraft list, fetched by itself the first time planes are heard without it, so each plane shows its
        exact type from the start. Tried once a day at most; Get aircraft types does it by hand."""
        if self._types_asked or not self.b_types.isEnabled():
            return
        self._types_asked = True
        from . import airinfo
        from .acdb import AIRCRAFT
        prefs = self.ctl.prefs
        if AIRCRAFT.available() or self.ctl.demo or not airinfo.allowed(prefs) or \
                not prefs.get("sky_types_auto", True):
            return
        last = prefs.get("sky_types_tried", 0) or 0
        if time.time() - last < 86400:
            return
        prefs.set("sky_types_tried", int(time.time()))
        self.get_types()

    _types_asked = False

    # The aircraft list
    def _show_types(self):
        from .acdb import AIRCRAFT
        if AIRCRAFT.available():
            self.types_note.setText("Aircraft types: {:,} aircraft listed".format(AIRCRAFT.count))
            self.b_types.setText("Update types")
        else:
            self.types_note.setText("Exact types (Boeing 737-800, Cessna 172) need the aircraft list")
            self.b_types.setText("Get aircraft types")

    def get_types(self):
        from .acdb import AIRCRAFT
        self.b_types.setEnabled(False)
        self.b_types.setText("Getting it…")
        self.types_note.setText("Downloading and sorting the aircraft list. This takes a minute.")

        def work():
            try:
                count = AIRCRAFT.download()
                self.types_ready.emit("{:,}".format(count))
            except Exception as exc:
                self.types_ready.emit("!" + (str(exc) or exc.__class__.__name__))

        threading.Thread(target=work, daemon=True, name="aircraft-types").start()

    def _types_done(self, result):
        self.b_types.setEnabled(True)
        self._show_types()
        if result.startswith("!"):
            self.types_note.setText("Could not get the aircraft list: %s" % result[1:])
            self.types_note.setToolTip("Or save aircraft.csv.gz (tar1090) or the OpenSky aircraft database as "
                                       "aircraft.csv in ~/.local/share/quartermaster-desktop and restart.")

    def _picked(self, row, _col):
        if 0 <= row < len(self.codes):
            self._pick(self.codes[row])

    PICK_ZOOM = 10              # a plane picked is shown at least this close, so it can be seen

    def _pick(self, code):
        """Follow one plane: the map goes to it and keeps it in the middle as it flies, until it is out of range or
        let go. Moving the map by hand looks around; FIT_AGAIN seconds later the map goes back to the plane."""
        self.map.selected = code
        self.map.follow(False)
        self.map._resume.stop()
        self.map.chase = True
        self.map.zoom = max(self.map.zoom, self.PICK_ZOOM)
        self.map.chase_plane()
        self._scroll_to = code
        self.refresh()

    def _mark_row(self):
        """The followed plane's row stays marked as the list is filled again each second; it is scrolled to only
        when it is picked, so the list never jumps under a finger."""
        code = self.map.selected
        if code is None or code not in self.codes:
            if self.table.selectedItems():
                self.table.clearSelection()
            return
        row = self.codes.index(code)
        blocked = self.table.blockSignals(True)
        try:
            if self.table.currentRow() != row or not self.table.selectedItems():
                self.table.selectRow(row)
        finally:
            self.table.blockSignals(blocked)
        if self._scroll_to == code:
            self._scroll_to = None
            item = self.table.item(row, 0)
            if item is not None:
                self.table.scrollToItem(item)

    def _show_following(self, chosen):
        """The bar over the details: which plane the map follows, and Stop following. The details get the most
        room while a plane is followed."""
        sl = self.side_layout
        if chosen is None:
            if not self.follow_bar.isHidden():
                self.follow_bar.hide()
                sl.setStretchFactor(self.table, 3)
                sl.setStretchFactor(self.detail_box, 2)
            return
        info = chosen["info"]
        where = "Following" if chosen["lat"] is not None else "Following (no position yet)"
        words = "%s  %s" % (where, ("★ " if info["military"] else "") + info["name"])
        if info["what"]:
            words += "  ·  " + info["what"]
        self.follow_title.setText(words)
        self.follow_title.setStyleSheet("color: %s" % plane_color(info, chosen["feet"], self._by_altitude()))
        if self.follow_bar.isHidden():
            self.follow_bar.show()
            sl.setStretchFactor(self.table, 2)
            sl.setStretchFactor(self.detail_box, 3)

    def _unpick(self):
        self.map.selected = None
        self.map.chase = False
        self._chosen_name = ""
        self.map.follow(True)
        self.table.clearSelection()
        self.refresh()

    def refresh(self):
        ctl, sky = self.ctl, self.ctl.sky
        if hasattr(self, "b_listen"):
            self.b_listen.setText("Stop listening" if sky is not None else "Listen")
            self.b_listen.setObjectName("danger" if sky is not None else "primary")
            self.b_listen.style().unpolish(self.b_listen)
            self.b_listen.style().polish(self.b_listen)
        fix = ctl.gps_fix()
        here = (fix["latitude"], fix["longitude"]) if fix.get("valid") else None
        if here is not None:
            self.map.set_position(here[0], here[1], ctl.heading(), center=self.map.selected is None)
        if sky is None:
            self.state.set("Not listening")
            self.count.setText("Plug in a receiver, select its source on Stick, and press Listen.")
            self.table.setRowCount(0)
            if self.map.planes:
                # It stopped without Stop being pressed here (another tool took the stick): no planes left behind.
                self.map.planes = []
                self.map.set_motion([])
                self.map.update()
            self._reach_of = None
            self.map.hint = ""
            if self.map.selected is not None:
                self.map.selected, self.map.chase = None, False
                self._show_following(None)
            self.table_hint.check()     # an empty list that stays empty is not told again by itself
            self._log_line()
            return
        st = sky.status()
        program = self._program()
        self.pulse.add(sky, st.get("frames", 0), time.monotonic())
        self.state.set(listen_words(st, program, self.pulse.rate()), "ok" if st.get("listening") else "warn")
        from .drivefeeds import sky_planes
        miles = units.imperial(ctl.cfg, ctl.prefs)
        clock = getattr(sky, "mono", None)
        now = clock() if callable(clock) else None
        every = sky_planes(sky, here, now)
        if self._reach_of is not sky:
            self._reach_of = sky
            self.reach.clear()      # the reach of this listen, from its start
        for r in every:
            if r["lat"] is not None:
                self.reach.add(r.get("bearing"), r["km"], r["lat"], r["lon"])
        self.map.reach = self.reach.outline() if self.ctl.prefs.get("sky_reach", True) else []
        military = sum(1 for r in every if r["info"]["military"])
        shown = self.filter.currentData()
        rows = [r for r in every if shown == "all" or (shown == "military") == bool(r["info"]["military"])]
        placed = sum(1 for r in rows if r["lat"] is not None)
        words = "%d aircraft  ·  %d on the map" % (len(every), placed)
        if len(rows) > placed:
            words += "  ·  %d with no position yet" % (len(rows) - placed)
        if military:
            words += "  ·  %d military" % military
        if shown != "all":
            words += "  ·  showing %d" % len(rows)
        furthest = self.reach.furthest()
        if furthest:
            words += "  ·  furthest %s" % units.distance(furthest * 1000.0, miles)
        self.count.setText(words)
        self._log_line()
        self._show_legend()
        by_altitude = self._by_altitude()
        planes = []
        for r in rows:
            if r["lat"] is None:
                continue
            name = ("★ " if r["info"]["military"] else "") + r["info"]["name"]
            if r["info"]["what"]:
                name += "  " + r["info"]["what"]
            planes.append((r["code"], r["lat"], r["lon"], r["heading"], r["feet"] if r["feet"] != "ground" else 0,
                           name, r["trail"][-200:], bool(r["info"]["military"]), r["feet"] == "ground",
                           plane_color(r["info"], r["feet"], by_altitude), tag_words(r, miles)))
        self.map.planes = planes
        self.map.hint = empty_map_words(st, self.pulse.quiet(), len(every),
                                        sum(1 for r in every if r["lat"] is not None), len(planes), here, program)
        self.map.set_motion([r for r in rows if r["lat"] is not None], clock if callable(clock) else None)
        if self.map.selected is not None and not any(r["code"] == self.map.selected for r in every):
            # The plane followed is no longer heard: out of range, or landed. The map shows every plane again.
            gone = self._chosen_name or self.map.selected.upper()
            self.map.selected, self.map.chase = None, False
            self.map.follow(True)
            win = self.window()
            if self.isVisible() and hasattr(win, "toast"):
                win.toast("%s is out of range" % gone, theme.AMBER, 4)
        self.map.chase_plane()
        self.map.update()
        self.codes = [r["code"] for r in rows]
        self.table.setRowCount(len(rows))
        mono_now = now
        if mono_now is None:
            mono_now = time.monotonic()
        with filling(self.table):       # every second, with every plane in the sky: see pages.filling
            for i, r in enumerate(rows):
                info, feet = r["info"], r["feet"]
                name_color = theme.RED if info["emergency"] else theme.MILITARY if info["military"] else \
                    theme.GOLD if r["code"] == self.map.selected else None
                values = (
                    cell(("★ " if info["military"] else "") + info["name"], name_color, mono=True),
                    cell(info["model"] or info["type_code"] or info["kind"] or "—",
                         None if by_altitude else type_color(type_group(info))),
                    cell(info["military"] or info["operator"] or info["owner"] or "—",
                         theme.MILITARY if info["military"] else None),
                    cell(feet_words(feet) or "—", altitude_color(feet if feet != "ground" else 0)),
                    cell("%d kt" % r["gs"] if r["gs"] is not None else "—"),
                    cell(("+%d" % r["rate"] if r["rate"] > 0 else "%d" % r["rate"]) if r["rate"] is not None else "—"),
                    cell(units.distance(r["km"] * 1000.0, miles) if r["km"] is not None else "—"),
                    cell("%03d°" % r["heading"] if r["heading"] is not None else "—"),
                    cell(r["squawk"] or "—", theme.RED if info["emergency"] else None, mono=True),
                    cell(info["registration"] or "—", None, mono=True),
                    cell(_ago(mono_now - r["last"]) if r.get("last") is not None else "—"))
                tip = plane_detail(r, miles)
                for col, item in enumerate(values):
                    item.setToolTip(tip)
                    self.table.setItem(i, col, item)
        if hasattr(self.table, "_fitter"):
            self.table._fitter.fit()
        self._mark_row()
        if not rows:
            self.table_hint.check()     # listening now, or the filter changed: the empty list says so
        self._auto_types()
        chosen = next((r for r in every if r["code"] == self.map.selected), None)
        if chosen is not None:
            online = None
            from . import airinfo
            if airinfo.allowed(ctl.prefs):
                online = airinfo.LOOKUP.get(chosen["code"], chosen["info"].get("callsign") or "")
            self.detail.setText(facts_html(chosen, miles, mono_now, online))
            if self._detail_code != chosen["code"]:
                self._detail_code = chosen["code"]
                self.detail_box.verticalScrollBar().setValue(0)
            self._chosen_name = chosen["info"]["name"]
            self._show_following(chosen)
        elif self._detail_code is not None or not self.detail.text():
            self._detail_code = None
            self._show_following(None)
            self.detail.setText("Tap a plane to follow it and see everything it says: who flies it, its type and "
                                "registration, both altitudes, speeds, climb, squawk, where it is from you and how "
                                "well it is heard.")
        if here is None and planes and self.map.following:
            # Never closer than a town: one plane alone would otherwise fill the map with nothing around it.
            self.map.fit([(p[1], p[2]) for p in planes], max_zoom=10)
        elif here is not None and planes and self.map.following:
            self.map.fit([here] + [(p[1], p[2]) for p in planes], max_zoom=11)
