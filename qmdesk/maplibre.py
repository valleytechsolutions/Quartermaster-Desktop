"""MapLibre, the map engine the WDGWars website uses, as an optional engine for the app's maps.

The base install has no browser engine, so it stays small and quick on small laptops. When MapLibre is chosen in
Settings > Offline maps (and Qt's web engine, PySide6-Addons, is installed), each map draws its streets with
MapLibre GL in a web view that sits right under it. Everything on top (your position, the heat line, the dots, the
WDGWars territory, pins, the key) is still drawn by the app, so it looks and works the same with either engine.

The page gets its map from a small web server of the app's own on 127.0.0.1, behind a random path:
  - the offline map files on this computer (the region downloads), first,
  - else OpenFreeMap's vector tiles, from the same disk cache the built-in engine fills (onlinemap.py), so a place
    seen with either engine works offline in both,
  - the label fonts, kept on disk after the first time.
Nothing is ever loaded from the internet by the page itself. If the web engine cannot start (no WebGL, say) the
map falls back to the built-in engine on its own.
"""

import importlib.util
import json
import os
from pathlib import Path
import secrets
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote, unquote, urlsplit

from . import distro, theme
from .paths import CACHE

ASSETS = Path(__file__).resolve().parent / "assets" / "maplibre"
FONTS_URL = "https://tiles.openfreemap.org/fonts/%s/%s.pbf"
FONTS = ("Noto Sans Regular", "Noto Sans Bold")
FIRST_RANGES = ("0-255", "256-511", "512-767", "768-1023", "8192-8447")   # Latin, Greek, Cyrillic, punctuation
FONT_CACHE_BYTES = 64 * 1024 * 1024
FONT_RANGE_BYTES = 4 * 1024 * 1024
_font_cache_lock = threading.Lock()
CREDIT = "OpenMapTiles · OpenFreeMap · MapLibre"
READY_S = 20                  # a page that has not drawn by then falls back to the built-in engine
RETRY_EVERY_MS = 30000        # tiles that could not be fetched are asked for again once the internet is back
ENGINE = {"name": "builtin", "failed": ""}   # set at start, before any map is made


def font_cache():
    return CACHE / "fonts"


# Is it there?
def available():
    """True when Qt's web engine can be imported (PySide6-Addons, or the distribution's package)."""
    try:
        return importlib.util.find_spec("PySide6.QtWebEngineWidgets") is not None and (ASSETS /
                                                                                      "maplibre-gl.js").exists()
    except (ImportError, ValueError):
        return False


def install_unavailable():
    if getattr(sys, "frozen", False) and not available():
        return "This package does not include MapLibre's Qt web engine. Use a package with MapLibre support or the built-in engine."
    return ""


def install_command():
    """How to add the web engine: (argv, None) to run, or (None, words) when it must be done by hand."""
    if reason := install_unavailable():
        return None, reason
    try:
        import PySide6
        version = PySide6.__version__
    except ImportError:
        return None, "Qt for Python is missing."
    from importlib import metadata
    try:
        metadata.version("PySide6-Essentials")
    except metadata.PackageNotFoundError:
        try:
            metadata.version("PySide6")
        except metadata.PackageNotFoundError:
            # The distribution's own Qt for Python: its web engine comes the same way.
            return None, ("This computer uses the system's Qt for Python. Add its web engine in a terminal with:\n" +
                          distro.install("python3-pyside6.qtwebenginewidgets", "python3-pyside6.qtwebenginecore"))
    return [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "PySide6-Addons==%s" % version], None


def prepare(prefs):
    """Called before the QApplication is made: Qt's web engine must be loaded first. Returns the engine in use."""
    ENGINE["name"], ENGINE["failed"] = "builtin", ""
    if prefs.get("map_engine") != "maplibre" or os.environ.get("QMDESK_OFFLINE") == "1" or not available():
        return ENGINE["name"]
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        # Chromium will not start its sandbox as root, which is how many run wardriving tools.
        os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")
    try:
        from PySide6.QtCore import QCoreApplication, Qt
        QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
        importlib.import_module("PySide6.QtWebEngineWidgets")    # must come before the QApplication
    except Exception as exc:
        ENGINE["failed"] = str(exc)
        return ENGINE["name"]
    ENGINE["name"] = "maplibre"
    return ENGINE["name"]


