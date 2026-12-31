"""A light slippy map drawn with QPainter: OpenStreetMap tiles, the route driven as a heat line, a density heat map
of what was found, and markers.

No browser engine is needed, so it runs well on small x86 and ARM laptops. Tiles are kept on disk and a tile seen
once works offline afterwards. The tile server can be changed, as the OpenStreetMap tile policy asks heavy users to.
"""

import math
import os
from pathlib import Path
import time

from PySide6.QtCore import QEasingCurve, QEvent, QPointF, QRectF, Qt, QTimer, QUrl, QVariantAnimation, Signal
from PySide6.QtGui import (QBrush, QColor, QEventPoint, QFont, QImage, QInputDevice, QPainter, QPainterPath, QPen,
                           QPolygonF, QRadialGradient)
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkProxyFactory, QNetworkReply, QNetworkRequest
import numpy as np
from PySide6.QtWidgets import (QAbstractButton, QAbstractSlider, QAbstractSpinBox, QApplication, QComboBox,
                               QLineEdit, QWidget)

from . import fastpath, theme, tilecache
from .paths import CACHE as CACHE_ROOT
from .tilecache import TileCache

TILE = 256
MIN_ZOOM, MAX_ZOOM = 2, 19
DEFAULT_SERVER = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
ATTRIBUTION = "© OpenStreetMap contributors"
MILES = False                     # the window keeps this to the app's distance units, for every map's scale bar
USER_AGENT = "QuartermasterDesktop/0.1 (+https://github.com/valleytechsolutions/Quartermaster)"
CACHE = CACHE_ROOT / "tiles"
MEMORY_TILES = 256
MEMORY_BYTES = 0         # additional limit on handhelds
TILE_BATCH_MS = 0        # desktop maps update as soon as a tile arrives
# Where map pictures come from: "auto" (offline region files first, then the tile server), "offline" (never the
# network) or "online". Shared by every map; Settings changes it.
SOURCE = {"mode": os.environ.get("QMDESK_MAP_SOURCE", "auto")}
_renderer = None


def renderer():
    """The one offline tile renderer every map shares."""
    global _renderer
    if _renderer is None:
        from .offline import Library
        from .vector import TileRenderer
        _renderer = TileRenderer(Library())
    return _renderer


_online_renderer = None


def online_renderer():
    """The renderer of the online vector map (OpenFreeMap), with threads of its own; None with no network allowed
    (QMDESK_OFFLINE=1, as in the tests)."""
    global _online_renderer
    if _online_renderer is None and os.environ.get("QMDESK_OFFLINE") != "1":
        from .onlinemap import OnlineLibrary, source
        from .vector import TileRenderer
        online = source()
        online.set_network_enabled(SOURCE["mode"] != "offline")
        _online_renderer = TileRenderer(OnlineLibrary(online))
        online.ready = _online_renderer.ready.emit
    return _online_renderer


def set_source(mode):
    SOURCE["mode"] = mode if mode in ("auto", "offline", "online") else "auto"
    from . import onlinemap
    onlinemap.set_network_enabled(SOURCE["mode"] != "offline" and os.environ.get("QMDESK_OFFLINE") != "1")
HEAT_CELL = 22          # pixels per heat map cell
TAP_SLOP = 12           # a finger may wander this far (pixels) and still be a tap, not a drag
ABSENT_S = 4.0          # how long a tile missing from the disk is taken to be still missing
FAILED_S = 60.0         # a tile that could not be fetched is asked for again after this
SNAP_MS = 170           # after a pinch, the glide to the nearest whole zoom level, where tiles are sharp
DRAG_SLOP = 6           # pixels a mouse press may move and still be a click (touch screens seen as a mouse jitter)
GLIDE_FAR = 400.0       # metres: a fix further than this from the last one jumps there instead of gliding
FRAME_MS = 33
LAYER_MARGIN = 192      # pixels drawn past each edge of a cached layer, so a slow pan reuses it
STILL_S = 0.8           # seconds a map rests after a drag, pinch or zoom before it counts as still (moving())
HEAT_LEVELS = 64        # steps of the heat map's colour, each one a spot drawn once
ROUTE_LEVELS = 48       # colours the heat line is drawn in: runs of one colour go down as one line
# Cold to hot, for the heat line and the heat map.
RAMP = [(0.0, (40, 110, 255)), (0.35, (40, 220, 200)), (0.6, (120, 230, 60)), (0.8, (255, 200, 0)),
        (1.0, (255, 60, 60))]


def ramp(t):
    t = max(0.0, min(1.0, t))
    for (t0, c0), (t1, c1) in zip(RAMP, RAMP[1:]):
        if t <= t1:
            k = (t - t0) / (t1 - t0) if t1 > t0 else 0
            return QColor(*(int((a + (b - a) * k) * theme.HEAT_LEVEL) for a, b in zip(c0, c1)))
    return QColor(*(int(v * theme.HEAT_LEVEL) for v in RAMP[-1][1]))


def mercator(lats, lons):
    """Web Mercator place of many points at once, from 0 to 1 across the world: numpy arrays (x, y)."""
    lat = np.clip(np.asarray(lats, dtype=np.float64), -85.0511, 85.0511)
    s = np.sin(np.radians(lat))
    x = (np.asarray(lons, dtype=np.float64) + 180.0) / 360.0
    y = 0.5 - np.log((1 + s) / (1 - s)) / (4 * math.pi)
    return x, y


def world_px(lat, lon, zoom):
    """Web Mercator pixel position of a point at a zoom level."""
    lat = max(-85.0511, min(85.0511, lat))
    n = TILE * (2 ** zoom)
    x = (lon + 180.0) / 360.0 * n
    s = math.sin(math.radians(lat))
    y = (0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)) * n
    return x, y


def metres_per_world_px(lat, zoom):
    """Metres on the ground in one world pixel at a latitude and zoom."""
    return 2 * math.pi * 6378137 * math.cos(math.radians(max(-85.0, min(85.0, lat)))) / (TILE * 2 ** zoom)


def metres_between(a, b):
    """Distance in metres between two (lat, lon), near enough for a few hundred metres."""
    k = math.cos(math.radians((a[0] + b[0]) / 2))
    return 111320.0 * math.hypot(a[0] - b[0], (a[1] - b[1]) * k)


def latlon(x, y, zoom):
    n = TILE * (2 ** zoom)
    lon = x / n * 360.0 - 180.0
    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / n))))
    return lat, lon


