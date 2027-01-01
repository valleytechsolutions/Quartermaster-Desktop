"""Everything else plugged in, on the Wardrive map while you drive: the aircraft an RTL-SDR stick hears, flying
across the map with who they are, and the LoRa nodes a Meshtastic or MeshCore radio hears, where they were heard.

Each has a bar on the map that says how many are around now and how many this drive has logged, and only shows
while its radio is plugged in. Tap a bar for what is drawn; tap a plane or a node on the map to see it.

The aircraft come from the same receiver the wardrive logs with (the engine's viewer taps its frames), so one stick
does both and nothing extra runs. The LoRa nodes come from the LoRa page's hub."""

import math
import time

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QSizePolicy, QWidget

from quartermaster.skyview import bearing, kilometres

from . import fastpath, planeid, theme, units
from .lorapage import NETWORK_COLORS, RELAYS, display_name, place_of, shape, signal_color
from .skypage import plane_color, plane_path
from .tilemap import TILE, TileMap, mercator

NOW_SECONDS = 60.0           # an aircraft heard in the last minute is around now
# A small antenna can go a minute without a position while the plane is heard all along. It is carried along its
# heading at its speed for all that time: one that stood still and then hopped kilometres looked broken.
PLACED_SECONDS = 120.0       # a position older than this is not drawn, nor a plane carried for longer
FRESH_SECONDS = 15.0         # after this long without one it is drawn fainter: where it is now is an estimate
STILL_SECONDS = 60.0         # the same for one on the ground, or whose speed or heading is not known
GROUND_SECONDS = 15.0        # a plane taxiing is carried no longer than this, as it soon turns
TRAIL_SECONDS = 300.0        # the trail drawn behind each plane
MESH_NOW = 600.0             # a LoRa node heard in the last ten minutes is around now
MESH_FLASH = 4.0             # a node rings for this long after each packet
EDGE_PLANES = 5              # planes off the map shown at its edge, nearest first
EDGE_ROOM = 110              # the least height between the controls for those edge marks
FRAME_MS = 100               # planes glide at ten frames a second while any is on the map
FAINT = 0.55                 # how a plane at an estimated place is drawn
KNOT = 0.514444              # metres per second

# What a bar's tap menu calls each layer.
SKY, MESH = "sky", "mesh"


# The data, once a second
def sky_planes(sky, here, now=None, lookup=None):
    """The aircraft heard in the last minute, nearest first, as dicts the map, the bar and the Aircraft page draw
    from. lookup(hex) gives what the aircraft list says of each (acdb.py), or {}."""
    if lookup is None:
        from .acdb import AIRCRAFT
        lookup = AIRCRAFT.find
    if sky is None:
        return []
    clock = getattr(sky, "mono", None)
    now = now if now is not None else (clock() if callable(clock) else time.monotonic())
    try:
        rows = sky.planes("near", here)
    except Exception:
        return []
    out = []
    for seen, km, angle in rows:
        at = getattr(seen, "pos_time", None)
        last = getattr(seen, "last", None) or at
        if last is None or now - last > NOW_SECONDS:
            continue
        try:
            record = lookup(seen.hex)
        except Exception:
            record = {}
        info = planeid.describe(seen.hex, getattr(seen, "flight", "") or "", getattr(seen, "category", "") or "",
                                getattr(seen, "squawk", "") or "", record)
        placed = seen.lat is not None and seen.lon is not None and at is not None and now - at <= PLACED_SECONDS
        trail, heights, fly = [], [], None
        if placed:
            try:
                points = [pt for pt in sky.track(seen.hex) if now - pt[0] <= TRAIL_SECONDS]
                trail = [(pt[1], pt[2]) for pt in points]
                heights = [pt[3] if len(pt) > 3 else None for pt in points]
                fly = flown(points)
            except Exception:
                trail, heights, fly = [], [], None
        knots, course = velocity({"gs": getattr(seen, "gs", None), "heading": seen.heading, "fly": fly})
        if placed and now - at > STILL_SECONDS and (seen.altitude == "ground" or not knots or course is None):
            placed, trail, heights = False, [], []
        # On the ground (skyfit.py), what it said in the air is not what it does now.
        flying = seen.altitude != "ground"

        def air(name):
            return getattr(seen, name, None) if flying else None
        out.append({"code": seen.hex, "lat": seen.lat if placed else None, "lon": seen.lon if placed else None,
                    "at": at, "heading": seen.heading, "feet": seen.altitude, "gs": getattr(seen, "gs", None),
                    "rate": air("rate"), "km": km, "squawk": getattr(seen, "squawk", "") or "",
                    "info": info, "trail": trail, "heights": heights, "last": last, "first": getattr(seen, "first", None),
                    "rssi": getattr(seen, "rssi", None), "messages": getattr(seen, "messages", None),
                    "category": getattr(seen, "category", "") or "", "ias": air("ias"),
                    "tas": air("tas"), "geo_feet": air("alt_geom"),
                    "track": getattr(seen, "track", None), "mag_heading": air("mag_heading"),
                    "baro_rate": air("baro_rate"), "geom_rate": air("geom_rate"),
                    "baro_feet": getattr(seen, "alt_baro", None), "bearing": angle, "placed": placed, "fly": fly})
        if placed and km is None and here is not None:
            # The engine gives no distance from a position this old: it is from where the plane is by now.
            spot = ahead(out[-1], now)
            out[-1]["km"], out[-1]["bearing"] = kilometres(here, *spot), bearing(here, *spot)
    return out