def wanted():
    return ENGINE["name"] == "maplibre" and not ENGINE["failed"]


# The style: the theme's colours, both vector layouts (Protomaps from region downloads, OpenMapTiles online).
GREEN = ["park", "forest", "wood", "nature_reserve", "grass", "grassland", "meadow", "garden", "golf_course",
         "cemetery", "playground", "recreation_ground", "pitch", "scrub", "village_green", "national_park",
         "protected_area", "farmland", "allotments", "orchard", "vineyard", "wetland"]
ROADS = {   # style: (Protomaps kinds, OpenMapTiles classes, width at map zoom 14, first map zoom)
    "path": (["path", "other"], ["track", "path", "footway", "cycleway"], 0.8, 14),
    "rail": (["rail"], ["rail", "transit"], 1.0, 11),
    "minor": (["minor_road"], ["minor", "service", "residential", "unclassified"], 1.4, 12),
    "major": (["major_road", "medium_road"], ["primary", "secondary", "tertiary"], 2.4, 8),
    "highway": (["highway"], ["motorway", "trunk"], 3.2, 5),
}
KIND = ["coalesce", ["get", "kind"], ["get", "class"], ["get", "subclass"], ""]
NAME = ["coalesce", ["get", "name:latin"], ["get", "name"], ""]


def _width(base):
    """Line width in MapLibre zoom (one less than the app's: its tiles are 512 px)."""
    stops = []
    for z in (4, 7, 10, 13, 16, 19):
        stops += [z, round(max(0.5, min(20.0, base * 2 ** ((z + 1 - 14) * 0.6))), 2)]
    return ["interpolate", ["linear"], ["zoom"]] + stops


def style(base, local_maxzoom=15, colors=None):
    c = dict(colors or theme.MAP)
    layers = [{"id": "background", "type": "background", "paint": {"background-color": c["land"]}}]
    for src in ("online", "local"):
        def add(layer_id, kind, source_layer, paint, flt=None, minzoom=None, layout=None):
            item = {"id": "%s-%s" % (src, layer_id), "type": kind, "source": src, "source-layer": source_layer,
                    "paint": paint}
            if flt is not None:
                item["filter"] = flt
            if minzoom is not None:
                item["minzoom"] = minzoom
            if layout:
                item["layout"] = layout
            layers.append(item)
        # Land first: where an offline file has the place, it covers what came from the internet.
        add("earth", "fill", "earth", {"fill-color": c["land"]})
        for name in ("landuse", "landcover"):
            add("green-" + name, "fill", name, {"fill-color": c["green"]},
                ["all", ["==", ["geometry-type"], "Polygon"], ["in", KIND, ["literal", GREEN]]])
        add("green-park", "fill", "park", {"fill-color": c["green"]}, ["==", ["geometry-type"], "Polygon"])
        add("water", "fill", "water", {"fill-color": c["water"]}, ["==", ["geometry-type"], "Polygon"])
        add("waterline", "line", "water", {"line-color": c["waterline"], "line-width": 1.2},
            ["==", ["geometry-type"], "LineString"])
        add("waterway", "line", "waterway", {"line-color": c["waterline"], "line-width": 1.2})
        for name in ("buildings", "building"):
            add(name, "fill", name, {"fill-color": c["building"]}, minzoom=13)
        add("boundaries", "line", "boundaries", {"line-color": c["boundary"], "line-width": 1,
                                                 "line-dasharray": [4, 3]},
            ["<=", ["to-number", ["get", "kind_detail"], 4], 4])
        add("boundary", "line", "boundary", {"line-color": c["boundary"], "line-width": 1, "line-dasharray": [4, 3]},
            ["<=", ["to-number", ["get", "admin_level"], 4], 4])
        for name, (pm, omt, w, first) in ROADS.items():
            paint = {"line-color": c[name], "line-width": _width(w)}
            if name in ("path", "rail"):
                paint["line-dasharray"] = [1, 2] if name == "path" else [3, 3]
            line = {"line-cap": "round", "line-join": "round"}
            add("roads-" + name, "line", "roads", paint, ["in", KIND, ["literal", pm]], first - 1, line)
            add("transportation-" + name, "line", "transportation", paint, ["in", KIND, ["literal", omt]],
                first - 1, line)
        text = {"text-color": c["label"], "text-halo-color": c["halo"], "text-halo-width": 1.4}
        for name in ("roads", "transportation_name"):
            add("label-" + name, "symbol", name, text, ["has", "name"], 14,
                {"symbol-placement": "line", "text-field": NAME, "text-font": [FONTS[0]], "text-size": 11})
        size = ["match", KIND, ["country"], 13, ["region", "state"], 12, ["city"], 14, ["town", "locality"], 12.5,
                ["village"], 11.5, 10.5]
        for name in ("places", "place"):
            add("label-" + name, "symbol", name, dict(text, **{"text-color": c["place"]}),
                ["all", ["==", ["geometry-type"], "Point"], ["has", "name"]], None,
                {"text-field": NAME, "text-font": [FONTS[1]], "text-size": size, "text-max-width": 8})
    return {
        "version": 8,
        "glyphs": base + "fonts/{fontstack}/{range}.pbf",
        "sources": {
            "online": {"type": "vector", "tiles": [base + "o/{z}/{x}/{y}.pbf"], "minzoom": 0, "maxzoom": 14},
            "local": {"type": "vector", "tiles": [base + "p/{z}/{x}/{y}.pbf"], "minzoom": 0,
                      "maxzoom": int(local_maxzoom)},
        },
        "layers": layers,
    }


