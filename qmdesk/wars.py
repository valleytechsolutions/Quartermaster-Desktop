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

Tens of thousands of cells can be kept, so nothing that runs on a GPS fix or a frame looks through them all: each
territory gets an Index (the cells by grid square, and numpy arrays to draw and count with), made in the background
with the answer it came from. The window only swaps the new territory in.
"""

import gc
import hashlib
import itertools
import json
import math
import os
from pathlib import Path
import platform
import sys
import threading
import time

import numpy as np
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
CELLS_VERSION = 2           # territory.json as a team table and short rows; version 1 was a list of tile dicts
CONVERT_AFTER = 10.0        # seconds after it is read that a territory.json of version 1 is written anew
MAX_TILES = 20000           # cells read from one answer
MAX_KEPT = 50000            # cells kept on disk from every area seen, so the territory is there with no internet
MAX_RABBITS = 500
STALE_S = 15 * 60           # territory older than this is shown with the time it is from
LOADING = "Loading WDGWars squares…"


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
    except (TypeError, ValueError, OverflowError):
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


# The territory, worked out once

KEY = 1 << 32           # a grid square's (row, column) as one number: row * KEY + column
# A box whose corner and size are this close to the grid's (a share of a square) is a grid cell: the site gives
# corners to six decimals, which on a grid of 1/120 of a degree is up to 6e-5 of a square off it.
ALIGN = 1e-4
EDGE = 3 * ALIGN        # a spot this close to a square's side (a share of a square) is looked for on both sides
SAME = 1e-9             # a box this close to the grid's size (a share of a square) is kept on disk as a short row
_SERIAL = itertools.count(1)
_NOWHERE = (math.nan,) * 4


def _inside(tile, lat, lon):
    if tile.get("box"):
        s, w, n, e = tile["box"]
        return s <= lat <= n and w <= lon <= e
    ring = tile.get("ring") or []
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        (yi, xi), (yj, xj) = ring[i][:2], ring[j][:2]
        if (yi > lat) != (yj > lat) and lon < (xj - xi) * (lat - yi) / ((yj - yi) or 1e-12) + xi:
            inside = not inside
        j = i
    return inside


def _grid_size(low, high):
    """The grid's size in degrees from boxes' sides (numpy arrays, south and north or west and east), or None: the
    size the answer gave, as near as the boxes tell it. Rounding finds the commonest size; then the size is the one
    that makes the most boxes' far sides from their near ones, out of that size as a decimal (0.02), as a whole
    fraction of a degree (1/120, which no decimal is) and the boxes' own average."""
    sizes = high - low
    if not len(sizes):
        return None
    values, counts = np.unique(np.round(sizes, 9), return_counts=True)
    best = float(values[np.argmax(counts)])
    if not best > 0:
        return None
    alike = np.abs(sizes - best) <= 1e-9
    choices = [best, float(np.mean(sizes[alike]))]
    whole = round(1.0 / best)
    if whole and abs(1.0 / whole - best) <= 1e-9:
        choices.insert(1, 1.0 / whole)
    low, high = low[alike], high[alike]
    made = [int(np.count_nonzero(low + size == high)) for size in choices]
    return choices[made.index(max(made))]


def _on_grid(s, w, n, e, glat, glng):
    """Which boxes are grid squares of this grid, and their rows and columns (numpy arrays): a corner within ALIGN of
    a square of the grid, measured in degrees (a share of a square), and the grid's size."""
    row, col = np.rint(s / glat), np.rint(w / glng)
    on = ((np.abs(s - row * glat) <= ALIGN * glat) & (np.abs(w - col * glng) <= ALIGN * glng)
          & (np.abs(n - s - glat) <= ALIGN * glat) & (np.abs(e - w - glng) <= ALIGN * glng))
    return on, row, col


def _corners(boxes, count):
    """(s, w, n, e) arrays, as one (4, count) array, from boxes of four numbers."""
    if not count:
        return np.empty((4, 0))
    flat = np.fromiter(itertools.chain.from_iterable(boxes), dtype=np.float64, count=4 * count)
    return np.ascontiguousarray(flat.reshape(count, 4).T)


