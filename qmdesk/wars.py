"""WDGWars on the map: the White Rabbit targets and the territory near you, drawn over the Wardrive and Plan maps.

WDGWars answers two questions with the player's own API key: /api/rabbits (the targets to chase) and
/api/game-state?lat=&lng= (the player's team and rank, and the territory tiles near that place that are wearing off).
The site asks a separate tool to name itself in its User-Agent, to tell the truth about the machine, to ask the
targets no more than once a minute and the game state every 30 to 60 seconds, and to wait as long as a 429 says.

Everything here runs off the GUI thread and is kept on disk, so the layer is there at once when the app starts and
a slow or missing internet never holds up a scan or the map. Nothing about the shape of a tile is made up: a tile
this version cannot read is counted, kept out of the drawing, and its shape saved so the next version can learn it.
"""

import hashlib
import json
import math
import os
from pathlib import Path
import platform
import sys
import threading
import time

from PySide6.QtCore import QObject, QTimer, Signal

from quartermaster import accounts as keys

from . import __version__, stats

BASE = stats.ENDPOINTS["wdgwars"]
RABBITS_EVERY = 60          # seconds between two questions about the targets
STATE_EVERY = 45            # and about the game state
MOVED_KM = 1.5              # a new place this far away asks the game state again sooner
FILE = "map.json"
MAX_TILES = 5000
MAX_RABBITS = 500


def _machine():
    """A short, stable mark for this machine (a hash of the machine id), as the site asks; it says nothing about you."""
    seed = ""
    for source in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
        try:
            seed = Path(source).read_text().strip()
        except OSError:
            continue
        if seed:
            break
    return hashlib.sha256(("qm-desk:" + (seed or platform.node())).encode()).hexdigest()[:6].upper()


def agent():
    system = platform.system() or "Linux"
    return "QuartermasterDesktop/%s (%s-%s; Python/%d.%d)" % (__version__, system, _machine(), *sys.version_info[:2])


# Reading the answers

def _num(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _point(item):
    """(lat, lon) from {"lat", "lng"|"lon"} or [lat, lon], or None."""
    if isinstance(item, dict):
        lat = _num(item.get("lat", item.get("latitude")))
        lon = _num(item.get("lng", item.get("lon", item.get("longitude"))))
    elif isinstance(item, (list, tuple)) and len(item) >= 2:
        lat, lon = _num(item[0]), _num(item[1])
    else:
        return None
    if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
        return None
    return lat, lon


def _team(item):
    for key in ("team", "gang", "owner", "faction", "crew", "owner_team", "team_name"):
        value = item.get(key)
        if isinstance(value, dict):
            value = value.get("name") or value.get("tag")
        if value not in (None, ""):
            if isinstance(value, int) and value in stats.FACTIONS:
                return stats.FACTIONS[value]
            return str(value)[:40]
    return ""


def _strength(item):
    """0..1: how much of a tile is left before it wears off, when the site says."""
    for key in ("strength", "hp", "health", "hardening", "level", "decay", "left", "percent"):
        value = _num(item.get(key))
        if value is None:
            continue
        if key == "decay":
            value = 1.0 - (value / 100.0 if value > 1 else value)
        elif value > 1:
            value = value / 100.0
        return max(0.0, min(1.0, value))
    return None


def _slippy(z, x, y):
    """The corners of a web map tile z/x/y."""
    n = 2 ** z

    def lat(row):
        return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * row / n))))
    return lat(y + 1), x / n * 360 - 180, lat(y), (x + 1) / n * 360 - 180