def mesh_nodes(hub, now=None):
    """The LoRa nodes heard on this run of the app, newest first, with where each is drawn."""
    if hub is None:
        return []
    now = now if now is not None else time.time()
    try:
        rows = hub.rows()
    except Exception:
        return []
    out = []
    for row in rows:
        if not row.get("live") or row.get("last") is None:
            continue
        spot = place_of(row)
        out.append(dict(row, spot=spot, age=max(0.0, now - row["last"])))
    out.sort(key=lambda r: r["age"])
    return out


def velocity(plane):
    """(knots, heading) it flies with, or (None, None): what it says, else what its last positions say."""
    gs, heading = plane.get("gs"), plane.get("heading")
    if gs is not None and heading is not None:
        return gs, heading
    return plane.get("fly") or (None, None)


def flown(points):
    """(knots, heading) from the last two positions far enough apart to tell, or None."""
    if len(points) < 2:
        return None
    last = points[-1]
    for before in reversed(points[:-1]):
        seconds = last[0] - before[0]
        if seconds > PLACED_SECONDS:
            return None
        if seconds >= 3.0:
            north = (last[1] - before[1]) * 111320.0
            east = (last[2] - before[2]) * 111320.0 * math.cos(math.radians(last[1]))
            knots = math.hypot(north, east) / seconds / KNOT
            return (knots, math.degrees(math.atan2(east, north)) % 360) if 30 <= knots <= 750 else None
    return None


def carried_for(plane):
    """How many seconds after its last position a plane is still carried along. One on the ground soon turns."""
    return GROUND_SECONDS if plane.get("feet") == "ground" else PLACED_SECONDS


def estimated(plane, now):
    """Whether where it is drawn is worked out from a position that is no longer fresh."""
    at = plane.get("at")
    return plane.get("lat") is not None and at is not None and now - at > FRESH_SECONDS


def _onward(lat, lon, plane, seconds):
    gs, heading = velocity(plane)
    if not gs or heading is None or seconds <= 0:
        return lat, lon
    metres = gs * KNOT * seconds
    rad = math.radians(heading)
    return (lat + metres * math.cos(rad) / 111320.0,
            lon + metres * math.sin(rad) / (111320.0 * max(0.05, math.cos(math.radians(lat)))))


def ahead(plane, now):
    """Where a plane is now: its last position carried along its heading at its speed since."""
    lat, lon, at = plane["lat"], plane["lon"], plane["at"]
    if lat is None or at is None:
        return lat, lon
    return _onward(lat, lon, plane, min(carried_for(plane), now - at))


EASE_SECONDS = 1.2           # a plane a new position puts elsewhere than carried slides there in this long
FAR_EASE_SECONDS = 3.0       # ... and in this long when it is kilometres off
EASE_METRES = 1000.0         # the slide takes longer from this far on
SNAP_METRES = 40000.0        # ... unless it is this far off: then it is simply drawn there
STALE_DRAWN = 3.0            # ... or it was last drawn longer ago than this


class Glide:
    """Where each plane is drawn, so that it moves like a plane and never hops. Between positions it is carried
    along its track at its speed, from where it has got to: when it says it turned, it turns there. When the next
    position says it is somewhere else, it slides there from where it was drawn, instead of jumping."""

    def __init__(self):
        # code -> (position time, drawn lat, drawn lon, off lat, off lon, eased from, drawn at, carried lat, lon)
        self.state = {}

    def spot(self, plane, now):
        if plane.get("lat") is None:
            return None
        code, at = plane["code"], plane.get("at")
        was = self.state.get(code)
        off_lat = off_lon = 0.0
        since = now
        if was is None or was[0] != at or at is None or now - was[6] > STALE_DRAWN:
            lat, lon = ahead(plane, now)
            # Start from where the plane would be drawn without it, if that was a moment ago (a map just shown again draws each
            # plane where it is).
            if was is not None and now - was[6] <= STALE_DRAWN:
                moved = _onward(was[1], was[2], plane, now - was[6])
                off_lat, off_lon = moved[0] - lat, moved[1] - lon
                if metres_off(off_lat, off_lon, lat) > SNAP_METRES:
                    off_lat = off_lon = 0.0
        else:
            end = at + carried_for(plane)
            lat, lon = _onward(was[7], was[8], plane, min(now, end) - min(was[6], end))
            off_lat, off_lon, since = was[3], was[4], was[5]
        k = max(0.0, 1.0 - (now - since) / ease_for(off_lat, off_lon, lat)) if (off_lat or off_lon) else 0.0
        on = k > 0
        k = k * k * (3 - 2 * k)  # smoothstep: no lurch at either end
        drawn = (lat + off_lat * k, lon + off_lon * k)
        self.state[code] = (at, drawn[0], drawn[1], off_lat if on else 0.0, off_lon if on else 0.0, since, now,
                            lat, lon)
        return drawn

    def easing(self, now):
        """Whether a plane is still sliding to its new position, which needs frames even when none moves."""
        return any((st[3] or st[4]) and now - st[5] < ease_for(st[3], st[4], st[1]) for st in self.state.values())

    def keep(self, codes):
        """Forget the planes no longer drawn."""
        for code in [c for c in self.state if c not in codes]:
            del self.state[code]