class _Columns:
    """What an Index is made from, one entry a tile: corners (4, n) (a ring's bounding box), kind (1 box, 2 ring,
    0 neither), style (a number into styles, [(team, the site's colour or "")]), share (how strongly it is drawn:
    less as it wears off) and seen."""

    __slots__ = ("corners", "kind", "style", "styles", "share", "seen")

    def __init__(self, corners, kind, style, styles, share, seen):
        self.corners, self.kind, self.style, self.styles, self.share, self.seen = \
            corners, kind, style, styles, share, seen

    @classmethod
    def read(cls, tiles):
        """From tile dicts: a few microseconds a tile."""
        count = len(tiles)
        corners, kinds = [], []
        for t in tiles:
            box = t.get("box")
            if box and len(box) == 4:
                corners.append(box)
                kinds.append(1)
                continue
            ring = t.get("ring")
            if ring:
                lats = [c[0] for c in ring]
                lons = [c[1] for c in ring]
                corners.append((min(lats), min(lons), max(lats), max(lons)))
                kinds.append(2)
            else:
                corners.append(_NOWHERE)
                kinds.append(0)
        table = {}
        style = np.fromiter((table.setdefault((t.get("team") or "", t.get("color") or ""), len(table))
                             for t in tiles), dtype=np.int32, count=count)
        strengths = [t.get("strength") for t in tiles]
        share = np.ones(count, dtype=np.float32)
        if any(v is not None for v in strengths):
            share = np.fromiter((1.0 if v is None else 0.4 + 0.6 * max(0.0, min(1.0, v)) for v in strengths),
                                dtype=np.float32, count=count)
        seen = np.fromiter((t.get("seen") or 0 for t in tiles), dtype=np.float64, count=count)
        return cls(_corners(corners, count), np.array(kinds, dtype=np.int8), style, list(table), share, seen)

    def take(self, where):
        """These columns at some places only (a numpy array of indices)."""
        return _Columns(self.corners[:, where], self.kind[where], self.style[where], self.styles, self.share[where],
                        self.seen[where])

    @staticmethod
    def join(parts):
        """Columns one after another, their style tables made one."""
        table = {}
        styles = []
        for part in parts:
            remap = np.array([table.setdefault(k, len(table)) for k in part.styles] or [0], dtype=np.int32)
            styles.append(remap[part.style] if len(part.style) else part.style)
        return _Columns(np.concatenate([p.corners for p in parts], axis=1),
                        np.concatenate([p.kind for p in parts]), np.concatenate(styles).astype(np.int32),
                        list(table), np.concatenate([p.share for p in parts]),
                        np.concatenate([p.seen for p in parts]))