def _box(item):
    """(south, west, north, east) of a tile given as a box, a web map tile or a centre and size; else None."""
    bounds = item.get("bbox", item.get("bounds"))
    if isinstance(bounds, (list, tuple)) and len(bounds) == 4:
        a, b, c, d = (_num(v) for v in bounds)
        if None not in (a, b, c, d):
            # GeoJSON order is west, south, east, north; most others say south, west, north, east.
            if abs(a) > 90 or abs(c) > 90:
                a, b, c, d = b, a, d, c
            return min(a, c), min(b, d), max(a, c), max(b, d)
    if isinstance(bounds, dict):
        item = dict(item, **bounds)
    edges = [_num(item.get(k)) for k in ("south", "west", "north", "east")]
    if None in edges:
        edges = [_num(item.get(k)) for k in ("min_lat", "min_lng", "max_lat", "max_lng")]
    if None in edges:
        edges = [_num(item.get(k)) for k in ("lat_min", "lng_min", "lat_max", "lng_max")]
    if None not in edges:
        s, w, n, e = edges
        return min(s, n), min(w, e), max(s, n), max(w, e)
    z, x, y = (item.get(k) for k in ("z", "x", "y"))
    tile = item.get("tile")
    if isinstance(tile, str) and tile.count("/") == 2:
        z, x, y = tile.split("/")
    try:
        z, x, y = int(z), int(x), int(y)
    except (TypeError, ValueError):
        z = None
    if z is not None and 0 <= z <= 22 and 0 <= x < 2 ** z and 0 <= y < 2 ** z:
        return _slippy(z, x, y)
    centre = _point(item)
    if centre is None:
        return None
    lat, lon = centre
    half_m = None
    for key, k in (("size_m", 0.5), ("size", 0.5), ("cell_m", 0.5), ("side_m", 0.5), ("radius_m", 1.0),
                   ("radius", 1.0), ("r", 1.0)):
        value = _num(item.get(key))
        if value and value > 0:
            half_m = value * k
            break
    if half_m is None:
        deg = _num(item.get("size_deg", item.get("cell_deg")))
        if deg and deg > 0:
            return lat - deg / 2, lon - deg / 2, lat + deg / 2, lon + deg / 2
        return None
    dlat = half_m / 111320.0
    dlon = half_m / (111320.0 * max(0.01, math.cos(math.radians(lat))))
    return lat - dlat, lon - dlon, lat + dlat, lon + dlon


def _ring(item):
    """A polygon given as [[lat, lng], ...], [{"lat", "lng"}, ...] or GeoJSON, as [(lat, lon), ...]; else None."""
    shape = item.get("polygon", item.get("coords", item.get("coordinates", item.get("geometry"))))
    geojson = False
    if isinstance(shape, dict):
        geojson = True
        shape = shape.get("coordinates")
        while isinstance(shape, list) and shape and isinstance(shape[0], list) and shape[0] \
                and isinstance(shape[0][0], list):
            shape = shape[0]            # the outer ring of a (multi) polygon
    if not isinstance(shape, list) or len(shape) < 3:
        return None
    points = []
    for corner in shape:
        if geojson and isinstance(corner, (list, tuple)) and len(corner) >= 2:
            corner = (corner[1], corner[0])
        point = _point(corner)
        if point is None:
            return None
        points.append(point)
    return points


def read_tiles(items):
    """[{"box": (s, w, n, e)} or {"ring": [...]}, "team", "strength"], and how many could not be read."""
    tiles, unread = [], 0
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            unread += 1
            continue
        ring = _ring(item)
        box = None if ring else _box(item)
        if ring is None and box is None:
            unread += 1
            continue
        tiles.append({"box": box, "ring": ring, "team": _team(item), "strength": _strength(item)})
        if len(tiles) >= MAX_TILES:
            break
    return tiles, unread


def read_rabbits(items):
    rabbits = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        point = _point(item)
        if point is None:
            continue
        name = item.get("name") or item.get("title") or item.get("label") or "White Rabbit"
        rabbits.append({"lat": point[0], "lon": point[1], "name": str(name)[:40]})
        if len(rabbits) >= MAX_RABBITS:
            break
    return rabbits


def read_state(data):
    """The player, their rank and the nearby territory from /api/game-state."""
    me = data.get("me") if isinstance(data.get("me"), dict) else {}
    rank = data.get("uconsole_rank") if isinstance(data.get("uconsole_rank"), dict) else {}
    team = _team(me)
    found = None
    for key in ("territory", "territories", "tiles", "decay_nearby"):
        if isinstance(data.get(key), list):
            found = key if found is None else found
    tiles, unread = read_tiles(data.get(found)) if found else ([], 0)
    return {"player": str(me.get("username") or "")[:40], "team": team, "level": me.get("level"),
            "rank": rank.get("position"), "of": rank.get("of"), "tiles": tiles, "unread": unread,
            "tiles_known": found is not None and data.get(found) is not None}


def shape(value, depth=0):
    """What an answer looks like, with no values in it: kept so an unknown tile format can be learnt."""
    if depth > 4:
        return "…"
    if isinstance(value, dict):
        return {k: shape(v, depth + 1) for k, v in list(value.items())[:30]}
    if isinstance(value, list):
        return [shape(value[0], depth + 1)] if value else []
    return type(value).__name__


# Asking the site

def _ask(path, key, ask=None):
    ask = ask or stats._request
    status, reply = ask("GET", BASE + path, {"X-API-Key": key}, timeout=15, agent=agent())
    try:
        data = json.loads(reply.decode("utf-8", "replace"))
    except (ValueError, AttributeError):
        data = None
    return status, data


def fetch_rabbits(key, ask=None):
    status, data = _ask("/api/rabbits", key, ask)
    if status == 200 and isinstance(data, dict) and data.get("ok", True):
        return status, read_rabbits(data.get("rabbits") or [])
    return status, None


