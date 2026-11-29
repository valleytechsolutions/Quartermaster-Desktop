"""Streets from the offline map files, as a graph to plan drives on: the way between two stops along real streets,
with each street's name, and a drive that covers every street of an area.

Nothing here touches the network. The roads come from the same region files the map draws, so planning works in a
car with no signal. Tiles are read once and kept; the graph grows as plans reach new places.
"""

from heapq import heappop, heappush
import math
import threading

from .core import bearing, distance_m
from .offline import tile_range
from .vector import OMT_ROADS, PM_ROADS, decode

DRIVABLE = {"highway", "major", "minor"}
ROAD_ZOOM = 15           # the most detailed zoom the region downloads keep
MERGE_M = 2.0            # road ends this close are the same place (they meet at a tile edge or a junction)
SNAP_M = 4.0             # a road that stops this close to another joins it (a T junction drawn without a shared point)
NEAREST_M = 250.0        # a stop further than this from every street is not on a street
GRID = 0.0005            # degrees: cells of the node index, about 50 m
# Some streets are slower to wardrive than others are worth: the plan leans away from motorways a little.
COST = {"highway": 1.25, "major": 1.0, "minor": 1.0}


def _road_class(layer, props):
    k = props.get("kind") or props.get("class") or ""
    if layer == "roads":
        style = PM_ROADS.get(k)
        if (props.get("kind_detail") or props.get("subclass")) in ("service", "parking_aisle", "driveway") and \
                style == "minor":
            return "service"
        return style
    if layer == "transportation":
        if (props.get("service") or "") in ("parking_aisle", "driveway"):
            return "service"
        return OMT_ROADS.get(k)
    return None


def _oneway(props):
    v = props.get("oneway")
    if v in (True, 1, "yes", "true", "1"):
        return 1
    if v in (-1, "-1", "reverse"):
        return -1
    return 0


def _clip(a, b, lo, hi):
    """The part of segment a-b inside the square [lo, hi], or None (Liang-Barsky)."""
    (x0, y0), (x1, y1) = a, b
    dx, dy = x1 - x0, y1 - y0
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, x0 - lo), (dx, hi - x0), (-dy, y0 - lo), (dy, hi - y0)):
        if p == 0:
            if q < 0:
                return None
            continue
        r = q / p
        if p < 0:
            if r > t1:
                return None
            t0 = max(t0, r)
        else:
            if r < t0:
                return None
            t1 = min(t1, r)
    return (x0 + t0 * dx, y0 + t0 * dy), (x0 + t1 * dx, y0 + t1 * dy)


def clip_line(line, extent):
    """Pieces of a tile line inside the tile itself, so neighbouring tiles meet at the very same edge points."""
    pieces, cur = [], []
    for a, b in zip(line, line[1:]):
        seg = _clip(a, b, 0.0, float(extent))
        if seg is None:
            if cur:
                pieces.append(cur)
                cur = []
            continue
        p, q = seg
        if cur and (abs(cur[-1][0] - p[0]) > 1e-6 or abs(cur[-1][1] - p[1]) > 1e-6):
            pieces.append(cur)
            cur = []
        if not cur:
            cur = [p]
        if abs(q[0] - p[0]) > 1e-9 or abs(q[1] - p[1]) > 1e-9:
            cur.append(q)
        if q != b:  # left the tile
            pieces.append(cur)
            cur = []
    if cur:
        pieces.append(cur)
    return [p for p in pieces if len(p) >= 2]


def tile_lines(data, z, x, y):
    """[(class, name, oneway, [(lat, lon)])] for the drivable streets of one vector tile."""
    out = []
    n = 1 << z
    for layer_name, (extent, feats) in decode(data).items():
        if layer_name not in ("roads", "transportation"):
            continue
        for kind, props, parts in feats:
            if kind != 2:
                continue
            cls = _road_class(layer_name, props)
            if cls not in DRIVABLE:
                continue
            name = props.get("name") or props.get("name:en") or props.get("ref") or ""
            for part in parts:
                for piece in clip_line(part, extent):
                    pts = []
                    for px, py in piece:
                        wx, wy = (x + px / extent) / n, (y + py / extent) / n
                        lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * wy))))
                        pts.append((lat, wx * 360.0 - 180.0))
                    out.append((cls, str(name), _oneway(props), pts))
    return out