class Index:
    """A territory's tiles worked out once, so that a GPS fix, a tap, a frame of the map or its key never look
    through them all: the grid cells by (row, column) of the answer's grid, the few other shapes (team outlines far
    out, boxes off the grid) apart, and numpy arrays to draw and count with.

    Made for one list of tiles and kept with it. A territory is never changed in place, only replaced, and the new
    one gets a new Index, made in the background with the answer it came from. serial tells one apart from the
    next, for pictures and counts kept by the map, and a newer territory from an older one (the one read at start
    has its serial given). columns: the same tiles' _Columns, when known already."""

    def __init__(self, tiles, columns=None, serial=None):
        self.tiles = tiles
        self.serial = serial if serial is not None else next(_SERIAL)
        columns = columns if columns is not None else _Columns.read(tiles)
        if len(columns.kind) != len(tiles):
            columns = _Columns.read(tiles)
        self.s, self.w, self.n, self.e = columns.corners
        kinds = columns.kind
        self.boxed, self.ringed = kinds == 1, kinds == 2
        # Only the styles in use, so that teams counts the teams that hold something.
        used = np.unique(columns.style)
        if len(used) == len(columns.styles):
            self.style, self.styles = columns.style, list(columns.styles)
        else:
            remap = np.zeros(len(columns.styles), dtype=np.int32)
            remap[used] = np.arange(len(used), dtype=np.int32)
            self.style = remap[columns.style]
            self.styles = [columns.styles[k] for k in used.tolist()]
        self.teams = len({team for team, _color in self.styles if team})
        self.share, self.seen = columns.share, columns.seen
        self.columns = _Columns(columns.corners, kinds, self.style, self.styles, self.share, self.seen)
        # The grid: the commonest cell size among the boxes, as the answer gave it (GRID when there are none).
        self.glat = _grid_size(self.s[self.boxed], self.n[self.boxed]) or GRID
        self.glng = _grid_size(self.w[self.boxed], self.e[self.boxed]) or GRID
        on, row, col = _on_grid(self.s, self.w, self.n, self.e, self.glat, self.glng)
        on &= self.boxed
        where = np.flatnonzero(on)
        keys = row[where].astype(np.int64) * KEY + col[where].astype(np.int64)
        _unique, first = np.unique(keys, return_index=True)
        first = np.sort(first)
        # One tile a square, the first in the list: a later copy can never be the answer to "who holds this spot?"
        # (the first one holds it too), and drawn twice it would only darken the square.
        self.cells = where[first]                       # where each grid cell is in tiles, in list order
        self.row = row[self.cells].astype(np.int64)
        self.col = col[self.cells].astype(np.int64)
        self.keys = keys[first]
        self.cell_style = self.style[self.cells]
        self.cell_share = self.share[self.cells]
        self._at = dict(zip(self.keys.tolist(), self.cells.tolist()))
        # Everything else: team outlines and boxes off the grid, looked through in list order. Few.
        self._apart = np.flatnonzero((kinds > 0) & ~on)
        self.others = self._apart.tolist()

    def first_at(self, lat, lon):
        """Where in tiles the first tile holding (lat, lon) is, or None: what a look through every tile in order
        finds, without the look. A spot on a side or a corner is in more than one square: each is tried."""
        if not (math.isfinite(lat) and math.isfinite(lon)):
            return None
        best = None
        if self._at:
            r, c = lat / self.glat, lon / self.glng
            tiles = self.tiles
            for row in range(math.floor(r - EDGE), math.floor(r + EDGE) + 1):
                for col in range(math.floor(c - EDGE), math.floor(c + EDGE) + 1):
                    pos = self._at.get(row * KEY + col)
                    if pos is not None and (best is None or pos < best) and _inside(tiles[pos], lat, lon):
                        best = pos
        for pos in self.others:
            if best is not None and pos > best:
                break
            if _inside(self.tiles[pos], lat, lon):
                return pos
        return best

    def held(self, key):
        """The grid cell at key (row, column), or None."""
        pos = self._at.get(int(key[0]) * KEY + int(key[1]))
        return self.tiles[pos] if pos is not None else None

    def _touching(self, bounds, at=None):
        """Which tiles (or the tiles at some places) touch bounds (south, west, north, east): a numpy mask."""
        s, w, n, e = bounds
        if at is None:
            return (self.n >= s) & (self.s <= n) & (self.e >= w) & (self.w <= e)
        return (self.n[at] >= s) & (self.s[at] <= n) & (self.e[at] >= w) & (self.w[at] <= e)

    def view_key(self, bounds):
        """What decides which tiles touch bounds: the rows and columns of the grid they reach, and which of the
        other shapes they touch. Two bounds with the same key touch the same tiles, so what is counted for one holds
        for the other: the map's key is counted again when this changes, not for every pixel of a pan."""
        s, w, n, e = bounds
        key = (math.ceil(s / self.glat), math.floor(n / self.glat), math.ceil(w / self.glng),
               math.floor(e / self.glng))
        if self.others:
            key += (np.packbits(self._touching(bounds, self._apart)).tobytes(),)
        return key

    def latest(self, bounds):
        """When the tiles touching bounds were last heard of (the newest of their times), or 0 when none says (team
        outlines carry no time). A place not asked about since yesterday is as of yesterday, even when today's
        answer about somewhere else came a minute ago."""
        seen = self.seen[self._touching(bounds)]
        return float(seen.max()) if seen.size else 0.0

    def count(self, bounds=None):
        """[(team, the site's colour or "", tiles)] for the tiles touching bounds (south, west, north, east), or
        all of them, teams in the order first met in the list. A team's colour is the first one given for it."""
        if not len(self.tiles):
            return []
        if bounds is None:
            styles = self.style
        else:
            styles = self.style[self._touching(bounds)]
        if not styles.size:
            return []
        counts = np.bincount(styles, minlength=len(self.styles))
        present, first = np.unique(styles, return_index=True)
        teams = {}
        for k in present[np.argsort(first, kind="stable")].tolist():
            team, color = self.styles[k]
            team = team or "Unclaimed"
            row = teams.get(team)
            if row is None:
                teams[team] = [color, int(counts[k])]
            else:
                row[1] += int(counts[k])
                row[0] = row[0] or color
        return [(team, color, n) for team, (color, n) in teams.items()]


def merge(tiles, index, fresh, asked, cells, now):
    """A new answer folded into what is kept, as a new list and its Index (the list kept is never changed, so the
    map goes on drawing it meanwhile). The cells inside the area asked about are replaced by the answer's, as is any
    cell the answer has again; cells elsewhere stay (seen before, kept for when there is no internet). Team outlines
    (zoomed far out) replace the outlines kept. The oldest cells go first when there are too many.
    Runs in the background, where the answer is read."""
    if index is None or index.tiles is not tiles:
        index = Index(tiles)
    stamp = int(now)
    hulls = [t for t in fresh if t.get("ring")]
    boxes = [dict(t, seen=stamp) for t in fresh if t.get("box")]
    new = _Columns.read(boxes)
    keep = index.boxed.copy()
    if cells or boxes:
        s, w, n, e = asked
        keep &= ~((index.s >= s) & (index.n <= n + 1e-9) & (index.w >= w) & (index.e <= e + 1e-9))
        if boxes and len(index.keys):
            on, row, col = _on_grid(*new.corners, index.glat, index.glng)
            again = row[on].astype(np.int64) * KEY + col[on].astype(np.int64)
            keep[index.cells[np.isin(index.keys, again)]] = False
    kept = np.flatnonzero(keep)
    out = [tiles[i] for i in kept.tolist()] + boxes
    columns = _Columns.join([index.columns.take(kept), new])
    if len(out) > MAX_KEPT:
        last = np.argsort(columns.seen, kind="stable")[-MAX_KEPT:]
        out = [out[i] for i in last.tolist()]
        columns = columns.take(last)
    if hulls or not cells:
        out += hulls
        columns = _Columns.join([columns, _Columns.read(hulls)])
    else:
        rings = np.flatnonzero(index.ringed)
        out += [tiles[i] for i in rings.tolist()]
        columns = _Columns.join([columns, index.columns.take(rings)])
    return out, Index(out, columns)


