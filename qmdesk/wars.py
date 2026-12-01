"""WDGWars on the map: who holds which ground, the White Rabbit targets, and your own ground that is wearing off.

WDGWars answers three questions with the player's own API key: /api/member-territories?bbox= (every team's cells in
the part of the world the map shows, each tagged with the team that holds it, as the portal's own map draws them),
/api/rabbits (the targets to chase) and /api/game-state?lat=&lng= (the player's team and rank, and their own cells
near that place that are wearing off). Territory is a grid: a cell is given by its south-west corner (lat, lng) and
the answer's grid_lat x grid_lng size (0.02 x 0.02 degrees in late 2026). Zoomed far out (below 6) the site sends
each team's outline instead of cells. The site keeps a snapshot refreshed every 5 minutes, so asking more often than
that only when the map moves is plenty.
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
TERRITORY_EVERY = 300       # and about who holds the ground on the map (the site's snapshot is 5 minutes old at most)
TERRITORY_PATH = "/api/member-territories"
GRID = 0.02                 # the portal's territory cell, in degrees, when an answer does not say
MAX_SPAN = 30.0             # degrees: a map showing more than this asks only around its centre
SOLO = "Solo players"       # cells held by players with no team
MOVED_KM = 1.5              # a new place this far away asks the game state again sooner
FILE = "map.json"
CELLS = "territory.json"    # every team's cells, kept apart: large, and written only when they change
MAX_TILES = 20000           # cells read from one answer
MAX_KEPT = 50000            # cells kept on disk from every area seen, so the territory is there with no internet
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
    for key in ("team", "gang", "team_name", "owner_team", "faction", "crew", "clan", "owner"):
        value = item.get(key)
        if isinstance(value, dict):
            value = value.get("name") or value.get("tag")
        if value not in (None, ""):
            if isinstance(value, int) and value in stats.FACTIONS:
                return stats.FACTIONS[value]
            return str(value)[:40]
    return ""


def _color(item):
    """The team's own colour on the portal ("#rrggbb"), when the answer carries it."""
    for key in ("color", "colour", "team_color", "team_colour", "gang_color", "fill"):
        value = item.get(key)
        if isinstance(value, str) and len(value) in (7, 9) and value.startswith("#"):
            try:
                int(value[1:], 16)
            except ValueError:
                continue
            return value[:7].lower()
    for key in ("team", "gang", "owner_team"):
        value = item.get(key)
        if isinstance(value, dict):
            found = _color(value)
            if found:
                return found
    return ""


def _owner(item):
    """Who took the cell (a player), when the answer says and it is not just the team again."""
    for key in ("owner", "player", "username", "user", "captured_by", "holder", "nick", "last_scanner"):
        value = item.get(key)
        if isinstance(value, dict):
            value = value.get("username") or value.get("name") or value.get("nick")
        if isinstance(value, str) and value.strip():
            return value.strip()[:40]
    return ""


def _count(item):
    for key in ("aps", "ap_count", "ap", "networks", "count", "nets", "points"):
        value = _num(item.get(key))
        if value is not None and value >= 0:
            return int(value)
    return None


STATES = ("fresh", "decaying", "critical", "vulnerable")


def _state(item):
    """fresh / decaying / critical / vulnerable, from the portal's flags or words; "" when it does not say."""
    if item.get("vulnerable") is True:
        return "vulnerable"
    if item.get("critical") is True:
        return "critical"
    if item.get("decaying") is True:
        return "decaying"
    for key in ("state", "status", "phase", "decay_state"):
        value = item.get(key)
        if isinstance(value, str) and value.lower() in STATES:
            return value.lower()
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
        # The portal's own grid: a bare corner is the 0.01 degree cell north-east of it.
        return lat, lon, min(90.0, lat + GRID), min(180.0, lon + GRID)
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


def _cell_key(key):
    """A cell named by its corner, as a dict key: "52.23,21.01", "52.23:21.01", "52.23_21.01" or "5223:2101"."""
    if not isinstance(key, str):
        return None
    for sep in (",", ":", "_", "|", ";", " "):
        if sep in key:
            a, b = key.split(sep, 1)
            lat, lon = _num(a), _num(b)
            if lat is None or lon is None:
                return None
            if "." not in key and (abs(lat) > 90 or abs(lon) > 180):
                lat, lon = lat * GRID, lon * GRID       # grid indices rather than degrees
            return _point((lat, lon))
    return None