class TileMap(QWidget):
    """Pan with the mouse or a finger, zoom with the wheel, a touchpad pinch or two fingers on a touch screen.
    Follows the GPS until the map is dragged; follow() turns it back on.

    zoom is a whole number at rest. While fingers pinch it is fractional, so the map grows smoothly under them,
    and when they lift it glides to the nearest whole level, where the tiles are sharp."""

    # A map whose pins are not the ones dropped by hand draws them itself, over its own layers, and sets this.
    own_pins = False
    route_on_top = False      # the route over the dots (Analyze), not under them

    followChanged = Signal(bool)
    clicked = Signal(float, float)

    def __init__(self, parent=None, server=None, cache=CACHE, online=True):
        super().__init__(parent)
        self.setMinimumSize(200, 160)
        self.setMouseTracking(True)
        self.server = server or os.environ.get("QMDESK_TILES", DEFAULT_SERVER)
        self.cache = Path(cache)
        self.online = online and os.environ.get("QMDESK_OFFLINE") != "1"
        self.zoom = 16
        self.center = (39.8283, -98.5795)  # until the first fix
        self.following = True
        self.route = []           # [(lat, lon, heat 0..1)]
        self.heat = []            # [(lat, lon, weight)]
        self.markers = []         # [(lat, lon, color, label)]
        self.points = []          # [(lat, lon, color, radius)]: every network and device found
        self.show_points = True
        self.circle = None        # (lat, lon, metres): how sure an estimate is
        # [(points [(lat, lon)], color, dashed[, dots[, arrows]])]: a planned drive, and the like. dots: the points
        # to mark (None: every point of a short line); arrows: chevrons along the line in its direction. Drawn into
        # a cached picture: assign a new list when they change.
        self.overlays = []
        # [{"box": (south, west, north, east), "color", "fill" (alpha), "width", "label"}]: squares of ground, such
        # as the WDGWars squares a plan sweeps. Under the overlays; a new list when they change.
        self.squares = []
        self.position = None      # (lat, lon, heading or None): the latest fix
        self.shown = None         # where the arrow is drawn: the latest fix, or on its way there while gliding
        # Opt-in, for a map you drive with (Wardrive): the arrow glides from fix to fix instead of jumping once a
        # second; the map looks ahead of you (lead, a share of its size); and after you drag it away it follows
        # you again by itself (resume_after seconds).
        self.glide = False
        self.lead = 0.0
        self.resume_after = 0
        self.show_heat = True
        self.wars = None          # a wars.Wars: WDGWars territory and targets, drawn while show_wars is on
        self.show_wars = False
        self.pins = []            # [{"lat", "lon", "when", "name"}]: spots pinned by hand
        self.pin_pick = None      # the "when" of a tapped pin
        self.wars_legend = True   # the key of who holds what, in the map's bottom left corner
        self.wars_pick = None     # a tapped cell, drawn with a bright edge
        self.show_route = True
        self._tiles = TileCache(MEMORY_TILES, MEMORY_BYTES)
        self._pending = set()
        self._failed = {}         # tile: when it could not be fetched
        self._absent = {}           # tile: when it was last found missing on disk
        self._drag = None
        self._wheel = 0             # wheel turn not yet worth a zoom step (touchpads send it in small pieces)
        self._touch = None          # the fingers on a touch screen, while any are down
        self._last_tap = None       # (time, place), for a double tap
        self._vector_shown = False
        self._credit = ""
        self.base = None            # the MapLibre view under the map, when that engine is on (maplibre.py)
        # The heat map, the route and the dots are drawn once into pictures a little bigger than the map, and
        # only drawn again when what they show changes, the zoom changes or the map moves past the margin. While
        # driving the map is drawn 30 times a second, and thousands of dots each time made it stutter.
        self._layers = TileCache(32)      # overlays, including their off-screen margin
        self._projected = TileCache(32)   # coordinate arrays
        self._sprites = TileCache(512)    # reusable dots
        self._idle = QTimer(self)
        self._idle.setSingleShot(True)
        self._idle.timeout.connect(self._release_hidden)
        self._view = None           # (x0, y0, x1, y1): what to draw while a layer is drawn, past the edges
        self.setAttribute(Qt.WidgetAttribute.WA_AcceptTouchEvents)
        self._glide = None          # (from (lat, lon, heading), started, seconds)
        self._last_fix = 0.0
        self._frames = QTimer(self)
        self._frames.setInterval(FRAME_MS)
        self._frames.timeout.connect(self._frame)
        self._resume = QTimer(self)
        self._resume.setSingleShot(True)
        self._resume.timeout.connect(self._come_back)
        self._back = QVariantAnimation(self)    # the slide back onto you when following starts again
        self._back.setDuration(600)
        self._back.setEasingCurve(QEasingCurve.Type.InOutCubic)
        self._back.setStartValue(0.0)
        self._back.setEndValue(1.0)
        self._back_from = None
        self._back.valueChanged.connect(self._sliding_back)
        self._snap = QVariantAnimation(self)
        self._snap.setDuration(SNAP_MS)
        self._snap.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._snap_to = (16, None)  # (zoom, the screen point that stays put)
        self._snap.valueChanged.connect(lambda z: self.set_zoom(float(z), self._snap_to[1]))
        self._snap.finished.connect(lambda: self.set_zoom(*self._snap_to))
        # A touchpad pinch (Wayland, macOS) settles once its fingers lift, or after a moment without news.
        self._gesture_at = None
        self._gesture_end = QTimer(self)
        self._gesture_end.setSingleShot(True)
        self._gesture_end.setInterval(250)
        self._gesture_end.timeout.connect(lambda: self.settle(self._gesture_at))
        # Many tiles may arrive in one frame. Only delay background tile notifications, never a touch or key.
        self._tile_timer = None
        if TILE_BATCH_MS:
            self._tile_timer = QTimer(self)
            self._tile_timer.setInterval(TILE_BATCH_MS)
            self._tile_timer.setSingleShot(True)
            self._tile_timer.timeout.connect(self.update)
        redraw = self._tile_ready if self._tile_timer is not None else self.update
        renderer().ready.connect(redraw)
        if self.online and online_renderer() is not None:
            online_renderer().ready.connect(redraw)
        # Use the proxy the system or the environment sets, as browsers on the same computer do.
        QNetworkProxyFactory.setUseSystemConfiguration(True)
        self._net = QNetworkAccessManager(self) if self.online else None
        if self._net is not None:
            self._net.finished.connect(self._arrived)

    # The picture
    def set_position(self, lat, lon, heading=None, center=True):
        now = time.monotonic()
        was = self._now_shown()
        self.position = (lat, lon, heading)
        gap, self._last_fix = now - self._last_fix, now
        if (self.glide and was is not None and self.isVisible() and
                0.5 < metres_between(was[:2], (lat, lon)) < GLIDE_FAR):
            # Glide over about the time until the next fix, so the arrow moves all the time without lagging.
            self._glide = (was, now, max(0.25, min(1.5, gap)))
            if not self._frames.isActive():
                self._frames.start()
        else:
            self._glide = None
            self.shown = self.position
        if self.following and center and not self._back.state() == QVariantAnimation.State.Running:
            self.center = self._follow_center(self._now_shown())
        self.update()

    def follow(self, on=True):
        """Keep the map on you (on), or leave it where it is. Turned off by dragging the map; with resume_after
        set it comes back by itself a while after the last touch."""
        self._resume.stop()
        self._back.stop()
        self.following = on
        if on and self.position:
            self.center = self._follow_center(self._now_shown())
        self.followChanged.emit(on)
        self.update()

    def user_moved(self):
        """Called whenever the person drags or zooms the map, by mouse, wheel, finger or touchpad. A map that
        keeps fitting itself to what it shows stops doing so here."""

    _moved_at = 0.0             # when the person last moved the map (time.monotonic())

    def _user_moving(self):
        self._moved_at = time.monotonic()
        self.user_moved()

    def moving(self):
        """True while the person moves the map (a drag, a pinch, the wheel), while its zoom glides to a whole level
        or slides back onto you, and for STILL_S after. What the map shows is not worth asking a server about until
        it rests: WDGWars asks once it does, not for every place a pan passes through. Following the GPS is not
        moving it: the map glides with you all the time you drive."""
        touch = self._touch
        if (touch is not None and touch.get("moved")) or (self._drag is not None and self._drag[2]):
            return True
        if self._gesture_end.isActive() or QVariantAnimation.State.Running in (self._snap.state(), self._back.state()):
            return True
        return time.monotonic() - self._moved_at < STILL_S

    def hold(self):
        """You are looking around the map: follow again only after resume_after seconds without a touch."""
        if self.resume_after and not self.following:
            self._resume.start(int(self.resume_after * 1000))

    def resume_in(self):
        """Seconds until the map follows you again by itself, or None."""
        if not self._resume.isActive():
            return None
        return max(0, math.ceil(self._resume.remainingTime() / 1000))

    def _come_back(self):
        if self.following or not self.position:
            return
        if not self.isVisible():
            self.follow(True)
            return
        self.following = True
        self.followChanged.emit(True)
        self._back_from = self.center
        self._back.start()

    def _sliding_back(self, k):
        if self._back_from is None or not self.following:
            return
        to = self._follow_center(self._now_shown())
        a = self._back_from
        self.center = (a[0] + (to[0] - a[0]) * k, a[1] + (to[1] - a[1]) * k)
        self.update()

    def _now_shown(self):
        """Where the arrow is right now: on its way from the last place to the latest fix while gliding."""
        if self._glide is None or self.position is None:
            return self.shown if self.shown is not None else self.position
        start, started, seconds = self._glide
        k = min(1.0, (time.monotonic() - started) / seconds)
        lat, lon, heading = self.position
        h0 = start[2]
        if heading is not None and h0 is not None:
            turn = (heading - h0 + 540.0) % 360.0 - 180.0      # the short way round
            heading = (h0 + turn * k) % 360.0
        return (start[0] + (lat - start[0]) * k, start[1] + (lon - start[1]) * k, heading)

    def now_shown(self):
        return self._now_shown()

    def _frame(self):
        if self._glide is None:
            self._frames.stop()
            return
        self.shown = self._now_shown()
        if time.monotonic() - self._glide[1] >= self._glide[2]:
            self._glide = None
            self.shown = self.position
        if self.following and self._back.state() != QVariantAnimation.State.Running:
            self.center = self._follow_center(self.shown)
        self.update()

    def _follow_center(self, place):
        """The middle of the map while following: you, or a little behind you when lead is set, so more of the
        road ahead is in view."""
        lat, lon = place[0], place[1]
        heading = place[2] if len(place) > 2 else None
        if not self.lead or heading is None:
            return (lat, lon)
        ahead = self.lead * min(self.width(), self.height())
        x, y = world_px(lat, lon, self.zoom)
        return latlon(x + ahead * math.sin(math.radians(heading)), y - ahead * math.cos(math.radians(heading)),
                      self.zoom)

    def set_route(self, points):
        if points is self.route or points == self.route:
            return              # the same line: the picture of it stays
        self.route = points
        self.update()

    def set_heat(self, points):
        if points is self.heat or points == self.heat:
            return
        self.heat = points
        self.update()

    def set_points(self, points):
        if points is self.points:
            return
        self.points = points
        self.update()

    def set_markers(self, markers):
        self.markers = markers
        self.update()

    smooth_zoom = True            # buttons, keys, the wheel and double taps glide to the new level

    def zoom_by(self, step, anchor=None):
        """One or more whole levels in or out. On screen it glides there (a quick wheel spin adds up); a hidden
        map jumps."""
        gliding = self._snap.state() == QVariantAnimation.State.Running
        self._moved_at = time.monotonic()           # buttons and keys zoom by hand too (moving())
        base = self._snap_to[0] if gliding else round(self.zoom)
        new = max(MIN_ZOOM, min(MAX_ZOOM, base + step))
        if not (self.smooth_zoom and self.isVisible()):
            self._stop_snap()
            if new != self.zoom:
                self.set_zoom(new, anchor)
            return
        if new == self.zoom and not gliding:
            return
        self._snap.stop()
        self._snap_to = (new, anchor)
        self._snap.setStartValue(float(self.zoom))
        self._snap.setEndValue(float(new))
        self._snap.start()

    def set_zoom(self, zoom, anchor=None):
        """Zoom to a level, whole or not. The place under anchor (a point on the map) stays where it is, unless
        the map follows the GPS: then it zooms about you."""
        zoom = max(MIN_ZOOM, min(MAX_ZOOM, zoom))
        if not self.following and self._resume.isActive():
            self.hold()
        if anchor is not None and not self.following:
            lat, lon = self.to_latlon(anchor)
            self.zoom = zoom
            px, py = world_px(lat, lon, zoom)
            self.center = latlon(px - (anchor.x() - self.width() / 2), py - (anchor.y() - self.height() / 2), zoom)
        else:
            self.zoom = zoom
            if self.following and self.lead and self.position:
                self.center = self._follow_center(self._now_shown())     # the look-ahead is in pixels
        self.update()

    def settle(self, anchor=None):
        """After a pinch: glide to the nearest whole zoom level."""
        target = int(max(MIN_ZOOM, min(MAX_ZOOM, round(self.zoom))))
        self._snap.stop()
        self._snap_to = (target, anchor)
        if abs(self.zoom - target) < 0.01 or not self.isVisible():
            self.set_zoom(target, anchor)
            return
        self._snap.setStartValue(float(self.zoom))
        self._snap.setEndValue(float(target))
        self._snap.start()

    def _stop_snap(self):
        """A new zoom or drag while the map still glides: finish the glide at once."""
        if self._snap.state() == QVariantAnimation.State.Running:
            self._snap.stop()
            self.set_zoom(*self._snap_to)

    def fit(self, points, margin=60, max_zoom=18):
        """Centre and zoom so that every (lat, lon) is in view. Leaves following as it is."""
        if not points:
            return
        self._stop_snap()
        lats, lons = [p[0] for p in points], [p[1] for p in points]
        self.center = ((min(lats) + max(lats)) / 2, (min(lons) + max(lons)) / 2)
        for zoom in range(max_zoom, MIN_ZOOM - 1, -1):
            x0, y0 = world_px(max(lats), min(lons), zoom)
            x1, y1 = world_px(min(lats), max(lons), zoom)
            if x1 - x0 <= self.width() - 2 * margin and y1 - y0 <= self.height() - 2 * margin:
                break
        self.zoom = zoom
        self.update()

    _centre_at, _centre_px = None, (0.0, 0.0)

    def to_screen(self, lat, lon):
        # A frame asks this once for every node, plane and point of a trail: where the centre lies is worked out
        # once for a centre and a zoom, not each time.
        at = (self.center[0], self.center[1], self.zoom)
        if at != self._centre_at:
            self._centre_at, self._centre_px = at, world_px(at[0], at[1], at[2])
        cx, cy = self._centre_px
        x, y = world_px(lat, lon, self.zoom)
        return QPointF(x - cx + self.width() / 2, y - cy + self.height() / 2)

    def to_latlon(self, point):
        cx, cy = world_px(*self.center, self.zoom)
        return latlon(cx + point.x() - self.width() / 2, cy + point.y() - self.height() / 2, self.zoom)

    def geo_bounds(self):
        """(south, west, north, east) of what the map shows."""
        north, west = self.to_latlon(QPointF(0, 0))
        south, east = self.to_latlon(QPointF(self.width(), self.height()))
        return min(south, north), min(west, east), max(south, north), max(west, east)

    # Tiles
    def _tile_path(self, z, x, y):
        return self.cache / str(z) / str(x) / ("%d.png" % y)

    def _tile(self, z, x, y):
        key = (z, x, y)
        mode = SOURCE["mode"]
        if mode != "online":
            drawn = renderer().get(z, x, y, self._scale())
            if drawn is None:
                return None          # being drawn: a coarser tile stands in meanwhile
            if drawn is not False:
                return drawn
        # Online: OpenFreeMap's vector tiles, drawn here and kept on disk. Raster tiles only where those fail.
        online = online_renderer() if self.online else None
        if online is not None:
            drawn = online.get(z, x, y, self._scale())
            if drawn is None:
                return None
            if drawn is not False:
                return drawn
        image = self._tiles.get(key)
        if image is not None:
            return image
        image = self._disk_tile(key)
        if image is not None:
            return image
        if self._net is not None and mode != "offline" and key not in self._pending and \
                time.monotonic() - self._failed.get(key, -FAILED_S) >= FAILED_S:
            self._pending.add(key)
            url = self.server.format(z=z, x=x, y=y, s="abc"[(x + y) % 3])
            request = QNetworkRequest(QUrl(url))
            request.setHeader(QNetworkRequest.KnownHeaders.UserAgentHeader, USER_AGENT)
            request.setAttribute(QNetworkRequest.Attribute.User, key)
            self._net.get(request)
        return None

    def _disk_tile(self, key):
        """A tile saved on disk, or None. A tile that is not there is looked for again only every ABSENT_S seconds,
        not on every frame: a map with no tiles for where you are would otherwise ask the disk dozens of times a
        frame while it glides."""
        now = time.monotonic()
        looked = self._absent.get(key)
        if looked is not None and now - looked < ABSENT_S:
            return None
        path = self._tile_path(*key)
        image = QImage(str(path)) if path.exists() else None
        if image is None or image.isNull():
            if len(self._absent) > 20000:
                self._absent.clear()
            self._absent[key] = now
            return None
        self._absent.pop(key, None)
        self._keep(key, image)
        return image

    def _scale(self):
        return 2.0 if self.devicePixelRatioF() > 1.2 else 1.0

    def _keep(self, key, image):
        self._tiles.keep(key, image)

    def _tile_ready(self):
        if self._tile_timer is None:
            self.update()
        elif self.isVisible() and not self._tile_timer.isActive():
            # Do not restart the timer on later arrivals. A continuous stream must still paint.
            self._tile_timer.start()

    def _arrived(self, reply):
        key = reply.request().attribute(QNetworkRequest.Attribute.User)
        self._pending.discard(key)
        if reply.error() != QNetworkReply.NetworkError.NoError:
            self._failed[key] = time.monotonic()
            reply.deleteLater()
            return
        data = bytes(reply.readAll())
        reply.deleteLater()
        image = QImage.fromData(data)
        if image.isNull():
            self._failed[key] = time.monotonic()
            return
        try:
            path = self._tile_path(*key)
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".part")
            tmp.write_bytes(data)
            os.replace(tmp, path)
        except OSError:
            pass
        if self.isVisible() or self._idle.isActive():
            self._keep(key, image)
            self._tile_ready()

    # Drawing
    def paintEvent(self, event):
        if (self._tile_timer is not None and self._tile_timer.isActive()
                and event.rect() == self.rect() and event.region().rectCount() == 1):
            self._tile_timer.stop()    # a full redraw from a pan or glide already includes the waiting tiles
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        self._vector_shown = False
        self._credit = ""
        base = self.base
        if base is not None and base.ready:
            # MapLibre draws the streets underneath; everything else is drawn here, as with the built-in engine.
            base.sync()
            self._vector_shown = True
            self._credit = base.credit
        else:
            p.fillRect(self.rect(), QColor(theme.MAP_BG))
            self._draw_tiles(p)
        wars = self.wars if self.show_wars else None
        if wars is not None and (wars.tiles or wars.territory):
            # Each territory and each list of your own cells has an Index with its own serial: drawn again only
            # when one of them is replaced, or your team or the tapped cell changes.
            self._draw_layer(p, "wars", self._draw_wars_tiles, (wars.index().serial, wars.own_index().serial,
                                                                 wars.me.get("team"),
                                                                 id(getattr(self, "wars_pick", None))))
        if self.show_heat and self.heat:
            self._draw_layer(p, "heat", self._draw_heat, (id(self.heat), len(self.heat), theme.HEAT_LEVEL))
        route = self.show_route and len(self.route) >= 2
        if route and not self.route_on_top:
            self._draw_route_layer(p)
        if self.show_points and self.points:
            self._draw_layer(p, "points", self._draw_points, (id(self.points), len(self.points)))
        if route and self.route_on_top:
            self._draw_route_layer(p)
        self._draw_overlays(p)
        self._draw_circle(p)
        self._draw_markers(p)
        if self.pins and not self.own_pins:
            self._draw_pins(p)
        if wars is not None and wars.rabbits:
            self._draw_rabbits(p, wars.rabbits)
        was, self.wars_key_rect = self.wars_key_rect, None
        if wars is not None and self.wars_legend:
            place = self._key_place
            self._draw_wars_legend(p, wars)     # also while the squares load, or why there are none
            now = self.wars_key_rect
            both = [r for r in (was, now) if r is not None]
            if self._key_place != place and both:
                # Moved or cut short to clear a control just shown, or back after one was hidden: Qt repainted only
                # where that control is, so where the key was and is now are painted again too.
                self.update(both[0].united(both[-1]).toAlignedRect().adjusted(-2, -2, 2, 2))
        self._draw_position(p)              # you, over the key: never hidden while driving
        self._draw_overlay(p)
        p.end()

    def _draw_route_layer(self, p):
        self._draw_layer(p, "route", self._draw_route, (id(self.route), len(self.route),
                                                        self.route[-1] if self.route else None,
                                                        theme.HEAT_LEVEL, getattr(self, "trace", None) and
                                                        id(self.trace)))

    def hideEvent(self, event):
        super().hideEvent(event)
        self._idle.start(0 if tilecache.SHARED.pressure else tilecache.IDLE_MS)

    def _release_hidden(self):
        if self.isVisible():
            return
        self._idle.stop()
        # Keep the data, camera and selection. The next paint rebuilds only what it needs.
        for cache in (self._tiles, self._layers, self._projected, self._sprites):
            cache.clear()
        self._absent.clear()
        self._failed.clear()

    def showEvent(self, event):
        self._idle.stop()
        super().showEvent(event)
        if self.base is None and not getattr(self, "_base_tried", False):
            self._base_tried = True
            from . import maplibre
            if maplibre.wanted():
                self.base = maplibre.attach(self)

    def _view_bounds(self, pad=0.0):
        """What a layer draws: the map, and its margin while a cached layer is being drawn."""
        if self._view is not None:
            x0, y0, x1, y1 = self._view
        else:
            x0, y0, x1, y1 = 0.0, 0.0, float(self.width()), float(self.height())
        return x0 - pad, y0 - pad, x1 + pad, y1 + pad

    def _origin(self):
        """The world pixel at the top left of the map, at the zoom it is drawn at."""
        cx, cy = world_px(*self.center, self.zoom)
        return cx - self.width() / 2, cy - self.height() / 2

    def _draw_layer(self, p, name, draw, data_key):
        """Draw one layer from its picture, drawing the picture again only when it must be."""
        w, h = self.width(), self.height()
        if w <= 0 or h <= 0:
            return
        dpr = self.devicePixelRatioF()
        key = (data_key, w, h, dpr, theme.NAME, round(self.zoom, 6) if self.zoom != round(self.zoom) else None)
        left, top = self._origin()
        layer = self._layers.get(name)
        m = LAYER_MARGIN
        if layer is not None and layer["key"][:5] == key[:5]:
            if layer["zoom"] == self.zoom:
                dx, dy = layer["left"] - left, layer["top"] - top
                if abs(dx) <= m and abs(dy) <= m:
                    p.drawImage(QPointF(dx - m, dy - m), layer["image"])
                    return
            elif self.zoom != round(self.zoom) and abs(self.zoom - layer["zoom"]) < 1.5:
                # Fingers pinch: the picture grows or shrinks with the map until they let go, if it still
                # covers the map.
                k = 2 ** (self.zoom - layer["zoom"])
                x = (layer["left"] - m) * k - left
                y = (layer["top"] - m) * k - top
                size = layer["image"].deviceIndependentSize()
                if x <= 0 and y <= 0 and x + size.width() * k >= w and y + size.height() * k >= h:
                    p.save()
                    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                    p.translate(x, y)
                    p.scale(k, k)
                    p.drawImage(QPointF(0, 0), layer["image"])
                    p.restore()
                    return
        image = QImage(int(math.ceil((w + 2 * m) * dpr)), int(math.ceil((h + 2 * m) * dpr)),
                       QImage.Format.Format_ARGB32_Premultiplied)
        image.setDevicePixelRatio(dpr)
        image.fill(Qt.GlobalColor.transparent)
        q = QPainter(image)
        q.setRenderHint(QPainter.RenderHint.Antialiasing)
        q.translate(m, m)
        self._view = (-m, -m, w + m, h + m)
        try:
            draw(q)
        finally:
            self._view = None
            q.end()
        layer = {"key": key, "image": image, "zoom": self.zoom, "left": left, "top": top}
        self._layers.keep(name, layer, image.sizeInBytes())
        p.drawImage(QPointF(-m, -m), image)

    def _project(self, name, items):
        """Mercator places of a list of (lat, lon, ...) items, worked out once per list."""
        cached = self._projected.get(name)
        if cached is not None and cached[0] is items and cached[1] == len(items):
            return cached[2]
        n = len(items)
        lats = np.fromiter((it[0] for it in items), dtype=np.float64, count=n)
        lons = np.fromiter((it[1] for it in items), dtype=np.float64, count=n)
        arrays = mercator(lats, lons)
        self._projected.keep(name, (items, n, arrays), sum(a.nbytes for a in arrays))
        return arrays

    def _screen_xy(self, name, items):
        """Screen x and y of every item, as numpy arrays."""
        mx, my = self._project(name, items)
        n = TILE * (2 ** self.zoom)
        left, top = self._origin()
        return mx * n - left, my * n - top

    def _draw_tiles(self, p, center=None, zoom=None, width=None, height=None):
        """The streets of what the map shows, or of any other place and size. True when every tile was there."""
        # Tiles of the nearest whole level, drawn a little bigger or smaller while a pinch is between levels.
        center, zoom = center or self.center, self.zoom if zoom is None else zoom
        width, height = width or self.width(), height or self.height()
        z = int(max(0, min(MAX_ZOOM, round(zoom))))
        k = 2 ** (zoom - z)
        size = TILE * k
        cx, cy = world_px(*center, zoom)
        left, top = cx - width / 2, cy - height / 2
        full = True
        n = 2 ** z
        x0, y0 = math.floor(left / size), math.floor(top / size)
        x1, y1 = math.floor((left + width) / size), math.floor((top + height) / size)
        whole = abs(k - 1.0) < 1e-9
        for ty in range(y0, y1 + 1):
            if ty < 0 or ty >= n:
                continue
            for tx in range(x0, x1 + 1):
                image = self._tile(z, tx % n, ty)
                if whole:
                    target = QRectF(tx * TILE - left, ty * TILE - top, TILE, TILE)
                else:
                    # Edges on whole pixels, so no hairline shows between scaled tiles.
                    ax, ay = round(tx * size - left), round(ty * size - top)
                    target = QRectF(ax, ay, round((tx + 1) * size - left) - ax, round((ty + 1) * size - top) - ay)
                if image is not None:
                    self._put(p, target, image)
                else:
                    full = False
                    self._draw_parent(p, z, tx % n, ty, target)
        return full

    def _put(self, p, target, image, source=None):
        if source is None:
            p.drawImage(target, image)
        else:
            k = image.width() / TILE
            p.drawImage(target, image, QRectF(source.x() * k, source.y() * k, source.width() * k,
                                              source.height() * k))
        if image.text("vector"):
            self._vector_shown = True
            if image.text("credit"):
                self._credit = image.text("credit")
        else:
            # Darken the light OSM style so it sits in a dark theme, and the heat stands out. Light themes keep it.
            if theme.TILE_SHADE:
                p.fillRect(target, theme.qcolor(theme.MAP_BG, theme.TILE_SHADE))

    def _draw_parent(self, p, zoom, x, y, target):
        """While a tile loads, a stretched piece of a coarser one it is part of, or the four finer ones it is made of
        (zooming out); else a plain grid."""
        for up in range(1, 8):
            z = zoom - up
            if z < 0:
                break
            image = self._in_memory((z, x >> up, y >> up)) or self._disk_tile((z, x >> up, y >> up))
            if image is not None:
                size = TILE / (1 << up)
                sx, sy = (x - ((x >> up) << up)) * size, (y - ((y >> up) << up)) * size
                self._put(p, target, image, QRectF(sx, sy, size, size))
                return
        p.fillRect(target, QColor(theme.MAP_EMPTY))
        p.setPen(QPen(QColor(theme.MAP_GRID), 1))
        p.drawRect(target)
        w, h = target.width() / 2, target.height() / 2
        for i in range(4):
            image = self._in_memory((zoom + 1, 2 * x + i % 2, 2 * y + i // 2))
            if image is not None:
                self._put(p, QRectF(target.x() + w * (i % 2), target.y() + h * (i // 2), w, h), image)

    def _in_memory(self, key):
        """A tile drawn or fetched lately, from whichever source has it."""
        image = renderer().cached(key + (self._scale(),)) if SOURCE["mode"] != "online" else None
        online = online_renderer() if self.online else None
        if image is None and online is not None:
            image = online.cached(key + (self._scale(),))
        return image if image is not None else self._tiles.get(key)

    def _draw_heat(self, p):
        if not self.heat:
            return
        mx, my = self._project("heat", self.heat)
        weights = self._projected.get("heat_w")
        if weights is None or weights[0] is not self.heat or weights[1] != len(self.heat):
            weights = (self.heat, len(self.heat),
                       np.fromiter((it[2] for it in self.heat), dtype=np.float64, count=len(self.heat)))
            self._projected.keep("heat_w", weights, weights[2].nbytes)
        weight = weights[2]
        n = TILE * (2 ** self.zoom)
        left, top = self._origin()
        wx, wy = mx * n, my * n
        x0, y0, x1, y1 = self._view_bounds(HEAT_CELL * 2)
        keep = (wx > left + x0) & (wx < left + x1) & (wy > top + y0) & (wy < top + y1)
        if not keep.any():
            return
        # Cells are fixed to the world, not the screen, so they hold still while the map pans.
        gx = np.floor(wx[keep] / HEAT_CELL).astype(np.int64)
        gy = np.floor(wy[keep] / HEAT_CELL).astype(np.int64)
        cells, where = np.unique(np.stack((gx, gy), axis=1), axis=0, return_inverse=True)
        values = np.bincount(where.ravel(), weights=weight[keep], minlength=len(cells))
        top_value = float(values.max())
        scale = math.log1p(top_value)
        dpr = p.device().devicePixelRatioF() if hasattr(p.device(), "devicePixelRatioF") else 1.0
        half = HEAT_CELL * 1.6
        ts = np.log1p(values) / scale if scale else np.ones(len(values))
        levels = np.clip(np.round(ts * (HEAT_LEVELS - 1)), 0, HEAT_LEVELS - 1).astype(int).tolist()
        for (gx, gy), level in zip(cells.tolist(), levels):
            p.drawImage(QPointF(gx * HEAT_CELL + HEAT_CELL / 2 - left - half,
                                gy * HEAT_CELL + HEAT_CELL / 2 - top - half), self._heat_sprite(level, dpr))

    def _heat_sprite(self, level, scale):
        """One soft heat spot of a level, drawn once: a radial fade of its colour on the cold-to-hot ramp."""
        key = ("heat", level, scale, theme.HEAT_LEVEL)
        image = self._sprites.get(key)
        if image is None:
            t = level / (HEAT_LEVELS - 1)
            radius = HEAT_CELL * 1.6
            size = radius * 2
            image = QImage(int(math.ceil(size * scale)), int(math.ceil(size * scale)),
                           QImage.Format.Format_ARGB32_Premultiplied)
            image.setDevicePixelRatio(scale)
            image.fill(Qt.GlobalColor.transparent)
            q = QPainter(image)
            q.setRenderHint(QPainter.RenderHint.Antialiasing)
            center = QPointF(radius, radius)
            color = ramp(t)
            grad = QRadialGradient(center, radius)
            inner = QColor(color)
            inner.setAlpha(int(70 + 110 * t))
            outer = QColor(color)
            outer.setAlpha(0)
            grad.setColorAt(0.0, inner)
            grad.setColorAt(1.0, outer)
            q.setPen(Qt.PenStyle.NoPen)
            q.setBrush(QBrush(grad))
            q.drawEllipse(center, radius, radius)
            q.end()
            self._sprites.keep(key, image)
        return image

    def _draw_route(self, p):
        if len(self.route) < 2:
            return
        xs, ys = self._screen_xy("route", self.route)
        x0, y0, x1, y1 = self._view_bounds(20)
        inside = (xs > x0) & (xs < x1) & (ys > y0) & (ys < y1)
        # A segment is drawn when either end is in view (or it crosses the view: both ends far apart).
        seg = inside[:-1] | inside[1:] | ((np.abs(np.diff(xs)) + np.abs(np.diff(ys))) > 40)
        if not seg.any():
            return
        heat = np.fromiter((it[2] for it in self.route), dtype=np.float64, count=len(self.route))
        level = np.clip(np.round((heat[:-1] + heat[1:]) / 2 * (ROUTE_LEVELS - 1)), 0, ROUTE_LEVELS - 1).astype(int)
        xs, ys, seg, level = xs.tolist(), ys.tolist(), seg.tolist(), level.tolist()
        # Runs of segments in view, and within them runs of one colour.
        runs, start = [], None
        for i, on in enumerate(seg):
            if on and start is None:
                start = i
            elif not on and start is not None:
                runs.append((start, i))
                start = None
        if start is not None:
            runs.append((start, len(seg)))
        # A dark casing first, so the line reads on any street colour.
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(0, 0, 0, 170), 9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                      Qt.PenJoinStyle.RoundJoin))
        for a, b in runs:
            p.drawPolyline([QPointF(xs[i], ys[i]) for i in range(a, b + 1)])
        pens = {}
        for a, b in runs:
            i = a
            while i < b:
                j = i
                while j + 1 < b and level[j + 1] == level[i]:
                    j += 1
                pen = pens.get(level[i])
                if pen is None:
                    pen = pens[level[i]] = QPen(ramp(level[i] / (ROUTE_LEVELS - 1)), 5, Qt.PenStyle.SolidLine,
                                                Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
                p.setPen(pen)
                p.drawPolyline([QPointF(xs[k], ys[k]) for k in range(i, j + 2)])
                i = j + 1

    def _sprite(self, color, r, scale):
        """One dot with its dark rim, drawn once and stamped wherever a dot of that colour and size goes."""
        if not isinstance(color, QColor):
            color = QColor(color)
        key = (color.rgba(), round(r, 2), scale)
        image = self._sprites.get(key)
        if image is None:
            size = int(math.ceil((r + 1.5) * 2))
            image = QImage(int(math.ceil(size * scale)), int(math.ceil(size * scale)),
                           QImage.Format.Format_ARGB32_Premultiplied)
            image.setDevicePixelRatio(scale)
            image.fill(Qt.GlobalColor.transparent)
            q = QPainter(image)
            q.setRenderHint(QPainter.RenderHint.Antialiasing)
            q.setPen(QPen(QColor(0, 0, 0, 170), 1.2))
            q.setBrush(color)
            q.drawEllipse(QPointF(size / 2, size / 2), r, r)
            q.end()
            self._sprites.keep(key, image)
        return image

    def _draw_points(self, p):
        if not self.points:
            return
        xs, ys = self._screen_xy("points", self.points)
        x0, y0, x1, y1 = self._view_bounds(10)
        keep = np.flatnonzero((xs > x0) & (xs < x1) & (ys > y0) & (ys < y1))
        if not len(keep):
            return
        # Small dots when zoomed out, so a city of networks stays readable; bigger as you zoom in.
        grow = 0.6 if self.zoom <= 13 else (0.85 if self.zoom <= 15 else 1.0)
        # Where dots land on the same pixel, the one drawn last is all that shows: draw only that one.
        px = np.round(xs[keep]).astype(np.int64)
        py = np.round(ys[keep]).astype(np.int64)
        spot = (px - int(x0)) * 1_000_003 + (py - int(y0))
        _, last = np.unique(spot[::-1], return_index=True)
        keep = np.sort(keep[len(keep) - 1 - last])
        scale = p.device().devicePixelRatioF() if hasattr(p.device(), "devicePixelRatioF") else 1.0
        points = self.points
        last, image, half = None, None, 0.0
        for i, x, y in zip(keep.tolist(), xs[keep].tolist(), ys[keep].tolist()):
            item = points[i]
            style = (item[2], item[3])
            if style != last:
                last = style
                image = self._sprite(item[2], item[3] * grow, scale)
                half = image.deviceIndependentSize().width() / 2
            p.drawImage(QPointF(x - half, y - half), image)

    def metres_per_px(self, lat):
        return 156543.03392 * math.cos(math.radians(lat)) / (2 ** self.zoom)

    def _draw_circle(self, p):
        if not self.circle:
            return
        lat, lon, metres = self.circle
        pt = self.to_screen(lat, lon)
        r = metres / self.metres_per_px(lat)
        p.setPen(QPen(theme.qcolor(theme.RED, 200), 2, Qt.PenStyle.DashLine))
        p.setBrush(theme.qcolor(theme.RED, 45))
        p.drawEllipse(pt, r, r)

    def _draw_overlays(self, p):
        if not self.overlays and not self.squares:
            return
        self._draw_layer(p, "overlays", self._paint_overlays,
                         (id(self.overlays), len(self.overlays), id(self.squares), len(self.squares)))

    def _paint_overlays(self, p):
        view = self._view_bounds(30)
        labels = []
        for sq in self.squares:
            s_, w, n, e = sq["box"]
            a, b = self.to_screen(n, w), self.to_screen(s_, e)
            rect = QRectF(a, b).normalized()
            if rect.right() < view[0] or rect.left() > view[2] or rect.bottom() < view[1] or rect.top() > view[3]:
                continue
            color = QColor(sq.get("color") or theme.GOLD)
            fill = QColor(color)
            fill.setAlpha(int(sq.get("fill", 40)))
            p.setBrush(fill)
            p.setPen(QPen(QColor(0, 0, 0, 150), sq.get("width", 2.0) + 2.5))
            p.drawRect(rect)
            p.setPen(QPen(color, sq.get("width", 2.0), Qt.PenStyle.DashLine if sq.get("dashed") else
                          Qt.PenStyle.SolidLine))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(rect)
            text = sq.get("label")
            if text and rect.width() > 46 and rect.height() > 24:
                labels.append((rect, color, text))
        for n, overlay in enumerate(self.overlays):
            points, color, dashed = overlay[:3]
            dots = overlay[3] if len(overlay) > 3 and overlay[3] is not None else (
                points if len(points) <= 80 else ())
            arrows = len(overlay) > 4 and bool(overlay[4])
            if len(points) >= 2:
                self._overlay_line(p, "ov%d" % n, points, QColor(color), dashed, arrows, view)
            if dots:
                p.setPen(QPen(QColor(0, 0, 0, 200), 2))
                p.setBrush(QColor(color))
                for lat, lon in dots:
                    pt = self.to_screen(lat, lon)
                    if view[0] < pt.x() < view[2] and view[1] < pt.y() < view[3]:
                        p.drawEllipse(pt, 5, 5)
        # The squares' labels over the lines: a drive over every street of a square covers most of it.
        for rect, color, text in labels:
            # One line, or a few ("\n"): as many as fit in the square, each cut short to its width.
            p.setFont(theme.ui_font(9 if rect.width() > 90 else 7.5, QFont.Weight.Bold))
            fm = p.fontMetrics()
            room = max(1, int((rect.height() - 14) // fm.height()))
            wide = int(rect.width() - 22)
            lines = [fm.elidedText(t, Qt.TextElideMode.ElideRight, wide) for t in text.split("\n")[:room]]
            box = QRectF(rect.left() + 5, rect.top() + 5, max(fm.horizontalAdvance(t) for t in lines) + 12,
                         fm.height() * len(lines) + 4)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, 175))
            p.drawRoundedRect(box, 6, 6)
            for i, line in enumerate(lines):
                p.setPen(color.lighter(130) if i == 0 else QColor(235, 235, 235))
                p.drawText(QRectF(box.left(), box.top() + 2 + i * fm.height(), box.width(), fm.height()),
                           Qt.AlignmentFlag.AlignCenter, line)

    def _overlay_line(self, p, name, points, color, dashed, arrows, view):
        """A long line (a plan over every street of a few squares runs to thousands of points): only the parts in
        view, with points closer than a pixel and a half merged."""
        xs, ys = self._screen_xy(name, points)
        inside = (xs > view[0]) & (xs < view[2]) & (ys > view[1]) & (ys < view[3])
        seg = inside[:-1] | inside[1:] | ((np.abs(np.diff(xs)) + np.abs(np.diff(ys))) > 40)
        if not seg.any():
            return
        xs, ys, seg = xs.tolist(), ys.tolist(), seg.tolist()
        lines, cur = [], None
        for i, on in enumerate(seg):
            if not on:
                if cur:
                    lines.append(cur)
                cur = None
                continue
            if cur is None:
                cur = [QPointF(xs[i], ys[i])]
            nxt = QPointF(xs[i + 1], ys[i + 1])
            last = cur[-1]
            if abs(nxt.x() - last.x()) + abs(nxt.y() - last.y()) >= 1.5 or i + 1 == len(xs) - 1:
                cur.append(nxt)
        if cur:
            lines.append(cur)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(0, 0, 0, 160), 7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                      Qt.PenJoinStyle.RoundJoin))
        for line in lines:
            p.drawPolyline(line)
        p.setPen(QPen(color, 4, Qt.PenStyle.DashLine if dashed else Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                      Qt.PenJoinStyle.RoundJoin))
        for line in lines:
            p.drawPolyline(line)
        if not arrows or self.zoom < 15:      # further out the streets are too close for arrows to help
            return
        # Chevrons every so often along the line, pointing the way it is driven.
        p.setPen(QPen(QColor(0, 0, 0, 200), 1.2))
        p.setBrush(color.lighter(135))
        gap = 0.0
        for line in lines:
            for a, b in zip(line, line[1:]):
                dx, dy = b.x() - a.x(), b.y() - a.y()
                length = math.hypot(dx, dy)
                if length <= 0:
                    continue
                at = 90.0 - gap
                while at <= length:
                    k = at / length
                    c = QPointF(a.x() + dx * k, a.y() + dy * k)
                    ux, uy = dx / length, dy / length
                    head = QPolygonF([QPointF(c.x() + ux * 6, c.y() + uy * 6),
                                      QPointF(c.x() - ux * 4 - uy * 5, c.y() - uy * 4 + ux * 5),
                                      QPointF(c.x() - ux * 4 + uy * 5, c.y() - uy * 4 - ux * 5)])
                    p.drawPolygon(head)
                    at += 90.0
                gap = (gap + length) % 90.0

    def _wars_path(self, tile, view):
        """A tile's outline on screen, or None when it is out of view: looked at before the outline is made."""
        x0, y0, x1, y1 = view
        box, ring = tile.get("box"), tile.get("ring")
        if box:
            s, w, n, e = box
        elif ring and len(ring) >= 3:
            lats, lons = [c[0] for c in ring], [c[1] for c in ring]
            s, w, n, e = min(lats), min(lons), max(lats), max(lons)
        else:
            return None
        a, b = self.to_screen(n, w), self.to_screen(s, e)
        if b.x() < x0 or a.x() > x1 or b.y() < y0 or a.y() > y1:
            return None
        if box:
            corners = [a, QPointF(b.x(), a.y()), b, QPointF(a.x(), b.y())]
        else:
            corners = [self.to_screen(c[0], c[1]) for c in ring]
        path = QPainterPath(corners[0])
        for c in corners[1:]:
            path.lineTo(c)
        path.closeSubpath()
        return path

    def _draw_wars_tiles(self, p):
        """WDGWars: every team's cells in its own colour (as on the portal), then your own cells that are wearing
        off, edged amber (critical) or red (vulnerable) with a hatch, so ground about to be lost stands out.
        Tens of thousands of cells can be kept: only those in view are looked at, and the grid cells are laid down
        a band of rows at a time (_wars_cells), not one by one."""
        from .wars import team_color
        wars = self.wars
        index = wars.index()
        view = self._view_bounds()
        mine = wars.me.get("team")
        small = self.zoom < 13           # cells only a few pixels wide: fill, no edges
        colors = [QColor(team_color(team, mine, color)) for team, color in index.styles]
        if len(index.cells):
            self._wars_cells(p, index, colors, small)
        if index.others:
            # Team outlines (zoomed far out) and boxes off the grid: few, each drawn as before once it is in view.
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            for pos in index.others:
                path = self._wars_path(index.tiles[pos], view)
                if path is None:
                    continue
                color = colors[int(index.style[pos])]
                share = float(index.share[pos])
                fill = QColor(color)
                fill.setAlpha(int((95 if small else 72) * share))
                p.setBrush(fill)
                if small:
                    p.setPen(Qt.PenStyle.NoPen)
                else:
                    edge = QColor(color)
                    edge.setAlpha(int(190 * share))
                    p.setPen(QPen(edge, 1.2))
                p.drawPath(path)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        own = bool(wars.territory)
        for tile in wars.tiles:
            path = self._wars_path(tile, view)
            if path is None:
                continue
            state = tile.get("state") or ""
            team = QColor(team_color(tile.get("team", ""), mine, tile.get("color", "")))
            warn = {"critical": QColor(theme.AMBER), "vulnerable": QColor(theme.RED)}.get(state)
            edge = QColor(warn or team)
            if not own:                  # no territory feed: these are the only cells, fill them
                fill = QColor(team)
                strength = tile.get("strength")
                fill.setAlpha(int(70 * (1.0 if strength is None else 0.35 + 0.65 * strength)))
                p.setBrush(fill)
                p.setPen(Qt.PenStyle.NoPen)
                p.drawPath(path)
            if warn is not None:
                hatch = QColor(warn)
                hatch.setAlpha(110)
                p.setBrush(QBrush(hatch, Qt.BrushStyle.BDiagPattern))
                p.setPen(Qt.PenStyle.NoPen)
                p.drawPath(path)
            edge.setAlpha(230)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(edge, 2.2 if warn is not None else 1.5,
                          Qt.PenStyle.SolidLine if warn is not None else Qt.PenStyle.DashLine))
            p.drawPath(path)
        pick = getattr(self, "wars_pick", None)
        if pick is not None:
            path = self._wars_path(pick, view)
            if path is not None:
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(QColor(0, 0, 0, 200), 5))
                p.drawPath(path)
                p.setPen(QPen(QColor(theme.TEXT), 2.5))
                p.drawPath(path)

    def _wars_cells(self, p, index, colors, small):
        """The territory's grid cells in view, laid down in a few calls however many there are (drawn one by one they
        took a third of a second). They go into a small picture, one pixel a cell (a block of cells far out, where a
        cell is under a pixel), whose columns and rows are put on whole device pixels here, each one rounded from
        where its cells truly are: the picture is widened to the pixels each column covers and drawn a row at a time,
        so Qt only ever repeats one row of pixels downwards. (Left to stretch a picture across, Qt slides its columns
        sideways, by several pixels across a wide or high-resolution map: it steps through the picture in
        1/65536ths of a pixel, cut short.) Axis-aligned and on whole pixels, nothing needs smoothing: no seams between
        cells and no cell laid twice. Zoomed in (13 and closer) each cell is edged too, on the same pixels."""
        x0, y0, x1, y1 = self._view_bounds()
        zoom = self.zoom
        n = TILE * 2 ** zoom
        left, top = self._origin()
        glat, glng = index.glat, index.glng
        north, west = latlon(left + x0, top + y0, zoom)
        south, east = latlon(left + x1, top + y1, zoom)
        rows, cols = index.row, index.col
        sel = np.flatnonzero((rows >= math.floor(south / glat) - 1) & (rows <= math.floor(north / glat))
                             & (cols >= math.floor(west / glng) - 1) & (cols <= math.floor(east / glng)))
        if not len(sel):
            return
        # From the layer's coordinates to its device pixels (its margin, and the screen's scale), and back.
        t = p.deviceTransform()
        sx, sy, dx, dy = t.m11(), t.m22(), t.dx(), t.dy()
        cell = n * min(glat, glng) / 360.0 * min(sx, sy)      # device pixels across a cell, at the least
        k = 1 if cell >= 1.0 else int(math.ceil(1.0 / cell))
        rr, cc = rows[sel], cols[sel]
        r_lo, c_lo = int(rr.min()) // k * k, int(cc.min()) // k * k      # blocks keep their cells as the map pans
        br, bc = (rr - r_lo) // k, (cc - c_lo) // k
        h, w = int(br.max()) + 1, int(bc.max()) + 1
        iy, ix = h - 1 - br, bc                         # north at the top
        # Where each column and row of the picture begins on the layer, to the device pixel. Cells reaching past the
        # layer are cut a few pixels beyond it.
        lng = (c_lo + np.arange(w + 1) * k) * glng
        _mx, my = mercator((r_lo + (h - np.arange(h + 1)) * k) * glat, np.zeros(h + 1))
        X = np.clip(np.rint(((lng + 180.0) / 360.0 * n - left) * sx + dx),
                    math.floor(x0 * sx + dx) - 8, math.ceil(x1 * sx + dx) + 8)
        Y = np.clip(np.rint((my * n - top) * sy + dy), math.floor(y0 * sy + dy) - 8, math.ceil(y1 * sy + dy) + 8)
        # Each cell's colour, premultiplied as Qt keeps it: the team's colour at the fill's strength.
        base = 95 if small else 72
        rgb = np.array([[c.red(), c.green(), c.blue()] for c in colors], dtype=np.int64).reshape(-1, 3)
        style, share = index.cell_style[sel], index.cell_share[sel]
        alpha = np.full(len(sel), base, dtype=np.int64) if (share == 1).all() else (base * share).astype(np.int64)
        tint = (rgb[style] * alpha[:, None] + 127) // 255
        at = iy * w + ix
        grid = np.zeros(h * w, dtype=np.uint32)
        if k == 1:
            # A pixel a cell, never two to one: the Index keeps one cell a square.
            grid[at] = ((alpha << 24) | (tint[:, 0] << 16) | (tint[:, 1] << 8) | tint[:, 2]).astype(np.uint32)
        else:
            # A block's colour is made from all its cells, as they blended when drawn one by one: as strong as the
            # share of it held, and the teams' colours mixed by how many cells each holds.
            for shift, value in ((24, alpha), (16, tint[:, 0]), (8, tint[:, 1]), (0, tint[:, 2])):
                part = np.bincount(at, weights=value, minlength=h * w) / float(k * k)
                grid |= np.rint(part).astype(np.uint32) << np.uint32(shift)
        grid = grid.reshape(h, w)
        across = int(X[-1] - X[0])
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        if across > 0:
            wide = np.ascontiguousarray(np.repeat(grid, np.diff(X).astype(np.intp), axis=1))
            image = QImage(wide.data, across, h, across * 4, QImage.Format.Format_ARGB32_Premultiplied)
            held = np.zeros(h, dtype=bool)
            held[iy] = True
            xl, wl = (X[0] - dx) / sx, across / sx
            for i in np.flatnonzero(held & (Y[1:] > Y[:-1])).tolist():
                p.drawImage(QRectF(xl, (Y[i] - dy) / sy, wl, (Y[i + 1] - Y[i]) / sy), image,
                            QRectF(0, i, across, 1))
            del image                                   # it reads wide's pixels: gone before they are
        if not small and k == 1:
            self._wars_edges(p, (h, w), iy, ix, style, share, colors, X, Y, (sx, sy, dx, dy))
        p.restore()

    def _wars_edges(self, p, shape, iy, ix, style, share, colors, X, Y, transform):
        """Each cell's sides in its team's colour, on the very pixels where the fills change: a side is the band of
        device pixels either side of that line, as wide as the 1.2 pixel pen cells were always edged with, so a fill
        never shows past its edge. A side two cells share is drawn once (the top and left of every cell, its right and
        bottom where it has no neighbour), and sides along a line meet without overlapping.
        They are rectangles, which Qt fills a row of pixels at a time, unsmoothed: a line that thick goes through
        Qt's stroker, and a rectangle over 95 pixels tall is shared out to Qt's threads, both far slower here, so a
        tall side is drawn in pieces."""
        h, w = shape
        sx, sy, dx, dy = transform
        occupied = np.zeros((h + 1, w + 1), dtype=bool)
        occupied[iy, ix] = True
        right, below = occupied[iy, ix + 1], occupied[iy + 1, ix]
        e = max(1, round(0.6 * min(sx, sy)))            # half a side, in device pixels
        xl, xr, yt, yb = X[ix], X[ix + 1], Y[iy], Y[iy + 1]
        # Along (the top, and the bottom where open): over the corners, short of where the next cell's own side
        # along the same line begins. Across (the left, and the right where open): between them.
        low, side = ~below, ~right
        top_end = np.where(right, xr - e, xr + e)
        low_end = np.where(right & ~occupied[iy + 1, ix + 1], xr - e, xr + e)
        x_0 = np.concatenate([xl - e, xl[low] - e, xl - e, xr[side] - e])
        x_1 = np.concatenate([top_end, low_end[low], xl + e, xr[side] + e])
        y_0 = np.concatenate([yt - e, yb[low] - e, yt + e, yt[side] + e])
        y_1 = np.concatenate([yt + e, yb[low] + e, yb - e, yb[side] - e])
        kind = style.astype(np.int64) * 256 + (190 * share).astype(np.int64)    # colour, and how strongly
        kind = np.concatenate([kind, kind[low], kind, kind[side]])
        keep = (x_1 > x_0) & (y_1 > y_0)
        x_0, x_1, y_0, y_1, kind = x_0[keep], x_1[keep], y_0[keep], y_1[keep], kind[keep]
        # Pieces of no more than 64 rows.
        pieces = np.ceil((y_1 - y_0) / 64.0).astype(np.intp)
        if (pieces > 1).any():
            first = np.repeat(np.cumsum(pieces) - pieces, pieces)
            nth = np.arange(int(pieces.sum())) - first
            x_0, x_1, kind = np.repeat(x_0, pieces), np.repeat(x_1, pieces), np.repeat(kind, pieces)
            start = np.repeat(y_0, pieces) + 64.0 * nth
            y_1 = np.minimum(start + 64.0, np.repeat(y_1, pieces))
            y_0 = start
        order = np.argsort(kind, kind="stable")
        x_0, x_1, y_0, y_1, kind = x_0[order], x_1[order], y_0[order], y_1[order], kind[order]
        cuts = (np.flatnonzero(np.diff(kind)) + 1).tolist()
        p.setPen(Qt.PenStyle.NoPen)
        for a, b in zip([0] + cuts, cuts + [len(kind)]):
            s, strength = divmod(int(kind[a]), 256)
            edge = QColor(colors[s])
            edge.setAlpha(strength)
            p.setBrush(edge)
            p.drawRects(fastpath.rects((x_0[a:b] - dx) / sx, (y_0[a:b] - dy) / sy, (x_1[a:b] - dx) / sx,
                                       (y_1[a:b] - dy) / sy))

    def _wars_rows(self, wars, bounds):
        """The key's rows, and when the squares on screen were last heard of: counted again only when they can have
        changed (another territory or list of your own cells, your team, the theme, or an edge of the map reaching
        another row or column of squares or another outline). A still frame costs nothing, a moving one about a
        millisecond."""
        index, own = wars.index(), wars.own_index()
        key = (index.serial, own.serial, wars.me.get("team"), theme.NAME, index.view_key(bounds),
               own.view_key(bounds))
        held = self._wars_key
        if held is None or held[0] != key:
            held = self._wars_key = (key, wars.legend(bounds), index.latest(bounds))
        return held[1], held[2]

    _wars_key = None
    wars_key_rect = None          # where the key was drawn last (None: it was not)

    def _draw_wars_legend(self, p, wars):
        """Which colour is which team, and how many cells each holds on screen: the key to the territory. It says too
        when the squares are loading, being updated, how old they are, or why there are none (Wars.key_words)."""
        bounds = self.geo_bounds()
        rows, seen = self._wars_rows(wars, bounds)
        note, warn = wars.key_words(not rows, bounds, seen)
        if not rows and not note:
            return
        font = theme.ui_font(8, QFont.Weight.DemiBold)
        p.setFont(font)
        fm = p.fontMetrics()
        mine = wars.me.get("team")
        room = self.width() - 16 - 360              # beside the map credit and the scale in the other corner
        lift = 0
        if room < 320:                              # a narrow map: the key goes full width, over the credit
            room, lift = self.width() - 24, 24      # the key may run 8 px past its room
        chips = []
        for team, color, count in rows:
            text = "%s %d" % (team if len(team) <= 16 else team[:15] + "…", count)
            if team == mine:
                text = "★ " + text
            chips.append((text, color, fm.horizontalAdvance(text) + 24))
        h = fm.height() + 8
        x, y = 8.0, self.height() - h - 8 - self.legend_lift - lift
        shown, more, more_w, note, note_w, width = self._key_fit(fm, chips, note, room)
        top = self._key_top(QRectF(x - 2, y - 2, width, h + 4))
        self._key_place = None if top == y - 2 else top
        if top is None:
            # No room clear of the controls above it either (a short map): it keeps its row and ends before the
            # first of them, with fewer teams and its words cut short. With no room even for that, it waits for
            # them to go (the Follow me pill goes by itself).
            room = min(room, self._key_room(QRectF(x - 2, y - 2, width, h + 4)) - 8)
            shown, more, more_w, note, note_w, width = self._key_fit(fm, chips, note, room, squeeze=True)
            self._key_place = ("short", room)
            if width > room + 8:
                return
            top = y - 2
        y = top + 2
        self.wars_key_rect = QRectF(x - 2, y - 2, width, h + 4)
        p.setPen(QPen(theme.qcolor(theme.LINE, 200), 1))
        p.setBrush(theme.qcolor(theme.BG, 215))
        p.drawRoundedRect(self.wars_key_rect, 8, 8)
        for text, color, w in shown:
            sw = QRectF(x + 6, y + h / 2 - 5, 10, 10)
            fill = QColor(color)
            fill.setAlpha(200)
            p.setBrush(fill)
            p.setPen(QPen(QColor(color), 1))
            p.drawRoundedRect(sw, 2, 2)
            p.setPen(QColor(theme.TEXT))
            p.drawText(QRectF(x + 20, y, w - 20, h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)
            x += w + 4
        if more:
            p.setPen(QColor(theme.MUTED))
            p.drawText(QRectF(x + 2, y, more_w, h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                       "+%d" % more)
            x += more_w
        if note:
            p.setPen(QColor(theme.AMBER if warn else theme.MUTED))
            p.drawText(QRectF(x + (6 if chips else 4), y, note_w, h),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, note)

    legend_lift = 0               # pages move the key up when something else sits in the bottom corner
    _key_place = None             # what moved the key last time it was laid out (None: nothing did)

    @staticmethod
    def _key_fit(fm, chips, note, room, squeeze=False):
        """What of the key fits in room px: (chips shown, how many not, the room "+N" takes, the note, the room it
        takes, the key's width, at most room + 8). As many chips as fit on one line, then "+N", then the note: the
        note always shows, the chips make room for it. Squeezed (beside a control on a short map), the note is cut
        short with "…" to make room for the first chip, or to fit at all; with no room for a team, or for a few
        words when no team is on screen, the key is wider than that."""
        note_w = fm.horizontalAdvance(note) + (16 if chips else 12) if note else 0
        shown, used = [], 0
        for i, chip in enumerate(chips):
            plus = 0 if i == len(chips) - 1 else fm.horizontalAdvance("+%d" % (len(chips) - i - 1)) + 14
            if shown and used + chip[2] + plus + note_w > room or squeeze and chip[2] + plus > room:
                break
            shown.append(chip)
            used += chip[2] + 4
        more = len(chips) - len(shown)
        more_w = fm.horizontalAdvance("+%d" % more) + 14 if more else 0
        if squeeze and note and used + more_w + note_w > room + 4:
            pad = 16 if chips else 12
            note = fm.elidedText(note, Qt.TextElideMode.ElideRight, int(room + 4 - used - more_w - pad))
            if len(note) < 5:               # a letter or three and "…" say nothing ("Load…" still does)
                note = ""
            note_w = fm.horizontalAdvance(note) + pad if note else 0
        if squeeze and not (shown if chips else note):
            return [], len(chips), 0, "", 0, room + 9
        return shown, more, more_w, note, note_w, used + more_w + note_w + 4

    def _controls(self):
        """Where the controls lying on the map are (the Wardrive page's Follow me and Guide me pills, its readout,
        zoom buttons and the rest), with a little room around each."""
        return [QRectF(c.geometry()).adjusted(-2, -2, 2, 2) for c in self.children()
                if isinstance(c, QWidget) and not c.isWindow() and c.isVisibleTo(self)]

    def _key_top(self, rect):
        """Where the top of the key goes: where it was laid out (rect), or, when it would cover a control on the map,
        just above it. None: there is no room clear of them all on the map."""
        controls = self._controls()
        top = rect.top()
        while True:
            hit = [c.top() for c in controls if c.intersects(rect.translated(0, top - rect.top()))]
            if not hit:
                return top
            top = min(hit) - rect.height()
            if top < 0:
                return None

    def _key_room(self, rect):
        """How wide the key can be in its row (rect) before the first control in it."""
        row = QRectF(rect.left(), rect.top(), self.width() - rect.left(), rect.height())
        return min([c.left() for c in self._controls() if c.intersects(row)] + [self.width()]) - rect.left()

    def _draw_rabbits(self, p, rabbits):
        """WDGWars White Rabbit targets: a ring and a dot, named when the map is close in."""
        ring = QColor(theme.TEXT)
        shade = QColor(0, 0, 0, 170)
        font = theme.ui_font(8, QFont.Weight.DemiBold)
        w, h = self.width(), self.height()
        for r in rabbits:
            pt = self.to_screen(r["lat"], r["lon"])
            if pt.x() < -20 or pt.y() < -20 or pt.x() > w + 20 or pt.y() > h + 20:
                continue
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(shade, 4))
            p.drawEllipse(pt, 9, 9)
            p.setPen(QPen(ring, 2))
            p.drawEllipse(pt, 9, 9)
            p.setPen(QPen(shade, 1))
            p.setBrush(ring)
            p.drawEllipse(pt, 3, 3)
            if self.zoom >= 14:
                p.setFont(font)
                p.setPen(shade)
                p.drawText(pt + QPointF(13, 5), r.get("name", ""))
                p.setPen(ring)
                p.drawText(pt + QPointF(12, 4), r.get("name", ""))

    def _draw_pins(self, p):
        """Pins dropped by hand: a map pin with its point on the spot, named when the map is close in."""
        w, h = self.width(), self.height()
        color = QColor(theme.PINK)
        font = theme.ui_font(8, QFont.Weight.DemiBold)
        for pin in self.pins:
            pt = self.to_screen(pin["lat"], pin["lon"])
            if pt.x() < -20 or pt.y() < -30 or pt.x() > w + 20 or pt.y() > h + 10:
                continue
            chosen = pin["when"] == self.pin_pick
            r = 7.5 if chosen else 6.0
            head = QPointF(pt.x(), pt.y() - r * 2.2)
            path = QPainterPath(pt)
            path.lineTo(head.x() - r * 0.9, head.y() + r * 0.6)
            path.arcTo(QRectF(head.x() - r, head.y() - r, 2 * r, 2 * r), 210, -240)
            path.closeSubpath()
            p.setPen(QPen(QColor(0, 0, 0, 200), 2.5 if chosen else 1.5))
            p.setBrush(color)
            p.drawPath(path)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(theme.BG))
            p.drawEllipse(head, r * 0.38, r * 0.38)
            if chosen or (pin.get("name") and self.zoom >= 15):
                from .pins import Pins
                text = Pins.label(pin)
                p.setFont(font)
                p.setPen(QColor(0, 0, 0, 170))
                p.drawText(head + QPointF(r + 5, 5), text)
                p.setPen(QColor(theme.TEXT))
                p.drawText(head + QPointF(r + 4, 4), text)

    def _draw_markers(self, p):
        for lat, lon, color, _label in self.markers:
            pt = self.to_screen(lat, lon)
            p.setPen(QPen(QColor(0, 0, 0, 200), 2))
            p.setBrush(QColor(color))
            p.drawEllipse(pt, 5, 5)

    def _draw_position(self, p):
        if not self.position:
            return
        lat, lon, heading = self.shown or self.position
        pt = self.to_screen(lat, lon)
        halo = QRadialGradient(pt, 26)
        halo.setColorAt(0, theme.qcolor(theme.GOLD, 110))
        halo.setColorAt(1, theme.qcolor(theme.GOLD, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(halo))
        p.drawEllipse(pt, 26, 26)
        if heading is not None:
            p.save()
            p.translate(pt)
            p.rotate(heading)
            arrow = QPainterPath(QPointF(0, -14))
            arrow.lineTo(9, 9)
            arrow.lineTo(0, 4)
            arrow.lineTo(-9, 9)
            arrow.closeSubpath()
            p.setPen(QPen(QColor(theme.MARK_EDGE), 2))
            p.setBrush(QColor(theme.GOLD))
            p.drawPath(arrow)
            p.restore()
        else:
            p.setPen(QPen(QColor(theme.MARK_EDGE), 3))
            p.setBrush(QColor(theme.GOLD))
            p.drawEllipse(pt, 8, 8)

    def credit_words(self):
        return ATTRIBUTION + ((" · " + self._credit if self._credit else " · Protomaps")
                              if self._vector_shown else "")

    def _draw_overlay(self, p):
        p.setFont(theme.ui_font(8))
        text = self.credit_words()
        rect = p.fontMetrics().boundingRect(text)
        box = QRectF(self.width() - rect.width() - 14, self.height() - rect.height() - 8, rect.width() + 10,
                     rect.height() + 4)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.qcolor(theme.BG, 170))
        p.drawRoundedRect(box, 4, 4)
        p.setPen(QColor(theme.MUTED))
        p.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
        if self.show_scale:
            self._draw_scale(p, box)

    show_scale = True             # a scale bar beside the map credit
    miles = None                  # the scale bar in feet and miles; None: as the app is set (MILES)

    def scale(self, most=96):
        """(pixels, words) for the longest round distance that fits in most pixels at the centre of the map."""
        lat = max(-85.0, min(85.0, self.center[0]))
        per_px = 2 * math.pi * 6378137 * math.cos(math.radians(lat)) / (TILE * 2 ** self.zoom)
        if per_px <= 0:
            return None
        if (MILES if self.miles is None else self.miles):
            steps = [(f * 0.3048, "%d ft" % f) for f in (10, 20, 50, 100, 200, 500, 1000, 2000)]
            steps += [(m * 1609.344, ("%g mi" % m)) for m in (0.5, 1, 2, 5, 10, 20, 50, 100, 200, 500, 1000)]
        else:
            steps = [(m, "%d m" % m) for m in (5, 10, 20, 50, 100, 200, 500)]
            steps += [(k * 1000.0, "%d km" % k) for k in (1, 2, 5, 10, 20, 50, 100, 200, 500, 1000)]
        best = None
        for metres, words in steps:
            if metres / per_px <= most:
                best = (metres / per_px, words)
        return best

    def _draw_scale(self, p, credit):
        found = self.scale()
        if found is None or credit.left() < 130:
            return
        px, words = found
        fm = p.fontMetrics()
        width = max(px, fm.horizontalAdvance(words)) + 14
        box = QRectF(credit.left() - width - 6, credit.top() - 6, width, credit.height() + 6)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.qcolor(theme.BG, 170))
        p.drawRoundedRect(box, 4, 4)
        x0, y = box.left() + 7, box.bottom() - 4
        p.setPen(QPen(QColor(theme.TEXT), 1.5))
        p.drawLine(QPointF(x0, y), QPointF(x0 + px, y))
        p.drawLine(QPointF(x0, y - 4), QPointF(x0, y))
        p.drawLine(QPointF(x0 + px, y - 4), QPointF(x0 + px, y))
        p.setPen(QColor(theme.TEXT))
        p.drawText(QRectF(box.left(), box.top() - 1, box.width(), box.height() - 3), Qt.AlignmentFlag.AlignCenter,
                   words)

    # Mouse
    def _hold_page(self):
        """A finger (or a drag) on the map moves the map: a scrolling page the map sits in stays where it is."""
        from .touch import hold_page
        hold_page(self)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._hold_page()
            self._stop_snap()
            self._drag = (event.position(), self.center, False)

    def mouseMoveEvent(self, event):
        if self._drag is None:
            return
        start, center, moved = self._drag
        delta = event.position() - start
        if not moved and abs(delta.x()) + abs(delta.y()) < DRAG_SLOP:
            return
        if self.following:
            self.follow(False)
        self.hold()
        self._user_moving()
        cx, cy = world_px(*center, self.zoom)
        self.center = latlon(cx - delta.x(), cy - delta.y(), self.zoom)
        self._drag = (start, center, True)
        self.update()

    def mouseReleaseEvent(self, event):
        if self._drag is not None and not self._drag[2]:
            self.clicked.emit(*self.to_latlon(event.position()))
        self._drag = None

    def mouseDoubleClickEvent(self, event):
        self._user_moving()
        self.zoom_by(1, event.position())

    def wheelEvent(self, event):
        # A mouse wheel sends 120 a notch; a touchpad sends many small pieces, which add up to a step.
        turn = event.angleDelta().y()
        if not turn:
            return
        if (turn > 0) != (self._wheel > 0):
            self._wheel = 0
        self._wheel += turn
        while abs(self._wheel) >= 120:
            step = 1 if self._wheel > 0 else -1
            self._wheel -= 120 * step
            self._user_moving()
            self.zoom_by(step, event.position())
        event.accept()

    # Touch: one finger drags and taps, two pinch
    def event(self, event):
        kind = event.type()
        if kind in (QEvent.Type.TouchBegin, QEvent.Type.TouchUpdate, QEvent.Type.TouchEnd, QEvent.Type.TouchCancel):
            return self._touch_event(event)
        if kind == QEvent.Type.NativeGesture and self._native_gesture(event):
            return True
        return super().event(event)

    def _touch_event(self, event):
        device = event.device()
        if device is not None and device.type() != QInputDevice.DeviceType.TouchScreen:
            event.ignore()          # a touchpad moves the pointer: the mouse code has it
            return False
        kind = event.type()
        if kind == QEvent.Type.TouchBegin and event.points() and self._on_control(event.points()[0].position()):
            event.ignore()          # a button on the map: Qt turns the touch into a click for it
            return False
        if kind == QEvent.Type.TouchBegin:
            self._hold_page()
        if kind == QEvent.Type.TouchCancel:
            self.touch({}, cancel=True)
        else:
            self.touch({pt.id(): QPointF(pt.position()) for pt in event.points()
                        if pt.state() != QEventPoint.State.Released})
        event.accept()
        return True

    def _on_control(self, point):
        widget = self.childAt(point.toPoint())
        while widget is not None and widget is not self:
            # A widget on the map that takes taps itself (a note you tap to close) sets the "map_tap" property.
            if isinstance(widget, (QAbstractButton, QAbstractSlider, QAbstractSpinBox, QComboBox, QLineEdit)) or \
                    widget.property("map_tap"):
                return True
            widget = widget.parentWidget()
        return False

    def touch(self, points, cancel=False):
        """The fingers on the map now: {id: QPointF} of those still down, empty once the last one lifts.

        One finger drags the map (and stops it following you); a short touch is a click, two quick ones zoom in.
        Two fingers pinch: the place between them stays between them as they spread, close and move, so a pinch
        zooms and drags at once. While the map follows you it zooms about you instead. A finger that comes or
        goes mid-way carries on from where the map is, without a jump."""
        t = self._touch
        if cancel or not points:
            self._touch = None
            if t is not None:
                if t["pinched"]:
                    self.settle(t["at"])
                elif not cancel and not t["moved"]:
                    self._tap(t["start"])
            return
        ids = sorted(points)[:2]
        if t is None:
            self._stop_snap()
            first = points[ids[0]]
            t = self._touch = {"ids": None, "moved": False, "pinched": False, "start": first, "at": first}
        if ids != t["ids"]:
            t["ids"] = ids
            if len(ids) > 1:
                a, b = points[ids[0]], points[ids[1]]
                mid = (a + b) / 2
                t.update(moved=True, pinched=True, zoom=self.zoom, gap=max(8.0, math.hypot(*(b - a).toTuple())),
                         anchor=self.to_latlon(mid), at=mid)
            else:
                t.update(origin=points[ids[0]], center=self.center, at=points[ids[0]])
            return
        if len(ids) > 1:
            a, b = points[ids[0]], points[ids[1]]
            mid = (a + b) / 2
            t["at"] = mid
            self._user_moving()
            zoom = max(MIN_ZOOM, min(MAX_ZOOM, t["zoom"] + math.log2(max(8.0, math.hypot(*(b - a).toTuple())) /
                                                                     t["gap"])))
            if self.following:
                self.set_zoom(zoom)
                return
            self.hold()
            ax, ay = world_px(*t["anchor"], zoom)
            self.zoom = zoom
            self.center = latlon(ax - (mid.x() - self.width() / 2), ay - (mid.y() - self.height() / 2), zoom)
            self.update()
            return
        here = points[ids[0]]
        t["at"] = here
        delta = here - t["origin"]
        if not t["moved"] and abs(delta.x()) + abs(delta.y()) < TAP_SLOP:
            return
        t["moved"] = True
        if self.following:
            self.follow(False)
        self.hold()
        self._user_moving()
        cx, cy = world_px(*t["center"], self.zoom)
        self.center = latlon(cx - delta.x(), cy - delta.y(), self.zoom)
        self.update()

    def _tap(self, point):
        now = time.monotonic()
        last = self._last_tap
        self._last_tap = (now, point)
        if last is not None and now - last[0] < QApplication.doubleClickInterval() / 1000.0 and \
                abs(point.x() - last[1].x()) + abs(point.y() - last[1].y()) < 40:
            self._last_tap = None
            self._user_moving()
            self.zoom_by(1, point)
            return
        self.clicked.emit(*self.to_latlon(point))

    def _native_gesture(self, event):
        """A touchpad pinch, where the system reports it (Wayland, macOS)."""
        kind = event.gestureType()
        if kind == Qt.NativeGestureType.ZoomNativeGesture:
            if self._snap.state() == QVariantAnimation.State.Running:
                self._snap.stop()
            self._gesture_at = event.position()
            self._user_moving()
            self.set_zoom(self.zoom + math.log2(max(0.25, 1.0 + event.value())), self._gesture_at)
            self._gesture_end.start()
            return True
        if kind == Qt.NativeGestureType.EndNativeGesture and self._gesture_end.isActive():
            self._gesture_end.stop()
            self.settle(self._gesture_at)
            return True
        return False