PAGE = """<!doctype html>
<html><head><meta charset="utf-8"><link rel="stylesheet" href="maplibre-gl.css">
<style>html,body,#map{margin:0;width:100%%;height:100%%;overflow:hidden;background:%(bg)s}</style></head>
<body><div id="map"></div><script src="maplibre-gl.js"></script><script>
var map = null;
var qmErrors = [];
var qmFailed = false;
function say(words) { document.title = "qm:" + words; }
function remember(error) {
  var words = String(error || "Unknown map error").slice(0, 300);
  qmErrors.push(words);
  if (qmErrors.length > 8) qmErrors.shift();
  return words;
}
function fatal(error) {
  if (qmFailed) return;
  qmFailed = true;
  say("error:" + remember(error));
}
function graphicsError(words) { return /webgl|shader|context.?lost|graphics context/i.test(words); }
window.addEventListener("error", function (e) {
  var words = remember(e.message);
  if (graphicsError(words)) fatal(words);
});
window.addEventListener("unhandledrejection", function (e) {
  var words = remember(e.reason && e.reason.message || e.reason);
  if (graphicsError(words)) fatal(words);
});
try {
  map = new maplibregl.Map({container: "map", style: "style.json", interactive: false, attributionControl: false,
    fadeDuration: 0, center: [%(lon)f, %(lat)f], zoom: %(zoom)f, maxPitch: 0, renderWorldCopies: true});
  map.on("load", function () { if (!qmFailed) say("ready"); });
  map.on("webglcontextlost", function () { fatal("WebGL context lost"); });
  map.on("error", function (e) {
    var words = remember(e && e.error && e.error.message || e);
    var requestError = e && e.error && (e.error.status || e.error.url);
    if (e && e.error && !e.tile && !e.sourceId && !requestError &&
        (graphicsError(words) || !map.loaded())) fatal(words);
  });
} catch (e) { fatal(e && e.message ? e.message : e); }
function qmView(lon, lat, zoom) { if (map && !qmFailed) map.jumpTo({center: [lon, lat], zoom: zoom}); }
function qmShot() {    // a picture of the map, for checks: kept in qmShotData
  map.once("render", function () { window.qmShotData = map.getCanvas().toDataURL("image/png"); });
  map.triggerRepaint();
}
function qmRestyle() { if (map && !qmFailed) map.setStyle("style.json?" + Date.now()); }
function qmRetry() {
  if (!map || qmFailed) return;
  var src = map.getSource("online");
  if (src && src.setTiles) src.setTiles(src.tiles.slice());
}
</script></body></html>
"""