# On disk: territory.json is {"version": 2, "grid": [lat, lng], "area", "when", "teams": [[name, colour]],
# "cells": [[lat, lng, team, aps, users, towers, seen]], "other": [[place in the list, tile]]}. A grid cell needs
# only its corner and its team; anything else (outlines, odd boxes, cells wearing off) is kept whole.

def _saved_box(value):
    if isinstance(value, (list, tuple)) and len(value) == 4:
        box = tuple(_num(v) for v in value)
        if None not in box:
            return box
    return None


def _saved_ring(value):
    if not isinstance(value, list) or len(value) < 3:
        return None
    ring = []
    for corner in value:
        if not isinstance(corner, (list, tuple)) or len(corner) < 2 or None in (_num(corner[0]), _num(corner[1])):
            return None
        ring.append(tuple(corner))
    return ring


def _read_one(t):
    """A tile as kept on disk, every part of it checked; None when it has no shape to draw."""
    box, ring = _saved_box(t.get("box")), _saved_ring(t.get("ring"))
    if box is None and ring is None:
        return None
    return {"box": box, "ring": ring, "team": t.get("team") or "", "strength": _num(t.get("strength")),
            "owner": t.get("owner", ""), "aps": t.get("aps"), "state": t.get("state", ""),
            "color": t.get("color") or "", "users": t.get("users"), "towers": t.get("towers"),
            "seen": _num(t.get("seen")) or 0}


def _read_saved(items):
    """Tiles as kept on disk (a list of tile dicts: map.json, and territory.json before version 2), each as
    _read_one reads it. Every user has tens of thousands kept this way, read as the app starts, so they are read as
    quickly as 0.2.37 read them: the squares' corners are checked all together, not one by one, and a list with
    anything odd in them is read again with care. An outline is read on its own."""
    if not isinstance(items, list):
        return []
    tiles = []
    for t in items:
        if not isinstance(t, dict):
            continue
        box = t.get("box")
        if type(box) is list and len(box) == 4 and not t.get("ring"):
            strength, seen = t.get("strength"), t.get("seen")
            tiles.append({"box": tuple(box), "ring": None, "team": t.get("team") or "",
                          "strength": strength if strength is None else _num(strength), "owner": t.get("owner", ""),
                          "aps": t.get("aps"), "state": t.get("state", ""), "color": t.get("color") or "",
                          "users": t.get("users"), "towers": t.get("towers"),
                          "seen": seen if type(seen) is float and seen - seen == 0 else _num(seen) or 0})
            continue
        tile = _read_one(t)
        if tile is not None:
            tiles.append(tile)
    corners = list(itertools.chain.from_iterable(t["box"] for t in tiles if t["box"] is not None))
    if not set(map(type, corners)) <= {float} or not np.isfinite(np.array(corners, dtype=np.float64)).all():
        tiles = [tile for tile in (_read_one(t) for t in items if isinstance(t, dict)) if tile is not None]
    return tiles


def _json(value):
    return json.dumps(value, separators=(",", ":"))


def _all_at_once(read, *args):
    """read(*args) with Python's cycle collector paused: a territory read from disk is a hundred thousand new objects
    or more, none of them in a cycle, and the collector walks through all of them again and again while they are
    made, a third of the time the reading takes. Other threads only miss a few collections meanwhile."""
    paused = gc.isenabled()
    gc.disable()
    try:
        return read(*args)
    finally:
        from . import qtgc
        if paused and not qtgc.active():
            gc.enable()


_SAVING = threading.Lock()
_written = {}                   # territory.json path: the serial of the territory last written there