def _items(value):
    """The cells in an answer, whichever way it lists them: a list, GeoJSON features, or a dict keyed by cell."""
    if isinstance(value, dict):
        if isinstance(value.get("features"), list):
            value = value["features"]
        else:
            items = []
            for key, item in value.items():
                corner = _cell_key(key)
                if corner is None:
                    continue
                item = dict(item) if isinstance(item, dict) else {"team": item}
                item.setdefault("lat", corner[0])
                item.setdefault("lng", corner[1])
                items.append(item)
            return items
    if not isinstance(value, list):
        return []
    items = []
    for item in value:
        if isinstance(item, dict) and isinstance(item.get("properties"), dict):
            merged = dict(item["properties"])
            merged["geometry"] = item.get("geometry")
            item = merged
        elif isinstance(item, (list, tuple)) and len(item) >= 2 and _point(item) is not None:
            item = {"lat": item[0], "lng": item[1], "team": item[2] if len(item) > 2 else ""}
        items.append(item)
    return items


def read_tiles(items, team="", color=""):
    """[{"box": (s, w, n, e)} or {"ring": [...]}, "team", "strength", "owner", "aps", "state", "color"], and
    how many could not be read. team/color fill in for cells that do not say whose they are (your own cells)."""
    tiles, unread = [], 0
    for item in _items(items):
        if not isinstance(item, dict):
            unread += 1
            continue
        ring = _ring(item)
        box = None if ring else _box(item)
        if ring is None and box is None:
            unread += 1
            continue
        tiles.append({"box": box, "ring": ring, "team": _team(item) or team, "strength": _strength(item),
                      "owner": _owner(item), "aps": _count(item), "state": _state(item),
                      "color": _color(item) or (color if not _team(item) else "")})
        if len(tiles) >= MAX_TILES:
            break
    return tiles, unread


def read_member_territories(data):
    """The portal's own territory answer: {grid_lat, grid_lng, gangs: {id: {name, color}}, cells: [{lat, lng,
    gang_id, count, users, ...}], solo_cells: [[lat, lng]], gang_hulls: [{gang_id, hull: [[lat, lng]]}]}."""
    glat = _num(data.get("grid_lat")) or GRID
    glng = _num(data.get("grid_lng")) or GRID
    if not (0 < glat <= 5 and 0 < glng <= 5):
        glat = glng = GRID
    gangs = {}
    raw = data.get("gangs")
    for gid, gang in (raw.items() if isinstance(raw, dict) else []):
        if isinstance(gang, dict):
            gangs[str(gid)] = (str(gang.get("name") or "Team #%s" % gid)[:40], _color(gang))
    tiles, unread = [], 0

    def team_of(item):
        gid = item.get("gang_id")
        name, color = gangs.get(str(gid), ("", ""))
        name = name or (str(item.get("gang"))[:40] if item.get("gang") else "") or (
            "Team #%s" % gid if gid not in (None, 0, "0", "") else "")
        return name, _color(item) or color

    for item in data.get("cells") if isinstance(data.get("cells"), list) else []:
        corner = _point(item) if isinstance(item, dict) else None
        if corner is None:
            unread += 1
            continue
        name, color = team_of(item)
        lat, lon = corner
        users = _num(item.get("users"))
        tiles.append({"box": (lat, lon, lat + glat, lon + glng), "ring": None, "team": name or SOLO,
                      "strength": None, "owner": "", "aps": _count(item), "state": "", "color": color,
                      "users": int(users) if users is not None else None,
                      "towers": int(_num(item.get("towers")) or 0)})
        if len(tiles) >= MAX_TILES:
            break
    for item in data.get("solo_cells") if isinstance(data.get("solo_cells"), list) else []:
        corner = _point(item)
        if corner is None or len(tiles) >= MAX_TILES:
            continue
        lat, lon = corner
        tiles.append({"box": (lat, lon, lat + glat, lon + glng), "ring": None, "team": SOLO, "strength": None,
                      "owner": "", "aps": None, "state": "", "color": ""})
    for item in data.get("gang_hulls") if isinstance(data.get("gang_hulls"), list) else []:
        if not isinstance(item, dict):
            continue
        ring = _ring({"polygon": item.get("hull")})
        if ring is None:
            unread += 1
            continue
        name, color = team_of(item)
        tiles.append({"box": None, "ring": ring, "team": name or SOLO, "strength": None, "owner": "",
                      "aps": None, "state": "", "color": color, "hull": True})
    return tiles, unread