def _cell(lat, lon):
    return int(math.floor(lat / GRID)), int(math.floor(lon / GRID))


def _project(p, a, b):
    """Where p falls on segment a-b: (t 0..1, the point, metres away). Flat earth, fine for one street."""
    k = math.cos(math.radians(p[0]))
    ax, ay = a[1] * k, a[0]
    bx, by = b[1] * k, b[0]
    px, py = p[1] * k, p[0]
    dx, dy = bx - ax, by - ay
    d2 = dx * dx + dy * dy
    t = 0.0 if d2 == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / d2))
    q = (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
    return t, q, distance_m(p, q)


class RoadGraph:
    """Every street point is a node; edges carry the street's name and class."""

    def __init__(self):
        self.nodes = []           # [(lat, lon)]
        self.adj = []             # [{neighbour: (metres, name, class, allowed)}]
        self.cells = {}           # cell -> [node ids]
        self.segs = {}            # cell -> {(a, b)}: the street pieces passing through it, a < b
        self.lock = threading.RLock()

    # Building
    def _node(self, lat, lon):
        cy, cx = _cell(lat, lon)
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                for i in self.cells.get((cy + dy, cx + dx), ()):
                    if distance_m(self.nodes[i], (lat, lon)) <= MERGE_M:
                        return i
        i = len(self.nodes)
        self.nodes.append((lat, lon))
        self.adj.append({})
        self.cells.setdefault((cy, cx), []).append(i)
        return i

    def _link(self, a, b, name, cls, oneway):
        if a == b:
            return
        metres = distance_m(self.nodes[a], self.nodes[b])
        old = self.adj[a].get(b)
        if old is None:
            self._index(a, b)
        forward, backward = oneway >= 0, oneway <= 0
        if old is not None:   # the same piece from two tiles, or two names: keep the friendlier one
            forward = forward or old[3]
            name = old[1] or name
        self.adj[a][b] = (metres, name, cls, forward)
        old = self.adj[b].get(a)
        if old is not None:
            backward = backward or old[3]
        self.adj[b][a] = (metres, name, cls, backward)

    def _cells_along(self, a, b):
        pa, pb = self.nodes[a], self.nodes[b]
        n = max(1, int(distance_m(pa, pb) // 20.0))
        return {_cell(pa[0] + (pb[0] - pa[0]) * k / n, pa[1] + (pb[1] - pa[1]) * k / n) for k in range(n + 1)}

    def _index(self, a, b, drop=False):
        key = (min(a, b), max(a, b))
        for c in self._cells_along(a, b):
            if drop:
                self.segs.get(c, set()).discard(key)
            else:
                self.segs.setdefault(c, set()).add(key)

    def add_lines(self, lines):
        with self.lock:
            touched = set()
            for cls, name, oneway, pts in lines:
                ids = [self._node(lat, lon) for lat, lon in pts]
                for a, b in zip(ids, ids[1:]):
                    self._link(a, b, name, cls, oneway)
                touched.update((ids[0], ids[-1]))
            for i in touched:
                if len(self.adj[i]) == 1:
                    self._snap_end(i)

    def _snap_end(self, i):
        """A street that ends right beside another street joins it there."""
        here = self.nodes[i]
        cy, cx = _cell(*here)
        best = None
        seen = set()
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                for a, b in self.segs.get((cy + dy, cx + dx), ()):
                    if (a, b) in seen or i in (a, b) or i in self.adj[a] or i in self.adj[b]:
                        continue
                    seen.add((a, b))
                    t, q, d = _project(here, self.nodes[a], self.nodes[b])
                    if d <= SNAP_M and (best is None or d < best[0]):
                        best = (d, a, b, t)
        if best is None:
            return
        _, a, b, t = best
        if t <= 0.02 or t >= 0.98:
            j = a if t < 0.5 else b
            mine = next(iter(self.adj[i].values()))
            self._link(i, j, mine[1], mine[2], 0)
            return
        self._index(a, b, drop=True)
        ab, ba = self.adj[a].pop(b), self.adj[b].pop(a, None)
        q = (self.nodes[a][0] + (self.nodes[b][0] - self.nodes[a][0]) * t,
             self.nodes[a][1] + (self.nodes[b][1] - self.nodes[a][1]) * t)
        m = len(self.nodes)
        self.nodes.append(q)
        self.adj.append({})
        self.cells.setdefault(_cell(*q), []).append(m)
        for u, v, e in ((a, m, ab), (m, b, ab)):
            self.adj[u][v] = (distance_m(self.nodes[u], self.nodes[v]), e[1], e[2], e[3])
            self._index(u, v)
        if ba is not None:
            for u, v in ((b, m), (m, a)):
                self.adj[u][v] = (distance_m(self.nodes[u], self.nodes[v]), ba[1], ba[2], ba[3])
        mine = next(iter(self.adj[i].values()))
        self._link(i, m, mine[1], mine[2], 0)

    # Questions
    def nearest(self, lat, lon, within=NEAREST_M):
        """The street node closest to (lat, lon), or None."""
        with self.lock:
            reach = int(within / 50) + 1
            cy, cx = _cell(lat, lon)
            best = None
            for ring in range(reach + 1):
                for dy in range(-ring, ring + 1):
                    for dx in range(-ring, ring + 1):
                        if max(abs(dy), abs(dx)) != ring:
                            continue
                        for i in self.cells.get((cy + dy, cx + dx), ()):
                            if not self.adj[i]:
                                continue
                            d = distance_m(self.nodes[i], (lat, lon))
                            if d <= within and (best is None or d < best[0]):
                                best = (d, i)
                if best is not None and best[0] < ring * 50:
                    break
            return best[1] if best else None

    def junction(self, i):
        return len(self.adj[i]) > 2

    def path(self, a, b, limit_m=60000.0):
        """The shortest drive from node a to node b as node ids, or None (A*)."""
        with self.lock:
            if a == b:
                return [a]
            goal = self.nodes[b]
            best = {a: 0.0}
            came = {}
            heap = [(distance_m(self.nodes[a], goal), 0.0, a)]
            while heap:
                _, g, u = heappop(heap)
                if u == b:
                    out = [b]
                    while out[-1] != a:
                        out.append(came[out[-1]])
                    return out[::-1]
                if g > best.get(u, 1e18) or g > limit_m:
                    continue
                for v, (metres, _name, cls, allowed) in self.adj[u].items():
                    if not allowed:
                        continue
                    ng = g + metres * COST.get(cls, 1.0)
                    if ng < best.get(v, 1e18):
                        best[v] = ng
                        came[v] = u
                        heappush(heap, (ng + distance_m(self.nodes[v], goal), ng, v))
            return None

    def leg(self, ids):
        """(points, names, junctions) of a path of node ids: names[i] is the street from point i to point i+1."""
        with self.lock:
            points = [self.nodes[i] for i in ids]
            names = [self.adj[u][v][1] for u, v in zip(ids, ids[1:])]
            junctions = [self.junction(i) for i in ids]
            return points, names, junctions

    def edges_within(self, center, radius_m):
        """Every street piece with both ends inside the circle, once each: {(a, b) with a < b}."""
        with self.lock:
            reach = int(radius_m / 50) + 2
            cy, cx = _cell(*center)
            inside = set()
            for dy in range(-reach, reach + 1):
                for dx in range(-reach, reach + 1):
                    for i in self.cells.get((cy + dy, cx + dx), ()):
                        if self.adj[i] and distance_m(self.nodes[i], center) <= radius_m:
                            inside.add(i)
            return {(min(u, v), max(u, v)) for u in inside for v in self.adj[u] if v in inside}

    def cover(self, center, radius_m, start=None, limit_m=80000.0, round_trip=True):
        """A drive over every street inside the circle, as node ids. Greedy: drive on along streets not yet
        driven, going as straight as the streets allow, and when every street here is done, take the shortest
        way to the nearest street still to do."""
        with self.lock:
            todo = self.edges_within(center, radius_m)
            if not todo:
                return None
            if start is None:
                start = min({u for e in todo for u in e}, key=lambda i: distance_m(self.nodes[i], center))
            here, route, driven, heading = start, [start], 0.0, None
            while todo and driven < limit_m:
                options = [v for v in self.adj[here] if (min(here, v), max(here, v)) in todo and
                           self.adj[here][v][3]]
                if options:
                    if heading is None:
                        v = options[0]
                    else:
                        v = min(options, key=lambda n: abs((bearing(self.nodes[here], self.nodes[n]) - heading
                                                            + 540) % 360 - 180))
                    heading = bearing(self.nodes[here], self.nodes[v])
                    todo.discard((min(here, v), max(here, v)))
                    driven += self.adj[here][v][0]
                    route.append(v)
                    here = v
                    continue
                hop = self._to_nearest_todo(here, todo)
                if hop is None:
                    break
                for u, v in zip(hop, hop[1:]):
                    todo.discard((min(u, v), max(u, v)))
                    driven += self.adj[u][v][0]
                if len(hop) > 1:
                    heading = bearing(self.nodes[hop[-2]], self.nodes[hop[-1]])
                route += hop[1:]
                here = hop[-1]
            if round_trip and here != start:
                back = self.path(here, start)
                if back:
                    route += back[1:]
            return route

    def _to_nearest_todo(self, a, todo):
        ends = {u for e in todo for u in e}
        best = {a: 0.0}
        came = {}
        heap = [(0.0, a)]
        while heap:
            g, u = heappop(heap)
            if u in ends and u != a:
                out = [u]
                while out[-1] != a:
                    out.append(came[out[-1]])
                return out[::-1]
            if g > best.get(u, 1e18):
                continue
            for v, (metres, _n, _c, allowed) in self.adj[u].items():
                if allowed and g + metres < best.get(v, 1e18):
                    best[v] = g + metres
                    came[v] = u
                    heappush(heap, (g + metres, v))
        return None


class RoadNetwork:
    """The streets of every offline map file, read tile by tile as plans need them."""

    def __init__(self, library):
        self.library = library
        self.graph = RoadGraph()
        self.loaded = set()
        self.lock = threading.Lock()

    def _zoom(self, lat, lon):
        for z in (ROAD_ZOOM, 14, 13):
            x0, y0, _, _ = tile_range((lon, lat, lon, lat), z)
            f = self.library.pick(z, x0, y0)
            if f is not None and f.vector:
                return min(z, f.maxzoom), f
        return None, None

    def covers(self, lat, lon):
        """True when an offline map file has the streets of this place."""
        return self._zoom(lat, lon)[0] is not None

    def ensure(self, points, pad_m=600.0):
        """Reads the streets around and between these points. Returns False when no map file has them."""
        if not points:
            return False
        lats, lons = [p[0] for p in points], [p[1] for p in points]
        dlat = pad_m / 111320.0
        dlon = pad_m / (111320.0 * max(0.2, math.cos(math.radians(sum(lats) / len(lats)))))
        bbox = (min(lons) - dlon, min(lats) - dlat, max(lons) + dlon, max(lats) + dlat)
        z, _ = self._zoom(lats[0], lons[0])
        if z is None:
            return False
        x0, y0, x1, y1 = tile_range(bbox, z)
        if (x1 - x0 + 1) * (y1 - y0 + 1) > 900:   # far too big an area to read at once
            return False
        with self.lock:
            for x in range(x0, x1 + 1):
                for y in range(y0, y1 + 1):
                    key = (z, x, y)
                    if key in self.loaded:
                        continue
                    self.loaded.add(key)
                    f = self.library.pick(z, x, y)
                    if f is None or not f.vector:
                        continue
                    try:
                        data = f.tile(z, x, y)
                        if data:
                            self.graph.add_lines(tile_lines(data, z, x, y))
                    except Exception:  # a damaged tile leaves a gap, not a crash
                        continue
        return True

    def route(self, a, b):
        """(points, names, junctions) along the streets from a to b, or None to go straight."""
        if not self.ensure([a, b]):
            return None
        g = self.graph
        na, nb = g.nearest(*a), g.nearest(*b)
        if na is None or nb is None:
            return None
        ids = g.path(na, nb)
        if ids is None:
            return None
        return g.leg(ids)

    def cover(self, center, radius_m, start=None, round_trip=True):
        """(points, names, junctions) of a drive over every street in the circle, or None."""
        if not self.ensure([center], pad_m=radius_m + 300):
            return None
        g = self.graph
        first = g.nearest(*start) if start else None
        ids = g.cover(center, radius_m, start=first, round_trip=round_trip)
        if not ids or len(ids) < 2:
            return None
        return g.leg(ids)