def save_cells(path, tiles, area_=None, when=0.0, index=None):
    """Keep the territory on disk, compactly. Run in the background: tens of thousands of cells take a while, and
    they are written in slices so the window is never held up for long. One write at a time, and never an older
    territory over a newer one (each Index's serial is newer than the last's)."""
    index = index if index is not None and index.tiles is tiles else Index(tiles)
    path = Path(path)
    with _SAVING:
        if _written.get(str(path), 0) > index.serial:
            return
        try:
            glat, glng = index.glat, index.glng
            near_lat, near_lng = SAME * glat, SAME * glng
            teams, cells, other = {}, [], []
            for i, t in enumerate(tiles):
                box = t.get("box")
                if (box and len(box) == 4 and not t.get("ring") and t.get("strength") is None and not t.get("owner")
                        and not t.get("state") and abs(box[2] - box[0] - glat) <= near_lat
                        and abs(box[3] - box[1] - glng) <= near_lng):
                    team = teams.setdefault((t.get("team") or "", t.get("color") or ""), len(teams))
                    cells.append([box[0], box[1], team, t.get("aps"), t.get("users"), t.get("towers"),
                                  t.get("seen") or 0])
                else:
                    other.append([i, dict(t, box=list(box) if box else None)])
            head = {"version": CELLS_VERSION, "grid": [glat, glng], "area": list(area_) if area_ else None,
                    "when": when, "teams": [list(k) for k in teams], "other": other}
            parts = [_json(head)[:-1], ',"cells":[']
            for start in range(0, len(cells), 4000):
                parts.append(("," if start else "") + _json(cells[start:start + 4000])[1:-1])
            parts.append("]}")
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".part")
            tmp.write_text("".join(parts))
            os.replace(tmp, path)
            _written[str(path)] = index.serial
        except (OSError, TypeError, ValueError):
            pass                # kept in memory all the same; written with the next answer


def load_cells(path):
    """(tiles, area, when, columns) from territory.json, either version; None when there is none to read. columns
    are the tiles' _Columns for their Index, read straight from the short rows (None: to be read from the tiles)."""
    try:
        data = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    if data.get("version") != CELLS_VERSION:
        return _read_saved(data.get("cells")), None, 0.0, None   # version 1 kept no area of its own (map.json did)
    try:
        glat, glng = (float(v) for v in data["grid"])
        teams = [(str(name), str(color)) for name, color in data.get("teams") or []]
        names, colors = [name for name, _c in teams], [color for _n, color in teams]
        rows = data.get("cells") or []
        tiles = [{"box": (lat, lng, lat + glat, lng + glng), "ring": None, "team": names[k], "strength": None,
                  "owner": "", "aps": aps, "state": "", "color": colors[k], "users": users, "towers": towers,
                  "seen": seen}
                 for lat, lng, k, aps, users, towers, seen in rows]
        count = len(tiles)
        if count:
            lat, lng, team, _aps, _users, _towers, seen = zip(*rows)
            lat, lng = np.array(lat, dtype=np.float64), np.array(lng, dtype=np.float64)
            team = np.array(team, dtype=np.int32)
            if team.min() < 0:
                raise ValueError("team")
            columns = _Columns(np.stack([lat, lng, lat + glat, lng + glng]), np.ones(count, dtype=np.int8), team,
                               teams, np.ones(count, dtype=np.float32), np.array(seen, dtype=np.float64))
        else:
            columns = _Columns.read([])
        other = sorted(((int(i), item) for i, item in data.get("other") or [] if isinstance(item, dict)),
                       key=lambda pair: pair[0])
    except (TypeError, ValueError, KeyError, IndexError):
        return [], None, 0.0, None
    if other:
        # The few tiles kept whole go back where they were in the list.
        whole, at, places, read = [], 0, [], []
        for i, item in other:
            tile = _read_saved([item])
            if not tile:
                continue
            take = max(0, i - len(whole))
            whole += tiles[at:at + take]
            at += take
            places.append(len(whole))
            whole += tile
            read += tile
        tiles = whole + tiles[at:]
        joined = _Columns.join([columns, _Columns.read(read)])
        apart = np.zeros(len(tiles), dtype=bool)
        apart[places] = True
        order = np.empty(len(tiles), dtype=np.int64)
        order[~apart] = np.arange(count)
        order[apart] = count + np.arange(len(read))
        columns = joined.take(order)
    area_ = data.get("area")
    area_ = tuple(area_) if isinstance(area_, list) and len(area_) == 4 else None
    return tiles, area_, _num(data.get("when")) or 0.0, columns