# The server
class Server:
    """Serves the page, MapLibre itself, the map's tiles and its fonts, on 127.0.0.1 only."""

    def __init__(self, library=None, online=None, fetch=None, fonts=None, mode=None):
        if library is None:
            from .offline import Library
            library = Library()
        self.library = library
        self.online = online
        self._fetch = fetch
        self.fonts = Path(fonts or font_cache())
        self.mode = mode or (lambda: "auto")
        self.token = secrets.token_hex(12)
        self.lock = threading.Lock()
        self.failed = 0             # online tiles that could not be had since the last retry
        self.style_zoom = None      # the offline files' top zoom when the style was last served
        self.httpd = None

    # What is served
    def local_maxzoom(self):
        with self.lock:
            zooms = [f.maxzoom for f in self.library.scan() if f.vector]
        return min(zooms) if zooms else 14

    def local_tile(self, z, x, y):
        if self.mode() == "online":
            return b""
        with self.lock:
            f = self.library.pick(z, x, y)
            if f is None or not f.vector or z > f.maxzoom:
                return b""
            try:
                return f.tile(z, x, y) or b""
            except Exception:
                return b""

    def online_tile(self, z, x, y):
        """The tile's bytes; b"" for none here (offline only); None when it could not be fetched."""
        if self.online is None:
            return b""
        offline_only = self.mode() == "offline"
        data = self.online.fetch_now(z, x, y, network=not offline_only)
        if data is None and offline_only:
            return b""
        if data is None:
            self.failed += 1
        return data

    def font(self, stack, rng):
        if "/" in stack or ".." in stack or not all(ch.isdigit() or ch == "-" for ch in rng):
            return None
        path = self.fonts / stack / ("%s.pbf" % rng)
        try:
            with path.open("rb") as stream:
                cached = stream.read(FONT_RANGE_BYTES + 1)
            if cached and len(cached) <= FONT_RANGE_BYTES:
                return cached
        except OSError:
            pass
        if self.mode() == "offline" or (self.online is None and self._fetch is None):
            return None             # no network allowed (QMDESK_OFFLINE=1 gives no online source)
        try:
            fetch = self._fetch
            if fetch is None:
                from .onlinemap import _get as fetch
            data = fetch(FONTS_URL % (quote(stack), rng))
            if not data or len(data) > FONT_RANGE_BYTES:
                return None
        except Exception:
            return None
        try:
            with _font_cache_lock:
                path.parent.mkdir(parents=True, exist_ok=True)
                part = path.with_suffix(".part%d" % threading.get_ident())
                try:
                    part.write_bytes(data)
                    os.replace(part, path)
                finally:
                    part.unlink(missing_ok=True)
                self._trim_fonts()
        except OSError:
            pass
        return data

    def _trim_fonts(self):
        """Called under the font-cache lock, only on background/server threads."""
        files = []
        for directory, _dirs, names in os.walk(self.fonts):
            for name in names:
                if not name.endswith(".pbf"):
                    continue
                path = Path(directory) / name
                try:
                    stat = path.stat()
                    files.append((stat.st_mtime_ns, stat.st_size, path))
                except OSError:
                    pass
        total = sum(size for _stamp, size, _path in files)
        for _stamp, size, path in sorted(files):
            if total <= FONT_CACHE_BYTES:
                break
            try:
                path.unlink()
                total -= size
            except OSError:
                pass

    def prefetch_fonts(self):
        """The fonts most labels need, so labels show offline from the first drive."""
        with _font_cache_lock:
            self._trim_fonts()
        for stack in FONTS:
            for rng in FIRST_RANGES:
                self.font(stack, rng)

    def page(self, lat=0.0, lon=0.0, zoom=2.0):
        return PAGE % {"bg": theme.MAP_BG or "#000", "lat": lat, "lon": lon, "zoom": zoom}

    def answer(self, path):
        """(status, content type, bytes) for a request path."""
        if os.environ.get("QMDESK_MAPLIBRE_DEBUG"):
            print("maplibre server: %s" % path.split("/", 2)[-1], file=sys.stderr)
        parts = urlsplit(path).path.split("/")
        if len(parts) < 3 or parts[1] != self.token:
            return 404, "text/plain", b"not here"
        rest = parts[2:]
        if rest == ["page.html"]:
            return 200, "text/html; charset=utf-8", self.page().encode("utf-8")
        if rest == ["style.json"]:
            self.style_zoom = self.local_maxzoom()
            body = json.dumps(style(self.base(), self.style_zoom)).encode("utf-8")
            return 200, "application/json", body
        if len(rest) == 1 and rest[0] in ("maplibre-gl.js", "maplibre-gl.css"):
            kind = "text/javascript" if rest[0].endswith(".js") else "text/css"
            return 200, kind, (ASSETS / rest[0]).read_bytes()
        if len(rest) == 4 and rest[0] in ("o", "p") and rest[3].endswith(".pbf"):
            try:
                z, x, y = int(rest[1]), int(rest[2]), int(rest[3][:-4])
            except ValueError:
                return 400, "text/plain", b"bad tile"
            data = self.local_tile(z, x, y) if rest[0] == "p" else self.online_tile(z, x, y)
            if data is None:
                return 503, "text/plain", b"not fetched"
            return 200, "application/x-protobuf", data
        if len(rest) == 3 and rest[0] == "fonts" and rest[2].endswith(".pbf"):
            data = self.font(unquote(rest[1]), rest[2][:-4])
            if data is None:
                return 404, "text/plain", b"no font"
            return 200, "application/x-protobuf", data
        return 404, "text/plain", b"not here"

    # Running
    def start(self):
        server = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self):
                try:
                    status, kind, body = server.answer(self.path)
                except Exception:
                    status, kind, body = 500, "text/plain", b"error"
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store" if status != 200 else "max-age=3600")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        threading.Thread(target=self.httpd.serve_forever, daemon=True, name="maplibre-server").start()
        return self

    def base(self):
        port = self.httpd.server_address[1] if self.httpd else 0
        return "http://127.0.0.1:%d/%s/" % (port, self.token)

    def stop(self):
        if self.httpd is not None:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None