def ease_for(off_lat, off_lon, lat):
    """Seconds for a slide: a second or so, longer over kilometres so the eye can follow it."""
    far = metres_off(off_lat, off_lon, lat) / EASE_METRES
    return min(FAR_EASE_SECONDS, EASE_SECONDS * max(1.0, math.sqrt(far)))


def metres_off(dlat, dlon, lat):
    return math.hypot(dlat * 111320.0, dlon * 111320.0 * math.cos(math.radians(lat)))


def feet_words(feet):
    if feet == "ground":
        return "on the ground"
    if feet is None:
        return ""
    return "{:,} ft".format(int(feet))


def draw_military_mark(p, pt, size=7.0):
    """A small star in a ring beside a military plane, so it stands out from the airliners whatever its height."""
    centre = QPointF(pt.x() + 12, pt.y() + 11)
    star = QPainterPath()
    for i in range(10):
        r = size if i % 2 == 0 else size * 0.42
        a = math.radians(-90 + 36 * i)
        point = QPointF(centre.x() + r * math.cos(a), centre.y() + r * math.sin(a))
        if i == 0:
            star.moveTo(point)
        else:
            star.lineTo(point)
    star.closeSubpath()
    p.setPen(QPen(QColor(0, 0, 0, 220), 2.4))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPath(star)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(theme.MILITARY))
    p.drawPath(star)


def plane_lines(plane):
    """Two short lines for a plane's label: who it is, then how it flies."""
    info = plane["info"]
    first = ("★ " if info["military"] else "") + info["name"]
    if info["emergency"]:
        first = "%s  %s" % (plane["squawk"], first)
    who = info["military"] or info["operator"]
    if who:
        first += "  " + who
    second = [w for w in (feet_words(plane["feet"]), "%d kt" % plane["gs"] if plane["gs"] else "", info["what"]) if w]
    return first, "  ·  ".join(second)


# The bar
_bar_plane = []


def bar_plane():
    """The small plane on the aircraft bar, made once."""
    if not _bar_plane:
        _bar_plane.append(plane_path(15))
    return _bar_plane[0]


class FeedBar(QWidget):
    """One radio's bar on the map: an icon, the big counts, and a line of what is newest. Elides, never cuts."""

    clicked = Signal()
    HEIGHT = 32

    def __init__(self, kind, title, parent=None):
        super().__init__(parent)
        self.kind, self.title = kind, title
        self.values = []          # [(number text, word)]
        self.detail = ""
        self.color = theme.TEXT
        self.alarm = False
        self.dimmed = False       # its layer is hidden on the map
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self._fonts()

    def _fonts(self):
        self.f_title = theme.ui_font(7.5, QFont.Weight.Bold)
        self.f_value = theme.ui_font(12, QFont.Weight.Bold)
        self.f_word = theme.ui_font(8.5, QFont.Weight.DemiBold)
        self.f_detail = theme.ui_font(8.5)
        # The bar is painted with every frame of the map under it: what it measures is kept until its words change.
        self.m_title, self.m_value = QFontMetrics(self.f_title), QFontMetrics(self.f_value)
        self.m_word, self.m_detail = QFontMetrics(self.f_word), QFontMetrics(self.f_detail)
        self._measured_for, self._measured = None, None
        self._elided_for, self._elided = None, ""

    def set(self, values, detail="", color=None, alarm=False):
        values = [(str(v), w) for v, w in values]
        color = color or theme.TEXT
        if (values, detail, color, alarm) == (self.values, self.detail, self.color, self.alarm):
            return
        geometry = [len(v) for v, _ in values] != [len(v) for v, _ in self.values] or detail != self.detail
        self.values, self.detail, self.color, self.alarm = values, detail, color, alarm
        self.setToolTip(self._tip())
        if geometry:
            self.updateGeometry()
        self.update()

    def set_dimmed(self, on):
        if on != self.dimmed:
            self.dimmed = on
            self.update()

    def _tip(self):
        counts = "  ·  ".join("%s %s" % (v, w) for v, w in self.values)
        tip = "%s: %s" % (self.title.title(), counts)
        if self.detail:
            tip += "\n" + self.detail
        return tip + "\nTap for what the map shows"

    def _measure(self):
        """(the title's width, each count's width with its word, each number's width alone)."""
        words = (self.title, tuple(self.values))
        if words != self._measured_for:
            numbers = [self.m_value.horizontalAdvance(v) for v, _ in self.values]
            parts = [n + 4 + self.m_word.horizontalAdvance(w) for n, (_, w) in zip(numbers, self.values)]
            self._measured_for, self._measured = words, (self.m_title.horizontalAdvance(self.title), parts, numbers)
        return self._measured

    def _widths(self):
        title, parts, _ = self._measure()
        return title, parts

    KEEP = 2        # counts a squeezed bar always shows; any after them wait for room (all are in its tool tip)

    def _fixed_width(self, keep=None):
        title, parts = self._widths()
        parts = parts if keep is None else parts[:keep]
        return 10 + 22 + 8 + title + 10 + sum(parts) + 17 * max(0, len(parts) - 1) + 12

    def sizeHint(self):
        width = self._fixed_width()
        if self.detail:
            width += 14 + self.m_detail.horizontalAdvance(self.detail)
        return QSize(width, self.HEIGHT)

    def minimumSizeHint(self):
        return QSize(self._fixed_width(self.KEEP), self.HEIGHT)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        edge = QColor(theme.RED) if self.alarm else QColor(theme.GOLD_DIM if self.underMouse() else theme.LINE)
        p.setPen(QPen(edge, 1.6 if self.alarm else 1))
        p.setBrush(theme.qcolor(theme.BG, 226))
        p.drawRoundedRect(box, box.height() / 2, box.height() / 2)
        color = QColor(theme.RED if self.alarm else self.color)
        if self.dimmed:
            color.setAlpha(110)
        # The icon in a ring
        mid = QPointF(10 + 11, box.center().y())
        p.setPen(Qt.PenStyle.NoPen)
        ring = QColor(color)
        ring.setAlpha(46)
        p.setBrush(ring)
        p.drawEllipse(mid, 11, 11)
        p.save()
        p.translate(mid)
        p.setBrush(color if not self.dimmed else Qt.BrushStyle.NoBrush)
        p.setPen(QPen(color, 1.2) if self.dimmed else Qt.PenStyle.NoPen)
        if self.kind == SKY:
            p.rotate(45)
            p.drawPath(bar_plane())
        else:
            p.drawPath(shape("ROUTER", 6.5))
            p.setPen(QPen(color, 1.3))
            p.setBrush(Qt.BrushStyle.NoBrush)
            for r in (9.0,):
                p.drawArc(QRectF(-r, -r, 2 * r, 2 * r), 30 * 16, 120 * 16)
        p.restore()
        x = 10 + 22 + 8
        right = self.width() - 12
        title_w, parts, numbers = self._measure()
        p.setFont(self.f_title)
        p.setPen(color)
        p.drawText(QRectF(x, 0, title_w + 1, self.height()), int(Qt.AlignmentFlag.AlignVCenter), self.title)
        x += title_w + 10
        for i, ((value, word), width, vw) in enumerate(zip(self.values, parts, numbers)):
            if i >= self.KEEP and x + width > right + 1:
                break           # a squeezed bar (beside the others on a small screen): this count waits for room
            if i:
                p.setPen(QPen(QColor(theme.LINE), 1))
                p.drawLine(QPointF(x - 9, box.top() + 9), QPointF(x - 9, box.bottom() - 9))
            p.setFont(self.f_value)
            p.setPen(QColor(theme.TEXT) if not self.dimmed else QColor(theme.MUTED))
            p.drawText(QRectF(x, 0, vw + 1, self.height()), int(Qt.AlignmentFlag.AlignVCenter), value)
            p.setFont(self.f_word)
            p.setPen(QColor(theme.MUTED))
            p.drawText(QRectF(x + vw + 4, 1, width - vw - 3, self.height()), int(Qt.AlignmentFlag.AlignVCenter), word)
            x += width + 17
        if self.detail:
            if self.values:
                x -= 3          # 14 after the last count, not the 17 between counts
            room = right - x
            if room > 24:
                p.setFont(self.f_detail)
                p.setPen(QColor(theme.RED) if self.alarm else QColor(theme.MUTED))
                if (self.detail, int(room)) != self._elided_for:
                    self._elided_for = (self.detail, int(room))
                    self._elided = self.m_detail.elidedText(self.detail, Qt.TextElideMode.ElideRight, int(room))
                text = self._elided
                p.drawText(QRectF(x, 0, room, self.height()), int(Qt.AlignmentFlag.AlignVCenter), text)
        p.end()