class Wars(QObject):
    """The WDGWars layer's data: asked in the background while a map that shows it is open, kept on disk.

    territory is a list of tile dicts, replaced whole (never changed in place) whenever an answer comes; index()
    gives its Index, which is made again if territory is replaced by anything else."""

    changed = Signal()
    _index = None                   # the Index of territory
    _loaded = (None, None, None)    # the territory read at start: its tiles, their _Columns and its serial
    _index_lock = threading.Lock()  # each Wars has its own (this one serves a Wars made without __init__)
    _own = None                     # and of tiles, your own cells wearing off
    asking = False                  # a question about the territory is out
    territory_failed = False        # the last question about the territory came to nothing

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
        self._index_lock = threading.Lock()     # held while the territory's Index is made, here or in the background
        self._result = None
        self._load()
        self.timer = QTimer(self)
        self.timer.setInterval(250)
        self.timer.timeout.connect(self._collect)

    # On disk
    def _load(self):
        """What was kept, read as the app starts. The territory's Index is made in the background just after, as an
        answer's is (index() waits for it if it is wanted first), and a territory.json kept the old way (0.2.37 and
        before) is written the new way there too, a little later, so the next start reads it in a third of the time."""
        try:
            data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        self.rabbits = [r for r in data.get("rabbits", []) if isinstance(r, dict) and "lat" in r and "lon" in r]
        self.tiles = _read_saved(data.get("tiles"))
        kept = _all_at_once(load_cells, self.path.parent / CELLS)
        if kept is None:            # before territory.json, the cells were in map.json
            kept = (_all_at_once(_read_saved, data.get("territory")), None, 0.0, None)
        tiles, area_, when, columns = kept
        self.territory, self._index = tiles, None
        old = data.get("territory_area")
        self.territory_area = area_ or (tuple(old) if isinstance(old, list) and len(old) == 4 else None)
        self.territory_when = when or _num(data.get("territory_when")) or 0.0
        self.me = data.get("me") if isinstance(data.get("me"), dict) else {}
        self.when = _num(data.get("when")) or 0.0
        self.tiles_known = bool(data.get("tiles_known"))
        # Its serial is taken now: any answer folded in from now on is newer, and is never written over by it.
        self._loaded = (tiles, columns, next(_SERIAL))
        if tiles:
            threading.Thread(target=self._settle, args=(columns is None, self.territory_area, self.territory_when),
                             daemon=True, name="wdgwars-load").start()

    def _settle(self, convert, area_, when):
        """In the background as the app starts: the Index of the territory read from disk, for the map's first paint.
        Then, when it was kept the old way (convert), that territory written the new way once the window is up:
        written at once, it held the window up by a tenth of a second, the two threads taking turns. Not when an
        answer has replaced it by then: that is written anyway."""
        tiles, columns, serial = self._loaded
        with self._index_lock:
            index = self._index
            if index is None or index.tiles is not tiles:
                index = Index(tiles, columns, serial)
                if self.territory is tiles:
                    self._index = index
        if convert:
            time.sleep(CONVERT_AFTER)
            if self.territory is tiles:
                save_cells(self.path.parent / CELLS, tiles, area_, when, index)

    def _save(self, state_shape, territory_shape=None, cells=False):
        """map.json: small, written here. The cells (territory.json) are written in the background with each
        answer; cells writes them here too, now."""
        if cells:
            save_cells(self.path.parent / CELLS, self.territory, self.territory_area, self.territory_when,
                       self.index())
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
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".part")
            tmp.write_text(json.dumps(data, separators=(",", ":")))
            os.replace(tmp, self.path)
        except OSError:
            pass

    # Asking
    def has_key(self):
        try:
            return keys.configured(self._accounts(), "wdgwars")
        except Exception:
            return False

    def poll(self, place=None, bounds=None, zoom=12, moving=False):
        """Called often by whichever map shows the layer: asks the site only when it is due.
        bounds (south, west, north, east) is what the map shows, so the territory asked about is what you see.
        moving: the map is being dragged, pinched or zoomed (TileMap.moving()). What it shows is asked about only once
        it rests, so a pan across town asks once, at the end, not every few seconds on the way."""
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
        want_territory = wanted is not None and not moving and self.territory_note != "no route" and (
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
        self._start(key, want_rabbits, want_state, place, wanted if want_territory else None, "wdgwars-map")
        return True

    def _start(self, key, want_rabbits, want_state, place, territory, name):
        self._busy = True
        # What an answer is folded into: the territory as it is now (it is only ever replaced, never changed).
        base = (self.territory, self._index)
        threading.Thread(target=self._work, args=(key, want_rabbits, want_state, place, territory, self._zoom, base),
                         daemon=True, name=name).start()
        self.timer.start()
        if territory is not None and not self.asking:
            self.asking = True
            self.changed.emit()             # the map's key says it is updating

    def _work(self, key, want_rabbits, want_state, place, territory=None, zoom=None, base=None):
        """In the background: ask, read the answers, and fold the territory into what is kept and write it down,
        so that the window only has to swap it in."""
        result = {"place": place, "asked": territory is not None}
        zoom = self._zoom if zoom is None else zoom
        try:
            if territory is not None:
                status, found, answer = fetch_territories(key, territory, self._ask, zoom)
                result["territory"] = (territory, status, found, answer)
                if status == 200 and found is not None:
                    tiles, index = base if base is not None else (self.territory, self._index)
                    when = self.clock()
                    merged, merged_index = merge(tiles, index, found["tiles"], territory, int(zoom) >= 6, when)
                    result["merged"] = (tiles, merged, merged_index, when)
                    save_cells(self.path.parent / CELLS, merged, territory, when, merged_index)
                elif status == 404:
                    save_cells(self.path.parent / CELLS, [])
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
        """In the window, every quarter second while a question is out: take the answers in. The heavy part (reading,
        folding in, the Index, writing to disk) was done in the background; here references are swapped."""
        with self._lock:
            result, self._result = self._result, None
        if result is None:
            return
        self.timer.stop()
        self._busy = False
        self.asking = False
        now = self.clock()
        statuses = []
        state_shape = territory_shape = None
        if "territory" in result:
            asked, status, found, territory_shape = result["territory"]
            if status == 200 and found is not None:
                cells = int(self._zoom) >= 6
                base, tiles, index, when = result.get("merged") or (None, None, None, now)
                if tiles is None or base is not self.territory:
                    # The territory was replaced while the answer was out (rare): fold the answer into that instead.
                    tiles, index = merge(self.territory, self._index, found["tiles"], asked, cells, when)
                    threading.Thread(target=save_cells, args=(self.path.parent / CELLS, tiles, asked, when, index),
                                     daemon=True, name="wdgwars-save").start()
                self._put(tiles, index)
                self.territory_area = asked
                self.territory_when = when
                self._cells_zoom = cells
                self.territory_unread = found["unread"]
                self.territory_note = ""
                self.territory_failed = False
            elif status == 404:
                # This account or server has no territory feed: stop asking, say so, keep the rest working.
                self.territory_note = "no route"
                self.territory, self.territory_area = [], None
                self.territory_failed = False
            elif status in (401, 403):
                self.territory_note = "refused"
                self.territory_failed = True
            else:
                if status == 429:
                    self._next_territory = max(self._next_territory, now + 15 * 60)
                self.territory_failed = True
            if status not in (200, 404):
                statuses.append(status)
        if "error" in result:
            if result.get("asked") and "territory" not in result:
                self.territory_failed = True
            self.note = "offline"
            self.changed.emit()
            return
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
            self._save(state_shape, territory_shape)
        else:
            self.note = "error %s" % ",".join(str(s) for s in statuses if s != 200)
        self.changed.emit()
        if self._region is not None:
            self.fetch_region(self._region)

    def words(self):
        """One line for the map: what the layer shows, or why it cannot. It says what the map's key says (key_words):
        loading, updating, or how old the territory is."""
        if self.note == "no key":
            return "WDGWars: add your API key in Settings > API Keys"
        if self.note == "key refused":
            return "WDGWars did not accept the API key"
        bits = []
        if self.me.get("team"):
            bits.append(self.me["team"])
        if self.me.get("rank"):
            bits.append("#%s%s" % (self.me["rank"], " of %s" % self.me["of"] if self.me.get("of") else ""))
        loading = False
        if self.territory:
            cells, teams = len(self.territory), self.index().teams
            bits.append("%d cell%s held by %d team%s" % (cells, "" if cells == 1 else "s", teams,
                                                       "" if teams == 1 else "s"))
            if self.asking:
                bits.append("updating…")
        elif self.territory_note == "no route":
            bits.append("no territory feed")
        elif self.asking or not (self.territory_when or self.territory_failed):
            bits.append("loading squares…")
            loading = True
        elif self.territory_when:
            bits.append("no squares held here")
        stale = self.as_of(full=True)
        if stale:
            bits.append("territory " + stale)
        bits.append("%d target%s" % (len(self.rabbits), "" if len(self.rabbits) == 1 else "s"))
        if self.tiles:
            bits.append("%d of yours wearing off" % len(self.tiles))
        if self.note in ("offline", "busy") or self.note.startswith("error"):
            bits.append("last seen %s" % (time.strftime("%H:%M", time.localtime(self.when)) if self.when
                                          else "never"))
        elif not self.when and not loading:
            bits.append("asking…")
        return "WDGWars  ·  " + "  ·  ".join(bits)

    def as_of(self, full=False, when=None):
        """"as of 14:05" while the territory shown is older than STALE_S or the last question about it came to
        nothing; "" while it is fresh. when: when what is shown was last heard of (the squares on the map), else
        the last answer. Another day's says the day ("as of 03 Dec"; full: and the time)."""
        when = when or self.territory_when
        if not self.territory or not when:
            return ""
        now = self.clock()
        if now - when <= STALE_S and not self.territory_failed:
            return ""
        then = time.localtime(when)
        if time.localtime(now)[:3] == then[:3]:
            return "as of " + time.strftime("%H:%M", then)
        return "as of " + time.strftime("%d %b %H:%M" if full else "%d %b", then)

    def key_words(self, empty, bounds=None, seen=None):
        """What the map's key says besides the teams' colours, or instead of them when no square on screen is held
        (empty): (words, warn), words "" for nothing. Short, so that the key fits a small screen. seen: when the
        squares on screen were last heard of (Index.latest): squares kept from another day say so until they are
        asked about again, even just after a fresh answer about somewhere else."""
        if not empty:
            if self.asking:
                return "updating…", False
            return self.as_of(when=seen), self.territory_failed
        if self.note == "no key":
            return "WDGWars: no API key", True
        if self.note == "key refused" or self.territory_note == "refused":
            return "WDGWars refused the key", True
        if self.territory_note == "no route":
            return "No WDGWars territory feed", True
        if self.asking:
            return LOADING, False
        if self.territory_failed:
            return {"offline": "WDGWars offline", "busy": "WDGWars busy"}.get(self.note, "WDGWars not answering"), True
        if not self.territory_when:
            return LOADING, False
        # Not asked about here yet: asked as soon as the map rests. A view wider than MAX_SPAN is never asked about
        # whole (only around where you are), so what was asked is all there is to wait for.
        if bounds is not None and bounds[2] - bounds[0] <= MAX_SPAN and bounds[3] - bounds[1] <= MAX_SPAN and \
                not covers(self.territory_area, area(bounds)):
            return LOADING, False
        return "No WDGWars squares here", False

    def stop(self):
        self.timer.stop()

    # What the map asks
    def _merge(self, tiles, asked, cells, now):
        """Fold an answer in here and now, on this thread (answers asked by poll are folded in the background)."""
        self._put(*merge(self.territory, self._index, tiles, asked, cells, now))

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
        self._zoom = 12
        self._start(key, False, False, None, wanted, "wdgwars-region")
        return True

    def index(self):
        """The territory's Index. An answer brings its own, made in the background, as does the territory read at
        start (waited for, if it is not made yet); one is made here only when territory was replaced by something
        else."""
        index = self._index
        if index is None or index.tiles is not self.territory:
            with self._index_lock:
                index, tiles = self._index, self.territory
                if index is None or index.tiles is not tiles:
                    loaded, columns, serial = self._loaded
                    index = Index(tiles, columns, serial) if tiles is loaded else Index(tiles)
                    self._index = index
        return index

    def _put(self, tiles, index):
        """A new territory and its Index, in place together."""
        with self._index_lock:
            self.territory, self._index = tiles, index

    def own_index(self):
        """The Index of tiles, your own cells that are wearing off."""
        own = self._own
        if own is None or own.tiles is not self.tiles:
            own = self._own = Index(self.tiles)
        return own

    def grid(self):
        """(lat, lng) size of the territory's grid squares, in degrees: GRID unless the site says otherwise."""
        index = self.index()
        return index.glat, index.glng

    def held(self, key):
        """The territory cell at key, (row, column) on the grid: (floor(lat / lat size), floor(lon / lng size)), as
        roads.square_key gives it. None when no one holds it. Quick enough to ask for every square of a flood fill.
        The tile is the one kept: read it, do not change it."""
        return self.index().held(key)

    def tile_at(self, lat, lon):
        """Who holds this spot: the territory cell there, with your own wear-off warning folded in; or None.
        The same answer as looking through every tile in order, but the cell is looked up, not searched for."""
        index = self.index()
        pos = index.first_at(lat, lon)
        held = index.tiles[pos] if pos is not None else None
        own = self.own_index()
        pos = own.first_at(lat, lon)
        mine = own.tiles[pos] if pos is not None else None
        if held is None and mine is None:
            return None
        found = dict(held or mine)
        if mine is not None:
            found["state"] = mine.get("state") or found.get("state", "")
            found["team"] = found.get("team") or mine.get("team", "")
            if mine.get("strength") is not None:
                found["strength"] = mine["strength"]
        return found

    def legend(self, bounds=None):
        """[(team, colour, cells)] for the cells in bounds (or all), biggest first, your own team flagged.
        Counted with numpy: about a millisecond for 50,000 cells."""
        mine = self.me.get("team")
        rows = self.index().count(bounds) or self.own_index().count(bounds)
        return [(team, color or team_color(team, mine, ""), n)
                for team, color, n in sorted(rows, key=lambda row: (row[0] != mine, -row[2], row[0]))]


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


__all__ = ["Index", "Wars", "agent", "area", "covers", "demo_ask", "detail", "for_controller", "fetch_rabbits",
           "fetch_state", "fetch_territories", "load_cells", "merge", "read_rabbits", "read_state", "read_territory",
           "read_tiles", "save_cells", "team_color"]