_server = None


def server():
    """The one server every map shares, started on first use."""
    global _server
    if _server is None:
        from . import tilemap
        from .onlinemap import source
        online = source() if os.environ.get("QMDESK_OFFLINE") != "1" else None
        _server = Server(online=online, mode=lambda: tilemap.SOURCE["mode"]).start()
        threading.Thread(target=_server.prefetch_fonts, daemon=True, name="maplibre-fonts").start()
    return _server


# The view under a map
_engines = []


def refresh_all():
    """Every MapLibre map loads its map again: the map source or the offline files changed."""
    for engine in list(_engines):
        engine.refresh()


def attach(tilemap):
    """A MapLibre view under this map, or None when the engine is not on (or could not start)."""
    if not wanted():
        return None
    try:
        return Engine(tilemap)
    except Exception as exc:
        ENGINE["failed"] = str(exc)
        return None


try:
    from PySide6.QtCore import QEvent, QObject, Qt, QTimer, QUrl
    from PySide6.QtGui import QColor
except ImportError:      # pragma: no cover
    QObject = object


class Engine(QObject):
    """Keeps a web view under its map at the same place and size, showing the same place at the same zoom."""

    def __init__(self, tilemap):
        super().__init__(tilemap)
        from PySide6.QtWebEngineCore import QWebEnginePage
        from PySide6.QtWebEngineWidgets import QWebEngineView

        class Page(QWebEnginePage):
            def javaScriptConsoleMessage(self, level, message, line, source):
                if os.environ.get("QMDESK_MAPLIBRE_DEBUG"):
                    print("maplibre: %s (%s:%d)" % (message[:400], source[-40:], line), file=sys.stderr)

        self.map = tilemap
        self.ready = False
        self.failed = False
        self._closed = False
        self.credit = CREDIT
        self._shown = None
        self._seen_fetched = 0
        self.server = server()
        view = QWebEngineView(tilemap.parentWidget())
        view.setPage(Page(view))
        view.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        view.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        view.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        view.page().setBackgroundColor(QColor(theme.MAP_BG))
        view.titleChanged.connect(self._title)
        view.loadFinished.connect(self._loaded)
        view.page().renderProcessTerminated.connect(self._terminated)
        self.view = view
        self._deadline = QTimer(self)
        self._deadline.setSingleShot(True)
        self._deadline.timeout.connect(lambda: self._fail("it did not draw within %d seconds" % READY_S))
        self._deadline.start(READY_S * 1000)
        self._retry = QTimer(self)
        self._retry.setInterval(RETRY_EVERY_MS)
        self._retry.timeout.connect(self._retry_failed)
        self._retry.start()
        _engines.append(self)
        tilemap.destroyed.connect(self.close)
        view.destroyed.connect(self.close)
        self._place()
        tilemap.installEventFilter(self)
        lat, lon = tilemap.center
        url = QUrl(self.server.base() + "page.html")
        # The first place goes in the page itself, so it opens where the map is.
        view.setHtml(self.server.page(lat, lon, max(0.0, tilemap.zoom - 1)), url)

    # Keeping it under the map
    def eventFilter(self, obj, event):
        if obj is self.map and event.type() in (QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.Show,
                                                 QEvent.Type.Hide, QEvent.Type.ParentChange,
                                                 QEvent.Type.ZOrderChange):
            self._place()
        return False

    def _place(self):
        if self._closed:
            return
        view, m = self.view, self.map
        if view.parentWidget() is not m.parentWidget():
            view.setParent(m.parentWidget())
        view.setGeometry(m.geometry())
        view.setVisible(m.isVisible())
        view.stackUnder(m)

    # The page
    def _loaded(self, ok):
        if self._closed:
            return
        if os.environ.get("QMDESK_MAPLIBRE_DEBUG"):
            print("maplibre: page loaded %s" % ok, file=sys.stderr)
        if not ok:
            self._fail("the page did not load")

    def _title(self, title):
        if self._closed:
            return
        if title == "qm:ready":
            self.ready = True
            self._deadline.stop()
            self._shown = None
            self.map.update()
        elif title.startswith("qm:error"):
            self._fail(title[len("qm:error:"):] or "unknown error")

    def _terminated(self, status, code):
        self._fail("the map renderer stopped (%s, code %s)" % (getattr(status, "name", str(status)), code))

    def _fail(self, why):
        if self._closed:
            return
        why = str(why)[:300]
        self.failed = True
        ENGINE["failed"] = why
        from shiboken6 import isValid
        window = self.map.window() if isValid(self.map) else None
        self.close()
        if hasattr(window, "toast"):
            window.toast("MapLibre is unavailable (%s), so the built-in map engine is used" % why, theme.AMBER)

    def _retry_failed(self):
        if self._closed or not self.ready:
            return
        if self.server.style_zoom is not None and self.server.local_maxzoom() != self.server.style_zoom:
            # Map files came or went: the offline source's top zoom is part of the style.
            self.view.page().runJavaScript("qmRestyle()")
            return
        online = self.server.online
        if online is None or not self.server.failed:
            return
        if online.fetched > self._seen_fetched or online.pending() == 0:
            self._seen_fetched = online.fetched
            self.server.failed = 0
            self.view.page().runJavaScript("qmRetry()")

    def refresh(self):
        if not self._closed and self.ready:
            self.view.page().runJavaScript("qmRestyle()")

    # Each frame
    def sync(self):
        """Called by the map as it paints: the web view goes where the map is, if it moved."""
        if self._closed:
            return
        lat, lon = self.map.center
        at = (round(lat, 7), round(lon, 7), round(self.map.zoom - 1, 4))
        if at != self._shown:
            self._shown = at
            self.view.page().runJavaScript("qmView(%.7f,%.7f,%.4f)" % (at[1], at[0], at[2]))

    def close(self):
        """Release this view without turning normal page disposal into a global engine failure."""
        if self._closed:
            return
        from shiboken6 import isValid
        self._closed, self.ready = True, False
        if self in _engines:
            _engines.remove(self)
        for timer in (self._deadline, self._retry):
            if isValid(timer):
                timer.stop()
        if isValid(self.map):
            self.map.removeEventFilter(self)
            if getattr(self.map, "base", None) is self:
                self.map.base = None
            self.map.update()
        if isValid(self.view):
            self.view.hide()
            self.view.deleteLater()
