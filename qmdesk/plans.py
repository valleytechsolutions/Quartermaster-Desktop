"""Plan a drive, then drive it with turn-by-turn directions.

Made for taking ground on WDGWars: tap one or more territory squares, or a team's whole territory at once
(Territory), and the app plans one drive down every street in them (a route-inspection tour on the streets of the
map, roads.Coverage), from a start pin to an end pin, or back to where it began. With no squares, a start and an end
pin plan a sweep of every street along the way between them. Stops tapped on the map plan the quickest drive through
them instead.

"Start drive" saves the plan, starts the wardrive and gives spoken turn-by-turn directions on the Wardrive map,
where the plan's squares fill in as their streets are driven. What was driven is kept beside the plan file
("<plan>.progress.json"), so a plan driven over a few days knows where it got to, and "Plan the rest" plans a drive
over only the streets still to drive. Streets come from the offline map files (and from the online street map where
there is none and it is allowed), so a plan made at home drives with no signal. Plans save as GeoJSON with their
turns, and export as GPX for other apps.
"""

from collections import Counter, deque
import hashlib
from collections import OrderedDict
from functools import partial
import json
import math
import os
import re
import threading
import time
from pathlib import Path

import numpy as np
from PySide6.QtCore import (QAbstractListModel, QEvent, QModelIndex, QObject, QPoint, QPointF, QRectF, QSize, Qt,
                            QTimer, Signal)
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QComboBox, QFrame, QHBoxLayout, QLineEdit, QListView,
                               QMessageBox, QScrollArea, QStyle, QStyledItemDelegate, QVBoxLayout,
                               QWidget)

from . import pins, planbook, roads, theme, wars
from .core import distance_m
from .guidance import Plan, describe, fmt_distance, fmt_duration
from .roads import SQUARE, Area, square_box, square_corner, square_key
from .tilemap import DRAG_SLOP, MIN_ZOOM, TAP_SLOP, TileMap, latlon, world_px
from .widgets import BackgroundRead, EmptyHint, Page, WorkerInbox, button, label, side_by_side

PLAN_COLOR = theme.PLAN
COVERED_M = 40.0
CELL_LAT, CELL_LON = 0.0004, 0.0016     # covered() grid cells: each wider than COVERED_M up to 77° north or south
WARDRIVE_SPEED = 25 / 3.6               # m/s: a steady wardriving pace through town, for the time a plan takes
DONE_SHARE = 0.98       # a plan driven this much is done: below it, the rest of it can be planned
SAVE_EVERY = 30.0       # seconds: what was driven of a plan is written down at most this often while it grows
FLOOD_MOST = 5000       # squares a Territory tap looks through at most: far more than one plan holds
BULK = 200              # route points fed at once from which Progress looks for what they pass all at once
CELL_ROW = 1 << 20      # covered() grid cells as one number: row * CELL_ROW + column (columns are within +-112,500)
SWEEPS = ((200, "Narrow sweep"), (400, "Medium sweep"), (800, "Wide sweep"))
FINISHES = (("start", "Finish back at the start"), ("end", "Finish at the end pin"), ("anywhere", "Finish anywhere"))
# The hints show one at a time in a chip at the top left of the map: short enough for a portrait screen and the
# HackberryPi's 720 x 720.
MODES = (("squares", "Squares", "Tap squares to drive every street in them"),
         ("territory", "Territory", "Tap a team's square for all its ground"),
         ("stops", "Route", "Tap destinations, in order"),
         ("start", "Start", "Tap where the drive starts"),
         ("end", "End", "Tap where the drive ends"))
# How a drive to destinations goes: (key, name, what it does). Detour and Max sweep the WDGWars squares the quickest
# way passes through (each one it runs PASS_INSIDE_M through), a few squares at a time, then go on to the destination.
ROUTE_STYLES = (("direct", "Direct", "A street route to each destination, without coverage sweeps"),
                ("detour", "Detour", "Through every square on the way, a Quick sweep of each"),
                ("max", "Max", "Every street of every block of each square on the way"))
STYLE_REACH = {"detour": roads.REACH["quick"], "max": 0.0}
PASS_INSIDE_M = 150.0   # a square the quickest way only clips a corner of is not swept
CHUNK = 6               # squares on the way swept as one drive: few enough that the streets read stay near the way
TRIP_SQUARES_MOST = 60  # squares one trip sweeps at most
KNOWN_MOST = 8          # plans made a moment ago kept ready, for a choice changed back
AHEAD_SQUARES = 12      # squares on the way up to which the other route styles are planned ahead, for their times
HERE_M = 25.0           # how far you can move before a plan from where you are starts somewhere else
STOP_TAP_PX = 22        # a tap this close to a destination on the map takes it out
PATH_ROLE = 256         # Qt.ItemDataRole.UserRole: a plan's file, in the list of plans
DETAIL_ROLE = 257       # the second, smaller line of a list row
NAME_MOST = 60          # characters of a plan's name kept in its file's name
UNSAFE = re.compile(r"[^A-Za-z0-9 _.()-]")      # and the characters left out of it
GROUND_WAIT = 45.0      # seconds a Territory pick waits for the rest of a team's ground to come from WDGWars


# Files
def plans_dir(root):
    path = Path(root) / "plans"
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def safe_name(name):
    return UNSAFE.sub("", name).strip()[:NAME_MOST] or time.strftime("Plan %Y-%m-%d %H%M")


def plan_path(root, name):
    """The file a plan of this name is saved in."""
    return plans_dir(root) / (safe_name(name) + ".geojson")


def save_plan(root, name, points, plan=None, extra=None, new=False):
    """A GeoJSON LineString, which other map apps open too. The street names, junctions and stops ride along in
    its properties, so the turns come back the same when it is opened again. new: only as a file of its own, never
    over another (FileExistsError)."""
    path = plan_path(root, name)
    props = {"name": name, "app": "Quartermaster Desktop"}
    if plan is not None:
        runs, last = [], None
        for i, n in enumerate(plan.names):
            if n != last:
                runs.append([i, n])
                last = n
        props.update(version=3, names=runs, stop_index=plan.stops)
        if plan.junctions is not None:
            props["junctions"] = [i for i, j in enumerate(plan.junctions) if j]
            props["loose"] = [i for i, j in enumerate(plan.junctions) if j is None]
    props.update(extra or {})
    data = {"type": "Feature", "properties": props,
            "geometry": {"type": "LineString", "coordinates": [[round(lon, 7), round(lat, 7)] for lat, lon in points]}}
    if new:
        with open(path, "x", encoding="utf-8") as f:
            f.write(json.dumps(data))
    else:
        planbook.write_json(path, data)
    return path


def plan_extra(result, squares=(), finish="start", start=None, end=None, stops=(), sweep=None, rest_of=None,
               corridor=None):
    """What a plan file keeps besides its line and turns: what the plan was made for (its squares, pins and how it
    ends, the sweep with no squares), the street it drives in all and square by square (square_m, in the order of
    squares), how long it is, and the plan it is the rest of. corridor: the sweep (a, b, half width) when it is not
    the one between the pins (the rest of a sweep starts where you are). result: run_job's answer with "kind" and
    "plan"."""
    if result["kind"] == "route" and result["facts"].get("swept"):
        squares = result["facts"]["swept"]          # the squares a Detour or Max drive sweeps on the way
    extra = {"kind": result["kind"], "finish": finish, "squares": [list(square_corner(k)) for k in squares]}
    if result["kind"] == "route":
        extra["route_style"] = result["facts"].get("style") or "direct"
    elif result["facts"].get("reach"):
        extra["coverage"] = next((k for k, m, _n, _w in roads.COVERAGES if m == result["facts"]["reach"]), None)
    for key, pin in (("start", start), ("end", end)):
        if pin is not None:
            extra[key] = [pin[1], pin[0]]
    if stops:
        extra["stops"] = [[lon, lat] for lat, lon in stops]
    facts = result["facts"]
    if "street_m" in facts:
        extra.update(street_m=round(facts["street_m"]), streets=facts["streets"])
        if facts.get("area_m"):
            extra["area_m"] = round(facts["area_m"])
        per = facts.get("per_square") or {}
        if squares and per:
            extra["square_m"] = [round(per.get(tuple(k), 0.0)) for k in squares]
        if not squares and sweep and result["kind"] == "cover":
            extra["sweep"] = int(sweep)
        if not squares and corridor is not None and result["kind"] == "cover":
            (alat, alon), (blat, blon), half = corridor
            extra["corridor"] = [[alon, alat], [blon, blat], float(half)]
    if result.get("plan") is not None:
        extra["length_m"] = round(result["plan"].length)
    if rest_of and result["kind"] == "cover":       # stops tapped instead make a drive of their own
        extra["rest_of"] = Path(rest_of).name
    return extra