def fetch_state(key, lat=None, lon=None, ask=None):
    path = "/api/game-state"
    if lat is not None and lon is not None:
        # Rounded to about a kilometre: enough for "near me", and the site never needs the exact spot.
        path += "?lat=%.2f&lng=%.2f" % (lat, lon)
    status, data = _ask(path, key, ask)
    if status == 200 and isinstance(data, dict) and data.get("ok", True):
        return status, read_state(data), shape(data)
    return status, None, None


def km(a, b):
    if a is None or b is None:
        return float("inf")
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 12742.0 * math.asin(min(1.0, math.sqrt(h)))


class Wars(QObject):
    """The WDGWars layer's data: asked in the background while a map that shows it is open, kept on disk."""

    changed = Signal()

    def __init__(self, root, accounts=None, ask=None, clock=time.time, parent=None):
        super().__init__(parent)
        self.path = Path(root) / "wdgwars" / FILE
        self._accounts = accounts or keys.load
        self._ask = ask
        self.clock = clock
        self.rabbits, self.tiles, self.me = [], [], {}
        self.note = ""
        self.when = 0.0
        self.unread = 0
        self.tiles_known = False
        self.place = None               # where the last game state was asked about
        self._next_rabbits = self._next_state = 0.0
        self._busy = False
        self._lock = threading.Lock()
        self._result = None
        self._load()
        self.timer = QTimer(self)
        self.timer.setInterval(250)
        self.timer.timeout.connect(self._collect)

    # On disk
    def _load(self):
        try:
            data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        self.rabbits = [r for r in data.get("rabbits", []) if isinstance(r, dict) and "lat" in r and "lon" in r]
        self.tiles = []
        for t in data.get("tiles", []):
            if isinstance(t, dict) and (t.get("box") or t.get("ring")):
                self.tiles.append({"box": tuple(t["box"]) if t.get("box") else None,
                                   "ring": [tuple(c) for c in t["ring"]] if t.get("ring") else None,
                                   "team": t.get("team", ""), "strength": t.get("strength")})
        self.me = data.get("me") if isinstance(data.get("me"), dict) else {}
        self.when = float(data.get("when") or 0)
        self.tiles_known = bool(data.get("tiles_known"))

    def _save(self, state_shape):
        data = {"when": self.when, "rabbits": self.rabbits, "tiles": self.tiles, "me": self.me,
                "tiles_known": self.tiles_known}
        if state_shape is not None:
            data["game_state_shape"] = state_shape
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".part")
            tmp.write_text(json.dumps(data))
            os.replace(tmp, self.path)
        except OSError:
            pass

    # Asking
    def has_key(self):
        try:
            return keys.configured(self._accounts(), "wdgwars")
        except Exception:
            return False

    def poll(self, place=None):
        """Called often by whichever map shows the layer: asks the site only when it is due."""
        if self._busy:
            return False
        now = self.clock()
        moved = place is not None and km(place, self.place) > MOVED_KM
        want_rabbits = now >= self._next_rabbits
        want_state = now >= self._next_state or (moved and now >= self._next_state - STATE_EVERY + 15)
        if not (want_rabbits or want_state):
            return False
        try:
            accounts = self._accounts()
        except Exception:
            accounts = {}
        if not keys.configured(accounts, "wdgwars"):
            if self.note != "no key":
                self.note = "no key"
                self.changed.emit()
            self._next_rabbits = self._next_state = now + 30
            return False
        key = accounts["wdgwars_key"]
        self._busy = True
        if want_rabbits:
            self._next_rabbits = now + RABBITS_EVERY
        if want_state:
            self._next_state = now + STATE_EVERY
        threading.Thread(target=self._work, args=(key, want_rabbits, want_state, place), daemon=True,
                         name="wdgwars-map").start()
        self.timer.start()
        return True

    def _work(self, key, want_rabbits, want_state, place):
        result = {"place": place}
        try:
            if want_rabbits:
                result["rabbits"] = fetch_rabbits(key, self._ask)
            if want_state:
                lat, lon = place if place is not None else (None, None)
                result["state"] = fetch_state(key, lat, lon, self._ask)
        except Exception as exc:        # no internet, a refused connection, a broken answer: try later
            result["error"] = str(exc)[:120]
        with self._lock:
            self._result = result

    def _collect(self):
        with self._lock:
            result, self._result = self._result, None
        if result is None:
            return
        self.timer.stop()
        self._busy = False
        now = self.clock()
        if "error" in result:
            self.note = "offline"
            self.changed.emit()
            return
        statuses = []
        state_shape = None
        if "rabbits" in result:
            status, rabbits = result["rabbits"]
            statuses.append(status)
            if rabbits is not None:
                self.rabbits = rabbits
        if "state" in result:
            status, state, state_shape = result["state"]
            statuses.append(status)
            if state is not None:
                self.place = result["place"]
                self.me = {k: state[k] for k in ("player", "team", "level", "rank", "of")}
                self.unread = state["unread"]
                if state["tiles_known"]:
                    self.tiles_known = True
                    self.tiles = state["tiles"]
        if 429 in statuses:
            self._next_rabbits = max(self._next_rabbits, now + 15 * 60)
            self._next_state = max(self._next_state, now + 15 * 60)
            self.note = "busy"
        elif any(s in (401, 403) for s in statuses):
            self.note = "key refused"
        elif all(s == 200 for s in statuses):
            self.note = ""
            self.when = now
            self._save(state_shape)
        else:
            self.note = "error %s" % ",".join(str(s) for s in statuses if s != 200)
        self.changed.emit()

    def words(self):
        """One line for the map: what the layer shows, or why it cannot."""
        if self.note == "no key":
            return "WDGWars: add your API key in Settings > API Keys"
        if self.note == "key refused":
            return "WDGWars did not accept the API key"
        bits = []
        if self.me.get("team"):
            bits.append(self.me["team"])
        if self.me.get("rank"):
            bits.append("#%s%s" % (self.me["rank"], " of %s" % self.me["of"] if self.me.get("of") else ""))
        bits.append("%d target%s" % (len(self.rabbits), "" if len(self.rabbits) == 1 else "s"))
        if self.tiles:
            bits.append("%d territory tile%s" % (len(self.tiles), "" if len(self.tiles) == 1 else "s"))
        if self.note in ("offline", "busy") or self.note.startswith("error"):
            bits.append("last seen %s" % (time.strftime("%H:%M", time.localtime(self.when)) if self.when
                                          else "never"))
        elif not self.when:
            bits.append("asking…")
        return "WDGWars  ·  " + "  ·  ".join(bits)

    def stop(self):
        self.timer.stop()