class FeedRow(QWidget):
    """The radio line and the bars on one line when they fit, each shrinking to its counts first (the words after
    them end in …), and on more lines when they do not. Never wider than the map."""

    GAP = 6

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.items = []
        policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def add(self, widget):
        widget.setParent(self)
        widget.installEventFilter(self)
        self.items.append(widget)

    def eventFilter(self, watched, event):
        if event.type() in (event.Type.Show, event.Type.Hide, event.Type.LayoutRequest):
            self.updateGeometry()
            self._place()
        return False

    def event(self, event):
        # A child's text or size changed: Qt asks this widget, which has no layout of its own, to lay out again.
        if event.type() == event.Type.LayoutRequest:
            self.updateGeometry()
            self._place()
            return True
        return super().event(event)

    def _shown(self):
        return [w for w in self.items if not w.isHidden()]

    def _lines(self, width):
        """[(widget, x, y, w, h)] for a width."""
        lines, line, used = [], [], 0
        for w in self._shown():
            least = min(width, max(w.minimumSizeHint().width(), 1))
            if line and used + self.GAP + least > width:
                lines.append(line)
                line, used = [], 0
            used += (self.GAP if line else 0) + least
            line.append(w)
        if line:
            lines.append(line)
        out, y = [], 0
        for line in lines:
            least = [min(width, max(w.minimumSizeHint().width(), 1)) for w in line]
            want = [max(a, min(width, w.sizeHint().width())) for a, w in zip(least, line)]
            spare = width - sum(least) - self.GAP * (len(line) - 1)
            room = sum(b - a for a, b in zip(least, want))
            k = 1.0 if room <= spare else (spare / room if room else 0.0)
            x, height = 0, max(w.sizeHint().height() for w in line)
            for w, a, b in zip(line, least, want):
                size = int(a + (b - a) * k)
                out.append((w, x, y, size, w.sizeHint().height()))
                x += size + self.GAP
            y += height + self.GAP
        return out, max(0, y - self.GAP)

    def heightForWidth(self, width):
        return self._lines(max(1, width))[1]

    def hasHeightForWidth(self):
        return True

    def sizeHint(self):
        shown = self._shown()
        width = sum(w.sizeHint().width() for w in shown) + self.GAP * max(0, len(shown) - 1)
        return QSize(width, self.heightForWidth(self.width() or width))

    def minimumSizeHint(self):
        return QSize(0, self.heightForWidth(max(1, self.width())))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place()

    def _place(self):
        for w, x, y, width, height in self._lines(max(1, self.width()))[0]:
            w.setGeometry(x, y, width, height)