def load_plan(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return [(lat, lon) for lon, lat in data["geometry"]["coordinates"]]


def _squares_of(props):
    """([(row, col)], {(row, col): metres of street}) from a plan file's properties."""
    raw = props.get("squares") or ()
    metres = props.get("square_m")
    if not (isinstance(metres, list) and len(metres) == len(raw)):
        metres = None
    squares, per = [], {}
    for i, corner in enumerate(raw):
        try:
            key = square_key(float(corner[0]) + SQUARE / 2, float(corner[1]) + SQUARE / 2)
        except (TypeError, ValueError, IndexError):
            continue
        squares.append(key)
        if metres is not None and isinstance(metres[i], (int, float)):
            per[key] = float(metres[i])
    return squares, per


def _pin(props, key):
    """A pin of a plan file ([lon, lat]) as (lat, lon), or None."""
    v = props.get(key)
    try:
        return (float(v[1]), float(v[0])) if isinstance(v, list) and len(v) == 2 else None
    except (TypeError, ValueError):
        return None


def _corridor(props):
    """The sweep a plan file keeps ([[lon, lat], [lon, lat], half width]) as ((lat, lon), (lat, lon), metres), or
    None."""
    v = props.get("corridor")
    try:
        a, b, half = v
        return (float(a[1]), float(a[0])), (float(b[1]), float(b[0])), float(half)
    except (TypeError, ValueError, IndexError):
        return None


def load_plan_full(path):
    """{"points", "plan" (guidance.Plan), "props", "squares" [(row, col)], "per_square" {(row, col): metres}} of a
    saved plan."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    points = [(lat, lon) for lon, lat in data["geometry"]["coordinates"]]
    props = data.get("properties") or {}
    names = None
    if props.get("names"):
        names = [""] * max(0, len(points) - 1)
        runs = props["names"] + [[len(names), None]]
        for (start, name), (end, _) in zip(runs, runs[1:]):
            for i in range(max(0, start), min(end, len(names))):
                names[i] = name or ""
    junctions = None
    if "junctions" in props:
        marked, loose = set(props["junctions"]), set(props.get("loose") or ())
        junctions = [None if i in loose else i in marked for i in range(len(points))]
    if "stop_index" in props:
        stop_index = [i for i in props["stop_index"] if 0 < i < len(points)]
    else:   # a plan from before turn-by-turn: every point was a stop
        stop_index = list(range(1, len(points) - 1))
    squares, per_square = _squares_of(props)
    return {"points": points, "props": props, "squares": squares, "per_square": per_square,
            "plan": Plan(points, names, junctions, stop_index, props.get("name") or Path(path).stem)}


def kind_of(props):
    """"cover" (every street of squares, or of a sweep between two pins) or "route" (stops)."""
    return props.get("kind") or ("cover" if "street_m" in props else "route")


def _ending(base, suffix):
    """base + suffix, base cut short when the two are longer than a plan's file name keeps (safe_name), so that
    the file name ends with the whole of suffix."""
    room, kept, n = NAME_MOST - len(suffix), [], 0
    for ch in base.strip():
        if not UNSAFE.match(ch):            # a character the file name keeps
            if n >= room:
                break
            n += 1
        kept.append(ch)
    return "".join(kept).rstrip() + suffix


def rest_name(root, name, parent=None):
    """The name of a plan of the streets `name` left: "<name> (rest)", or "(rest 2)" and on when that is taken, a
    long name cut short so that its file name keeps the "(rest)". Looked for on the very file save_plan writes, so
    a plan is never saved over (the plan being driven may be one of them), nor is parent (the plan's file)."""
    base = re.sub(r"\s*\(rest(?: \d+)?\)$", "", name or "").strip() or "Plan"
    taken = Path(parent).name if parent else None
    for n in range(1, 1000):
        candidate = _ending(base, " (rest)" if n == 1 else " (rest %d)" % n)
        path = plan_path(root, candidate)
        if path.name != taken and not path.exists():
            return candidate
    return _ending(base, " (rest %s)" % time.strftime("%H%M%S"))


def _esc(text):
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def export_gpx(path, name, points, waypoints=(), plan=None):
    """The drive as a GPX route (with each turn's direction when known) and track, and pins as waypoints."""
    if plan is not None and plan.turns:
        rows = "".join('<rtept lat="%.7f" lon="%.7f"><name>%s</name></rtept>' % (m.lat, m.lon, _esc(m.instruction()))
                       for m in plan.turns)
    else:
        rows = "".join('<rtept lat="%.7f" lon="%.7f"/>' % (lat, lon) for lat, lon in points)
    track = "<trk><name>%s</name><trkseg>%s</trkseg></trk>" % (_esc(name), "".join(
        '<trkpt lat="%.7f" lon="%.7f"/>' % (lat, lon) for lat, lon in points)) if plan is not None else ""
    Path(path).write_text('<?xml version="1.0" encoding="UTF-8"?>\n<gpx version="1.1" creator="Quartermaster Desktop" '
                          'xmlns="http://www.topografix.com/GPX/1/1">%s<rte><name>%s</name>%s</rte>%s</gpx>\n'
                          % ("".join(waypoints), _esc(name), rows, track), encoding="utf-8")


# How much is driven
def densify(points, step=20.0):
    """Points every `step` metres along the plan, to measure how much of it was driven."""
    out = []
    for a, b in zip(points, points[1:]):
        n = max(1, int(distance_m(a, b) // step))
        out += [(a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n) for i in range(n)]
    return out + points[-1:]


def _metres(a, b):
    """distance_m() between the rows of two (n, 2) arrays of (lat, lon), all at once."""
    lat1, lon1, lat2, lon2 = np.radians(a[:, 0]), np.radians(a[:, 1]), np.radians(b[:, 0]), np.radians(b[:, 1])
    h = np.sin((lat2 - lat1) / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371000 * np.arcsin(np.minimum(1.0, np.sqrt(h)))


def _samples(points, size=SQUARE, step=20.0):
    """densify()'s points, once each place (about 13 m: a street the plan drives twice is one street to drive),
    as (lats, lons, the metres of street each stands for, square rows, square columns).

    A point stands for the metres of plan from it to the next point, and for those of the points after it in the
    same place on the same pass (a street drawn with a point every few metres has several to a place); a later pass
    through the place adds nothing, nor does a street that crosses it (so a street not driven at all counts a
    little short where it meets others).

    numpy, all at once: a plan of a full 25 squares has some 30,000 of them, made on the GUI thread when the plan is
    opened or its drive starts, and one at a time in Python that took a tenth of a second."""
    pts = np.asarray(points, dtype=np.float64).reshape(-1, 2)
    pts = pts[np.isfinite(pts).all(axis=1)]         # a damaged file's point that is no place: the rest still counts
    if len(pts) == 0:
        empty = np.empty(0)
        return empty, empty, empty, empty.astype(np.int64), empty.astype(np.int64)
    a, b = pts[:-1], pts[1:]
    d = _metres(a, b)
    n = np.maximum(1, np.floor_divide(d, step)).astype(np.int64)
    seg = np.repeat(np.arange(len(a)), n)
    i = np.arange(len(seg)) - np.repeat(np.cumsum(n) - n, n)
    lat = np.append(a[seg, 0] + (b[seg, 0] - a[seg, 0]) * i / n[seg], pts[-1, 0])
    lon = np.append(a[seg, 1] + (b[seg, 1] - a[seg, 1]) * i / n[seg], pts[-1, 1])
    metres = np.append(d[seg] / n[seg], 0.0)
    place = np.rint(lat / 0.00012).astype(np.int64) * 4_000_000 + np.rint(lon / 0.00016).astype(np.int64)
    run = np.flatnonzero(np.r_[True, place[1:] != place[:-1]])            # one pass through a place each
    metres = np.add.reduceat(metres, run)
    first = np.sort(np.unique(place[run], return_index=True)[1])          # the first pass through each place
    lat, lon, metres = lat[run[first]], lon[run[first]], metres[first]
    rows = np.floor(lat / size + 1e-9).astype(np.int64)                    # as square_key() does
    cols = np.floor(lon / size + 1e-9).astype(np.int64)
    return lat, lon, metres, rows, cols


def covered(plan, route):
    """Share of the plan driven: its points that have a route point within COVERED_M.

    Checked every few seconds during a drive, so the route is put in a grid first: each point of the plan looks
    only at the route points in its own cell and the cells around it. Looking through the whole route for each
    point of the plan froze the window for seconds after a few hours with a long plan shown."""
    if len(plan) < 2 or not route:
        return 0.0
    dense = densify(plan)
    grid = {}
    for r in route:
        grid.setdefault((int(r[0] // CELL_LAT), int(r[1] // CELL_LON)), []).append(r[:2])
    near = 0
    for p in dense:
        gy, gx = int(p[0] // CELL_LAT), int(p[1] // CELL_LON)
        if any(distance_m(p, r) < COVERED_M for dy in (-1, 0, 1) for dx in (-1, 0, 1)
               for r in grid.get((gy + dy, gx + dx), ())):
            near += 1
    return near / len(dense)


def progress_path(plan_path):
    """Where what was driven of a plan is kept: beside it, as "<plan>.progress.json". Never in the plan file
    itself, which the Wardrive page reads again whenever it changes."""
    path = Path(plan_path)
    return path.with_name(path.stem + ".progress.json")


def fingerprint(points):
    """(how many, a hash) of a plan's points, to 7 decimals as its file keeps them: the progress kept for a plan
    is only read back for those very points, so a plan saved again with other streets starts afresh."""
    if not points:
        return 0, ""
    with np.errstate(invalid="ignore", over="ignore"):      # a damaged file's point that is no place: no warning
        whole = np.round(np.asarray(points, dtype=np.float64) * 1e7).astype(np.int64)
    return len(points), hashlib.sha1(whole.tobytes()).hexdigest()[:20]


class Progress:
    """How much of a plan's streets is driven, as a whole and square by square, fed the drive's route as it grows.

    The plan is cut into points every 20 m, once each place (a street driven twice by the plan counts once); a
    point is done when the route passes within COVERED_M. Each new route point only looks at the plan points near
    it, so this stays cheap however long the drive. What was driven stays done when a wardrive is stopped and
    another started on the same plan, and once attach()ed to a plan file it is kept beside it (save(), load()), so
    it is still there after a restart, days later.

    also: the progress of the plans this one is the rest of, fed and kept along with it, so driving the rest of a
    plan counts for that plan too."""

    def __init__(self, points, squares=(), size=SQUARE):
        self.size = size
        self.squares = list(squares)
        keys = set(self.squares)
        lat, lon, metres, rows, cols = _samples(points, size)
        self.samples = list(zip(lat.tolist(), lon.tolist()))
        self.weight = metres.tolist()
        self.square_of = list(zip(rows.tolist(), cols.tolist()))
        if keys:
            # The way to and between the squares: not what the squares need
            self.square_of = [sq if sq in keys else None for sq in self.square_of]
        self.grid = {}
        gy = np.floor_divide(lat, CELL_LAT).astype(np.int64)
        gx = np.floor_divide(lon, CELL_LON).astype(np.int64)
        for i, cell in enumerate(zip(gy.tolist(), gx.tolist())):
            self.grid.setdefault(cell, []).append(i)
        self._xy = np.column_stack((lat, lon))
        self._cells = gy * CELL_ROW + gx          # the grid's cells as numbers, for _passed()
        self.done = set()
        self.total = dict(Counter(self.square_of))
        self.got = {sq: 0 for sq in self.total}
        self._route = None
        self._fed = 0
        self.drive = set()          # points done by the route being fed: taken back if that drive is thrown away
        self.also = []
        self.path = None            # the plan file, once attached
        self.file = None            # where it is kept (progress_path), once attached
        self.key = None             # fingerprint() of the points it was made for
        self.dirty = False          # more was driven since it was last written
        self.saved_at = -1e9
        self.changes = 0            # goes up whenever what is done changes: for a screen that shows it
        self._stamp = None          # the file's time when it was last read or written

    def feed(self, route):
        if route is not self._route or len(route) < self._fed:
            self._route, self._fed = route, 0
            self.drive = set()
        first = max(0, self._fed - 1)       # the last point may have moved on since
        new = route[first:]
        if len(new) > BULK:
            self._mark(self._passed(new))
        else:
            for r in new:
                gy, gx = int(r[0] // CELL_LAT), int(r[1] // CELL_LON)
                for dy in (-1, 0, 1):
                    for dx in (-1, 0, 1):
                        for i in self.grid.get((gy + dy, gx + dx), ()):
                            if i not in self.done and distance_m(self.samples[i], r[:2]) < COVERED_M:
                                self._mark((i,))
        self._fed = first + len(new)        # (not len(route): it may have grown meanwhile, on another thread)
        for other in self.also:
            other.feed(route)

    def go_on(self, route):
        """Fed (away from the window) a copy of the start of route, the drive's own: goes on along route itself from
        where the copy ended, so its next feed looks only at what came after, and what the copy marked stays this
        drive's."""
        for prog in [self] + self.also:
            if prog._route is not None and prog._route is not route and len(route) >= prog._fed:
                prog._route = route

    def _mark(self, points):
        for i in points:
            if i not in self.done:
                self.done.add(i)
                self.drive.add(i)
                self.got[self.square_of[i]] += 1
                self.dirty = True
                self.changes += 1

    def _passed(self, route, chunk=4096):
        """The plan points not done yet that the route passes within COVERED_M, for a long route all at once: numpy,
        where a point at a time took a fifth of a second for a few hours' drive. That is fed in one go when a plan is
        chosen part way through a drive, and when the streets missed at the end of a plan are planned (the new plan,
        and the one it is the rest of, each starting afresh). In chunks, to keep the pairs looked at few."""
        left = np.ones(len(self.samples), dtype=bool)
        if self.done:
            left[np.fromiter(self.done, np.int64, len(self.done))] = False
        left = np.flatnonzero(left)
        left = left[np.argsort(self._cells[left], kind="stable")]
        cells = self._cells[left]
        hit = np.zeros(len(self.samples), dtype=bool)
        for first in range(0, len(route) if len(left) else 0, chunk):
            r = np.array([p[:2] for p in route[first:first + chunk]], dtype=np.float64).reshape(-1, 2)
            gy = np.floor_divide(r[:, 0], CELL_LAT).astype(np.int64)
            gx = np.floor_divide(r[:, 1], CELL_LON).astype(np.int64)
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    want = (gy + dy) * CELL_ROW + (gx + dx)
                    lo = np.searchsorted(cells, want, "left")
                    n = np.searchsorted(cells, want, "right") - lo
                    pairs = int(n.sum())
                    if not pairs:
                        continue
                    # Pair by pair, a route point and a plan point in the cell next to it
                    which = np.repeat(np.arange(len(r)), n)
                    at = np.repeat(lo - (np.cumsum(n) - n), n) + np.arange(pairs)
                    near = _metres(self._xy[left[at]], r[which]) < COVERED_M
                    hit[left[at[near]]] = True
        return np.flatnonzero(hit).tolist()

    def fed_by(self, route):
        """True when route is the one it is being fed (the drive now, or the last one)."""
        return route is self._route and route is not None

    def forget_drive(self, also=True):
        """Takes back what the route being fed had done: its drive was thrown away, and its networks with it, so
        those streets are not taken. also: of the plans this one is the rest of too."""
        for i in self.drive:
            if i in self.done:
                self.done.discard(i)
                self.got[self.square_of[i]] -= 1
        if self.drive:
            self.dirty = True
            self.changes += 1
        self.drive = set()
        for other in self.also if also else ():
            other.forget_drive()

    def share(self):
        """Share of what the plan is for that is driven: the squares' streets when it has squares, else all of it."""
        if self.squares:
            total = sum(n for sq, n in self.total.items() if sq is not None)
            return sum(n for sq, n in self.got.items() if sq is not None) / total if total else 0.0
        return len(self.done) / len(self.samples) if self.samples else 0.0

    def by_square(self):
        """{square: share driven} of each square the plan sweeps."""
        return {sq: self.got.get(sq, 0) / self.total[sq] if self.total.get(sq) else 1.0 for sq in self.squares}

    def _left(self):
        whole = not self.squares
        return (i for i in range(len(self.samples)) if i not in self.done and (whole or self.square_of[i] is not None))

    def todo(self):
        """The points still to drive: of the squares' streets when the plan has squares, else of all of it."""
        return [self.samples[i] for i in self._left()]

    def missed_m(self):
        """About how many metres of street are still to drive, counted as todo() is. A street not driven at all
        counts a little short: its first and last COVERED_M are done by driving the streets it meets."""
        return sum(self.weight[i] for i in self._left())

    # Kept on disk
    def attach(self, plan_path, points):
        """Keeps this progress in the plan's progress file, and reads back what that file says was driven, when it
        was written for these very points. Returns itself."""
        self.path = Path(plan_path)
        self.file = progress_path(plan_path)
        self.key = fingerprint(points)
        self.load()
        return self

    def made_for(self, plan_path, key, squares):
        """True when this is the progress of that plan file, made for points of that fingerprint and those squares."""
        return (self.file is not None and self.file == progress_path(plan_path) and self.key == tuple(key) and
                self.squares == list(squares))

    def runs(self):
        """The points done, as [first, last + 1] runs: a drive goes along the plan, so they come in long runs."""
        out = []
        for i in sorted(self.done):
            if out and out[-1][1] == i:
                out[-1][1] = i + 1
            else:
                out.append([i, i + 1])
        return out

    def load(self):
        """What the file says was driven. False, and nothing changed, when there is no file or it was written for
        other points."""
        if self.file is None:
            return False
        try:
            stamp = self.file.stat().st_mtime_ns
            data = json.loads(self.file.read_text(encoding="utf-8"))
            self._stamp = stamp
            if not isinstance(data, dict) or [data.get("points"), data.get("hash")] != list(self.key) or \
                    data.get("samples") != len(self.samples):
                return False
            done, n = set(), len(self.samples)
            for a, b in data.get("done") or ():
                done.update(range(max(0, int(a)), min(n, int(b))))
        except (OSError, ValueError, TypeError):
            return False
        self.done = done
        self.got = {sq: 0 for sq in self.total}
        for i in done:
            self.got[self.square_of[i]] += 1
        self.drive = set()
        self.dirty = False
        self.changes += 1
        return True

    def reload(self):
        """Reads the file again when it was written since (by the Wardrive page, during a drive). True when it
        brought something."""
        if self.file is None:
            return False
        try:
            stamp = self.file.stat().st_mtime_ns
        except OSError:
            return False
        return stamp != self._stamp and self.load()

    def save(self, now=None, every=SAVE_EVERY):
        """Writes what was driven to the file when more was driven since, at most every `every` seconds (0: now),
        and the same for the plans this one is the rest of. True when this one was written."""
        now = time.monotonic() if now is None else now
        wrote = False
        for prog in [self] + self.also:
            if prog.file is None or not prog.dirty or now - prog.saved_at < every:
                continue
            data = {"version": 1, "points": prog.key[0], "hash": prog.key[1], "samples": len(prog.samples),
                    "done": prog.runs(), "share": round(prog.share(), 4), "left_m": round(prog.missed_m()),
                    "when": int(time.time())}
            tmp = prog.file.with_name(prog.file.name + ".part")
            try:
                tmp.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
                os.replace(tmp, prog.file)
                prog._stamp = prog.file.stat().st_mtime_ns
            except OSError:
                continue
            prog.dirty, prog.saved_at = False, now
            wrote = wrote or prog is self
        return wrote


def _same(known, path, points, squares):
    """The Progress in known made for that plan file, points and squares, or None."""
    key = fingerprint(points)
    return next((p for p in known if p is not None and p.made_for(path, key, squares)), None)


def load_progress(path, full, chain=True, reuse=()):
    """The Progress of a saved plan (load_plan_full's answer), with what its file says was driven. chain: a plan of
    the streets another plan left ("rest_of") feeds that plan's progress too, and that one's, up the line.

    reuse: Progress made already (the Wardrive page's, during a drive). One made for the same plan file, points and
    squares is used again instead of one read afresh: it knows what the drive now did of that plan, to take it back
    if the drive is thrown away. Only the first in the line feeds the others (also): any other's also is emptied."""
    prog = _same(reuse, path, full["points"], full["squares"]) or \
        Progress(full["points"], full["squares"]).attach(path, full["points"])
    prog.also = []
    folder = Path(path).parent
    seen, parent = {Path(path).name}, full["props"].get("rest_of")
    while chain and isinstance(parent, str) and Path(parent).name not in seen and len(seen) < 6:
        parent = Path(parent).name          # a file beside this one, never anywhere else
        seen.add(parent)
        try:
            data = json.loads((folder / parent).read_text(encoding="utf-8"))
            props = data.get("properties") or {}
            points = [(lat, lon) for lon, lat in data["geometry"]["coordinates"]]
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            break
        if len(points) < 2:
            break
        squares = _squares_of(props)[0]
        other = _same(reuse, folder / parent, points, squares) or \
            Progress(points, squares).attach(folder / parent, points)
        if other is prog or any(other is p for p in prog.also):
            break
        other.also = []
        prog.also.append(other)
        parent = props.get("rest_of")
    return prog


def root_of(progress):
    """The progress a plan's streets still to drive are judged on: its own, or for the rest of a plan, that of the
    plan first in the line, whose streets it is driving. (The rest's own points also hold the streets that link the
    ones left, driven already: missing those leaves nothing undriven.)"""
    if progress is None:
        return None
    return progress.also[-1] if progress.also else progress


def settle(progress, known, route, source=None):
    """A Progress made and fed away from the window (fed a copy of source, the drive's route), with the plans it is
    the rest of, taken into the window's hands: each of those the window has a Progress of already (known) uses
    that one, fed already and knowing what the drive now did of it; the rest go on along route from where the copy
    ended. Returns progress."""
    chain = []
    for other in progress.also:
        mine = next((p for p in known if p is not None and p is not progress and p.file is not None and
                     p.file == other.file and p.key == other.key and p.squares == other.squares), None)
        if mine is not None:
            mine.also = []
            other = mine
        if all(other is not p for p in chain):
            chain.append(other)
    progress.also = chain
    if source is route:
        progress.go_on(route)
    return progress


def chain_of(progress):
    """The progress and those of the plans it is the rest of, as a list."""
    return [progress] + list(progress.also) if progress is not None else []


def let_go(file, *progress):
    """The plan kept in `file` was deleted: each Progress kept there (of progress, or of the plans they are the rest
    of) is kept nowhere from now on, so that writing it down does not make the file again."""
    for prog in progress:
        for p in chain_of(prog):
            if p.file is not None and p.file == file:
                p.file = None


def rest_job(full, progress, here=None):
    """The job (run_job) for the streets of a saved plan not driven yet: a cover drive over the squares (or the
    sweep between the pins) it was made for, of only the streets where progress has points still to drive (for the
    rest of a plan, give the progress of the plan first in the line: root_of). From `here` (where you are), or else
    where the plan starts; it finishes as the plan does, so a plan back to its start still ends there. None for a
    plan of stops, or when nothing is left."""
    props, points = full["props"], full["points"]
    if kind_of(props) != "cover" or progress is None or len(points) < 2:
        return None
    todo = progress.todo()
    if not todo:
        return None
    origin = _pin(props, "start") or points[0]
    last = _pin(props, "end") or points[-1]
    finish = props.get("finish") if props.get("finish") in dict(FINISHES) else "start"
    start, end = here or origin, None
    if finish == "end":
        end = last
    elif finish == "start" and here is not None and distance_m(here, origin) > 50:
        end, finish = origin, "end"         # back where the plan began, as it would have
    job = {"kind": "cover", "squares": list(full["squares"]), "start": start, "end": end, "finish": finish,
           "todo": todo}
    if not full["squares"]:
        job["corridor"] = _corridor(props) or (origin, last, float(props.get("sweep") or 400))
    return job


def keep_rest(answer, root, parent, full, job, route=None):
    """Away from the window, once the streets of `parent` (a saved plan, load_plan_full's `full`) not driven yet are
    planned (run_job's answer to `job`): kept as a plan of its own, "<name> (rest)", that counts for the plan it is
    the rest of, read back as the Wardrive map reads a plan, with its Progress fed a copy of route (the drive now).
    The window then only has to switch to it. Adds "path", "full", "progress" and "route" to the answer."""
    parent = Path(parent)
    props = full["props"]
    base = props.get("name") or parent.stem
    plan = Plan(answer["points"], answer["names"], answer["junctions"], answer["stops"], base)
    answer.update(plan=plan, kind="cover")
    extra = plan_extra(answer, job["squares"], job["finish"], job["start"], job["end"], (), props.get("sweep"),
                       parent.name, job.get("corridor"))
    path = None
    try:
        for _ in range(20):
            plan.name = rest_name(root, base, parent)
            try:
                path = save_plan(root, plan.name, answer["points"], plan, extra, new=True)
                break
            except FileExistsError:         # made a moment ago, by another hand: the next name
                continue
        if path is None:
            raise OSError("no free name")
        rest = load_plan_full(path)
        progress = load_progress(path, rest)
    except (OSError, ValueError, KeyError, TypeError):
        return {"ok": False, "why": "The plan of the streets missed could not be saved"}
    if route is not None:
        progress.feed(route[:])
    answer.update(path=path, full=rest, progress=progress, route=route)
    return answer


# The list of plans
def plan_facts(path):
    """What the list of plans says about a saved plan: {"squares", "length_m", "share" (None when it was never
    driven), "when"}. Reads the whole file and its progress, so it runs away from the window (PlanFacts)."""
    path = Path(path)
    when = path.stat().st_mtime
    data = json.loads(path.read_text(encoding="utf-8"))
    props = data.get("properties") or {}
    points = [(lat, lon) for lon, lat in data["geometry"]["coordinates"]]
    length = props.get("length_m")
    if not isinstance(length, (int, float)):
        length = sum(distance_m(a, b) for a, b in zip(points, points[1:]))
    share = None
    try:
        kept = json.loads(progress_path(path).read_text(encoding="utf-8"))
        if [kept.get("points"), kept.get("hash")] == list(fingerprint(points)):
            share = max(0.0, min(1.0, float(kept.get("share") or 0.0)))
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return {"squares": len(_squares_of(props)[0]), "length_m": float(length), "share": share, "when": when}


def facts_line(facts, miles=False, now=None):
    """The line under a plan's name in the list: "2 squares · 48 mi · 37% driven · 1 Dec"."""
    bits = []
    n = facts.get("squares") or 0
    if n:
        bits.append("%d square%s" % (n, "" if n == 1 else "s"))
    bits.append(fmt_distance(facts.get("length_m") or 0.0, miles))
    if facts.get("share") is not None:
        bits.append("%d%% driven" % int(facts["share"] * 100))
    if facts.get("when"):
        day = time.localtime(facts["when"])
        same_year = day.tm_year == time.localtime(now if now is not None else time.time()).tm_year
        bits.append("%d %s" % (day.tm_mday, time.strftime("%b" if same_year else "%b %Y", day)))
    return " · ".join(bits)


def plan_index(root):
    """Get both timestamps in one pass, without reading any route or progress contents."""
    stamps = {}
    paths = []
    try:
        with os.scandir(plans_dir(root)) as entries:
            for entry in entries:
                name = os.path.normcase(entry.name)
                if not name.endswith((".geojson", ".progress.json")):
                    continue
                try:
                    if not entry.is_file():
                        continue
                    stamps[name] = entry.stat().st_mtime_ns
                except OSError:
                    continue
                if name.endswith(".geojson"):
                    paths.append(Path(entry.path))
    except OSError:
        return [], {}
    paths.sort(key=lambda p: (-stamps[os.path.normcase(p.name)], p.name.casefold()))
    return paths, {str(p): (stamps[os.path.normcase(p.name)],
                            stamps.get(os.path.normcase(p.stem + ".progress.json"), 0)) for p in paths}


class PlanFacts(QObject):
    """Reads what the list of plans says about each plan in a thread of its own, and keeps it by the times of the
    plan file and of its progress file: the list shows the names at once and their details a moment later, and a
    file is read again only when it changed (a progress file does, every half minute of a drive)."""

    ready = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._inbox = WorkerInbox(self, self._notify)
        self.known = {}             # path: (stamp, facts or None)
        self._todo = OrderedDict()
        self._lock = threading.Lock()
        self._thread = None

    @staticmethod
    def stamp(path):
        try:
            plan = Path(path).stat().st_mtime_ns
        except OSError:
            return None
        try:
            kept = progress_path(path).stat().st_mtime_ns
        except OSError:
            kept = 0
        return plan, kept

    def get(self, path):
        held = self.known.get(str(path))
        return held[1] if held else None

    def want(self, paths, stamps=None):
        """Only keep the latest request for each file, even when progress changes mid-read."""
        if stamps is None:
            stamps = {str(path): self.stamp(path) for path in paths}
        else:
            with self._lock:
                for name in self.known.keys() - stamps.keys():
                    self.known.pop(name)
                    self._todo.pop(name, None)
        changed = False
        with self._lock:
            for name, stamp in stamps.items():
                held = self.known.get(name)
                if stamp is not None and (held is None or held[0] != stamp):
                    self._todo[name] = stamp
                    self.known[name] = (stamp, held[1] if held else None)
                    changed = True
            if changed and self._thread is None:
                self._thread = threading.Thread(target=self._run, args=(self._inbox.begin(),),
                                                daemon=True, name="plan-facts")
                self._thread.start()
        return changed

    def _notify(self, _done):
        self.ready.emit()

    def _run(self, send):
        while True:
            with self._lock:
                if not self._todo:
                    self._thread = None
                    break
                path, stamp = self._todo.popitem(last=False)
            try:
                facts = plan_facts(path)
            except Exception:
                facts = None
            with self._lock:
                held = self.known.get(path)
                if held is not None and held[0] == stamp:
                    self.known[path] = (stamp, facts)
        send(True)


def short_time(seconds):
    """A time for a small button: "35 min", "1h 15m"."""
    minutes = max(1, int(round(seconds / 60.0)))
    return "%d min" % minutes if minutes < 60 else "%dh %02dm" % (minutes // 60, minutes % 60)


def length_km(points):
    return sum(distance_m(a, b) for a, b in zip(points, points[1:])) / 1000.0


# Squares, and who holds them
def _covers(area_, box, eps=1e-9):
    return (area_ is not None and area_[0] <= box[0] + eps and area_[1] <= box[1] + eps and
            area_[2] >= box[2] - eps and area_[3] >= box[3] - eps)


def holder_words(wars_layer, key, mine=None):
    """Who holds a square, for its label: "Yours", the team's name or "Free", with how many networks it holds
    when the territory says; "" while that is not known (the territory there not asked about yet)."""
    s, w, n, e = square_box(key)
    tile = wars_layer.tile_at((s + n) / 2, (w + e) / 2)
    team = (tile or {}).get("team") or ""
    if not team:
        return "Free" if wars_layer.territory_when and _covers(wars_layer.territory_area, (s, w, n, e)) else ""
    words = "Yours" if mine and team == mine else team
    if tile.get("aps"):
        words += " · %d nets" % tile["aps"]
    return words


def square_overlays(squares, progress=None, picked=(), wars_layer=None, metres=None, miles=False):
    """TileMap.squares entries for a plan's squares: each edged in the plan's colour and filled as it is driven
    (progress: {square: share driven}). On the Wardrive map (no metres) each says its share driven. On the Plan page
    (metres: {square: metres of street}) each says who holds it (with wars_layer) over its street and the time that
    takes, and the share driven when it has one."""
    out = []
    mine = wars_layer.me.get("team") if wars_layer is not None else None
    for key in squares:
        s, w, n, e = square_box(key)
        lines = []
        color = theme.PLAN
        fill = 45
        share = progress.get(key, 0.0) if progress is not None else None
        if share is not None:
            color = theme.GREEN if share >= 0.95 else theme.PLAN
            fill = 25 + int(70 * share)
        if progress is not None and metres is None:
            lines.append("%d%%" % int(share * 100))
        else:
            if wars_layer is not None:
                lines.append(holder_words(wars_layer, key, mine))
            street = (metres or {}).get(key)
            if street is not None:
                lines.append("%s · %s%s" % (fmt_distance(street, miles), fmt_duration(street / WARDRIVE_SPEED),
                                            " · %d%%" % int(share * 100) if share else ""))
        out.append({"box": (s, w, n, e), "color": color, "fill": fill, "width": 3.0 if key in picked else 2.2,
                    "label": "\n".join(t for t in lines if t)})
    return out


def flood(held, key, most=FLOOD_MOST):
    """The squares held by the team that holds `key`, joined to it side by side through each other, nearest first:
    breadth first from key, so the first n are the n nearest in steps across the grid. held((row, col)) is the
    tile there or None (wars.Wars.held). (squares, team), or ([], "") when no team holds key."""
    first = held(key)
    team = (first or {}).get("team") or ""
    if not team:
        return [], ""
    order, seen, queue = [key], {key}, deque([key])
    while queue and len(order) < most:
        r, c = queue.popleft()
        for nb in ((r - 1, c), (r, c + 1), (r + 1, c), (r, c - 1)):
            if nb not in seen:
                seen.add(nb)
                tile = held(nb)
                if tile is not None and (tile.get("team") or "") == team:
                    order.append(nb)
                    queue.append(nb)
    return order[:most], team


def connected(squares, key):
    """The squares of `squares` joined to key side by side through each other, key among them, in their order."""
    pool = set(squares)
    if key not in pool:
        return []
    group, queue = {key}, deque([key])
    while queue:
        r, c = queue.popleft()
        for nb in ((r - 1, c), (r, c + 1), (r + 1, c), (r, c - 1)):
            if nb in pool and nb not in group:
                group.add(nb)
                queue.append(nb)
    return [k for k in squares if k in group]


# Planning, away from the window
def run_job(job, net, progress=None):
    """Plans one drive. job: {"kind": "cover", "squares", "start", "end", "finish", "sweep"[, "todo", "corridor",
    "coverage" (roads.COVERAGES)]} or {"kind": "route", "stops"[, "style" (ROUTE_STYLES)]}. todo: only the streets near these points (the rest of a plan); corridor: the
    sweep (a, b, half width) when it is not the one between start and end. Returns {"ok", "why", "points",
    "names", "junctions", "stops", "facts"}."""
    if job["kind"] == "cover":
        corridor = job.get("corridor")
        if corridor is None and not job["squares"] and job.get("start") and job.get("end"):
            corridor = (job["start"], job["end"], float(job.get("sweep") or 400))
        area = Area(job["squares"], corridor)
        points, names, junctions, facts = net.cover(area, job.get("start"), job.get("end"), job.get("finish", "start"),
                                                    progress=progress, todo=job.get("todo"),
                                                    reach=roads.REACH.get(job.get("coverage"), 0.0))
        if points is None:
            return {"ok": False, "why": facts}
        return {"ok": True, "kind": "cover", "points": points, "names": names, "junctions": junctions, "stops": [],
                "facts": facts}
    return _route_job(job, net, progress)


def squares_along(points, size=SQUARE, inside=PASS_INSIDE_M, step=25.0):
    """The squares a line runs through, in the order it reaches them: each it runs at least `inside` metres through,
    and those its first and last points are in."""
    if not points:
        return []
    order, metres = [], {}
    for a, b in zip(points, points[1:]):
        d = distance_m(a, b)
        n = max(1, int(d // step))
        for k in range(n):
            t = (k + 0.5) / n
            key = square_key(a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, size)
            if key not in metres:
                metres[key] = 0.0
                order.append(key)
            metres[key] += d / n
    ends = {square_key(*points[0], size), square_key(*points[-1], size)}
    return [k for k in order if metres[k] >= inside or k in ends]


class _Line:
    """A drive put together leg by leg: its points, the street name of each piece and which points are junctions."""

    def __init__(self, first):
        self.points, self.names, self.junctions = [first], [], [None]

    def add(self, points, names, junctions):
        if len(points) < 2:
            return
        if distance_m(self.points[-1], points[0]) > 1.0:
            self.names.append("")
            self.points.append(points[0])
            self.junctions.append(junctions[0])
        self.names += list(names)
        self.points += list(points[1:])
        self.junctions += list(junctions[1:])


class Superseded(Exception):
    """A newer plan is asked for: this one is not needed any more."""


def _quickest(net, a, b, progress=None):
    """(points, names, junctions) of the quickest way along the streets, or None (no street map there)."""
    try:
        leg = net.route(a, b) if progress is None else net.route(a, b, progress=progress)
    except Superseded:
        raise
    except Exception:
        leg = None
    return leg if leg is not None and len(leg[0]) >= 2 else None


def _route_job(job, net, progress=None):
    """A drive through destinations in order (run_job's "route"). style "direct": the quickest way to each.
    "detour" and "max": on each leg, the squares the quickest way runs through are swept (a Quick sweep, or every
    street), CHUNK squares at a time, each drive ending on the side of the next destination; then on to it. A square
    swept on one leg is not swept again on the next."""
    stops = job["stops"]
    order = None
    if job.get("order"):
        order = net.order(stops, ends=job["order"] == "ends", progress=progress)
        stops = [stops[i] for i in order]
    style = job.get("style") or "direct"
    style = style if style in STYLE_REACH or style == "direct" else "direct"
    line = _Line(stops[0])
    index, straight = [], 0
    swept, per, done = [], {}, set()
    street = area_m = streets = missed = failed = 0
    for a, b in zip(stops, stops[1:]):
        leg = _quickest(net, a, b, progress)
        if style != "direct":
            keys = [k for k in squares_along(leg[0] if leg else [a, b]) if k not in done]
            if len(done) + len(keys) > job.get("most", TRIP_SQUARES_MOST):
                return {"ok": False, "why": "That trip runs through more than %d squares. Create separate plans "
                        "or use Direct." % TRIP_SQUARES_MOST}
            here = a
            for i in range(0, len(keys), CHUNK):
                chunk = keys[i:i + CHUNK]
                area = Area(chunk)
                out = b if area.contains(*b) else net._edge_point(area, b)
                points, names, junctions, facts = net.cover(area, here, out, "end", progress=progress,
                                                            reach=STYLE_REACH[style])
                if points is None:
                    continue                # no streets there (or no street map): the quickest way goes on
                line.add(points, names, junctions)
                here = points[-1]
                done.update(chunk)
                swept += chunk
                street += facts["street_m"]
                area_m += facts.get("area_m", facts["street_m"])
                streets += facts["streets"]
                missed += facts.get("missed", 0)
                failed += facts.get("failed_tiles", 0)
                for k, m in (facts.get("per_square") or {}).items():
                    per[k] = per.get(k, 0.0) + m
            if here != a:
                leg = _quickest(net, here, b, progress)
            a = here
        if leg is None:
            leg = ([a, b], [""], [None, None])
            # Further than a street is from a tap, the way is not known: no street map there.
            straight += distance_m(a, b) > roads.NEAREST_M
        line.add(*leg)
        index.append(len(line.points) - 1)
    facts = {"straight": straight, "legs": len(stops) - 1, "style": style}
    if order is not None:
        facts["order"] = order
    if swept:
        facts.update(swept=swept, street_m=street, area_m=area_m, streets=streets, missed=missed,
                     per_square=per, failed_tiles=failed)
    return {"ok": True, "kind": "route", "points": line.points, "names": line.names, "junctions": line.junctions,
            "stops": index[:-1], "facts": facts}


class Planner(QObject):
    """Plans in a thread of its own, newest request first: tapping another square while one plan is being made
    drops it for the newer choice as soon as it can stop. A job's "then" (answer -> answer) runs there too, on a
    plan made: what is done with it before the window has it. Jobs given to ahead() are planned when nothing else
    is asked for."""

    done = Signal(int, object)        # request number, run_job's answer
    step = Signal(int, str)           # request number, what it is doing
    spare = Signal(object, object)    # the key a job of ahead() was given with, run_job's answer

    def __init__(self, net=None, parent=None):
        super().__init__(parent)
        self.net = net
        self._lock = threading.Lock()
        self._inbox = WorkerInbox(self, self._notify)
        self._job = None
        self._ahead = []
        self.number = 0
        self._thread = None

    def ask(self, job):
        with self._lock:
            self.number += 1
            self._job = (self.number, job)
            self._ahead = []
            self._start()
            return self.number

    def ahead(self, jobs):
        """Plans these too ([(key, job)]), one by one, until something is asked for. In place of any left from the
        last call."""
        with self._lock:
            self._ahead = list(jobs)
            if self._ahead:
                self._start()

    def _start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, args=(self._inbox.begin(),), daemon=True,
                                            name="planner")
            self._thread.start()

    def _notify(self, number, value):
        if number is None:
            self.spare.emit(*value)
        elif isinstance(value, str):
            self.step.emit(number, value)
        else:
            self.done.emit(number, value)

    def _run(self, send):
        while True:
            with self._lock:
                key = None
                if self._job is not None:
                    number, job = self._job
                    self._job = None
                elif self._ahead:
                    number, (key, job) = None, self._ahead.pop(0)
                else:
                    self._thread = None
                    send()
                    return

            def progress(done, total, number=number):
                if self._job is not None:
                    raise Superseded
                if number is not None and total > 8 and done % 4 == 0:
                    send(number, "Reading the streets: %d of %d map pieces" % (done, total), final=False)

            try:
                answer = run_job(job, self.net or roads.network(), progress)
                if answer.get("ok") and job.get("then") is not None:
                    answer = job["then"](answer)
            except Superseded:
                continue
            except Exception as exc:   # never take the window down with it
                answer = {"ok": False, "why": "The plan could not be made (%s)." % exc}
            send(number, answer if number is not None else (key, answer), final=False)


# Lists
class TwoLines(QStyledItemDelegate):
    """A list row of two lines, tall enough for a finger: what it is, and smaller under it its details; with an
    icon before them when it has one (Qt.DecorationRole, a QPixmap)."""

    def __init__(self, parent=None, height=44):
        super().__init__(parent)
        self.height = height

    def sizeHint(self, option, index):
        return QSize(max(40, option.rect.width()), self.height)

    def paint(self, p, option, index):
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(option.rect).adjusted(2, 1, -2, -1)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        if selected:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(theme.ACCENT_TINT))
            p.drawRoundedRect(r, 6, 6)
        x = r.left() + 8
        icon = index.data(Qt.ItemDataRole.DecorationRole)
        if isinstance(icon, QPixmap) and not icon.isNull():
            size = icon.deviceIndependentSize()
            p.drawPixmap(QPointF(x, r.center().y() - size.height() / 2), icon)
            x += size.width() + 8
        width = max(10.0, r.right() - 6 - x)
        title = index.data(Qt.ItemDataRole.DisplayRole) or ""
        detail = index.data(DETAIL_ROLE) or ""
        p.setFont(theme.ui_font(9.5, QFont.Weight.DemiBold))
        top_fm = p.fontMetrics()
        p.setFont(theme.ui_font(8.5))
        low_fm = p.fontMetrics()
        high = top_fm.height() + (low_fm.height() if detail else 0)
        y = r.top() + (r.height() - high) / 2
        p.setFont(theme.ui_font(9.5, QFont.Weight.DemiBold))
        p.setPen(QColor(theme.GOLD if selected else theme.TEXT))
        p.drawText(QRectF(x, y, width, top_fm.height()), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                   top_fm.elidedText(title, Qt.TextElideMode.ElideRight, int(width)))
        if detail:
            p.setFont(theme.ui_font(8.5))
            p.setPen(QColor(theme.MUTED))
            p.drawText(QRectF(x, y + top_fm.height(), width, low_fm.height()),
                       int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                       low_fm.elidedText(detail, Qt.TextElideMode.ElideRight, int(width)))
        p.restore()


class SavedPlans(QAbstractListModel):
    """The saved-plan library only formats visible rows."""

    def __init__(self, reader, parent):
        super().__init__(parent)
        self.reader = reader
        self.metadata = {}
        self.paths = []
        self.active = None
        self.miles = False

    def replace(self, paths, active, miles):
        if self.paths != paths:
            self.beginResetModel()
            self.paths = paths
            self.active, self.miles = active, miles
            self.endResetModel()
        elif paths:
            self.active, self.miles = active, miles
            self.dataChanged.emit(self.index(0), self.index(len(paths) - 1))

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.paths)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or index.row() >= len(self.paths):
            return None
        path = self.paths[index.row()]
        active = str(path) == self.active
        if role == PATH_ROLE:
            return str(path)
        if role == Qt.ItemDataRole.DisplayRole:
            item = self.metadata.get(path.name, {})
            return ("● " if active else "") + ("★ " if item.get("favorite") else "") + self.title(path)
        if role == DETAIL_ROLE:
            facts = self.reader.get(path)
            return facts_line(facts, self.miles) if facts else ""
        if role == Qt.ItemDataRole.ToolTipRole:
            return "Shown on the Wardrive map" if active else path.name

    def title(self, path):
        return str(self.metadata.get(path.name, {}).get("title") or path.stem)


class TurnModel(QAbstractListModel):
    """The turns of the plan shown, a row each made only when it comes into view: a plan over every street of a
    few squares has thousands of turns."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.turns = []
        self.miles = False
        self._icons = {}

    def set_turns(self, turns, miles=False):
        self.beginResetModel()
        self.turns, self.miles = list(turns), miles
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.turns)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not 0 <= index.row() < len(self.turns):
            return None
        m = self.turns[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return m.instruction()
        if role == DETAIL_ROLE:
            return "Start" if m.kind == "depart" else "at %s" % fmt_distance(m.at, self.miles)
        if role == Qt.ItemDataRole.DecorationRole:
            key = (m.kind, m.side, theme.NAME)
            if key not in self._icons:
                from .navview import turn_pixmap
                self._icons[key] = turn_pixmap(m.kind, m.side, 22, theme.TEXT)
            return self._icons[key]
        if role == Qt.ItemDataRole.ToolTipRole:
            return m.instruction()
        return None


class PlanMap(TileMap):
    """The planning map: the squares picked, the drive, and its start, end and stops, which can be dragged."""

    pin_moved = Signal(object, float, float)        # "start", "end" or a stop's index, and where it was let go

    def __init__(self, parent=None):
        super().__init__(parent)
        self._held = None           # the pin being dragged: [which, where it was, from
        #                             the finger to its spot, where the finger came down, moved]
        self.start_pin = None
        self.end_pin = None
        self.stops = []
        self.grid = False           # the WDGWars square grid, while squares are being picked
        self.turn = None            # (lat, lon, kind, side): the turn picked in the list of turns

    # Pins dragged to another place
    def pin_at(self, at):
        """The pin drawn under a point of the map: "start", "end", a stop's index or None. The one on top first."""
        for which, pin in (("end", self.end_pin), ("start", self.start_pin)):
            if pin is not None:
                spot = self.to_screen(*pin)
                if abs(at.x() - spot.x()) <= 16 and spot.y() - 38 <= at.y() <= spot.y() + 10:
                    return which
        best = None
        for i, stop in enumerate(self.stops):
            spot = self.to_screen(*stop)
            d = math.hypot(at.x() - spot.x(), at.y() - spot.y())
            if d <= STOP_TAP_PX and (best is None or d <= best[0]):
                best = (d, i)
        return best[1] if best else None

    def _pin(self, which):
        return self.start_pin if which == "start" else self.end_pin if which == "end" else self.stops[which]

    def _set_pin(self, which, where):
        if which == "start":
            self.start_pin = where
        elif which == "end":
            self.end_pin = where
        else:
            self.stops[which] = where
        self.update()

    def _hold_pin(self, at):
        which = self.pin_at(at)
        self._held = None if which is None else [which, self._pin(which), self.to_screen(*self._pin(which)) - at, at,
                                                 False]

    def _drag_pin(self, at, slop):
        """True while a pin is held (the map stays where it is)."""
        held = self._held
        if held is None:
            return False
        delta = at - held[3]
        if held[4] or abs(delta.x()) + abs(delta.y()) >= slop:
            held[4] = True
            self._set_pin(held[0], self.to_latlon(at + held[2]))
        return True

    def _drop_pin(self, cancel=False):
        """Lets go of the pin held. True when it was moved."""
        held, self._held = self._held, None
        if held is None or not held[4]:
            return False
        if cancel:
            self._set_pin(held[0], held[1])
        else:
            self.pin_moved.emit(held[0], *self._pin(held[0]))
        return True

    def mousePressEvent(self, event):
        super().mousePressEvent(event)
        if event.button() == Qt.MouseButton.LeftButton:
            self._hold_pin(event.position())

    def mouseMoveEvent(self, event):
        if self._drag is None or not self._drag_pin(event.position(), DRAG_SLOP):
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._drop_pin():
            self._drag = None
        super().mouseReleaseEvent(event)

    def touch(self, points, cancel=False):
        if cancel or not points:
            if self._drop_pin(cancel):
                self._touch = None
                return
        elif len(points) == 1:
            at = next(iter(points.values()))
            if self._touch is None:
                self._hold_pin(at)
            elif self._drag_pin(at, TAP_SLOP):
                return
        else:
            self._drop_pin(cancel=True)         # a second finger: a pinch, not a drag
        super().touch(points, cancel)

    def _draw_overlays(self, p):
        if self.grid and self.zoom >= 11:
            self._draw_grid(p)
        super()._draw_overlays(p)

    def fit_under(self, points, top=0, margin=12, max_zoom=18):
        """fit(), into the part of the map under the controls over its top (top: where they end, in pixels), so that
        the labels of the squares at the top, in their top left corners, are not under them. With too little room
        under them, fit() over the whole map."""
        if not points:
            return
        if top <= 0 or self.height() - top < 4 * margin + 100:
            return self.fit(points)
        self._stop_snap()
        lats, lons = [p[0] for p in points], [p[1] for p in points]
        for zoom in range(max_zoom, MIN_ZOOM - 1, -1):
            x0, y0 = world_px(max(lats), min(lons), zoom)
            x1, y1 = world_px(min(lats), max(lons), zoom)
            if x1 - x0 <= self.width() - 2 * margin and y1 - y0 <= self.height() - top - 2 * margin:
                break
        self.zoom = zoom
        # The middle of the points in the middle of the room under the controls
        self.center = latlon((x0 + x1) / 2, (y0 + y1) / 2 - top / 2, zoom)
        self.update()

    def _draw_grid(self, p):
        south, west, north, east = self.geo_bounds()
        rows = range(int(math.floor(south / SQUARE)), int(math.floor(north / SQUARE)) + 2)
        cols = range(int(math.floor(west / SQUARE)), int(math.floor(east / SQUARE)) + 2)
        if len(rows) * len(cols) > 900:
            return
        color = QColor(theme.TEXT)
        color.setAlpha(70)
        p.setPen(QPen(color, 1, Qt.PenStyle.DashLine))
        for r in rows:
            y = self.to_screen(r * SQUARE, west).y()
            p.drawLine(QPointF(0, y), QPointF(self.width(), y))
        for c in cols:
            x = self.to_screen(south, c * SQUARE).x()
            p.drawLine(QPointF(x, 0), QPointF(x, self.height()))

    def _draw_markers(self, p):
        super()._draw_markers(p)
        font = theme.ui_font(8, QFont.Weight.Bold)
        p.setFont(font)
        for n, (lat, lon) in enumerate(self.stops, 1):
            self._badge(p, self.to_screen(lat, lon), str(n), QColor(theme.PLAN), 9)
        if self.turn is not None:
            from .navview import draw_turn
            lat, lon, kind, side = self.turn
            at = self.to_screen(lat, lon)
            r = 17.0
            p.setPen(QPen(QColor(0, 0, 0, 210), 2))
            p.setBrush(QColor(theme.GOLD))
            p.drawEllipse(at, r, r)
            draw_turn(p, QRectF(at.x() - r * 0.8, at.y() - r * 0.8, r * 1.6, r * 1.6), kind, side, theme.ON_ACCENT)
        if self.start_pin is not None:
            self._flag(p, self.to_screen(*self.start_pin), "S", QColor(theme.GREEN))
        if self.end_pin is not None:
            self._flag(p, self.to_screen(*self.end_pin), "E", QColor(theme.RED))

    @staticmethod
    def _badge(p, at, text, color, r):
        p.setPen(QPen(QColor(0, 0, 0, 210), 2))
        p.setBrush(color)
        p.drawEllipse(at, r, r)
        p.setPen(QColor(theme.ON_ACCENT))
        p.drawText(QRectF(at.x() - r, at.y() - r, 2 * r, 2 * r), Qt.AlignmentFlag.AlignCenter, text)

    def _flag(self, p, at, text, color):
        """A map pin with a letter in its head, its point on the spot."""
        r = 11.0
        head = QPointF(at.x(), at.y() - r * 2.1)
        path = QPainterPath(at)
        path.lineTo(head.x() - r * 0.9, head.y() + r * 0.6)
        path.arcTo(QRectF(head.x() - r, head.y() - r, 2 * r, 2 * r), 210, -240)
        path.closeSubpath()
        p.setPen(QPen(QColor(0, 0, 0, 210), 2))
        p.setBrush(color)
        p.drawPath(path)
        p.setPen(QColor("#ffffff"))
        p.setFont(theme.ui_font(9, QFont.Weight.Black))
        p.drawText(QRectF(head.x() - r, head.y() - r, 2 * r, 2 * r), Qt.AlignmentFlag.AlignCenter, text)


class PlanPage(Page):
    title = "Plan a drive"

    def __init__(self, ctl, parent=None):
        super().__init__(ctl, parent)
        self.mode = "squares"
        self.squares = []           # [(row, col)] in the order picked
        self.start = self.end = None
        self.stops = []             # destinations, in order (Route)
        self.swept = []             # the squares a Detour or Max drive sweeps on the way: [(row, col)]
        self.coverage = ctl.prefs.get("plan_coverage", "complete")
        if self.coverage not in roads.REACH:
            self.coverage = "complete"
        self.route_style = ctl.prefs.get("plan_route", "direct")
        if self.route_style not in dict((k, n) for k, n, _w in ROUTE_STYLES):
            self.route_style = "direct"
        self.result = None          # the planned drive: run_job's answer, plus "plan" (guidance.Plan)
        self.points = []            # its line
        self.opened = None          # {"path", "full", "progress"}: the saved plan shown, as opened from the list
        self.todo = None            # with "Plan the rest": the points of that plan not driven yet
        self.corridor = None        # and the sweep it was made for, when it had no squares
        self.rest_of = None         # and its file's name
        self._asked = 0
        self.pending = False        # a plan is asked for and not back yet
        self._listed = None
        self._centered = False
        self._pins_seen = 0
        self._progress_seen = None
        self._shown_routing = None  # whether the drive shown was planned as a Route
        self._pick = None           # the last Territory pick: {"squares" it added, the squares "after" it}
        self._ground = None         # a Territory pick waiting on more of the team's ground (_ask_ground)
        self.planner = Planner(parent=self)
        self.planner.done.connect(self._planned)
        self.planner.step.connect(self._step)
        self.planner.spare.connect(self._planned_ahead)
        self._known = {}            # _key(job) -> its answer: the last few plans made, and those made ahead
        self._spot = None           # where you were when a plan last started from where you are (_here)
        self._ordering = False      # the plan asked for also puts the destinations in the shortest order
        self._soon = QTimer(self)    # a plan follows a moment after the last tap, not after every tap
        self._soon.setSingleShot(True)
        self._soon.setInterval(650)
        self._soon.timeout.connect(self._plan)
        self.facts_reader = PlanFacts(self)
        self.facts_reader.ready.connect(self._facts_ready)
        self._index_read = BackgroundRead(self)
        self._index_read.ready.connect(self._apply_index)
        self._next_index = 0.0

        root = QHBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(12)
        self.root = root

        # The panel: the plan made, how it ends, its turns, and the plans kept
        side = QFrame()
        side.setObjectName("card")
        side.setFixedWidth(300)
        outer = QVBoxLayout(side)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea { background: transparent; }")
        body = QWidget()
        body.setObjectName("planPanel")
        body.setStyleSheet("#planPanel { background: transparent; }")
        scroll.setWidget(body)
        outer.addWidget(scroll)
        self.scroll = scroll
        from .planpanel import PlanWorkspace, _section
        sections = QVBoxLayout(body)
        sections.setContentsMargins(12, 10, 12, 12)
        sections.setSpacing(0)
        panels = [_section()[0] for _ in range(3)]
        for panel in panels:
            sections.addWidget(panel)
        sl = panels[1].layout()
        self.side = side

        # First, as it is the first thing to choose: how much of each square a capture drives, or how a drive to
        # destinations goes; three choices each, one shown at a time.
        self.cover_box, self.cover_buttons, self.cover_note = self._choices(
            "HOW MUCH OF EACH SQUARE", [(k, n, w) for k, _m, n, w in roads.COVERAGES], self.coverage,
            self._coverage_changed)
        sl.addWidget(self.cover_box)
        self.style_box, self.style_buttons, self.style_note = self._choices(
            "HOW TO GET THERE", ROUTE_STYLES, self.route_style, self._style_changed)
        sl.addWidget(self.style_box)
        sl.addWidget(label("THE DRIVE", "section", 9))
        self.headline = label("Nothing planned yet", None, 13, QFont.Weight.Bold, wrap=True)
        sl.addWidget(self.headline)
        self.facts = label("Tap one or more squares on the map. Every street in them is planned into one drive, "
                           "to take the whole square.", "muted", 9.5, wrap=True)
        self.facts.setTextFormat(Qt.TextFormat.PlainText)
        sl.addWidget(self.facts)
        self.status = label("", None, 9, wrap=True)
        self.status.hide()
        sl.addWidget(self.status)
        self.b_order = button("Shortest order", None, self._order)
        self.b_order.setToolTip("Put the destinations in the order that makes the shortest drive. The first stays "
                                "first when the drive starts there; an End pin stays last.")
        self.b_order.setMinimumHeight(38)
        self.b_order.hide()
        sl.addWidget(self.b_order)

        self.choice = label("", "muted", 9, wrap=True)
        self.choice.setTextFormat(Qt.TextFormat.PlainText)
        sl.addWidget(self.choice)
        self.finish = QComboBox()
        for key, text in FINISHES:
            self.finish.addItem(text, key)
        self.finish.setCurrentIndex(max(0, [k for k, _ in FINISHES].index(ctl.prefs.get("plan_finish", "start"))
                                        if ctl.prefs.get("plan_finish", "start") in dict(FINISHES) else 0))
        self.finish.currentIndexChanged.connect(self._finish_changed)
        sl.addWidget(self.finish)
        self.sweep = QComboBox()
        for metres, text in SWEEPS:
            self.sweep.addItem("%s (%d m each side)" % (text, metres), metres)
        want = int(ctl.prefs.get("plan_sweep", 400) or 400)
        self.sweep.setCurrentIndex(next((i for i, (m, _) in enumerate(SWEEPS) if m == want), 1))
        self.sweep.setToolTip("With no squares picked: how far either side of the line from start to end every "
                              "street is swept")
        self.sweep.currentIndexChanged.connect(self._sweep_changed)
        self.sweep.hide()                   # until a start and an end pin are set with no squares
        sl.addWidget(self.sweep)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.b_undo, self.b_redo = button("Undo"), button("Redo")
        for b in (self.b_undo, self.b_redo, button("Clear", None, self._clear)):
            b.setMinimumHeight(38)
            row.addWidget(b)
        sl.addLayout(row)

        sl.addSpacing(4)
        sl.addWidget(label("KEEP IT", "section", 9))
        self.name = QLineEdit()
        self.name.setPlaceholderText("Name this plan")
        sl.addWidget(self.name)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.b_save = button("Save", None, self._save)
        self.b_copy = button("Save copy", None, lambda: self._save(copy=True))
        self.b_copy.setToolTip("Save as a separate plan with its own progress")
        self.b_gpx = button("GPX", None, self._gpx)
        self.b_gpx.setToolTip("Export the drive and its turns as GPX for other apps")
        for b in (self.b_save, self.b_copy, self.b_gpx):
            b.setEnabled(False)
            b.setMinimumHeight(38)
            row.addWidget(b)
        sl.addLayout(row)

        # Under the panel, in view however far it is scrolled: what the page is for
        foot = QVBoxLayout()
        foot.setContentsMargins(12, 8, 12, 10)
        foot.setSpacing(6)
        self.b_rest = button("Plan the rest", None, self._plan_rest)
        self.b_rest.setToolTip("Plan a drive over only the streets of this plan not driven yet, from where you are")
        self.b_rest.setMinimumHeight(38)
        self.b_rest.hide()
        foot.addWidget(self.b_rest)
        self.b_go = button("▶  Start drive", "primary", self._start_drive)
        self.b_go.setToolTip("Save the plan, start the wardrive and give turn-by-turn directions on the Wardrive map")
        self.b_go.setMinimumHeight(40)
        self.b_go.setEnabled(False)
        foot.addWidget(self.b_go)
        outer.addLayout(foot)

        # Every turn of the drive: tap one to see it on the map
        sl.addSpacing(4)
        self.turns_title = label("TURNS", "section", 9)
        sl.addWidget(self.turns_title)
        self.turn_model = TurnModel(self)
        self.turns = QListView()
        self.turns.setModel(self.turn_model)
        self.turns.setItemDelegate(TwoLines(self.turns, 38))
        self.turns.setUniformItemSizes(True)
        self.turns.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.turns.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.turns.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.turns.setToolTip("Tap a turn to see it on the map")
        self.turns.clicked.connect(self._turn_picked)
        sl.addWidget(self.turns)
        for w in (self.turns_title, self.turns):
            w.hide()

        sl = panels[0].layout()
        head = QHBoxLayout()
        head.addWidget(label("YOUR PLANS", "section", 9))
        self.plan_count = label("", "muted", 9)
        head.addWidget(self.plan_count)
        head.addStretch()
        self.plan_sort = QComboBox()
        self.plan_sort.addItems(["Recent", "Name", "Longest", "Shortest"])
        self.plan_sort.setToolTip("Sort saved plans")
        head.addWidget(self.plan_sort)
        sl.addLayout(head)
        self.plan_search = QLineEdit()
        self.plan_search.setPlaceholderText("Find a saved plan…")
        self.plan_search.setClearButtonEnabled(True)
        sl.addWidget(self.plan_search)
        self.list = QListView()
        self.library = SavedPlans(self.facts_reader, self.list)
        self.list.setModel(self.library)
        self.list.setItemDelegate(TwoLines(self.list, 46))
        self.list.setUniformItemSizes(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setMinimumHeight(150)
        self.list_hint = EmptyHint(self.list, lambda: "No matching plans" if self._listed else
                                   "No plans yet. Plan a drive and press Save or Start drive.")
        self.list.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.plan_search.textChanged.connect(self._facts_ready)
        self.plan_sort.currentIndexChanged.connect(self._facts_ready)
        sl.addWidget(self.list)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.b_use = button("Show on Wardrive", None, self._use)
        self.b_use.setToolTip("Show this plan on the Wardrive map without directions")
        self.b_delete = button("Delete", "danger", self._delete)
        self.list.selectionModel().currentChanged.connect(self._library_actions)
        for b in (self.b_use, self.b_delete):
            b.setEnabled(False)
            b.setMinimumHeight(38)
            row.addWidget(b)
        sl.addLayout(row)
        sl.addStretch(1)
        root.addWidget(side)

        # The map, with what a tap does on top
        self.map = PlanMap()
        self._auto_view = None
        self._refit = QTimer(self)
        self._refit.setSingleShot(True)
        self._refit.timeout.connect(self._refit_view)
        self.map.follow(False)
        self.map.clicked.connect(self._tap)
        self.map.pin_moved.connect(self._pin_moved)
        self.map.grid = True
        tools = QVBoxLayout(self.map)
        tools.setContentsMargins(8, 8, 8, 8)
        tools.setSpacing(6)
        bar = QHBoxLayout()
        bar.setSpacing(6)
        self.modes = {}
        group = QButtonGroup(self)
        group.setExclusive(True)
        for key, text, tip in MODES:
            b = button(text, "mapTool", lambda _=False, k=key: self.set_mode(k), checkable=True)
            b.setToolTip(tip)
            b.setMinimumHeight(36)
            group.addButton(b)
            self.modes[key] = b
            bar.addWidget(b)
        self.modes["squares"].setChecked(True)
        self.modes["stops"].setToolTip("Drop destination pins to drive to, in order: tap one again to take it out. "
                                        "The drive starts at the Start pin, or where you are.")
        self.modes["territory"].setToolTip("Tap a square held by a team: every square of that team's ground joined "
                                           "to it, nearest first. Tap a picked square to take its group out.")
        bar.addSpacing(6)
        self.b_wars = button("Wars", "mapTool", self._wars_toggle, checkable=True)
        self.b_wars.setToolTip("WDGWars: who holds each square, and the White Rabbit targets")
        self.b_wars.setMinimumHeight(36)
        bar.addWidget(self.b_wars)
        bar.addStretch(1)
        self.tools_row = bar
        self.tools_more = QHBoxLayout()     # Wars moves down here when the map is too narrow for one line
        self.tools_more.setSpacing(6)
        self.tools_more.addStretch(1)
        tools.addLayout(bar)
        tools.addLayout(self.tools_more)
        # The hint and the WDGWars line each in a row of their own with room after them: a label set to the left
        # by alignment is measured for the whole width, so a wrapped line was given the height of one and cut off.
        self.hint = label(MODES[0][2], None, 8.5)
        self.wars_note = label("", None, 8.5)
        self.wars_note.setWordWrap(True)
        self.wars_note.hide()
        for w in (self.hint, self.wars_note):
            line = QHBoxLayout()
            line.setSpacing(0)
            line.addWidget(w)
            line.addStretch(1)
            tools.addLayout(line)
        tools.addStretch(1)
        self.wars = wars.for_controller(ctl)
        self.map.wars = self.wars
        self.pins = pins.for_controller(ctl)       # spots pinned on the Wardrive map
        self.map.pins = self.pins.items
        self.map.show_wars = bool(ctl.prefs.get("wars_layer"))
        self.b_wars.setChecked(self.map.show_wars)
        self.wars.changed.connect(self._wars_news)
        self.map.installEventFilter(self)
        root.addWidget(self.map, 1)
        # The shared layer may already have sent its change before Plan was first opened.
        self._wars_changed()
        self._show_choices()
        self._shown_routing = self._routing()
        self._describe()
        self.workspace = PlanWorkspace(self, outer, panels, tools)

    def _choices(self, title, options, current, changed):
        """A titled row of three buttons, one of them on, with what the one on does under it: (box, {key: button},
        note)."""
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 2, 0, 2)
        lay.setSpacing(5)
        lay.addWidget(label(title, "section", 8.5))
        row = QHBoxLayout()
        row.setSpacing(4)
        group = QButtonGroup(box)
        group.setExclusive(True)
        buttons = {}
        for key, name, what in options:
            b = button(name, "filter", lambda _=False, k=key: changed(k), checkable=True)
            b.setStyleSheet("padding: 3px 4px;")
            b.setToolTip(what)
            b.setMinimumHeight(34)
            b.setChecked(key == current)
            group.addButton(b)
            buttons[key] = b
            row.addWidget(b, 1)
        lay.addLayout(row)
        note = label(dict((k, w) for k, _n, w in options)[current], "muted", 8.5, wrap=True)
        lay.addWidget(note)
        box._group = group
        return box, buttons, note

    def _show_times(self):
        """How long the drive takes with each choice, on its button, as far as it is known."""
        jobs = self._variants()
        for buttons, names in ((self.cover_buttons, {k: n for k, _m, n, _w in roads.COVERAGES}),
                               (self.style_buttons, {k: n for k, n, _w in ROUTE_STYLES})):
            for key, b in buttons.items():
                job = jobs.get(key)
                known = self._known.get(self._key(job)) if job is not None else None
                text = names[key]
                if known is not None:
                    text += "\n" + short_time(known["length_m"] / WARDRIVE_SPEED)
                if text != b.text():
                    b.setText(text)
                    b.setMinimumHeight(44 if known is not None else 34)

    def _variants(self):
        """{choice: job} of the drive picked with each coverage, or each way to get there."""
        if self.todo is not None or self.opened is not None or self._job() is None:
            return {}
        if self._routing():
            return {k: self._job(k) for k, _n, _w in ROUTE_STYLES}
        return {k: self._job(k) for k in roads.REACH} if self.squares else {}

    @staticmethod
    def _key(job):
        """What tells one job from another."""
        if job["kind"] == "route":
            return ("route", job["style"]) + tuple(tuple(p) for p in job["stops"])
        return ("cover", tuple(sorted(job["squares"])), job["start"], job["end"], job["finish"], job["sweep"],
                job.get("coverage"))

    def _keep_known(self, job, answer):
        """Keeps a plan made for a choice changed back to it. One with streets missing for want of internet is
        made again."""
        if not answer.get("ok") or answer["facts"].get("failed_tiles") or job.get("todo") is not None:
            return
        key = self._key(job)
        self._known.pop(key, None)
        self._known[key] = dict(answer, length_m=length_km(answer["points"]) * 1000.0)
        while len(self._known) > KNOWN_MOST:
            del self._known[next(iter(self._known))]

    def _plan_ahead(self):
        """The other choices planned too, once the one picked is: their times show, and picking one is instant."""
        jobs = []
        for job in self._variants().values():
            key = self._key(job)
            if key in self._known:
                self._known[key] = self._known.pop(key)     # still wanted: not the next to go
            else:
                jobs.append((job, dict(job, most=AHEAD_SQUARES)))
        self.planner.ahead(jobs)

    def _planned_ahead(self, job, answer):
        self._keep_known(job, answer)
        self._show_times()

    def _coverage_changed(self, key):
        self.coverage = key
        self.cover_buttons[key].setChecked(True)
        self.cover_note.setText(dict((k, w) for k, _m, _n, w in roads.COVERAGES)[key])
        self.ctl.prefs.set("plan_coverage", key)
        if self.squares and self.todo is None:
            self._changed()             # the rest of a plan drives every street it left, whatever this says
        else:
            self.workspace.edits.record()

    def _style_changed(self, key):
        self.route_style = key
        self.style_buttons[key].setChecked(True)
        self.style_note.setText(dict((k, w) for k, _n, w in ROUTE_STYLES)[key])
        self.ctl.prefs.set("plan_route", key)
        self._changed()

    def _routing(self):
        """True when the drive planned goes to destinations (Route), not over squares or a sweep."""
        return self.mode == "stops" or (bool(self.stops) and not self.squares)

    def _show_choices(self):
        """Route: how the drive goes. Squares: how much of each square, and how it finishes."""
        routing = self._routing()
        self.style_box.setVisible(routing)
        self.cover_box.setVisible(not routing and (self.mode in ("squares", "territory") or bool(self.squares)))
        self.finish.setVisible(not routing)
        # An order to choose: two destinations or more after the first place and before the last
        self.b_order.setVisible(routing and len(self.stops) - (0 if self.start or self._here() else 1) >= 2)

    def set_shape(self, shape):
        """Portrait: the map on top and the panel under it."""
        super().set_shape(shape)
        side_by_side(self.root, self.side, shape, 300, 330)
        self._size_turns()

    def eventFilter(self, watched, event):
        if watched is self.map and event.type() == QEvent.Type.Resize:
            self._fit_tools()
            if self._auto_view is not None:
                self._refit.start(0)        # let the button layout settle after rotation
        return super().eventFilter(watched, event)

    def _fit_tools(self):
        """The mode buttons and Wars on one line when they fit, else Wars on a line of its own under them, so no
        button ever cuts its own name; and the WDGWars line no wider than the map."""
        buttons = list(self.modes.values()) + [self.b_wars]
        room = self.map.width() - 16
        need = sum(b.sizeHint().width() for b in buttons) + 6 * len(buttons) + 6
        self.hint.setMaximumWidth(max(120, room))
        self._fit_note()
        # On a very narrow map (a 480 px portrait screen) the last mode buttons join Wars on the second line too.
        if need <= room:
            first = buttons
        else:
            first, used = [], 0
            for b in buttons[:-1]:
                used += b.sizeHint().width() + 6
                if used > room and first:
                    break
                first.append(b)
        second = [b for b in buttons if b not in first]
        if [self.tools_row.itemAt(i).widget() for i in range(self.tools_row.count())
                if self.tools_row.itemAt(i).widget() is not None] == first:
            return
        for b in buttons:
            self.tools_row.removeWidget(b)
            self.tools_more.removeWidget(b)
        for i, b in enumerate(first):
            # Wars after the little gap that sets it apart from the modes, before the stretch
            self.tools_row.insertWidget(self.tools_row.count() - 1 if b is self.b_wars else i, b)
        for i, b in enumerate(second):
            self.tools_more.insertWidget(i, b)

    def _fit_note(self):
        """The WDGWars line on one line when the map has room for it, else wrapped to the room there is. (A label
        that wraps is otherwise laid out far narrower than it could be.)"""
        note = self.wars_note
        room = max(120, min(460, self.map.width() - 16))
        need = note.fontMetrics().horizontalAdvance(note.text()) + 20      # its padding and edge
        note.setMaximumWidth(room)
        note.setMinimumWidth(min(need, room))

    def _glass(self):
        style = ("background: rgba(%s,215); border: 1px solid %s; border-radius: 8px; padding: 4px 9px; color: %s;"
                 % (theme.BG_RGB, theme.LINE, theme.TEXT))
        self.hint.setStyleSheet(style)
        self.wars_note.setStyleSheet(style)

    # What a tap does
    def set_mode(self, mode):
        self.mode = mode
        if not self.modes[mode].isChecked():
            self.modes[mode].setChecked(True)
        self._show_hint()
        self.map.grid = mode in ("squares", "territory")
        if mode == "territory" and not self.map.show_wars:
            self.b_wars.setChecked(True)        # a team's ground is picked off the WDGWars layer
            self._wars_toggle(True)
        was = self._shown_routing
        self._show_choices()
        self._describe()
        if self.result is None and not self.pending:
            self._describe_result()
        if was is not None and was != self._routing() and self._job() is not None:
            self._changed()                     # Route and Squares plan different drives from the same pins
        self._shown_routing = self._routing()
        self.map.update()

    def _show_hint(self):
        text = dict((k, tip) for k, _t, tip in MODES)[self.mode]
        if (self.mode == "start" and self.start) or (self.mode == "end" and self.end):
            text = "Drag the pin to move it, tap it to remove it"
        self.hint.setText(text)

    def _pin_moved(self, which, lat, lon):
        """A pin dragged to another place on the map."""
        if which == "start":
            self.start = (lat, lon)
        elif which == "end":
            self.end = (lat, lon)
        elif which < len(self.stops):
            self.stops[which] = (lat, lon)
            self.workspace.edits.keep_labels()
        self._changed()

    def _order(self):
        """The destinations in the order that makes the shortest drive."""
        self._ordering = True
        self._changed()

    def _ordered(self, order):
        """The planned order of _job's stops, taken over: the destinations and their names and notes."""
        first = 1 if self._from_elsewhere() else 0
        old = [i - first for i in order if first <= i < first + len(self.stops)]
        if old == list(range(len(self.stops))):
            return self._toast("The destinations are in the shortest order already", theme.GREEN)
        self.stops = [self.stops[i] for i in old]
        self.map.stops = list(self.stops)
        self.workspace.edits.reorder(old)
        self._toast("Shortest order set. Undo puts yours back.", theme.GREEN)

    def _tap(self, lat, lon):
        if self.mode == "territory":
            if not self._tap_territory(square_key(lat, lon)):
                return
            self.stops = []
            self._drop_rest()
        elif self.mode == "squares":
            key = square_key(lat, lon)
            if key in self.squares:
                self.squares.remove(key)
            elif len(self.squares) >= roads.MAX_SQUARES:
                return self._toast("At most %d squares in one plan" % roads.MAX_SQUARES, theme.AMBER)
            else:
                self.squares.append(key)
                held = self.wars.tile_at(lat, lon) if self.map.show_wars else None
                if held is not None:
                    self._toast(wars.detail(held, self.wars.me.get("team")).split("\n")[0], None, 2.5)
            self.stops = []
            self._drop_rest()
        elif self.mode in ("start", "end") and self.map.pin_at(self.map.to_screen(lat, lon)) == self.mode:
            if self.mode == "start":
                self.start = None               # a pin tapped again comes out
            else:
                self.end = None
        elif self.mode == "start":
            self.start = (lat, lon)
            if self.stops:
                self.set_mode("stops")          # back to the destinations, from the new start
            elif self.squares and self.finish.currentData() != "end":
                self.set_mode("squares")        # nothing else is needed: the next tap must not end the drive
            elif self.end is None:
                self.set_mode("end")
        elif self.mode == "end":
            self.end = (lat, lon)
            if not self.stops and self.finish.currentData() != "end":
                self.finish.setCurrentIndex(1)     # an end pin means finishing there
        else:
            near = self._stop_near(lat, lon)
            if near is not None:
                del self.stops[near]            # a destination tapped again comes out
            else:
                self.stops.append((lat, lon))
        self._changed()

    def _stop_near(self, lat, lon):
        """The destination drawn under a tap at (lat, lon), or None."""
        at = self.map.to_screen(lat, lon)
        best = None
        for i, stop in enumerate(self.stops):
            p = self.map.to_screen(*stop)
            d = math.hypot(p.x() - at.x(), p.y() - at.y())
            if d <= STOP_TAP_PX and (best is None or d < best[0]):
                best = (d, i)
        return best[1] if best else None

    def _here(self):
        """Where you are, to plan from. The same spot while it moves less than HERE_M: a fix that wanders about a
        parked car must not make every plan a new one."""
        fix = self.ctl.gps_fix()
        if not fix.get("valid"):
            return None
        here = (fix["latitude"], fix["longitude"])
        if self._spot is None or distance_m(self._spot, here) > HERE_M:
            self._spot = here
        return self._spot

    def _territory_known(self, key):
        """True when who holds this square is known: the territory around it was asked about."""
        return bool(self.wars.territory_when) and _covers(self.wars.territory_area, square_box(key))

    def _tap_territory(self, key):
        """Territory: a tap on a team's square picks every square of that team's ground joined to it, nearest first,
        as many as one plan holds; a tap on a picked square takes its group out. True when the squares changed.

        The WDGWars layer only knows the ground around what the map has shown. When the team's ground runs on past
        that, the ground as far as one plan could reach is asked for, and the pick is made again when it comes
        (_ground_loaded)."""
        self._ground = None
        if key in self.squares:
            group = set(connected(self.squares, key))
            self.squares = [k for k in self.squares if k not in group]
            self._toast("Took out %d square%s" % (len(group), "" if len(group) == 1 else "s"), None, 2.5)
            return True
        if not self.map.show_wars:
            self.b_wars.setChecked(True)
            self._wars_toggle(True)
        if not self.wars.has_key():
            self._toast("Add your WDGWars API key in Settings > API Keys to pick a team's ground", theme.AMBER, 6)
            return False
        order, team = flood(self.wars.held, key)
        if not team:
            if not self._territory_known(key):
                self._toast("The WDGWars squares are still loading. Tap again in a moment.", theme.AMBER)
            else:
                self._toast("No team holds this square", theme.AMBER)
            return False
        base = list(self.squares)
        if len(base) >= roads.MAX_SQUARES:
            self._toast("At most %d squares in one plan" % roads.MAX_SQUARES, theme.AMBER)
            return False
        taken, total = self._take_ground(base, order)
        if self._ground_edge(order) and self._ask_ground(key, team, base):
            self._toast("Picked %s. Loading the rest of their ground…" % self._noun(team)(taken), theme.GOLD, 6)
        else:
            self._say_ground(team, taken, total, self._ground_edge(order))
        return True

    def _noun(self, team):
        """n -> how many of the team's squares, in words: "14 Crusade squares", "3 of your team's squares"."""
        mine = self.wars.me.get("team")
        if team == wars.SOLO:
            return lambda n: "%d square%s held by solo players" % (n, "" if n == 1 else "s")
        if mine and team == mine:
            return lambda n: "%d of your team's squares" % n
        return lambda n: "%d %s square%s" % (n, team, "" if n == 1 else "s")

    def _take_ground(self, base, order):
        """The squares picked: base (those picked before) and the nearest of order (a team's ground, nearest first)
        not among them, as many as fit. Kept as one pick, which Undo takes back whole. Returns (how many of the
        ground were picked, how many of it there were to pick)."""
        picked = set(base)
        new = [k for k in order if k not in picked]
        room = max(0, roads.MAX_SQUARES - len(base))
        self.squares = list(base) + new[:room]
        self._pick = {"squares": new[:room], "after": list(self.squares)}
        return min(room, len(new)), len(new)

    def _ground_edge(self, order):
        """True when a team's ground (order) may go on past what is known of it: it reaches a square the WDGWars
        layer was not asked about, or the flood stopped at FLOOD_MOST."""
        ground = set(order)
        return len(order) >= FLOOD_MOST or any(
            nb not in ground and not self._territory_known(nb) for r, c in order
            for nb in ((r - 1, c), (r, c + 1), (r + 1, c), (r, c - 1)))

    def _say_ground(self, team, taken, total, edge):
        """What a Territory pick picked. edge: the ground goes on past what is known ("at least")."""
        noun = self._noun(team)
        if taken >= total:
            self._toast("Picked %s%s" % (noun(taken), " (their ground goes on past what is loaded)" if edge else ""),
                        theme.GOLD, 5 if edge else 3.5)
        else:
            self._toast("Picked the %d nearest of %s%s (the most one plan holds)" % (
                taken, "at least " if edge else "", noun(total)), theme.GOLD, 5)

    def _ask_ground(self, key, team, base):
        """Asks the WDGWars layer for the ground around key, as far as one plan's squares could reach from it
        (whatever the team's ground looks like, its nearest squares are all in there). False when it cannot be
        asked."""
        room = max(1, roads.MAX_SQUARES - len(base))
        s, w, _n, _e = square_box((key[0] - room, key[1] - room))
        _s, _w, n, e = square_box((key[0] + room, key[1] + room))
        # Set first: the layer may say it is asking before fetch_region returns.
        self._ground = {"key": key, "team": team, "base": list(base), "area": wars.area((s, w, n, e)),
                        "after": list(self.squares), "until": time.monotonic() + GROUND_WAIT}
        if self.wars.fetch_region((s, w, n, e)):
            return True
        self._ground = None
        return False

    def _ground_loaded(self, news=True):
        """The ground a Territory pick asked for has come: the pick is made again with it, nearest first, as many as
        fit, unless the squares were changed since. news: called for the WDGWars layer's own news (else for the
        clock: then only a wait gone on too long ends)."""
        g = self._ground
        if g is None:
            return
        if self.squares != g["after"]:
            self._ground = None                 # picked or taken out since: that stands
            return
        if not wars.covers(self.wars.territory_area, g["area"]):
            # Not come yet. Asking went wrong when the layer is offline, or the territory is refused or not served
            # (only a clean answer brings what was asked for, when it was waiting on another question).
            failed = news and not self.wars.asking and (self.wars.note == "offline" or
                                                        self.wars.territory_note in ("no route", "refused"))
            if failed or time.monotonic() > g["until"]:
                self._ground = None
                self._toast("The rest of the %s ground could not be loaded: picked %s" % (
                    g["team"], self._noun(g["team"])(len(self.squares) - len(g["base"]))), theme.AMBER, 5)
            return
        self._ground = None
        order, team = flood(self.wars.held, g["key"])
        if team != g["team"]:
            return                              # the square changed hands meanwhile: the pick stands as it was
        taken, total = self._take_ground(g["base"], order)
        self._say_ground(team, taken, total, self._ground_edge(order))
        if self.squares != g["after"]:
            self.stops = []
            self._drop_rest()
            self._changed()

    def _ground_wait(self):
        if self._ground is not None:
            self._ground_loaded(news=False)

    def _drop_rest(self):
        """The squares changed: the plan is made of every street again, not only of those another plan left."""
        self.todo = self.corridor = self.rest_of = None

    def _undo(self):
        self.workspace.edits.undo()

    def _redo(self):
        self.workspace.edits.redo()

    def _clear(self):
        self.squares, self.stops, self.start, self.end, self.swept = [], [], None, None, []
        self._pick = self._ground = None
        self._drop_rest()
        self.name.clear()
        self.workspace.edits.clear_text()
        self._changed()

    def _finish_changed(self):
        self.ctl.prefs.set("plan_finish", self.finish.currentData())
        if self.finish.currentData() == "end" and self.end is None and self.mode != "end":
            self.set_mode("end")
            self._toast("Tap the map where the drive should end")
        self._changed()

    def _sweep_changed(self):
        self.ctl.prefs.set("plan_sweep", int(self.sweep.currentData()))
        self._changed()

    def _from_elsewhere(self):
        """Where a Route starts: the start pin, else where you are; None: at the first destination."""
        return self.start or (self._here() if self.stops else None)

    def _job(self, choice=None):
        """What to plan, or None. choice: with this coverage or way to get there, not the one picked."""
        if self._routing():
            origin = self._from_elsewhere()
            stops = ([origin] if origin else []) + self.stops + ([self.end] if self.end else [])
            if len(stops) < 2:
                return None
            return {"kind": "route", "stops": stops, "style": choice or self.route_style}
        if self.squares or (self.start and self.end) or self.corridor:
            finish = self.finish.currentData()
            if finish == "end" and self.end is None:
                finish = "start"
            start = self.start or self._here()
            job = {"kind": "cover", "squares": list(self.squares), "start": start, "end": self.end,
                   "finish": finish, "sweep": int(self.sweep.currentData())}
            if self.squares:
                job["coverage"] = choice or self.coverage
            if self.todo is not None:
                job["todo"] = self.todo
                if self.corridor is not None and not self.squares:
                    job["corridor"] = self.corridor
            return job
        return None

    def _changed(self):
        """Something picked changed: show it, and plan again in a moment."""
        self.opened = None               # what is shown is no longer the plan opened from the list
        self.workspace.edits.record()
        self.map.start_pin, self.map.end_pin, self.map.stops = self.start, self.end, list(self.stops)
        self._shown_routing = self._routing()
        self._show_sweep()
        self._show_choices()
        self._show_hint()
        self._describe()
        self._show_times()
        job = self._job()
        if job is None:
            self._ordering = False
            self._soon.stop()
            self._asked = self.planner.number + 1      # whatever is being planned now is no longer wanted
            self.pending = False
            self.status.hide()
            self._set_result(None)
            return
        known = None if self._ordering or job.get("todo") is not None else self._known.get(self._key(job))
        if known is not None:                       # planned a moment ago, or ahead
            self._soon.stop()
            self._asked = self.planner.number + 1
            self.pending = False
            self._take_plan(job, known)
            return
        self.pending = True
        self.workspace.result_changed()
        for b in (self.b_go, self.b_save, self.b_copy, self.b_gpx):
            b.setEnabled(False)          # the drive shown is for the old choice until the new one is planned
        self.b_rest.hide()
        self._show_squares()
        self.map.update()
        self._busy("Planning…")
        self._soon.start()

    def _show_sweep(self):
        """How wide a sweep is: only for a sweep between two pins, with no squares."""
        self.sweep.setVisible(not self._routing() and not self.squares and self.start is not None and
                              self.end is not None)

    def _describe(self):
        bits = []
        if self._routing():
            n = len(self.stops) + (self.end is not None)
            bits.append("from %s" % ("the start pin" if self.start else "your position" if self._here() else
                                     "the first destination"))
            bits.append("%d destination%s" % (n, "" if n == 1 else "s") if n else "no destination yet")
            self.choice.setText("  ·  ".join(bits))
            return
        if self.squares:
            bits.append("%d square%s" % (len(self.squares), "" if len(self.squares) == 1 else "s"))
        bits.append("start: %s" % ("pin" if self.start else "your position" if self.ctl.gps_fix().get("valid")
                                   else "inside the area"))
        if self.end:
            bits.append("end: pin")
        if self.stops:
            bits.append("%d stop%s" % (len(self.stops), "" if len(self.stops) == 1 else "s"))
        self.choice.setText("  ·  ".join(bits))

    def _plan(self):
        job = self._job()
        if job is None:
            return
        if self._ordering:
            job["order"] = "ends" if self.end else "first"
        self._planning = job
        self._asked = self.planner.ask(job)

    def _busy(self, text):
        self.status.setText(text)
        self.status.setStyleSheet("color: %s;" % theme.GOLD)
        self.status.show()

    def _step(self, number, text):
        if number == self._asked:
            self._busy(text)

    def _planned(self, number, answer):
        if number != self._asked or self._soon.isActive():
            return              # an older plan: the choice has changed since
        self.pending = False
        ordering, self._ordering = self._ordering, False
        job = self._planning
        if not answer.get("ok"):
            self._set_result(None)
            self.status.setText(answer.get("why") or "No plan")
            self.status.setStyleSheet("color: %s;" % theme.AMBER)
            self.status.show()
            return
        order = answer["facts"].pop("order", None)
        if ordering and order is not None:
            self._ordered(order)
            job = dict(job, stops=[job["stops"][i] for i in order])
        self._keep_known(job, answer)
        self._take_plan(job, answer)

    def _take_plan(self, job, answer):
        """A plan made for what is picked now: shown, and the other choices planned after it."""
        self.status.hide()
        answer = dict(answer)
        answer["plan"] = Plan(answer["points"], answer["names"], answer["junctions"], answer["stops"],
                              self.name.text())
        answer.setdefault("kind", "cover" if "street_m" in answer["facts"] else "route")
        self._set_result(answer)
        if not self.map.rect().contains(self.map.to_screen(*answer["points"][0]).toPoint()):
            self._fit(answer["points"])
        self._show_times()
        self._plan_ahead()

    def _set_result(self, answer):
        self._auto_view = None
        self.result = answer
        self.points = list(answer["points"]) if answer else []
        on = answer is not None
        self.swept = list(answer["facts"].get("swept") or ()) if on and answer.get("kind") == "route" else []
        for b in (self.b_go, self.b_save, self.b_copy, self.b_gpx):
            b.setEnabled(on)
        self.map.overlays = [(self.points, theme.PLAN, False, [], True)] if on else []
        self.map.turn = None
        self.turn_model.set_turns(answer["plan"].turns if on else (), self._miles())
        for w in (self.turns_title, self.turns):
            w.setVisible(on and bool(self.turn_model.turns))
        self._size_turns()
        self._show_squares()
        self._describe_result()
        self.workspace.result_changed()
        self.map.update()

    def _describe_result(self):
        """The headline and the facts of the drive shown, and Plan the rest when it is a plan part driven."""
        answer = self.result
        self._show_rest()
        if answer is None:
            self.headline.setText("Nothing planned yet")
            if self._routing():
                text = ("Tap the map to drop a destination, as many as you like, in order; tap one again to take "
                        "it out. Direct follows a street route; Detour and Max also sweep the squares on the way.")
            elif self.mode in ("squares", "territory"):
                text = ("Tap one or more squares on the map. Their streets are planned into one drive, as much "
                        "of each square as you choose below.")
            else:
                text = "Set a start and an end pin to sweep every street between them."
            self.facts.setText(text)
            return
        miles = self._miles()
        plan = answer["plan"]
        self.headline.setText("%s  ·  about %s" % (fmt_distance(plan.length, miles),
                                                   fmt_duration(plan.length / WARDRIVE_SPEED)))
        facts = answer["facts"]
        lines = []
        if answer["kind"] == "cover":
            if self.todo is not None:
                lines.append("The rest of %s: only its streets not driven yet" % (
                    Path(self.rest_of).stem if self.rest_of else "the plan"))
            street = facts["street_m"]
            lines.append("%d streets (%s) %s" % (facts["streets"], fmt_distance(street, miles),
                                                 "in %d square%s" % (len(self.squares), "" if len(self.squares) == 1
                                                                     else "s") if self.squares else
                                                 "between the pins"))
            lines.append(self._reach_line(facts, miles))
            again = max(0.0, plan.length - street)
            lines.append("%d%% of the driving links them up%s" % (
                round(100 * again / plan.length), "" if facts.get("reach") else ", over a street a second time")
                if plan.length else "")
            if facts.get("missed"):
                lines.append("%d street%s cannot be reached by a legal drive and are left out" % (
                    facts["missed"], "" if facts["missed"] == 1 else "s"))
            if facts.get("failed_tiles"):
                lines.append("Some streets could not be read (no internet for the online map): plan again "
                             "later, or download this area in Settings > Offline maps.")
        else:
            style = facts.get("style") or "direct"
            n = facts.get("legs", 0)
            lines.append("%s to %d destination%s" % (
                {"direct": "Direct route", "detour": "Detour", "max": "Max"}.get(style, "A drive"), n,
                "" if n == 1 else "s"))
            if facts.get("swept"):
                k = len(facts["swept"])
                lines.append("Sweeps %d square%s on the way: %d streets (%s)" % (
                    k, "" if k == 1 else "s", facts.get("streets", 0), fmt_distance(facts.get("street_m", 0), miles)))
                lines.append(self._reach_line(dict(facts, reach=STYLE_REACH.get(style, 0.0)), miles))
            elif style != "direct":
                lines.append("No streets were found in the squares on the way: it follows the direct route.")
            if facts.get("straight"):
                lines.append("%d of %d legs are straight lines: there is no street map there." % (
                    facts["straight"], facts["legs"]))
            if facts.get("failed_tiles"):
                lines.append("Some streets could not be read (no internet for the online map): plan again "
                             "later, or download this area in Settings > Offline maps.")
        prog = self.opened["progress"] if self.opened else None
        judge = root_of(prog)
        if judge is not None and judge.done:
            # Of the rest of a plan: how much of the plan first in the line is driven, whose streets it drives.
            share = judge.share()
            lines.append("%s%d%% driven%s" % (
                "" if judge is prog or judge.path is None else "%s is " % judge.path.stem, int(share * 100),
                ", about %s of street left" % fmt_distance(judge.missed_m(), miles) if share < DONE_SHARE else
                ": every street of it"))
        turns = describe(plan, miles).split("  ·  ")[-1]
        lines.append(turns)
        self.facts.setText("\n".join(t for t in lines if t))

    @staticmethod
    def _reach_line(facts, miles):
        """How much of the squares' street a lighter sweep drives: "" for every street."""
        reach, area = facts.get("reach") or 0.0, facts.get("area_m") or 0.0
        if not reach or not area or facts["street_m"] >= 0.995 * area:
            return ""
        return "%d%% of the %s of street there, none of it more than about %s from the drive" % (
            round(100 * min(1.0, facts["street_m"] / area)), fmt_distance(area, miles), fmt_distance(reach, miles))

    def _progress_changes(self):
        """How often what is driven of the opened plan, and of those it is the rest of, changed: shown again when
        this does."""
        return tuple(p.changes for p in chain_of(self.opened["progress"] if self.opened else None))

    def _show_rest(self):
        """Plan the rest: offered while the plan opened from the list is part driven (the rest of a plan: while the
        plan first in the line is)."""
        prog = root_of(self.opened["progress"]) if self.opened else None
        share = prog.share() if prog is not None else 0.0
        offer = (prog is not None and not self.pending and 0.0 < share < DONE_SHARE and
                 kind_of(self.opened["full"]["props"]) == "cover")
        if offer:
            self.b_rest.setText("Plan the rest (%d%% left)" % max(1, 100 - int(share * 100)))
        self.b_rest.setVisible(offer)

    def _show_squares(self):
        """The squares picked, on the map: who holds each while planning and, once the drive is planned, the
        street in each and the time it takes (with how much is driven, for a plan opened from the list)."""
        metres = {}
        if self.result is not None and not self.pending:
            metres = self.result["facts"].get("per_square") or {}
        prog = self.opened["progress"] if self.opened else None
        shares = prog.by_square() if prog is not None and prog.done else None
        keys = self.swept if self._routing() else self.squares
        self.map.squares = square_overlays(keys, shares, () if self.opened or keys is self.swept else keys[-1:],
                                           self.wars if self.map.show_wars else None, metres, self._miles())
        self.map.update()

    def _fit(self, points):
        """The map on the drive and its squares, under the buttons and notes over the top of the map."""
        if not points:
            return
        # Keep two corners, not a second route. Rotation can then refit even a long drive in constant time.
        south = north = points[0][0]
        west = east = points[0][1]
        for lat, lon in points:
            if lat < south:
                south = lat
            elif lat > north:
                north = lat
            if lon < west:
                west = lon
            elif lon > east:
                east = lon
        for key in (self.swept if self._routing() else self.squares):
            s, w, n, e = square_box(key)
            south, west, north, east = min(south, s), min(west, w), max(north, n), max(east, e)
        self._bounds = [(south, west), (north, east)]
        self._fit_bounds()

    def _refit_view(self):
        if self._auto_view == (self.map.center, self.map.zoom) and self.map.turn is None:
            self._fit_bounds()
        else:
            self._auto_view = None          # preserve the user's own pan, zoom or turn selection

    def _fit_bounds(self):
        bottom = 0
        for w in list(self.modes.values()) + [self.b_wars, self.hint, self.wars_note]:
            if w.isVisibleTo(self.map):
                bottom = max(bottom, w.mapTo(self.map, QPoint(0, w.height())).y())
        self.map.fit_under(self._bounds, bottom)
        self._auto_view = self.map.center, self.map.zoom

    def _size_turns(self):
        """About eight turns in view on a laptop, five under the map of a portrait screen; then the list scrolls."""
        rows = min(len(self.turn_model.turns), 5 if self.shape == "narrow" else 8)
        self.turns.setFixedHeight(max(1, rows) * 38 + 12)

    def _turn_picked(self, index):
        """A turn tapped in the list: the map goes to it, close enough to see the streets, and marks it."""
        if not index.isValid() or not 0 <= index.row() < len(self.turn_model.turns):
            return
        m = self.turn_model.turns[index.row()]
        self.map.follow(False)
        self.map.zoom = 16
        self.map.center = (m.lat, m.lon)
        self.map.turn = (m.lat, m.lon, m.kind, m.side)
        self.map.update()

    def _miles(self):
        from . import units
        return units.imperial(self.ctl.cfg, self.ctl.prefs)

    # Keeping and driving a plan
    def _default_name(self):
        if self.squares:
            what = "Sweep of %d square%s" % (len(self.squares), "" if len(self.squares) == 1 else "s")
        elif self.result and self.result["kind"] == "cover":
            what = "Sweep"
        elif self.result and self.result["facts"].get("style") in ("detour", "max"):
            what = "%s drive" % self.result["facts"]["style"].title()
        else:
            what = "Drive"
        return "%s %s" % (what, time.strftime("%Y-%m-%d %H%M"))

    def _save(self, quiet=False, copy=False):
        if self.result is None:
            return self._toast("Plan a drive first", theme.AMBER)
        name = self.name.text().strip() or self._default_name()
        if not copy and self.rest_of and plan_path(self.ctl.root, name).name == self.rest_of:
            # It would be saved over the plan it is the rest of, which would then be the rest of itself.
            self._toast("That is the name of the plan this is the rest of: give this one another name",
                        theme.AMBER, 5)
            return None
        extra = plan_extra(self.result, self.squares, self.finish.currentData(), self.start, self.end, self.stops,
                           int(self.sweep.currentData()), self.rest_of, self.corridor)
        if self.workspace.edits.labels:
            extra["stop_notes"] = self.workspace.edits.labels
        if self.workspace.notes.toPlainText():
            extra["trip_notes"] = self.workspace.notes.toPlainText()
        try:
            if copy:
                base = safe_name(name)
                for n in range(1, 1001):
                    suffix = " (copy)" if n == 1 else " (copy %d)" % n
                    candidate = base[:NAME_MOST - len(suffix)].rstrip() + suffix
                    try:
                        path = save_plan(self.ctl.root, candidate, self.points, self.result["plan"], extra, new=True)
                        break
                    except FileExistsError:
                        continue
                else:
                    return self._toast("Choose another name for the copy", theme.AMBER)
            else:
                path = save_plan(self.ctl.root, name, self.points, self.result["plan"], extra)
        except OSError as exc:
            self._toast("Could not save plan: %s" % exc, theme.RED)
            return None
        self.plan_search.clear()
        self.workspace.filter.setCurrentIndex(0)
        self.name.setText(path.stem)
        self._listed = None
        self._fill()
        self._select(path)
        if copy or (self.opened and self.opened["path"] != str(path)):
            self._open_path(path)
        else:
            self.workspace.edits.saved()
        if not quiet:
            self._toast("Plan saved")
        return path

    def _select(self, path):
        try:
            row = self.library.paths.index(Path(path))
        except ValueError:
            return
        self.list.setCurrentIndex(self.library.index(row))

    def _start_drive(self):
        """Save, start the wardrive, and drive the plan with directions on the Wardrive map."""
        path = self._save(quiet=True)
        if not path:
            return
        full = load_plan_full(path)
        self.ctl.prefs.set("plan", str(path))
        self.ctl.prefs.set("show_plan", True)
        self.ctl.start_guidance(full["plan"], roads.network() if any(full["plan"].names) else None, path)
        win = self.window()
        if hasattr(win, "open_page"):
            win.open_page("Wardrive")
            page = win.pages["Wardrive"]
            if not self.ctl.wardriving:
                page.toggle()
            page.refresh()
            win.toast("Plan started: follow the directions. %s" % (
                "Squares fill in as their streets are driven." if self.squares else ""), theme.GREEN, 5)

    def _plan_rest(self):
        """A new plan over only the streets of the opened plan not driven yet, from where you are (or where it
        starts), shown as any plan is: "<name> (rest)"."""
        opened = self.opened
        if not opened or opened["progress"] is None:
            return
        fix = self.ctl.gps_fix()
        here = (fix["latitude"], fix["longitude"]) if fix.get("valid") else None
        job = rest_job(opened["full"], root_of(opened["progress"]), here)
        if job is None:
            return self._toast("Every street of this plan is driven", theme.GREEN)
        full = opened["full"]
        self.squares = list(job["squares"])
        self.start, self.end, self.stops = job["start"], job["end"], []
        self.finish.blockSignals(True)
        self.finish.setCurrentIndex([k for k, _ in FINISHES].index(job["finish"]))
        self.finish.blockSignals(False)
        self.todo, self.corridor = job["todo"], job.get("corridor")
        self.rest_of = Path(opened["path"]).name
        self.name.setText(rest_name(self.ctl.root, full["props"].get("name") or Path(opened["path"]).stem,
                                    opened["path"]))
        if self.mode not in ("squares", "territory"):
            self.set_mode("squares")
        self._changed()
        self._toast("Planning the streets of %s not driven yet" % Path(opened["path"]).stem, None, 3)

    def _fill(self):
        self._index_read.discard = True
        self._apply_index(plan_index(self.ctl.root))

    def _apply_index(self, snapshot):
        paths, stamps = snapshot
        if (paths != self._listed or self.library.active != self.ctl.prefs.get("plan")
                or self.library.miles != self._miles()):
            self._listed = paths
            self._facts_ready()
        self.facts_reader.want(paths, stamps)
        self._next_index = time.monotonic() + 5

    def _library_actions(self):
        enabled = self.list.currentIndex().isValid()
        self.b_use.setEnabled(enabled)
        self.b_delete.setEnabled(enabled)
        self.workspace.selection()

    def _facts_ready(self):
        current = self._current_path()
        query = self.plan_search.text().strip().casefold()
        mode = self.workspace.filter.currentData()
        paths = list(self._listed or ())
        if query or mode:
            paths = [p for p in paths if self.workspace.visible(p, query, mode)]
        order = self.plan_sort.currentIndex()
        if order == 1:
            paths.sort(key=lambda p: self.library.title(p).casefold())
        elif order in (2, 3):
            def length(path):
                facts = self.facts_reader.get(path)
                if not facts:
                    return float("inf")
                return facts["length_m"] * (-1 if order == 2 else 1)
            paths.sort(key=length)
        self.library.replace(paths, self.ctl.prefs.get("plan"), self._miles())
        filtered = query or mode
        self.plan_count.setText("%d / %d" % (len(paths), len(self._listed or ())) if filtered else str(len(paths)))
        if current and self._current_path() != current:
            self._select(current)
        self._library_actions()

    def _progress_for(self, path, full):
        """What was driven of a saved plan, with the plans it is the rest of: the Wardrive page's own while it
        shows that plan (the very one it feeds), else read from their files."""
        if len(full["points"]) < 2:
            return None
        live = getattr(self.ctl, "progress", None)
        if live is not None and live.made_for(path, fingerprint(full["points"]), full["squares"]):
            return live
        return load_progress(path, full)        # read again from their files when the Wardrive page writes them

    def _open(self, item):
        return self._open_path(item.data(PATH_ROLE))

    def _open_path(self, path):
        path = str(path)
        try:
            full = load_plan_full(path)
            props = full["props"]
            stops = [planbook.coordinates((lat, lon)) for lon, lat in props.get("stops") or []]
        except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, OverflowError):
            return self._toast("That plan could not be read", theme.RED)
        self._drop_rest()
        routed = kind_of(props) == "route"
        # A drive to destinations keeps the squares it sweeps on the way: shown, not picked.
        self.squares = [] if routed else full["squares"]
        self.start, self.end = _pin(props, "start"), _pin(props, "end")
        self.stops = stops
        if routed:
            self._set_choice(self.style_buttons, props.get("route_style") or "direct", self._style_changed)
        else:
            self._set_choice(self.cover_buttons, props.get("coverage") or "complete", self._coverage_changed)
        self._shown_routing = None              # the saved drive is shown as it is, not planned again
        if routed and self.mode != "stops" and self.stops:
            self.set_mode("stops")
        elif not routed and self.mode == "stops":
            self.set_mode("squares")
        finish = props.get("finish")
        if finish in dict(FINISHES):
            self.finish.blockSignals(True)
            self.finish.setCurrentIndex([k for k, _ in FINISHES].index(finish))
            self.finish.blockSignals(False)
        width = next((i for i, (m, _) in enumerate(SWEEPS) if m == props.get("sweep")), None)
        if width is not None:
            self.sweep.blockSignals(True)
            self.sweep.setCurrentIndex(width)
            self.sweep.blockSignals(False)
        self._soon.stop()
        self._asked = self.planner.number + 1
        self.pending = False
        self.map.start_pin, self.map.end_pin, self.map.stops = self.start, self.end, list(self.stops)
        self._show_sweep()
        self._show_choices()
        self._show_hint()
        self._describe()
        plan = full["plan"]
        facts = {}
        if "street_m" in props:
            facts = {"street_m": props["street_m"], "streets": props.get("streets", 0),
                     "per_square": full["per_square"], "area_m": props.get("area_m") or 0.0,
                     "reach": roads.REACH.get(props.get("coverage"), 0.0)}
        if routed:
            facts.update(style=props.get("route_style") or "direct", legs=len(plan.stops) + 1,
                         swept=list(full["squares"]))
        progress = self._progress_for(path, full)
        self.opened = {"path": str(path), "full": full, "progress": progress}
        self._progress_seen = self._progress_changes()
        if kind_of(props) == "cover" and isinstance(props.get("rest_of"), str):
            # The rest of another plan stays so when it is saved again (Start drive saves it): what it is the rest
            # of, and the sweep it was made for. Planned again (another pin, or how it ends), it is the rest again,
            # of the streets still to drive then.
            self.rest_of, self.corridor = Path(props["rest_of"]).name, _corridor(props)
            judge = root_of(progress)
            self.todo = judge.todo() if judge is not None else None
        self._set_result({"ok": True, "points": plan.points, "names": plan.names, "junctions": plan.junctions,
                          "stops": plan.stops, "facts": facts, "plan": plan, "kind": kind_of(props)})
        self.status.hide()
        self._ordering = False
        self._show_times()
        self.name.setText(Path(path).stem)
        self.workspace.edits.opened(props)
        if plan.points:
            self._fit(plan.points)
        return True

    def _set_choice(self, buttons, key, changed):
        """One of three choices put on as a saved plan had it, without planning again."""
        if key not in buttons:
            return
        if changed == self._style_changed:
            self.route_style = key
            self.style_note.setText(dict((k, w) for k, _n, w in ROUTE_STYLES)[key])
        else:
            self.coverage = key
            self.cover_note.setText(dict((k, w) for k, _m, _n, w in roads.COVERAGES)[key])
        buttons[key].setChecked(True)

    def _current_path(self):
        return self.list.currentIndex().data(PATH_ROLE)

    def _use(self):
        path = self._current_path()
        if path is None:
            return self._toast("Pick a plan in the list first", theme.AMBER)
        self.ctl.prefs.set("plan", path)
        self.ctl.prefs.set("show_plan", True)
        self._listed = None
        self._fill()
        self._toast("The plan shows on the Wardrive map. Guide me there gives the directions.")

    def _gpx(self):
        if self.result is None:
            return
        name = self.name.text().strip() or self._default_name()
        path = plans_dir(self.ctl.root) / (safe_name(name) + ".gpx")
        marks = self.pins.gpx_points()
        export_gpx(path, name, self.points, marks, self.result["plan"])
        self._toast("Saved %s%s" % (path, "  (with %d pin%s)" % (len(marks), "" if len(marks) == 1 else "s")
                                    if marks else ""))

    def _delete(self):
        path = self._current_path()
        if path is None:
            return
        from . import popups
        if popups.ask(self, "Delete plan?", "Delete %s and its saved progress?" % Path(path).stem,
                      default=QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        try:
            Path(path).unlink(missing_ok=True)
            progress_path(path).unlink(missing_ok=True)
        except OSError as exc:
            self._toast("Could not delete plan: %s" % exc, theme.RED)
            self._fill()
            return
        # The Wardrive page may be keeping what is driven of it (the plan driven, or one it is the rest of), and
        # would write it down again when the drive stops.
        let_go(progress_path(path), getattr(self.ctl, "progress", None), *getattr(self.ctl, "progress_kept", ()))
        if self.ctl.prefs.get("plan") == path:
            self.ctl.prefs.set("plan", "")
        if self.opened and self.opened["path"] == path:
            self.opened = None
            self._describe_result()
        if Path(path).name in self.workspace.metadata:
            self.workspace.update_entry(Path(path).name, None)
        self._listed = None
        self._fill()

    def _toast(self, text, color=None, seconds=3.5):
        win = self.window()
        if hasattr(win, "toast"):
            win.toast(text, color, seconds)

    # WDGWars over the map
    def _wars_toggle(self, on):
        self.ctl.prefs.set("wars_layer", bool(on))
        self.map.show_wars = bool(on)
        if on and not self.wars.has_key():
            self._toast("Add your WDGWars API key in Settings > API Keys to see who holds each square",
                        theme.AMBER, 6)
        self._wars_changed()
        self.refresh()

    def _wars_news(self):
        self._wars_changed()
        self._ground_loaded()

    def _wars_changed(self):
        self.wars_note.setVisible(self.map.show_wars)
        words = self.wars.words()
        if words != self.wars_note.text():
            self.wars_note.setText(words)
            self._fit_note()
        self._glass()
        if self.squares:
            self._show_squares()
        self.map.update()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._index_read.discard = True
        self.workspace.edits.flush()
        self.planner.ahead(())
        self._known.clear()             # map files may be added or taken away before the page is seen again

    def shown(self):
        # Reuse a populated library on return. Save, delete and manual refresh still read immediately.
        self.refresh(periodic=bool(self._listed))

    def refresh(self, periodic=False):
        if not periodic:
            self._fill()
        elif time.monotonic() >= self._next_index:
            self._index_read.start(partial(plan_index, self.ctl.root))
        on = bool(self.ctl.prefs.get("wars_layer"))
        if on != self.map.show_wars:            # turned on or off on the Wardrive map
            self.map.show_wars = on
            self.b_wars.setChecked(on)
            self._wars_changed()
        if on:
            self.wars.poll(self.map.center, self.map.geo_bounds(), self.map.zoom, moving=self.map.moving())
        if self.map.pins is not self.pins.items or self._pins_seen != len(self.pins.items):
            self.map.pins = self.pins.items
            self._pins_seen = len(self.pins.items)
            self.map.update()
        prog = self.opened["progress"] if self.opened else None
        if prog is not None:
            for p in chain_of(prog):
                p.reload()                      # written by the Wardrive page during a drive
            if self._progress_changes() != self._progress_seen:
                self._progress_seen = self._progress_changes()
                self._show_squares()
                self._describe_result()
        self._ground_wait()
        fix = self.ctl.gps_fix()
        if fix.get("valid"):
            self.map.set_position(fix["latitude"], fix["longitude"], self.ctl.heading(), center=False)
            if not self._centered and not self.points and not self.squares:
                self._centered = True
                self.map.center = (fix["latitude"], fix["longitude"])
                self.map.zoom = 14


__all__ = ["PlanFacts", "PlanPage", "Planner", "Progress", "connected", "covered", "densify", "export_gpx", "facts_line",
           "fingerprint", "flood", "holder_words", "load_plan", "load_plan_full", "load_progress", "plan_extra",
           "plan_facts", "progress_path", "rest_job", "rest_name", "run_job", "save_plan", "square_overlays"]