def read_territory(data):
    """Every team's cells from /api/member-territories (or another territory answer), and how many could not be
    read."""
    if isinstance(data, dict) and ("grid_lat" in data or "gangs" in data or "solo_cells" in data
                                   or "gang_hulls" in data):
        return read_member_territories(data)
    if isinstance(data, list):
        # /api/territories: one outline per team, [{name, color, hull: [[lat, lng], ...]}].
        if data and isinstance(data[0], dict) and "hull" in data[0]:
            data = [dict(item, polygon=item.get("hull"), team=item.get("name") or item.get("gang"))
                    for item in data if isinstance(item, dict)]
        return read_tiles(data)
    if not isinstance(data, dict):
        return [], 0
    for key in ("territories", "territory", "cells", "tiles", "zones", "areas", "features", "data", "items",
                "results", "map"):
        value = data.get(key)
        if isinstance(value, dict) and key in ("data", "map", "results"):
            return read_territory(value)
        if isinstance(value, (list, dict)) and value:
            if key == "features" or isinstance(value, list):
                return read_tiles(data if key == "features" else value)
            return read_tiles(value)
    if data.get("type") == "FeatureCollection":
        return read_tiles(data)
    return read_tiles(data)          # a dict keyed by cell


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
    color = _color(me)
    found = None
    for key in ("decay_nearby", "territory", "territories", "tiles"):
        if isinstance(data.get(key), (list, dict)):
            found = key if found is None else found
    # Cells in decay_nearby are the player's own team's (the site only warns you about your own ground).
    tiles, unread = read_tiles(data.get(found), team, color) if found else ([], 0)
    for tile in tiles:
        if not tile["state"]:
            tile["state"] = "decaying"
    return {"player": str(me.get("username") or "")[:40], "team": team, "color": color, "level": me.get("level"),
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


def area(bounds, centre=None):
    """The part of the world to ask about: the map's bounds, rounded out to whole cells, at most MAX_SPAN wide."""
    if bounds is None:
        if centre is None:
            return None
        bounds = (centre[0] - 0.05, centre[1] - 0.07, centre[0] + 0.05, centre[1] + 0.07)
    s, w, n, e = bounds
    if n - s > MAX_SPAN or e - w > MAX_SPAN:
        lat, lon = centre if centre is not None else ((s + n) / 2, (w + e) / 2)
        half = MAX_SPAN / 2
        s, w, n, e = lat - half, lon - half, lat + half, lon + half
    snap = lambda v, up: round((math.ceil(v / GRID) if up else math.floor(v / GRID)) * GRID, 2)
    return (max(-90.0, snap(s, False)), max(-180.0, snap(w, False)),
            min(90.0, snap(n, True)), min(180.0, snap(e, True)))


def covers(outer, inner):
    return (outer is not None and inner is not None and outer[0] <= inner[0] and outer[1] <= inner[1]
            and outer[2] >= inner[2] and outer[3] >= inner[3])


def fetch_territories(key, bounds, ask=None, zoom=12):
    """Every team's cells inside bounds (south, west, north, east), as the portal's map asks for them: compact,
    for this zoom (the site sends outlines instead of cells below 6), bbox as west,south,east,north."""
    s, w, n, e = bounds
    query = "?compact=1&slim=1&zoom=%d&bbox=%.4f,%.4f,%.4f,%.4f" % (max(0, min(22, int(zoom))), w, s, e, n)
    status, data = _ask(TERRITORY_PATH + query, key, ask)
    if status == 200 and data is not None and not (isinstance(data, dict) and data.get("ok") is False):
        tiles, unread = read_territory(data)
        return status, {"tiles": tiles, "unread": unread}, shape(data)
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
        self.territory = []             # every team's cells in the area last asked about
        self.territory_area = None      # (s, w, n, e) that answer covers
        self.territory_note = ""        # "" when it worked; else why there is no territory (no route, refused...)
        self.territory_unread = 0
        self._next_territory = 0.0
        self._zoom = 12
        self._cells_zoom = None         # True when the territory on hand is cells (zoom 6+), False for outlines
        self.territory_when = 0.0       # when the territory was last asked about
        self._region = None             # a region to keep for offline use, asked after the question in flight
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
        self.tiles = self._read_saved(data.get("tiles"))
        try:
            kept = json.loads((self.path.parent / CELLS).read_text())
        except (OSError, ValueError):
            kept = {}
        if not isinstance(kept, dict):
            kept = {}
        # Cells kept before territory.json existed lived in map.json.
        self.territory = self._read_saved(kept.get("cells", data.get("territory")))
        area_ = data.get("territory_area")
        self.territory_area = tuple(area_) if isinstance(area_, list) and len(area_) == 4 else None
        self.territory_when = float(data.get("territory_when") or 0)
        self.me = data.get("me") if isinstance(data.get("me"), dict) else {}
        self.when = float(data.get("when") or 0)
        self.tiles_known = bool(data.get("tiles_known"))

    @staticmethod
    def _read_saved(items):
        tiles = []
        for t in items if isinstance(items, list) else []:
            if isinstance(t, dict) and (t.get("box") or t.get("ring")):
                tiles.append({"box": tuple(t["box"]) if t.get("box") else None,
                              "ring": [tuple(c) for c in t["ring"]] if t.get("ring") else None,
                              "team": t.get("team", ""), "strength": t.get("strength"),
                              "owner": t.get("owner", ""), "aps": t.get("aps"), "state": t.get("state", ""),
                              "color": t.get("color", ""), "users": t.get("users"), "towers": t.get("towers"),
                              "seen": t.get("seen", 0)})
        return tiles

    def _save(self, state_shape, territory_shape=None, cells=False):
        data = {"when": self.when, "rabbits": self.rabbits, "tiles": self.tiles, "me": self.me,
                "tiles_known": self.tiles_known,
                "territory_area": list(self.territory_area) if self.territory_area else None,
                "territory_when": self.territory_when}
        try:
            old = json.loads(self.path.read_text())
        except (OSError, ValueError):
            old = {}
        for name in ("game_state_shape", "territory_shape"):
            if isinstance(old, dict) and name in old:
                data[name] = old[name]
        if state_shape is not None:
            data["game_state_shape"] = state_shape
        if territory_shape is not None:
            data["territory_shape"] = territory_shape
        files = [(self.path, data)]
        if cells:
            files.append((self.path.parent / CELLS, {"cells": [dict(t, box=list(t["box"]) if t.get("box") else None)
                                                               for t in self.territory]}))
        for path, value in files:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_suffix(".part")
                tmp.write_text(json.dumps(value, separators=(",", ":")))
                os.replace(tmp, path)
            except OSError:
                pass

    # Asking
    def has_key(self):
        try:
            return keys.configured(self._accounts(), "wdgwars")
        except Exception:
            return False

    def poll(self, place=None, bounds=None, zoom=12):
        """Called often by whichever map shows the layer: asks the site only when it is due.
        bounds (south, west, north, east) is what the map shows, so the territory asked about is what you see."""
        if self._busy:
            return False
        now = self.clock()
        moved = place is not None and km(place, self.place) > MOVED_KM
        want_rabbits = now >= self._next_rabbits
        want_state = now >= self._next_state or (moved and now >= self._next_state - STATE_EVERY + 15)
        wanted = area(bounds, place)
        # Crossing zoom 6 changes what the site sends (outlines or cells), as does leaving the area asked about.
        stale = (not covers(self.territory_area, wanted) or
                 (self._cells_zoom is not None and (int(zoom) >= 6) != self._cells_zoom))
        want_territory = wanted is not None and self.territory_note != "no route" and (
            now >= self._next_territory or (stale and now >= self._next_territory - TERRITORY_EVERY + 3))
        if not (want_rabbits or want_state or want_territory):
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
        if want_territory:
            self._next_territory = now + TERRITORY_EVERY
            # Ask a little more than the screen, so a small pan or a turn of the screen needs no new question.
            s, w, n, e = wanted
            dy, dx = (n - s) * 0.25, (e - w) * 0.25
            wanted = area((s - dy, w - dx, n + dy, e + dx), place)
            self._zoom = zoom
        threading.Thread(target=self._work, args=(key, want_rabbits, want_state, place,
                                                  wanted if want_territory else None),
                         daemon=True, name="wdgwars-map").start()
        self.timer.start()
        return True

    def _work(self, key, want_rabbits, want_state, place, territory=None):
        result = {"place": place}
        try:
            if territory is not None:
                result["territory"] = (territory,) + fetch_territories(key, territory, self._ask, self._zoom)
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
        state_shape = territory_shape = None
        cells = False
        if "territory" in result:
            asked, status, found, territory_shape = result["territory"]
            if status == 200 and found is not None:
                self._merge(found["tiles"], asked, int(self._zoom) >= 6, now)
                cells = True
                self.territory_area = asked
                self.territory_when = now
                self._cells_zoom = int(self._zoom) >= 6
                self.territory_unread = found["unread"]
                self.territory_note = ""
            elif status == 404:
                # This account or server has no territory feed: stop asking, say so, keep the rest working.
                self.territory_note = "no route"
                self.territory, self.territory_area = [], None
                cells = True
            elif status in (401, 403):
                self.territory_note = "refused"
            elif status == 429:
                self._next_territory = max(self._next_territory, now + 15 * 60)
            if status not in (200, 404):
                statuses.append(status)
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
                self.me = {k: state[k] for k in ("player", "team", "color", "level", "rank", "of")}
                self.unread = state["unread"]
                if state["tiles_known"]:
                    self.tiles_known = True
                    self.tiles = state["tiles"]
        if not statuses:
            statuses = [200]
        if 429 in statuses:
            self._next_rabbits = max(self._next_rabbits, now + 15 * 60)
            self._next_state = max(self._next_state, now + 15 * 60)
            self.note = "busy"
        elif any(s in (401, 403) for s in statuses):
            self.note = "key refused"
        elif all(s == 200 for s in statuses):
            self.note = ""
            self.when = now
            self._save(state_shape, territory_shape, cells)
        else:
            self.note = "error %s" % ",".join(str(s) for s in statuses if s != 200)
        self.changed.emit()
        if self._region is not None:
            self.fetch_region(self._region)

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
        if self.territory:
            teams = len({t["team"] for t in self.territory if t.get("team")})
            bits.append("%d cell%s held by %d team%s" % (len(self.territory), "" if len(self.territory) == 1 else "s",
                                                       teams, "" if teams == 1 else "s"))
        elif self.territory_note == "no route":
            bits.append("no territory feed")
        if self.territory and self.territory_when and self.clock() - self.territory_when > 15 * 60:
            bits.append("territory as of %s" % time.strftime("%d %b %H:%M", time.localtime(self.territory_when)))
        bits.append("%d target%s" % (len(self.rabbits), "" if len(self.rabbits) == 1 else "s"))
        if self.tiles:
            bits.append("%d of yours wearing off" % len(self.tiles))
        if self.note in ("offline", "busy") or self.note.startswith("error"):
            bits.append("last seen %s" % (time.strftime("%H:%M", time.localtime(self.when)) if self.when
                                          else "never"))
        elif not self.when:
            bits.append("asking…")
        return "WDGWars  ·  " + "  ·  ".join(bits)

    def stop(self):
        self.timer.stop()

    # What the map asks
    def _merge(self, tiles, asked, cells, now):
        """Fold a new answer into what is kept: the cells inside the area asked about are replaced by the answer's,
        cells elsewhere stay (seen before, kept for when there is no internet). Team outlines (zoomed far out) replace
        the outlines kept. The oldest cells go first when there are too many."""
        hulls = [t for t in tiles if t.get("ring")]
        fresh = [dict(t, seen=now) for t in tiles if t.get("box")]
        kept = [t for t in self.territory if t.get("box")]
        old_hulls = [t for t in self.territory if t.get("ring")]
        if cells or fresh:
            s, w, n, e = asked
            kept = [t for t in kept if not (s <= t["box"][0] and t["box"][2] <= n + 1e-9 and w <= t["box"][1]
                                            and t["box"][3] <= e + 1e-9)]
            kept += fresh
            if len(kept) > MAX_KEPT:
                kept.sort(key=lambda t: t.get("seen", 0))
                kept = kept[-MAX_KEPT:]
        if hulls or not cells:
            old_hulls = hulls
        self.territory = kept + old_hulls

    def fetch_region(self, bounds):
        """Keep the territory of a whole region (an offline map being saved), asked in the background now."""
        wanted = area(bounds)
        if wanted is None or self.territory_note == "no route" or not self.has_key():
            return False
        if self._busy:
            self._region = wanted
            return True
        self._region = None
        key = self._accounts()["wdgwars_key"]
        self._busy = True
        self._zoom = 12
        threading.Thread(target=self._work, args=(key, False, False, None, wanted), daemon=True,
                         name="wdgwars-region").start()
        self.timer.start()
        return True

    @staticmethod
    def _inside(tile, lat, lon):
        if tile.get("box"):
            s, w, n, e = tile["box"]
            return s <= lat <= n and w <= lon <= e
        ring = tile.get("ring") or []
        inside = False
        j = len(ring) - 1
        for i in range(len(ring)):
            (yi, xi), (yj, xj) = ring[i], ring[j]
            if (yi > lat) != (yj > lat) and lon < (xj - xi) * (lat - yi) / ((yj - yi) or 1e-12) + xi:
                inside = not inside
            j = i
        return inside

    def tile_at(self, lat, lon):
        """Who holds this spot: the territory cell there, with your own wear-off warning folded in; or None."""
        held = next((t for t in self.territory if self._inside(t, lat, lon)), None)
        mine = next((t for t in self.tiles if self._inside(t, lat, lon)), None)
        if held is None and mine is None:
            return None
        found = dict(held or mine)
        if mine is not None:
            found["state"] = mine.get("state") or found.get("state", "")
            found["team"] = found.get("team") or mine.get("team", "")
            if mine.get("strength") is not None:
                found["strength"] = mine["strength"]
        return found

    @staticmethod
    def _in(tiles, bounds):
        if bounds is None:
            return list(tiles)
        found = []
        for tile in tiles:
            s, w, n, e = tile["box"] if tile.get("box") else (
                min(c[0] for c in tile["ring"]), min(c[1] for c in tile["ring"]),
                max(c[0] for c in tile["ring"]), max(c[1] for c in tile["ring"]))
            if not (n < bounds[0] or s > bounds[2] or e < bounds[1] or w > bounds[3]):
                found.append(tile)
        return found

    def legend(self, bounds=None):
        """[(team, colour, cells)] for the cells in bounds (or all), biggest first, your own team flagged."""
        counts = {}
        colors = {}
        for tile in self._in(self.territory, bounds) or self._in(self.tiles, bounds):
            team = tile.get("team") or "Unclaimed"
            counts[team] = counts.get(team, 0) + 1
            if tile.get("color") and team not in colors:
                colors[team] = tile["color"]
        mine = self.me.get("team")
        return [(team, colors.get(team) or team_color(team, mine, ""), n)
                for team, n in sorted(counts.items(), key=lambda kv: (kv[0] != mine, -kv[1], kv[0]))]


def demo_ask():
    """Demo mode only: a made-up WDGWars around wherever the map is, so the layer can be seen with no account."""
    import random
    where = {"place": (40.0150, -105.2705)}
    teams = (("Arcanum", "#a970ff"), ("Crusade", "#ff4d5e"), ("Technocracy", "#2ad4ff"), ("Night Owls", "#ffb02e"))

    def owner(row, col):
        rng = random.Random(row * 7919 + col)
        if rng.random() < 0.22:
            return None
        # Teams hold whole neighbourhoods, as on the real map, with ragged edges where they fight.
        pick = (row // 3 + col // 4 + (1 if rng.random() < 0.18 else 0)) % len(teams)
        return teams[pick], rng

    def ask(method, url, headers, body=None, timeout=15, agent=None):
        rng = random.Random(7)
        lat0, lon0 = where["place"]
        query = dict(part.split("=", 1) for part in url.split("?", 1)[1].split("&")) if "?" in url else {}
        if "lat" in query:
            lat0, lon0 = where["place"] = float(query["lat"]), float(query["lng"])
        if "/api/rabbits" in url:
            body = {"ok": True, "rabbits": [{"lat": lat0 + rng.uniform(-0.02, 0.02),
                                             "lng": lon0 + rng.uniform(-0.03, 0.03),
                                             "name": "Rabbit %d" % (i + 1)} for i in range(4)]}
        elif TERRITORY_PATH in url:
            w, s, e, n = (float(v) for v in query["bbox"].split(","))
            cells, solo = [], []
            for row in range(int(math.floor(s / GRID)), int(math.ceil(n / GRID))):
                for col in range(int(math.floor(w / GRID)), int(math.ceil(e / GRID))):
                    held = owner(row, col)
                    if held is None:
                        continue
                    (team, _color), cell = held
                    if cell.random() < 0.06:
                        solo.append([round(row * GRID, 2), round(col * GRID, 2)])
                        continue
                    cells.append({"lat": round(row * GRID, 2), "lng": round(col * GRID, 2),
                                  "count": cell.randint(3, 240), "users": cell.randint(1, 4), "user_id": 0,
                                  "towers": 0, "gang_id": teams.index((team, _color)) + 1})
            body = {"ok": True, "grid_lat": GRID, "grid_lng": GRID, "cells": cells, "solo_cells": solo,
                    "gang_hulls": [],
                    "gangs": {str(i + 1): {"name": name, "color": color, "members": 3 + 5 * i}
                              for i, (name, color) in enumerate(teams)}}
        else:
            row0, col0 = int(math.floor(lat0 / GRID)), int(math.floor(lon0 / GRID))
            tiles = []
            for row in range(row0 - 6, row0 + 7):
                for col in range(col0 - 8, col0 + 9):
                    held = owner(row, col)
                    if held is None or held[0][0] != "Technocracy" or held[1].random() < 0.55:
                        continue
                    state = held[1].choice(["decaying", "critical", "vulnerable"])
                    tiles.append({"lat": round(row * GRID, 2), "lng": round(col * GRID, 2),
                                  "critical": state == "critical", "vulnerable": state == "vulnerable"})
            body = {"ok": True, "me": {"username": "demo", "level": 7, "team": {"name": "Technocracy",
                                                                                 "color": "#2ad4ff"}},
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


def team_color(team, mine, site=""):
    """The team's colour: the portal's own when it said, so the map looks like the site; else a steady one from the
    theme. With no colour from the site your own team is the accent."""
    from . import theme
    if site:
        return site
    if mine and team and team == mine:
        return theme.GOLD
    named = {"arcanum": theme.VIOLET, "crusade": theme.RED, "technocracy": theme.CYAN}
    if team and team.lower() in named:
        return named[team.lower()]
    choices = (theme.BLUE, theme.PINK, theme.ORANGE, theme.LIME, theme.GREEN, theme.AMBER)
    if not team:
        return theme.MUTED
    return choices[int(hashlib.md5(team.encode()).hexdigest(), 16) % len(choices)]


def detail(tile, mine=""):
    """Words for a tapped cell: whose it is, who took it, how many networks, and how it is holding."""
    if tile is None:
        return ""
    team = tile.get("team") or "Unclaimed"
    lines = ["%s%s" % (team, "  (your team)" if mine and team == mine else "")]
    bits = []
    if tile.get("owner") and tile["owner"] != team:
        bits.append("taken by %s" % tile["owner"])
    if tile.get("aps") is not None:
        bits.append("%d network%s" % (tile["aps"], "" if tile["aps"] == 1 else "s"))
    if tile.get("users"):
        bits.append("%d player%s" % (tile["users"], "" if tile["users"] == 1 else "s"))
    if tile.get("towers"):
        bits.append("%d relay tower%s" % (tile["towers"], "" if tile["towers"] == 1 else "s"))
    if bits:
        lines.append("  ·  ".join(bits))
    state = tile.get("state") or ""
    words = {"decaying": "Decaying: still full strength, scan it again to keep it fresh",
             "critical": "Critical: half strength, a rival needs fewer scans",
             "vulnerable": "Vulnerable: one rival scan takes it",
             "fresh": "Fresh"}
    if state in words:
        lines.append(words[state])
    elif tile.get("strength") is not None:
        lines.append("%d%% strength left" % round(tile["strength"] * 100))
    if tile.get("box"):
        s, w, n, e = tile["box"]
        lines.append("Cell %.2f, %.2f  ·  %.0f m across" % (s, w, (e - w) * 111320 * math.cos(math.radians(s))))
    return "\n".join(lines)


__all__ = ["Wars", "agent", "area", "covers", "demo_ask", "detail", "for_controller", "fetch_rabbits", "fetch_state",
           "fetch_territories", "read_rabbits", "read_state", "read_territory", "read_tiles", "team_color"]