# The map
class WardriveMap(TileMap):
    """The Wardrive map, with the planes and the LoRa nodes drawn over the drive."""

    picked = Signal(object)         # ("plane", code), ("node", key) or None

    def __init__(self, parent=None):
        super().__init__(parent)
        self.planes = []
        self.nodes = []
        self.show_planes = True
        self.show_trails = True
        self.by_altitude = False    # planes coloured by height instead of by type (Stick tab)
        self.show_mesh = True
        self.selected = None
        self.safe = None            # QRectF the edge markers keep inside: clear of the buttons and bars
        self.icon = plane_path(24)
        self.edge_icon = plane_path(15)
        self._sky_clock = time.monotonic
        self.flights = Glide()
        self._trails = {}           # plane code: (trail list, its length, Mercator x, y), see _trail_path
        self._flying = QTimer(self)
        self._flying.setInterval(FRAME_MS)
        self._flying.timeout.connect(self._fly)
        self.clicked.connect(self._clicked)

    # What is drawn
    def set_planes(self, planes, clock=None):
        self.planes = planes
        if clock is not None:
            self._sky_clock = clock
        if self.selected and self.selected[0] == "plane" and not any(p["code"] == self.selected[1] for p in planes):
            self.selected = None
            self.picked.emit(None)
        self.flights.keep({p["code"] for p in planes})
        self._fly_or_rest()
        self.update()

    def _fly_or_rest(self):
        """Frames for the planes only while one of them moves and the map is on screen: on any other page the timer
        would wake the app ten times a second to draw nothing."""
        moving = self.isVisible() and self.show_planes and \
            any(p["lat"] is not None and velocity(p)[0] for p in self.planes)
        if moving and not self._flying.isActive():
            self._flying.start()
        elif not moving:
            self._flying.stop()

    def showEvent(self, event):
        super().showEvent(event)
        self._fly_or_rest()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._flying.stop()

    def set_nodes(self, nodes):
        self.nodes = nodes
        if self.selected and self.selected[0] == "node" and not any(n["key"] == self.selected[1] for n in nodes):
            self.selected = None
            self.picked.emit(None)
        self.update()

    def _fly(self):
        if not self.isVisible():
            return
        # Only worth a frame when a plane is on the map now.
        now = self._sky_clock()
        rect = QRectF(self.rect()).adjusted(-40, -40, 40, 40)
        if self.flights.easing(now) or \
                any(p["lat"] is not None and rect.contains(self.to_screen(*ahead(p, now))) for p in self.planes):
            self.update()

    def _trail_path(self, plane, zoom):
        """The plane's trail as a path in world pixels at this zoom (draw it with the painter moved by -_origin()).
        Made once for each new trail (a second's news) with numpy, and only moved with the map on each frame:
        placing its points one by one, some ten frames a second for every plane, cost more than the whole map."""
        trail = plane["trail"]
        held = self._trails.get(plane["code"])
        if held is None or held[0] is not trail or held[1] != len(trail) or held[2] != zoom:
            mx, my = mercator([t[0] for t in trail], [t[1] for t in trail])
            n = TILE * (2 ** zoom)
            held = self._trails[plane["code"]] = (trail, len(trail), zoom, fastpath.path(mx * n, my * n, [0]),
                                                  QPointF(float(mx[-1] * n), float(my[-1] * n)))
            if len(self._trails) > 4 * max(16, len(self.planes)):
                live = {q["code"] for q in self.planes}
                self._trails = {code: v for code, v in self._trails.items() if code in live}
        return held[3], held[4]

    def plane_spot(self, plane, now=None):
        if plane["lat"] is None:
            return None
        return self.flights.spot(plane, self._sky_clock() if now is None else now)

    # Picking
    def pick(self, lat, lon, reach=22):
        at = self.to_screen(lat, lon)
        best, found = reach * reach, None
        now = self._sky_clock()
        if self.show_planes:
            for plane in self.planes:
                spot = self.plane_spot(plane, now)
                if spot is None:
                    continue
                pt = self.to_screen(*spot)
                d = (pt.x() - at.x()) ** 2 + (pt.y() - at.y()) ** 2
                if d <= best:
                    best, found = d, ("plane", plane["code"])
        if self.show_mesh and found is None:
            for node in self.nodes:
                if node["spot"] is None:
                    continue
                pt = self.to_screen(node["spot"][0], node["spot"][1])
                d = (pt.x() - at.x()) ** 2 + (pt.y() - at.y()) ** 2
                if d <= best:
                    best, found = d, ("node", node["key"])
        if found is None and self.pins:
            for pin in self.pins:
                pt = self.to_screen(pin["lat"], pin["lon"])
                pt.setY(pt.y() - 12)            # the pin's head, where a finger lands
                d = (pt.x() - at.x()) ** 2 + (pt.y() - at.y()) ** 2
                if d <= best:
                    best, found = d, ("pin", pin["when"])
        wars = self.wars if self.show_wars else None
        if found is None and wars is not None and wars.tile_at(lat, lon) is not None:
            found = ("wars", (round(lat, 6), round(lon, 6)))
        return found

    def _clicked(self, lat, lon):
        found = self.pick(lat, lon)
        if found != self.selected:
            self.selected = found
            self.wars_pick = self.chosen() if found and found[0] == "wars" else None
            self.pin_pick = found[1] if found and found[0] == "pin" else None
            self.picked.emit(found)
            self.update()

    def chosen(self):
        if self.selected is None:
            return None
        kind, key = self.selected
        if kind == "wars":
            return self.wars.tile_at(*key) if self.wars is not None else None
        if kind == "pin":
            return next((pin for pin in self.pins if pin["when"] == key), None)
        items = self.planes if kind == "plane" else self.nodes
        field = "code" if kind == "plane" else "key"
        return next((item for item in items if item[field] == key), None)

    # Drawing
    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        drawn = []
        if self.show_mesh and self.nodes:
            self._draw_nodes(p, drawn)
        if self.show_planes and self.planes:
            self._draw_planes(p, drawn)
        p.end()

    def _draw_nodes(self, p, drawn):
        chosen = self.selected[1] if self.selected and self.selected[0] == "node" else None
        for node in sorted(self.nodes, key=lambda n: (n["key"] == chosen, -n["age"])):
            spot = node["spot"]
            if spot is None:
                continue
            pt = self.to_screen(spot[0], spot[1])
            if not QRectF(self.rect()).adjusted(-20, -20, 20, 20).contains(pt):
                continue
            color = QColor(NETWORK_COLORS.get(node["network"], theme.TEXT))
            selected = node["key"] == chosen
            size = (8.0 if node["role"] in RELAYS else 6.5) + (2 if selected else 0)
            if node["age"] < MESH_FLASH:
                k = node["age"] / MESH_FLASH
                ring = QColor(color)
                ring.setAlpha(int(170 * (1 - k)))
                p.setPen(QPen(ring, 2))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(pt, size + 5 + 12 * k, size + 5 + 12 * k)
            if node["age"] > MESH_NOW:
                color.setAlpha(130)
            p.save()
            p.translate(pt)
            if spot[2]:
                p.setPen(QPen(QColor(0, 0, 0, 220), 1.5))
                p.setBrush(color)
            else:
                dim = QColor(color)
                dim.setAlpha(70)
                p.setPen(QPen(color, 1.5, Qt.PenStyle.DashLine))
                p.setBrush(dim)
            p.drawPath(shape(node["role"], size))
            if selected:
                p.setPen(QPen(QColor(theme.TEXT), 2))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(QPointF(0, 0), size + 6, size + 6)
            p.restore()
            if selected or self.zoom >= 15:
                text = node["short"] or display_name(node)
                if len(text) > 14:
                    text = text[:13] + "…"
                self._label(p, pt + QPointF(size + 6, 4), [(text, QColor(theme.TEXT), True)], drawn, selected)

    def _draw_planes(self, p, drawn):
        now = self._sky_clock()
        chosen = self.selected[1] if self.selected and self.selected[0] == "plane" else None
        view = QRectF(self.rect())
        off = []
        origin = None
        for plane in sorted(self.planes, key=lambda q: q["code"] == chosen):
            spot = self.plane_spot(plane, now)
            if spot is None:
                continue
            pt = self.to_screen(*spot)
            color = QColor(plane_color(plane["info"], plane["feet"], self.by_altitude))
            selected = plane["code"] == chosen
            if self.show_trails and len(plane["trail"]) > 1:
                path, last = self._trail_path(plane, self.zoom)
                trail = QColor(color)
                trail.setAlpha(170 if selected else 95)
                p.setPen(QPen(trail, 2.6 if selected else 1.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                              Qt.PenJoinStyle.RoundJoin))
                p.setBrush(Qt.BrushStyle.NoBrush)
                if origin is None:
                    origin = self._origin()
                p.translate(-origin[0], -origin[1])
                p.drawPath(path)
                p.translate(origin[0], origin[1])
                p.drawLine(QPointF(last.x() - origin[0], last.y() - origin[1]), pt)     # on to where it is now
            if not view.adjusted(-14, -14, 14, 14).contains(pt):
                off.append((plane, pt, color))
                continue
            if plane["info"]["emergency"]:
                p.setPen(QPen(QColor(theme.RED), 2.2))
                p.setBrush(theme.qcolor(theme.RED, 40))
                p.drawEllipse(pt, 22, 22)
            p.save()
            p.translate(pt)
            p.rotate(plane["heading"] or 0)
            if estimated(plane, now):
                p.setOpacity(FAINT)
            p.setPen(QPen(QColor(0, 0, 0, 230), 1.4))
            p.setBrush(color)
            p.drawPath(self.icon)
            p.restore()
            if plane["info"]["military"]:
                draw_military_mark(p, pt)
            if selected:
                p.setPen(QPen(QColor(theme.TEXT), 2))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(pt, 19, 19)
            first, second = plane_lines(plane)
            self._label(p, pt + QPointF(16, -4), [(first, QColor(theme.TEXT), True), (second, color, False)], drawn,
                        selected)
        self._draw_edges(p, off, chosen)

    def _draw_edges(self, p, off, chosen):
        """Planes beyond the map, at its edge where they are: a small plane pointing its way, its name and how
        far. The nearest few, the chosen one and any in an emergency."""
        if not off:
            return
        if self.safe is None:
            return                  # no room between the controls: the bar names the nearest instead
        safe = self.safe.adjusted(16, 16, -16, -16)
        if safe.width() < 160 or safe.height() < EDGE_ROOM:
            return                  # a short map: the road stays clear, and the bar names the nearest
        off.sort(key=lambda item: (not item[0]["info"]["emergency"], item[0]["code"] != chosen,
                                   item[0]["km"] if item[0]["km"] is not None else 1e9))
        mid = safe.center()
        drawn = []
        if safe.height() < 2 * EDGE_ROOM:
            off = off[:3]           # a smaller map: only the nearest few
        miles = getattr(self, "miles", False)
        for plane, pt, color in off[:EDGE_PLANES]:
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
            p.rotate(-angle + (plane["heading"] or 0))
            p.setPen(QPen(QColor(0, 0, 0, 200), 1))
            p.drawPath(self.edge_icon)
            p.restore()
            far = units.distance(plane["km"] * 1000.0, miles) if plane["km"] is not None else ""
            text = plane["info"]["name"] + ("  " + far if far else "")
            # The words go inwards, so they stay on the map.
            p.setFont(theme.ui_font(8, QFont.Weight.Bold))
            width = p.fontMetrics().horizontalAdvance(text)
            x = at.x() + 17 if at.x() < mid.x() else at.x() - 17 - width
            y = at.y() + 4 if abs(dy * k) < safe.height() / 2 - 2 else (at.y() + 26 if at.y() < mid.y() else
                                                                         at.y() - 20)
            if abs(dy * k) >= safe.height() / 2 - 2:
                x = max(safe.left(), min(safe.right() - width, at.x() - width / 2))
            self._label(p, QPointF(x, y), [(text, QColor(theme.RED) if plane["info"]["emergency"] else
                                            QColor(theme.TEXT), True)], drawn, plane["code"] == chosen, size=8)

    def _label(self, p, at, lines, drawn, force=False, size=8.5):
        """Lines of words with a halo, unless they would cover another label (the chosen one always shows). Each
        label is drawn once into a picture, kept while its words stay the same, and stamped on every frame: drawn
        afresh it was five pieces of text a line, ten times a second, for every plane and node on the map."""
        key = (tuple((t, QColor(c).rgba(), b) for t, c, b in lines), size, theme.NAME, self.devicePixelRatioF())
        held = _LABELS.get(key)
        if held is None:
            held = _LABELS[key] = _label_picture(lines, size, key[3])
            if len(_LABELS) > LABELS_KEPT:
                for old in list(_LABELS)[:LABELS_KEPT // 2]:
                    del _LABELS[old]
        pixmap, width, heights, ascent = held
        box = QRectF(at.x() - 2, at.y() - heights[0] + 2, width + 4, sum(heights))
        if not force and any(box.intersects(other) for other in drawn):
            return
        drawn.append(box)
        p.drawPixmap(QPointF(at.x() - LABEL_PAD, at.y() - LABEL_PAD - ascent), pixmap)


LABEL_PAD = 3           # room around a label's words in its picture, for the halo
LABELS_KEPT = 600       # label pictures kept; the oldest half goes past this
_LABELS = {}


def _label_picture(lines, size, dpr):
    """(picture, width of the words, height of each line, ascent of the first) for a map label: each line with a
    dark halo one pixel round it, as _label drew it straight on the map. The first line's baseline is LABEL_PAD +
    ascent from the picture's top."""
    fonts = [_label_font(size, bold) for _text, _color, bold in lines]
    heights = [m.height() for _f, m in fonts]
    width = max(m.horizontalAdvance(t) for (_f, m), (t, _c, _b) in zip(fonts, lines))
    ascent = max(m.ascent() for _f, m in fonts)
    w = width + 2 * LABEL_PAD + 2
    h = ascent + sum(heights) + 2 * LABEL_PAD
    pixmap = QPixmap(max(1, math.ceil(w * dpr)), max(1, math.ceil(h * dpr)))
    pixmap.setDevicePixelRatio(dpr)
    pixmap.fill(Qt.GlobalColor.transparent)
    q = QPainter(pixmap)
    q.setRenderHint(QPainter.RenderHint.Antialiasing)
    q.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    halo = theme.qcolor(theme.MAP["halo"], 225)
    x, y = float(LABEL_PAD), float(LABEL_PAD + ascent)
    for (text, color, _bold), (font, _m), lh in zip(lines, fonts, heights):
        if not text:
            continue
        q.setFont(font)
        q.setPen(halo)
        for ox, oy in ((1, 1), (-1, 1), (1, -1), (-1, -1)):
            q.drawText(QPointF(x + ox, y + oy), text)
        q.setPen(QColor(color))
        q.drawText(QPointF(x, y), text)
        y += lh - 1
    q.end()
    return pixmap, width, heights, ascent


_LABEL_FONTS = {}


def _label_font(size, bold):
    """The font and its metrics for map labels, made once (per theme font) instead of on every frame."""
    key = (size, bold, theme.NAME)
    found = _LABEL_FONTS.get(key)
    if found is None:
        font = theme.ui_font(size, QFont.Weight.Bold) if bold else theme.ui_font(size - 0.5)
        found = _LABEL_FONTS[key] = (font, QFontMetrics(font))
    return found


# The words on the bars
def sky_bar(planes, logged, state, miles):
    """(values, detail, alarm) for the aircraft bar."""
    values = [("{:,}".format(len(planes)), "now")]
    if logged is not None:
        values.append(("{:,}".format(logged), "logged"))
    alarm = next((p for p in planes if p["info"]["emergency"]), None)
    if alarm is not None:
        info = alarm["info"]
        return values, "Squawk %s %s: %s" % (alarm["squawk"], info["emergency"].lower(), info["name"]), True
    if state:
        return values, state, False
    nearest = next((p for p in planes if p["km"] is not None), None)
    if nearest is None:
        return values, ("Listening" if not planes else "%d heard, no position yet" % len(planes)), False
    info = nearest["info"]
    who = info["military"] or info["operator"] or info["what"]
    bits = [info["name"] + ((" " + who) if who else ""), units.distance(nearest["km"] * 1000.0, miles),
            feet_words(nearest["feet"])]
    return values, "Nearest " + "  ·  ".join(b for b in bits if b), False


def mesh_bar(nodes, status, logged, miles, now=None):
    """(values, detail, alarm) for the LoRa bar."""
    near = [n for n in nodes if n["age"] <= MESH_NOW]
    values = [("{:,}".format(len(near)), "now"), ("{:,}".format(len(nodes)), "nodes")]
    if logged is not None:
        values.append(("{:,}".format(logged), "packets"))
    radios = status.get("radios") or []
    listening = [r for r in radios if r.get("state") == "listening"]
    if not listening:
        radio = radios[0] if radios else {}
        words = {"starting": "connecting", "gone": "unplugged", "failed": "stopped"}.get(radio.get("state"), "")
        return values, "%s %s" % (radio.get("label") or "LoRa radio", words or "connecting"), False
    if not nodes:
        return values, "%s listening" % " + ".join(sorted({r.get("network", "") for r in listening})), False
    last = nodes[0]
    rssi = "%d dBm" % last["rssi"] if last.get("rssi") is not None else ""
    age = "%d s ago" % last["age"] if last["age"] < 120 else "%d min ago" % (last["age"] // 60)
    return values, "Last  %s  ·  %s" % (display_name(last), "  ·  ".join(w for w in (rssi, age) if w)), False


def plane_detail(plane, miles, now=None):
    """Everything about one plane in a few lines: who, what, how it flies, where, and how well it is heard."""
    info = plane["info"]
    who = [info["name"]]
    owner = info["owner"]
    if owner and info["operator"] and owner.lower().startswith(info["operator"].lower()):
        who[0] = "%s  ·  %s" % (info["name"], owner)       # "United Airlines" says it better than "United"
        owner = ""
    for word in (info["military"], "" if len(who[0]) > len(info["name"]) else info["operator"], owner):
        if word and word not in who:
            who.append(word)
    if info["emergency"]:
        who.insert(0, "SQUAWK %s %s" % (plane["squawk"], info["emergency"].upper()))
    what = [info["model"], info["type_code"] if info["type_code"] and info["type_code"] not in info["model"] else "",
            info["kind"] if info["kind"] and info["kind"] != info["model"] else "",
            "built %s" % info["year"] if info["year"] else ""]
    ident = [("reg " + info["registration"]) if info["registration"] else "", "hex " + plane["code"].upper(),
             info["country"]]
    how = [feet_words(plane["feet"]), "%d kt" % plane["gs"] if plane["gs"] else "",
           "%03d°" % plane["heading"] if plane["heading"] is not None else "",
           ("climbing %d ft/min" % plane["rate"] if plane["rate"] and plane["rate"] > 64 else
            "descending %d ft/min" % -plane["rate"] if plane["rate"] and plane["rate"] < -64 else "level"
            if plane["rate"] is not None else "")]
    where = []
    if plane["km"] is not None:
        where.append(units.distance(plane["km"] * 1000.0, miles) + " away")
    elif not plane.get("placed"):
        where.append("no position heard yet")
    if plane["squawk"] and not info["emergency"]:
        where.append("squawk " + plane["squawk"])
    if plane.get("rssi") is not None:
        where.append("%.0f dBFS" % plane["rssi"])
    if plane.get("messages"):
        where.append("{:,} messages".format(plane["messages"]))
    lines = ["  ·  ".join(w for w in part if w) for part in (who, what, ident, how, where)]
    return "\n".join(line for line in lines if line)


def node_detail(node, miles):
    lines = [display_name(node) + "  ·  " + {"meshtastic": "Meshtastic", "meshcore": "MeshCore"}.get(
        node["network"], node["network"]) + ("  ·  " + node["role"].replace("_", " ").title() if node["role"] else "")]
    how = []
    if node.get("rssi") is not None:
        how.append("%d dBm" % node["rssi"])
    if node.get("snr") is not None:
        how.append("SNR %.1f" % node["snr"])
    if node.get("hops") is not None:
        how.append("%d hop%s" % (node["hops"], "" if node["hops"] == 1 else "s"))
    how.append("%d packet%s" % (node["packets"], "" if node["packets"] == 1 else "s"))
    lines.append("  ·  ".join(how))
    spot = node["spot"]
    if spot is not None and not spot[2]:
        lines.append("Drawn where it was heard best: it has not said where it is")
    return "\n".join(lines)


__all__ = ["FeedBar", "FeedRow", "WardriveMap", "sky_planes", "mesh_nodes", "sky_bar", "mesh_bar", "plane_detail",
           "node_detail", "signal_color", "SKY", "MESH"]