def demo_ask():
    """Demo mode only: a made-up WDGWars around wherever the map is, so the layer can be seen with no account."""
    import random
    where = {"place": (40.0150, -105.2705)}

    def ask(method, url, headers, body=None, timeout=15, agent=None):
        rng = random.Random(7)
        lat0, lon0 = where["place"]
        if "lat=" in url:
            query = dict(part.split("=") for part in url.split("?", 1)[1].split("&"))
            lat0, lon0 = where["place"] = float(query["lat"]), float(query["lng"])
        if "/api/rabbits" in url:
            body = {"ok": True, "rabbits": [{"lat": lat0 + rng.uniform(-0.02, 0.02),
                                             "lng": lon0 + rng.uniform(-0.03, 0.03),
                                             "name": "Rabbit %d" % (i + 1)} for i in range(4)]}
        else:
            step = 0.004
            tiles = []
            for row in range(-4, 5):
                for col in range(-5, 6):
                    if rng.random() < 0.45:
                        continue
                    s0, w0 = lat0 + row * step, lon0 + col * step * 1.3
                    tiles.append({"bbox": [s0, w0, s0 + step, w0 + step * 1.3],
                                  "team": rng.choice(["Arcanum", "Crusade", "Technocracy"]),
                                  "strength": round(rng.uniform(0.2, 1.0), 2)})
            body = {"ok": True, "me": {"username": "demo", "level": 7, "team": "Technocracy"},
                    "uconsole_rank": {"position": 12, "of": 240}, "decay_nearby": tiles}
        return 200, json.dumps(body).encode()
    return ask


def for_controller(ctl):
    """The one Wars every map shares, made the first time a page asks."""
    wars = getattr(ctl, "wars_layer", None)
    if wars is None:
        wars = Wars(ctl.root, accounts=ctl.accounts if not ctl.demo else (lambda: {"wdgwars_key": "demo"}),
                    ask=demo_ask() if ctl.demo else None)
        ctl.wars_layer = wars
    return wars


def team_color(team, mine):
    """A steady colour per team, from the theme. Your own team is always the accent."""
    from . import theme
    if mine and team and team == mine:
        return theme.GOLD
    named = {"arcanum": theme.VIOLET, "crusade": theme.RED, "technocracy": theme.CYAN}
    if team and team.lower() in named:
        return named[team.lower()]
    choices = (theme.BLUE, theme.PINK, theme.ORANGE, theme.LIME, theme.GREEN, theme.AMBER)
    if not team:
        return theme.MUTED
    return choices[int(hashlib.md5(team.encode()).hexdigest(), 16) % len(choices)]


__all__ = ["Wars", "agent", "demo_ask", "for_controller", "fetch_rabbits", "fetch_state", "read_rabbits", "read_state", "read_tiles", "team_color"]
