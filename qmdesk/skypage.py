"""Aircraft: the planes an RTL-SDR stick hears, laid out like Recon. The numbers on top, the sky in the middle (a map
with rings of distance, or a radar scope), and the planes detected beside it, by kind. Tap one to follow it and see
everything it says, while a small scope on the map keeps the whole sky in sight. Military and other state aircraft
have a colour of their own and a star. It shares the wardrive's receiver when a wardrive is listening, as on the
CardputerZero."""

import html
import math
import threading
import time

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import (QComboBox, QFrame, QHBoxLayout, QMenu, QScrollArea, QSplitter, QStackedWidget,
                               QVBoxLayout, QWidget)

from . import distro, sdrtools, theme, tilemap, units
from .skylist import SORTS, KindChips, PlaneHead, PlaneList, climb_of, list_row, sorted_rows
from .skytilt import SkyTilt
from .skyscope import NEAR_REACH, SkyScope, ring_plate, unit_metres
from .tilemap import MIN_ZOOM, TileMap, latlon, world_px
from .widgets import Chip, ElideLabel, EmptyHint, Page, Reflow, StatCard, button, card, label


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
# The same kinds in a word, for the chips over the list, in the order they are shown there.
KIND_CHIPS = (("emergency", "Emergency"), ("military", "Military"), ("airliner", "Airliner"), ("jet", "Jet"),
              ("light", "Light"), ("heli", "Helicopter"), ("other", "Other"), ("unknown", "No type"))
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
REACH_SHOWN = 18            # slices heard before the outline is drawn: fewer join planes up rather than show a reach
RING_PX = 78                # the least room between two rings of distance on the map
RING_STEPS = (0.1, 0.25, 0.5, 1, 2, 5, 10, 20, 25, 50, 100, 200, 500)
FIT_ROOM = (56, 60, 76, 46)     # left, top, right, bottom: kept clear of planes for their names and the buttons
FIT_MS = 450                # the map glides to a new view of every plane in this long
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

    def shown(self, here):
        """The outline drawn on the map: each slice reaches as far as the best of it and its neighbours, so one near
        plane between two far ones is no dent. Nothing until planes came from half the compass or more."""
        if here is None or len(self.far) < REACH_SHOWN:
            return []
        width, out = 360.0 / self.bins, []
        for key in range(self.bins):
            km = max((self.far[k % self.bins][0] for k in range(key - 2, key + 3) if k % self.bins in self.far),
                     default=0.0)
            a = math.radians((key + 0.5) * width)
            out.append((here[0] + km * math.cos(a) / 111.32,
                        here[1] + km * math.sin(a) / (111.32 * max(0.05, math.cos(math.radians(here[0]))))))
        return out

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
        self.near = False           # stays on you at a close zoom, instead of showing every plane
        self.rings = True           # rings of distance around you
        self.ring_miles = False
        self.scopes = ()            # the Radar and 3D views: while one covers the map, nothing is drawn under it
        self._ring_paths = {}
        self._sides = {}            # code -> the side its name was put on last, tried first so names stay put
        self._fitted = None         # the size of the map when it was last fitted to every plane
        self._refit = QVariantAnimation(self)
        self._refit.setDuration(FIT_MS)
        self._refit.setStartValue(0.0)
        self._refit.setEndValue(1.0)
        self._refit.valueChanged.connect(self._refitting)
        self._refit_from = self._refit_to = None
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
        from .drivefeeds import velocity
        moving = self.isVisible() and any(velocity(r)[0] for r in self.motion.values())
        if moving and not self._flying.isActive():
            self._flying.start()
        elif not moving:
            self._flying.stop()

    def _fly(self):
        if self.isVisible():
            self.chase_plane()
            self.update()
            for child in self.findChildren(SkyScope):
                child.update()

    def scope(self):
        """The Radar or 3D view that covers the map now, or None."""
        return next((s for s in self.scopes if not s.isHidden()), None)

    # What the 3D view lays its planes on
    def draw_ground(self, p, center, zoom, width, height):
        """The streets around a place, whatever engine draws the flat map. True while tiles are still missing."""
        self._vector_shown, self._credit = False, ""
        return not self._draw_tiles(p, center, zoom, width, height)

    def tiles_changed(self):
        """Something that is new whenever the map files or their source are."""
        return getattr(tilemap.renderer().library, "revision", None), tilemap.renderer().generation, \
            tilemap.SOURCE["mode"]

    # Every plane in view
    def _follow_center(self, place):
        # With a GPS fix every plane is shown around you; the zoom is theirs, the middle is yours.
        return super()._follow_center(place)

    def show_all(self, points, max_zoom=11, here=None):
        """Every (lat, lon) in view, clear of the buttons: around you when here is given (the GPS has a fix), so you
        are always in the middle and the map moves with you. It then keeps its zoom until a plane nears its edge, or
        until they have drawn together enough for a closer look, and glides to the new view: refitted every second
        it would never rest."""
        if not points or self._refit.state() == QVariantAnimation.State.Running:
            return
        w, h = self.width(), self.height()
        left, right = min(FIT_ROOM[0], w * 0.16), min(FIT_ROOM[2], w * 0.2)
        top, bottom = min(FIT_ROOM[1], h * 0.18), min(FIT_ROOM[3], h * 0.16)
        if here is not None:
            left = right = max(left, right)
            top = bottom = max(top, bottom)
            # As far on every side as the furthest plane is on any: that keeps you in the middle.
            hx, hy = world_px(*here, 0)
            far = [(abs(x - hx), abs(y - hy)) for x, y in (world_px(*pt, 0) for pt in points)]
            dx, dy = max(f[0] for f in far), max(f[1] for f in far)
            points = [here, latlon(hx - dx, hy - dy, 0), latlon(hx + dx, hy + dy, 0)]
        lats, lons = [pt[0] for pt in points], [pt[1] for pt in points]

        def span(zoom):
            x0, y0 = world_px(max(lats), min(lons), zoom)
            x1, y1 = world_px(min(lats), max(lons), zoom)
            return x0, y0, x1, y1

        def fits(zoom, spare=1.0):
            x0, y0, x1, y1 = span(zoom)
            return (x1 - x0) * spare <= w - left - right and (y1 - y0) * spare <= h - top - bottom
        # Half levels too, or the planes could end up filling only half the map. Just over the half, so the map is
        # drawn from the finer level made smaller, which stays sharp.
        levels = (z + half for z in range(int(max_zoom), MIN_ZOOM - 1, -1) for half in (0.51, 0) if
                  z + half <= max_zoom)
        zoom = next((z for z in levels if fits(z)), MIN_ZOOM)
        again = self._fitted == (w, h)
        if again:
            safe = QRectF(left / 2, top / 2 + 8, w - (left + right) / 2, h - (top + bottom) / 2 - 8)
            if all(safe.contains(self.to_screen(*pt)) for pt in points) and \
                    not (zoom > self.zoom and fits(zoom, 1.15)):
                return
        x0, y0, x1, y1 = span(zoom)
        centre = here or latlon((x0 + x1) / 2 + (right - left) / 2, (y0 + y1) / 2 + (bottom - top) / 2, zoom)
        self._stop_snap()
        self._fitted = (w, h)
        if again and self.isVisible() and self.smooth_zoom:
            self._refit_from, self._refit_to = (self.center, self.zoom), (centre, zoom)
            self._refit.start()
        else:
            self.center, self.zoom = centre, zoom
            self.update()

    def _refitting(self, k):
        if self._refit_to is None or not self.following:
            return
        k = k * k * (3 - 2 * k)
        (a, za), (b, zb) = self._refit_from, self._refit_to
        if self.position:
            b = self._follow_center(self._now_shown())      # you may have moved meanwhile
        self.zoom = za + (zb - za) * k if k < 1.0 else zb
        self.center = (a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k)
        self.update()

    def let_fit_go(self):
        """The map no longer shows every plane: moved by hand, following one, or none to show."""
        self._refit.stop()
        self._refit_to = None
        self._fitted = None

    def follow(self, on=True):
        if not on:
            self.let_fit_go()
        super().follow(on)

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

    def estimated(self, code):
        """Whether a plane is drawn where it must be by now, not where it just said it is."""
        from .drivefeeds import estimated
        row = self.motion.get(code)
        return row is not None and estimated(row, self.clock())

    def user_moved(self):
        """Moved by hand: the map stops fitting itself, and fits every plane again FIT_AGAIN seconds after the last
        touch."""
        self.chase = False          # looking around: back on the followed plane FIT_AGAIN seconds later
        self.let_fit_go()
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
        if self.scope() is not None:
            return                      # the Radar or 3D view covers all of it
        super().paintEvent(event)
        p = QPainter(self)
        try:
            self._draw_planes(p)
            self.round_corners(p)
        finally:
            p.end()

    def round_corners(self, p):
        """The card it lies in has round corners, so the map does too."""
        whole, inside = QPainterPath(), QPainterPath()
        whole.addRect(QRectF(self.rect()))
        inside.addRoundedRect(QRectF(self.rect()), 9, 9)
        p.setPen(Qt.PenStyle.NoPen)
        p.fillPath(whole.subtracted(inside), QColor(theme.PANEL))

    def _draw_reach(self, p):
        if len(self.reach) < 3:
            return
        p.setPen(QPen(theme.qcolor(theme.BLUE, 95), 1.2, Qt.PenStyle.DashLine))
        p.setBrush(theme.qcolor(theme.BLUE, 14))
        p.drawPolygon(QPolygonF([self.to_screen(lat, lon) for lat, lon in self.reach]))

    def ring_every(self):
        """The distance between two rings, in miles or kilometres, that leaves RING_PX between them."""
        per_px = self.metres_per_px(self.position[0]) / unit_metres(self.ring_miles)
        return next((s for s in RING_STEPS if s / per_px >= RING_PX), RING_STEPS[-1])

    def _ring_path(self, lat, lon, metres):
        key = (round(lat, 4), round(lon, 4), round(metres))
        path = self._ring_paths.get(key)
        if path is None:
            if len(self._ring_paths) > 60:
                self._ring_paths.clear()
            path = []
            k = max(0.05, math.cos(math.radians(lat)))
            for i in range(180):
                a = math.radians(i * 2)
                path.append((lat + metres * math.cos(a) / 111320.0, lon + metres * math.sin(a) / (111320.0 * k)))
            self._ring_paths[key] = path
        return path

    def _draw_rings(self, p):
        """Rings of distance around you, each with its distance on it: how far a plane is reads off the map, with or
        without streets on it."""
        if not self.rings or not self.position:
            return
        lat, lon = self.position[0], self.position[1]
        step = self.ring_every()
        metres = step * unit_metres(self.ring_miles)
        px = metres / max(1e-6, self.metres_per_px(lat))
        here = self.to_screen(lat, lon)
        off = math.hypot(here.x() - self.width() / 2, here.y() - self.height() / 2)
        half = math.hypot(self.width(), self.height()) / 2
        first, last = max(1, math.ceil((off - half) / px)), int((off + half) / px)
        if last - first > 24:
            return
        view, taken = QRectF(self.rect()).adjusted(24, 12, -24, -26), self.controls_over()
        p.setFont(theme.ui_font(7.5, QFont.Weight.DemiBold))
        plates = []
        for i in range(first, last + 1):
            pts = [self.to_screen(*at) for at in self._ring_path(lat, lon, metres * i)]
            p.setPen(QPen(theme.qcolor(theme.GOLD, 62), 1))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPolygon(QPolygonF(pts))
            # North-east first, as on the Recon radar; then wherever the ring crosses the map.
            for at in (22, 157, 67, 112, 0, 45, 90, 135, *range(0, 180, 4)):
                pt = pts[at]
                if view.contains(pt) and not any(c.adjusted(-22, -8, 22, 8).contains(pt) for c in taken):
                    plates.append((pt, "%g %s" % (step * i, "mi" if self.ring_miles else "km")))
                    break
        for pt, words in plates:
            ring_plate(p, pt, words, theme.BG)

    def _draw_planes(self, p):
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        self._draw_reach(p)
        self._draw_rings(p)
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
        controls = self.controls_over()
        icons = [QRectF(item[1].x() - 11, item[1].y() - 11, 22, 22) for item in labels]
        if self.position:
            you = self.to_screen(self.position[0], self.position[1])
            icons.append(QRectF(you.x() - 11, you.y() - 11, 22, 22))
        self.draw_labels(p, labels, icons, self.rect(), controls)
        self._draw_edges(p, off, controls)
        self.draw_hint(p)

    def controls_over(self, but=None):
        """Where the buttons and the small scope lie over the map, and the line with its scale and credit."""
        over = [QRectF(c.geometry()) for c in self.children()
                if isinstance(c, QWidget) and c is not but and c not in self.scopes and c.isVisibleTo(self)]
        if but is None:
            over.append(QRectF(self.width() - 330, self.height() - 28, 330, 28))
        return over

    def _bad_plane(self):
        if not getattr(self, "_told_bad", False):
            self._told_bad = True
            from quartermaster import faults
            faults.note("Drawing an aircraft")

    def draw_hint(self, p):
        """Why there is no plane to see, in words, at the foot of the map."""
        if not self.hint or any(True for _ in self.planes):
            return
        p.setFont(theme.ui_font(9))
        box = QRectF(62, 0, max(40, self.width() - 124), self.height() - 34)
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
        color = self.color_of(plane)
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
        self.draw_icon(p, plane, pt)
        labels.append(self.label_of(plane, pt))

    def color_of(self, plane):
        feet, rest = plane[4], plane[7:]
        if len(rest) > 2 and rest[2]:
            return QColor(rest[2])
        return QColor(theme.MILITARY if rest and rest[0] else altitude_color(feet))

    def draw_icon(self, p, plane, pt, small=False):
        """A plane where it is, turned the way it flies: ringed when it is the one followed, with a star when it is
        military."""
        from .drivefeeds import FAINT, draw_military_mark
        p.save()
        if self.estimated(plane[0]):
            p.setOpacity(FAINT)
        p.translate(pt)
        p.rotate(plane[3] or 0)
        p.setPen(QPen(QColor(0, 0, 0, 220), 1.4))
        p.setBrush(self.color_of(plane))
        p.drawPath(self.edge_icon if small else self.icon)
        p.restore()
        if len(plane) > 7 and plane[7] and not small:
            draw_military_mark(p, pt)
        if plane[0] == self.selected:
            p.setPen(QPen(QColor(theme.TEXT), 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(pt, 20, 20)

    def label_of(self, plane, pt):
        rest = plane[7:]
        chosen = plane[0] == self.selected
        return (chosen, pt, plane[5], plane[4], self.color_of(plane), len(rest) > 1 and bool(rest[1]),
                rest[3] if len(rest) > 3 and chosen else "", plane[0])

    def draw_labels(self, p, labels, icons, area, controls):
        """The names, the chosen plane's first and then the nearest: each beside its plane on whichever side is free
        of other names, planes and buttons. One with no free side is left out until there is room."""
        drawn = []
        area = QRectF(area).adjusted(2, 2, -2, -2)
        bold, small = theme.ui_font(8.5, QFont.Weight.Bold), theme.ui_font(7.5, QFont.Weight.DemiBold)
        for chosen, pt, name, feet, color, ground, tag, code in sorted(labels, key=lambda item: not item[0]):
            if chosen and tag:
                drawn.append(QRectF(self._draw_tag(p, pt, name, tag, color, area)))
                continue
            second = "on the ground" if ground else feet_words(feet)
            climb = climb_of((self.motion.get(code) or {}).get("rate"))
            if second and not ground and climb:
                second += " ↑" if climb > 0 else " ↓"
            p.setFont(bold)
            wide = p.fontMetrics().horizontalAdvance(name)
            p.setFont(small)
            wide = max(wide, p.fontMetrics().horizontalAdvance(second)) + 8
            high = 27 if second else 16
            sides = {"right": (pt.x() + 13, pt.y() - high / 2), "left": (pt.x() - 13 - wide, pt.y() - high / 2),
                     "below": (pt.x() - wide / 2, pt.y() + 13), "above": (pt.x() - wide / 2, pt.y() - 13 - high)}
            last = self._sides.get(code, "right")
            box = None
            for side in (last, *(k for k in sides if k != last)):
                trial = QRectF(sides[side][0], sides[side][1], wide, high)
                if area.contains(trial) and not any(trial.intersects(o) for o in drawn) and \
                        not any(trial.intersects(o) for o in controls) and \
                        not any(trial.intersects(o) and not o.contains(pt) for o in icons):
                    box = trial
                    self._sides[code] = side
                    break
            if box is None:
                continue
            drawn.append(box)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.qcolor(theme.BG, 205))
            p.drawRoundedRect(box, 5, 5)
            p.setFont(bold)
            p.setPen(QColor(theme.TEXT))
            p.drawText(QPointF(box.x() + 4, box.y() + 12), name)
            if second:
                p.setFont(small)
                p.setPen(color)
                p.drawText(QPointF(box.x() + 4, box.y() + 23.5), second)
        if len(self._sides) > 400:
            self._sides.clear()

    def _draw_tag(self, p, pt, name, tag, color, area):
        """The followed plane's card beside it on the map: its name, and its altitude, speed and distance, on a
        panel edged in its colour. Returns the card's rectangle, which other labels keep clear of."""
        bold, small = theme.ui_font(9, QFont.Weight.Bold), theme.ui_font(8)
        p.setFont(bold)
        top_fm = p.fontMetrics()
        p.setFont(small)
        low_fm = p.fontMetrics()
        wide = max(top_fm.horizontalAdvance(name), low_fm.horizontalAdvance(tag)) + 16
        high = top_fm.height() + low_fm.height() + 10
        x = pt.x() + 24 if pt.x() + 24 + wide <= area.right() or pt.x() - 24 - wide < area.left() else \
            pt.x() - 24 - wide
        card = QRectF(x, max(area.top(), min(area.bottom() - high, pt.y() - high / 2)), wide, high)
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

    def _draw_edges(self, p, off, controls=()):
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
            if any(c.adjusted(-16, -16, 16, 16).contains(at) for c in controls):
                continue                # a button or the small scope is there; the scope shows this plane anyway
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
            if code != self.selected and any(box.intersects(other) for other in (*drawn, *controls)):
                continue
            drawn.append(box)
            p.setPen(theme.qcolor(theme.MAP["halo"], 220))
            p.drawText(QPointF(x + 1, y + 1), name)
            p.setPen(QColor(theme.TEXT))
            p.drawText(QPointF(x, y), name)


def matches(r, only):
    """Whether the list and the map show a plane: only is "all", "military", "civil" or one of TYPE_GROUPS."""
    if only == "military":
        return bool(r["info"]["military"])
    if only == "civil":
        return not r["info"]["military"]
    return only == "all" or type_group(r["info"]) == only


def kinds_of(rows, only):
    """The chips over the list: [(key, words, colour, how many)], only the kinds in the sky now, and the one
    picked."""
    out = [("all", "All", None, len(rows))]
    for key, words in KIND_CHIPS:
        count = sum(1 for r in rows if matches(r, key))
        if count or key == only:
            out.append((key, words, type_color(key), count))
    if only == "civil" or 0 < sum(1 for r in rows if r["info"]["military"]) < len(rows):
        out.append(("civil", "Civil", theme.MUTED, sum(1 for r in rows if not r["info"]["military"])))
    return out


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
        return "%d aircraft on the map are hidden by the filter over the list." % placed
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
    from .drivefeeds import estimated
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
        meaning = info["squawk_words"]
        squawk = "%s, %s" % (squawk, info["emergency"].upper() if info["emergency"] else
                              meaning if meaning[:2].isupper() else meaning[:1].lower() + meaning[1:])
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
        where.append(("Position heard", _ago(now - r["at"]) + (", carried on from there" if estimated(r, now) else ""),
                      None))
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


def facts_html(r, miles, now=None, online=None, title_too=True):
    """plane_facts as a small two-column table per group, under the plane's photo when one was found. title_too:
    its name and kind first (left out under a PlaneHead, which says them)."""
    info = with_online(r["info"], (online or (None, None, None))[1])
    photo = (online or (None, None, None))[2]
    title = html.escape(info["name"])
    if info["military"]:
        title = '<span style="color:%s">★ %s</span>' % (theme.MILITARY, title)
    if info["emergency"]:
        title = '<span style="color:%s">%s %s</span>' % (theme.RED, html.escape(info["emergency"].upper()), title)
    what = html.escape(info["what"] or "")
    out = ['<div style="font-size:11pt; font-weight:600">%s</div>' % title] if title_too else []
    if what and title_too:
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
        root.setContentsMargins(16, 10, 16, 14)
        root.setSpacing(10)
        self.only = ctl.prefs.get("sky_filter", "all")
        if self.only not in ("all", "civil") and self.only not in dict(KIND_CHIPS):
            self.only = "all"
        # The sky in six numbers, as on Recon and Wardrive.
        cards = Reflow(min_width=106)
        self.s_count = StatCard("Aircraft", theme.GOLD)
        self.s_near = StatCard("Nearest", theme.TEXT)
        self.s_high = StatCard("Highest", theme.BLUE)
        self.s_far = StatCard("Furthest", theme.VIOLET)
        self.s_military = StatCard("Military", theme.MILITARY)
        self.s_rate = StatCard("Messages", theme.TEXT)
        for s in (self.s_count, self.s_near, self.s_high, self.s_far, self.s_military, self.s_rate):
            cards.add(s)
        self.counters = cards
        root.addWidget(cards)
        split = QSplitter(Qt.Orientation.Horizontal)
        split.setObjectName("gapSplit")
        split.setHandleWidth(12)
        split.setChildrenCollapsible(False)
        self.split, self.split_moved = split, False
        split.splitterMoved.connect(lambda *_: setattr(self, "split_moved", True))
        split.addWidget(self._map_card())
        split.addWidget(self._side_card())
        split.setStretchFactor(0, 5)
        split.setStretchFactor(1, 3)
        split.setSizes([800, 400])
        root.addWidget(split, 1)
        self.types_ready.connect(self._types_done)
        self._show_types()
        self.codes = []
        self._detail_code = None
        self._chosen_name = ""
        self.reach = Reach()
        self._reach_of = None
        self.pulse = Pulse()
        self.set_view(ctl.prefs.get("sky_view", "map"), remember=False)
        self._show_mode()
        self._show_legend()

    def _map_card(self):
        """The sky: the map or the radar, with its buttons on it, and under it what listens and what it hears."""
        frame, lay = card(margins=(8, 8, 8, 8), spacing=7)
        self.map_card = frame
        self.map = SkyMap()
        self.map.setMinimumSize(200, 130)
        self.map.planePicked.connect(self._pick)
        self.map.followChanged.connect(lambda _on: self._show_mode())
        self.radar = SkyScope(self.map, large=True)
        self.radar.picked.connect(self._pick)
        self.mini = SkyScope(self.map)
        self.mini.opened.connect(self.show_every)
        self.tilted = SkyTilt(self.map)
        self.tilted.picked.connect(self._pick)
        self.map.scopes = (self.radar, self.tilted)
        self.map.glide = True               # you move smoothly from fix to fix, and the map with you
        self.map._frames.setInterval(self.map._flying.interval())       # at the pace of the planes
        over = QVBoxLayout(self.map)
        over.setContentsMargins(9, 9, 9, 30)

        def tool(text, tip, on_click, checkable=True):
            b = button(text, "mapTool", on_click, checkable=checkable)
            b.setToolTip(tip)
            b.setMinimumHeight(28)
            return b
        top = QHBoxLayout()
        top.setSpacing(5)
        self.b_map = tool("Map", "The planes on the map", lambda *_: self.set_view("map"))
        self.b_radar = tool("Radar", "The planes on a radar scope: you in the middle, north up, no streets",
                            lambda *_: self.set_view("radar"))
        self.b_tilt = tool("3D", "The map laid flat with every plane as high over it as it flies. Drag to turn and tilt "
                                 "it, double-click to put it straight.", lambda *_: self.set_view("3d"))
        self.b_all = tool("All planes", "Show every plane heard", lambda *_: self.show_every())
        self.b_near = tool("Near me", "Stay on you, close in", lambda *_: self.show_near())
        self.b_full = tool("⤢", "The map over the whole page", self.full_map)
        top.addWidget(self.b_map)
        top.addWidget(self.b_radar)
        top.addWidget(self.b_tilt)
        top.addSpacing(8)
        top.addWidget(self.b_all)
        top.addWidget(self.b_near)
        top.addStretch(1)
        top.addWidget(self.b_full)
        over.addLayout(top)
        over.addStretch(1)
        low = QHBoxLayout()
        low.addStretch(1)
        zoom = QVBoxLayout()
        zoom.setSpacing(5)
        self.b_in = tool("+", "Closer", lambda *_: self.zoom_by(1), checkable=False)
        self.b_out = tool("−", "Further out", lambda *_: self.zoom_by(-1), checkable=False)
        self.b_save = tool("⤓", "Save this map, for when there is no internet", self.save_map, checkable=False)
        self.b_save.setAccessibleName("Save this map")
        for b in (self.b_save, self.b_in, self.b_out):
            b.setFixedWidth(34)
            zoom.addWidget(b)
        low.addLayout(zoom)
        over.addLayout(low)
        self.map.installEventFilter(self)
        lay.addWidget(self.map, 1)
        foot = QHBoxLayout()
        foot.setSpacing(10)
        self.foot = QWidget()
        self.foot.setLayout(foot)
        foot.setContentsMargins(0, 0, 0, 0)
        self.state = Chip("Not listening")
        foot.addWidget(self.state)
        self.count = ElideLabel("")
        self.count.setObjectName("muted")
        self.count.setFont(theme.ui_font(9))
        foot.addWidget(self.count, 1)
        lay.addWidget(self.foot)
        return frame

    def _side_card(self):
        """The planes detected; or, once one is picked, everything about it."""
        side, sl = card(margins=(12, 10, 8, 10))
        self.side = side
        self.panel = QStackedWidget()
        # The planes, by kind
        listed = QWidget()
        ll = QVBoxLayout(listed)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(8)
        head = QHBoxLayout()
        head.setSpacing(6)
        head.addWidget(label("DETECTED", "section", 9))
        head.addStretch(1)
        self.sort = QComboBox()
        for key, text in SORTS:
            self.sort.addItem(text, key)
        self.sort.setCurrentIndex(max(0, self.sort.findData(self.ctl.prefs.get("sky_sort", "near"))))
        self.sort.activated.connect(self._sorted)
        self.sort.setToolTip("The order of the list. An emergency always comes first.")
        head.addWidget(self.sort)
        self.b_more = button("⋯", None, self._more)
        self.b_more.setToolTip("Rings, reach, colours and the aircraft list")
        self.b_more.setAccessibleName("More")
        self.b_more.setFixedWidth(40)
        self.b_more.setStyleSheet("padding-left: 4px; padding-right: 4px;")
        head.addWidget(self.b_more)
        ll.addLayout(head)
        self.kinds = KindChips()
        self.kinds.chosen.connect(self.set_filter)
        ll.addWidget(self.kinds)
        # Coloured by height, the planes need a key of their own: the chips give the kinds' colours.
        self.legend = label("", None, 8, QFont.Weight.DemiBold, wrap=True)
        self.legend.setTextFormat(Qt.TextFormat.RichText)
        self._legend_of = None
        ll.addWidget(self.legend)
        self.list = PlaneList()
        self.list.setMinimumHeight(PlaneList.ROW_HEIGHT + 4)
        self.list.planePicked.connect(self._pick)
        self.table_hint = EmptyHint(self.list, self._hint)
        ll.addWidget(self.list, 1)
        self.panel.addWidget(listed)
        # The one followed
        one = QWidget()
        ol = QVBoxLayout(one)
        ol.setContentsMargins(0, 0, 0, 0)
        ol.setSpacing(8)
        follow_row = QHBoxLayout()
        follow_row.setContentsMargins(0, 0, 4, 0)
        follow_row.setSpacing(8)
        self.b_unfollow = button("‹ All planes", None, self._unpick)
        self.b_unfollow.setToolTip("Stop following: back to the list, and the map shows every plane again.")
        follow_row.addWidget(self.b_unfollow)
        self.follow_title = ElideLabel("")
        self.follow_title.setObjectName("muted")
        self.follow_title.setFont(theme.ui_font(9, QFont.Weight.DemiBold))
        self.follow_title.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        follow_row.addWidget(self.follow_title, 1)
        self.follow_bar = QFrame()
        self.follow_bar.setLayout(follow_row)
        self.follow_bar.hide()
        ol.addWidget(self.follow_bar)
        self.head = PlaneHead()
        ol.addWidget(self.head)
        # Everything it says, in a box that scrolls by itself (and under a finger).
        self.detail = label("", "help", 9.5, wrap=True)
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
        self.detail_box.setMinimumHeight(44)
        ol.addWidget(self.detail_box, 1)
        self.panel.addWidget(one)
        sl.addWidget(self.panel, 1)
        # What is kept of the planes heard: a wardrive logs them itself; without one, this tab does (airlog.py), and
        # the uploader sends the file to WDGWars and Wardrift as it does a wardrive's.
        self.log_note = ElideLabel("")
        self.log_note.setObjectName("muted")
        self.log_note.setFont(theme.ui_font(8.5))
        self.side_foot = QWidget()
        fl = QVBoxLayout(self.side_foot)
        fl.setContentsMargins(0, 0, 0, 0)
        fl.setSpacing(6)
        fl.addWidget(self.log_note)
        # The exact type of each plane comes from a free list of registered aircraft, saved once.
        self.types_bar = QWidget()
        types = QHBoxLayout(self.types_bar)
        types.setContentsMargins(0, 0, 4, 0)
        self.types_note = ElideLabel("")
        self.types_note.setObjectName("muted")
        self.types_note.setFont(theme.ui_font(8.5))
        self.b_types = button("Get aircraft types", None, self.get_types)
        self.b_types.setToolTip("Download the free list of registered aircraft (about 10 MB), so each plane shows its "
                                "exact type, registration, owner and year. Works offline after.")
        types.addWidget(self.types_note, 1)
        types.addWidget(self.b_types)
        fl.addWidget(self.types_bar)
        sl.addWidget(self.side_foot)
        side.setMinimumWidth(330)
        return side

    # What the map shows
    def set_view(self, view, remember=True):
        """ "map", "radar" or "3d"."""
        for name, scope in (("radar", self.radar), ("3d", self.tilted)):
            scope.setVisible(view == name)
            if view == name:
                scope.setGeometry(self.map.rect())
                scope.lower()           # under the buttons
        if remember:
            self.ctl.prefs.set("sky_view", view if view in ("radar", "3d") else "map")
        self._show_mode()
        self.map.update()

    def _show_mode(self):
        """The buttons on the map say what it shows, and the small scope is there when that is not every plane."""
        m, scope = self.map, self.map.scope()
        self.b_map.setChecked(scope is None)
        self.b_radar.setChecked(scope is self.radar)
        self.b_tilt.setChecked(scope is self.tilted)
        if scope is not None:
            every, near = scope.step is None, m.near
        else:
            every, near = m.following and not m.near, m.following and m.near
        self.b_all.setChecked(every)
        self.b_near.setChecked(near)
        self.b_near.setEnabled(bool(m.position))
        w, h = m.width(), m.height()
        self.b_all.setText("All planes" if w >= 420 else "All")     # a map this narrow has no room for more
        self.b_near.setText("Near me" if w >= 420 else "Near")
        size = max(96, min(160, int(min(w, h) * 0.36)))
        show = scope is None and not every and bool(m.planes) and w >= 300 and h >= 190
        self.mini.setVisible(show)
        if show:
            self.mini.setGeometry(9, h - size - 9, size, size)

    def show_every(self):
        """Every plane in view, and none followed."""
        self.map.near = False
        self.radar.near(False)
        self.tilted.near(False)
        self._unpick()

    def show_near(self):
        """You in the middle, close in, and none followed."""
        self.map.near = True
        self.map.let_fit_go()
        self.radar.near(True)
        self.tilted.near(True)
        self._unpick()
        if self.map.position:
            metres = NEAR_REACH[bool(self.map.ring_miles)] * unit_metres(self.map.ring_miles)
            room = max(60, min(self.map.width(), self.map.height()) / 2)
            now = self.map.metres_per_px(self.map.position[0])
            self.map.set_zoom(max(MIN_ZOOM, round(self.map.zoom - math.log2(metres / room / now))))
        self._show_mode()

    def save_map(self, *_):
        """Keep the ground under these planes on this computer: what the map shows, or all the radar reaches."""
        from . import mapsave
        scope = self.map.scope()
        middle = scope.centre() if scope is not None else None
        box = mapsave.around(*middle, scope.reach()) if middle is not None else mapsave.shown_on(self.map)
        return mapsave.open_for(self, box, "Aircraft map")

    def zoom_by(self, by):
        if self.map.scope() is not None:
            self.map.scope().zoom_by(by)
        else:
            if self.map.following and not self.map.near:
                self.map.user_moved()       # off the view of every plane, for as long as after a drag
            self.map.zoom_by(by)
        self._show_mode()

    def full_map(self, *_):
        """The map alone on the page, without the numbers and the list."""
        on = self.b_full.isChecked()
        self.side.setVisible(not on)
        self.b_full.setText("⤡  Exit" if on else "⤢")
        self.b_full.setToolTip("Back to the list" if on else "The map over the whole page")
        self._fit_height()

    def eventFilter(self, watched, event):
        if watched is self.map and event.type() == QEvent.Type.Resize:
            self.radar.setGeometry(self.map.rect())
            self.tilted.setGeometry(self.map.rect())
            self._show_mode()
        return False

    def _sorted(self, _index):
        self.ctl.prefs.set("sky_sort", self.sort.currentData())
        self.list.scrollToTop()
        self.refresh()

    def set_filter(self, only):
        self.only = only
        self.ctl.prefs.set("sky_filter", only)
        self.list.scrollToTop()
        self.refresh()

    def _more(self):
        menu, prefs = QMenu(self), self.ctl.prefs
        for key, words, default in (("sky_rings", "Rings of distance", True), ("sky_reach", "How far the stick hears",
                                    True), ("sky_by_altitude", "Colour planes by altitude", False)):
            action = menu.addAction(words)
            action.setCheckable(True)
            action.setChecked(bool(prefs.get(key, default)))
            action.toggled.connect(lambda on, k=key: (prefs.set(k, bool(on)), self.refresh()))
        menu.addSeparator()
        menu.addAction("Save this map…", self.save_map)
        types = menu.addAction(self.b_types.text())
        types.setEnabled(self.b_types.isEnabled())
        types.triggered.connect(self.get_types)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        menu.popup(self.b_more.mapToGlobal(self.b_more.rect().bottomLeft()))

    def _hint(self):
        if self.ctl.sky is None:
            from . import hackrf_aircraft
            if hackrf_aircraft.enabled(self.ctl.prefs):
                return "Connect the selected HackRF in USB / HRF mode and press Listen."
            return "Plug in an RTL-SDR stick and press Listen to see the planes around you."
        if self.only == "military":
            return "No military aircraft heard right now. They show here, with a star, as soon as one is."
        if self.only != "all":
            return "None of these heard right now. Tap All for every aircraft."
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
            self.legend.setText(legend_html(True) if key[0] else "")
            self.legend.setVisible(key[0])

    def set_shape(self, shape):
        """Portrait: the sky on top, the planes under it."""
        super().set_shape(shape)
        narrow = shape == "narrow"
        self.side.setMinimumWidth(0 if narrow else (270 if shape == "short" else 330))
        if (self.split.orientation() == Qt.Orientation.Vertical) == narrow:
            return
        self.split.setOrientation(Qt.Orientation.Vertical if narrow else Qt.Orientation.Horizontal)
        self.split_moved = False
        self._share()

    def _share(self):
        """The room between the sky and the list, until it is dragged by hand."""
        if self.split_moved:
            return
        narrow = self.split.orientation() == Qt.Orientation.Vertical
        total = max(400, self.split.height() if narrow else self.split.width())
        first = total * (11 if narrow else 13) // 20
        self.split.setSizes([first, total - first])

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_height()
        self._share()

    def _fit_height(self):
        """A short page (the tab on an 800 x 480 screen) gives its height to the map and the list: the numbers go,
        the kinds keep to one line, and a plane's four numbers are left to the details under them."""
        high, narrow = self.height(), self.shape == "narrow"
        tight = high < (560 if narrow else 420)
        full = self.b_full.isChecked()
        self.counters.setVisible(not tight and not full)
        if narrow:                      # one row of numbers, so the sky and the list under it get the height
            self.counters.set_min_width(48)
            self.counters.set_compact(True)
        roomy = not narrow or self.width() >= 560
        self.s_far.setVisible(roomy)            # the line under the map says these two as well
        self.s_rate.setVisible(roomy)
        self.kinds.set_single(tight or (narrow and high < 640))
        self.head.set_short(tight or (narrow and high < 640))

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
        self.log_note.setVisible(bool(words))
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
            # Nothing left to ask for: the line goes, and updating the list is in the ⋯ menu.
            self.types_note.setText("Aircraft types: {:,} aircraft listed".format(AIRCRAFT.count))
            self.b_types.setText("Update types")
            self.types_bar.hide()
        else:
            self.types_note.setText("Exact types (Boeing 737-800) need the aircraft list")
            self.b_types.setText("Get aircraft types")
            self.types_bar.show()

    def get_types(self):
        from .acdb import AIRCRAFT
        self.b_types.setEnabled(False)
        self.b_types.setText("Getting it…")
        self.types_bar.show()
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
            self.types_bar.show()
            self.types_note.setText("Could not get the aircraft list: %s" % result[1:])
            self.types_note.setToolTip("Or save aircraft.csv.gz (tar1090) or the OpenSky aircraft database as "
                                       "aircraft.csv in ~/.local/share/quartermaster-desktop and restart.")

    PICK_ZOOM = 9               # a plane picked is shown at least this close, so it can be seen

    def _pick(self, code):
        """Follow one plane: the map goes to it and keeps it in the middle as it flies, until it is out of range or
        let go. Moving the map by hand looks around; FIT_AGAIN seconds later the map goes back to the plane."""
        self.map.selected = code
        self.map.follow(False)
        self.map._resume.stop()
        self.map.chase = True
        self.map.zoom = max(self.map.zoom, self.PICK_ZOOM)
        self.map.chase_plane()
        self.refresh()

    def _show_following(self, chosen, online=None, miles=False, now=None):
        """The panel turns from the planes to the one followed, and back."""
        if chosen is None:
            self.follow_bar.hide()
            self.panel.setCurrentIndex(0)
            self.side_foot.show()
            return
        info = with_online(chosen["info"], (online or (None, None, None))[1])
        row = dict(chosen, info=info)
        self.follow_title.setText("Following %s" % info["name"] if chosen["lat"] is not None else
                                  "Following %s (no position yet)" % info["name"])
        route = ""
        if online and online[0]:
            from .airinfo import route_words
            route = route_words(online[0])
        feet, track = chosen["feet"], chosen.get("track", chosen["heading"])
        altitude = altitude_color(feet if feet != "ground" else 0) if feet is not None else None
        facts = [("ALTITUDE", "Ground" if feet == "ground" else feet_words(feet) or "—", altitude),
                 ("SPEED", "%d kt" % chosen["gs"] if chosen["gs"] is not None else "—", None),
                 ("DISTANCE", units.distance(chosen["km"] * 1000.0, miles) if chosen["km"] is not None else "—", None),
                 ("FLYING", _heading(track) or "—", None)]
        self.head.tell(list_row(row, miles, plane_color(info, feet, self._by_altitude()), altitude), route, facts)
        words = facts_html(chosen, miles, now, online, title_too=False)
        if words != self.detail.text():
            self.detail.setText(words)
        self.follow_bar.show()
        self.panel.setCurrentIndex(1)
        self.side_foot.hide()           # its room goes to what the plane says

    def _unpick(self):
        self.map.selected = None
        self.map.chase = False
        self._chosen_name = ""
        self.map.follow(True)
        self.refresh()

    def _show_numbers(self, every, miles, program, listening):
        placed = [r for r in every if r["lat"] is not None]
        self.s_count.set(len(every), "%d on the map" % len(placed) if listening else "not listening")
        near = next(iter(sorted_rows([r for r in placed if r["km"] is not None], "near")), None)
        # An emergency leads the list whatever its order, but the nearest plane is the nearest.
        if near is not None:
            near = min((r for r in placed if r["km"] is not None), key=lambda r: r["km"])
        self.s_near.set(units.distance(near["km"] * 1000.0, miles) if near else "—",
                        "%s  ·  %s" % (near["info"]["name"], units.compass(near["bearing"])) if near else
                        ("needs a GPS fix" if placed else ""))
        high = max((r for r in every if isinstance(r["feet"], (int, float)) and math.isfinite(r["feet"])),
                   key=lambda r: r["feet"], default=None)
        self.s_high.set(feet_words(high["feet"]) if high else "—", high["info"]["name"] if high else "")
        far = self.reach.furthest() if listening else None
        self.s_far.set(units.distance(far * 1000.0, miles) if far else "—", "since you started" if far else "")
        military = [r for r in every if r["info"]["military"]]
        self.s_military.set(len(military), military[0]["info"]["name"] if len(military) == 1 else
                            "in the sky now" if military else "none now")
        rate = self.pulse.rate() if listening else None
        self.s_rate.set("—" if rate is None else "%s/s" % (("%.0f" % rate) if rate >= 1 or not rate else
                                                            "%.1f" % rate), program or ("" if listening else ""))

    def refresh(self):
        ctl, sky = self.ctl, self.ctl.sky
        if hasattr(self, "b_listen"):
            self.b_listen.setText("Stop listening" if sky is not None else "Listen")
            self.b_listen.setObjectName("danger" if sky is not None else "primary")
            self.b_listen.style().unpolish(self.b_listen)
            self.b_listen.style().polish(self.b_listen)
        fix = ctl.gps_fix()
        here = (fix["latitude"], fix["longitude"]) if fix.get("valid") else None
        miles = units.imperial(ctl.cfg, ctl.prefs)
        self.map.ring_miles = self.radar.miles = self.tilted.miles = self.mini.miles = miles
        self.map.rings = bool(ctl.prefs.get("sky_rings", True))
        if here is not None:
            self.map.set_position(here[0], here[1], ctl.heading(), center=self.map.selected is None)
        self._show_legend()
        if sky is None:
            self.state.set("Not listening")
            self.count.setText("Plug in a receiver, select its source on Stick, and press Listen.")
            self.codes = []
            self.list.show_rows([])
            self.kinds.show_kinds([], self.only)
            if self.map.planes:
                # It stopped without Stop being pressed here (another tool took the stick): no planes left behind.
                self.map.planes = []
                self.map.set_motion([])
                self.map.update()
            self.map.let_fit_go()
            self._reach_of = None
            self.map.reach = []
            self.map.hint = ""
            if self.map.selected is not None:
                self.map.selected, self.map.chase = None, False
                self.map.follow(True)
            self._detail_code = None
            self._show_following(None)
            self._show_numbers([], miles, "", False)
            self.table_hint.check()     # an empty list that stays empty is not told again by itself
            self._log_line()
            self._show_mode()
            self.radar.update()
            self.tilted.update()
            return
        st = sky.status()
        program = self._program()
        self.pulse.add(sky, st.get("frames", 0), time.monotonic())
        self.state.set(listen_words(st, program, self.pulse.rate()), "ok" if st.get("listening") else "warn")
        from .drivefeeds import sky_planes
        clock = getattr(sky, "mono", None)
        now = clock() if callable(clock) else None
        every = sky_planes(sky, here, now)
        if self._reach_of is not sky:
            self._reach_of = sky
            self.reach.clear()      # the reach of this listen, from its start
        for r in every:
            if r["lat"] is not None:
                self.reach.add(r.get("bearing"), r["km"], r["lat"], r["lon"])
        self.map.reach = self.reach.shown(here) if ctl.prefs.get("sky_reach", True) else []
        military = sum(1 for r in every if r["info"]["military"])
        rows = [r for r in every if matches(r, self.only)]
        placed = sum(1 for r in rows if r["lat"] is not None)
        words = "%d aircraft  ·  %d on the map" % (len(every), placed)
        if len(rows) > placed:
            words += "  ·  %d with no position yet" % (len(rows) - placed)
        if military:
            words += "  ·  %d military" % military
        if self.only != "all":
            words += "  ·  showing %d" % len(rows)
        furthest = self.reach.furthest()
        if furthest and (self.counters.isHidden() or self.s_far.isHidden()):
            words += "  ·  furthest %s" % units.distance(furthest * 1000.0, miles)
        self.count.setText(words)
        self._show_numbers(every, miles, program, True)
        self._log_line()
        by_altitude = self._by_altitude()
        planes = []
        for r in rows:
            if r["lat"] is None:
                continue
            planes.append((r["code"], r["lat"], r["lon"], r["heading"], r["feet"] if r["feet"] != "ground" else 0,
                           ("★ " if r["info"]["military"] else "") + r["info"]["name"], r["trail"][-200:],
                           bool(r["info"]["military"]), r["feet"] == "ground",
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
        mono_now = now if now is not None else time.monotonic()
        rows = sorted_rows(rows, self.sort.currentData())
        self.codes = [r["code"] for r in rows]
        self.list.show_rows([list_row(r, miles, plane_color(r["info"], r["feet"], by_altitude),
                                      altitude_color(r["feet"] if r["feet"] != "ground" else 0)
                                      if r["feet"] is not None else None, plane_detail(r, miles)) for r in rows])
        self.kinds.show_kinds(kinds_of(every, self.only), self.only)
        if not rows:
            self.table_hint.check()     # listening now, or the filter changed: the empty list says so
        self._auto_types()
        chosen = next((r for r in every if r["code"] == self.map.selected), None)
        if chosen is not None:
            online = None
            from . import airinfo
            if airinfo.allowed(ctl.prefs):
                online = airinfo.LOOKUP.get(chosen["code"], chosen["info"].get("callsign") or "")
            self._show_following(chosen, online, miles, mono_now)
            if self._detail_code != chosen["code"]:
                self._detail_code = chosen["code"]
                self.detail_box.verticalScrollBar().setValue(0)
            self._chosen_name = chosen["info"]["name"]
        else:
            self._detail_code = None
            self._show_following(None)
        if not planes:
            self.map.let_fit_go()
        elif self.map.following and not self.map.near:
            # Never closer than a town: one plane alone would otherwise fill the map with nothing around it.
            self.map.show_all([self.map.spot(p[0], p[1], p[2], mono_now) for p in planes],
                              max_zoom=10 if here is None else 11, here=here)
        self._show_mode()
        self.radar.update()
        self.tilted.update()
        self.mini.update()
