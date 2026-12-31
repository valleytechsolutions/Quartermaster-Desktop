"""Streets from the offline map files, as a graph to plan drives on: the way between two stops along real streets,
with each street's name, and a drive that covers every street of an area.

Nothing here touches the network. The roads come from the same region files the map draws, so planning works in a
car with no signal. Tiles are read once and kept; the graph grows as plans reach new places.
"""

from concurrent.futures import ThreadPoolExecutor
from heapq import heapify, heappop, heappush
import math
import threading

from .core import bearing, distance_m
from .offline import tile_range
from .tour import Tour, strong_parts
from .vector import OMT_ROADS, PM_ROADS, decode

DRIVABLE = {"highway", "major", "minor"}
ROAD_LAYERS = frozenset(("roads", "transportation"))    # the street layers of Protomaps and OpenMapTiles builds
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
    """[(class, name, oneway, [(lat, lon)])] for the drivable streets of one vector tile. Only the road layers are
    read: buildings, land and labels are most of a town tile and a plan needs none of them."""
    out = []
    n = 1 << z
    for layer_name, (extent, feats) in decode(data, only=ROAD_LAYERS).items():
        if layer_name not in ROAD_LAYERS:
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

    def reach(self, a, others, limit_m=300000.0):
        """{node: cost} of the shortest drives from node a to each of the others that can be reached."""
        with self.lock:
            wanted, found = set(others), {}
            best, heap = {a: 0.0}, [(0.0, a)]
            while heap and len(found) < len(wanted):
                g, u = heappop(heap)
                if g > best[u]:
                    continue
                if g > limit_m:
                    break
                if u in wanted:
                    found[u] = g
                for v, (metres, _name, cls, allowed) in self.adj[u].items():
                    ng = g + metres * COST.get(cls, 1.0)
                    if allowed and ng < best.get(v, 1e18):
                        best[v] = ng
                        heappush(heap, (ng, v))
            return found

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



# The ground a drive has to cover
SQUARE = 0.02            # degrees: a WDGWars territory cell (wars.GRID), south-west corner first
READERS = 6              # online map pieces asked for at once
REGION_PAD_M = 450.0     # streets this far outside the area may be driven to get from one part of it to another
WIDE_PAD_M = 1600.0      # and this far, when streets of the area cannot be got to or away from any nearer
CUT_OFF_SHARE = 0.01     # the share of the area's street out of reach from which the wider ring is looked at
INSIDE_SHARE = 0.5       # a street counts as the area's when at least this much of it is inside
INSIDE_LEAST_M = 80.0    # a street that runs on far past the area is cut at its edge when this much is inside
MAX_SQUARES = 25
MAX_STREETS_M = 900000.0 # far more street than one drive: pick fewer squares
# A street is still to drive when a point of the plan not yet driven is this close to it. Under plans.COVERED_M (a
# plan point is driven once the car passes within 40 m), so a street driven past a point leaves no point this close.
TODO_NEAR_M = 30.0
# How much of a square a drive takes: every street, or enough streets to put the remaining streets within this
# geometric distance of the drive. This spacing does not predict radio reception.
# (key, reach in metres, name, what it means)
COVERAGES = (("quick", 250.0, "Quick", "A fast pass: no street left more than about 250 m from the drive"),
             ("thorough", 100.0, "Thorough", "Skips side streets within about 100 m of the drive (geometric distance)"),
             ("complete", 0.0, "Complete", "Every street of every block: the whole square"))
REACH = {key: metres for key, metres, _n, _w in COVERAGES}
UNAVAILABLE_ROUTE = ("A connected route could not be found using the mapped one-way directions. "
                     "Move the start or end pin, choose Finish anywhere, or select a smaller area.")


def square_key(lat, lon, size=SQUARE):
    """(row, column) of the territory cell holding this spot."""
    return int(math.floor(lat / size + 1e-9)), int(math.floor(lon / size + 1e-9))


def square_box(key, size=SQUARE):
    """(south, west, north, east) of a cell."""
    return key[0] * size, key[1] * size, (key[0] + 1) * size, (key[1] + 1) * size


def square_corner(key, size=SQUARE):
    """The cell's south-west corner, as WDGWars gives it."""
    return round(key[0] * size, 6), round(key[1] * size, 6)


class Area:
    """Where every street is to be driven: whole territory squares, and/or a corridor of streets either side of
    the straight line between a start and an end pin."""

    def __init__(self, squares=(), corridor=None, size=SQUARE):
        self.size = size
        self.squares = sorted({tuple(k) for k in squares})
        self._keys = set(self.squares)
        self.corridor = corridor        # (a, b, half width in metres) or None

    def __bool__(self):
        return bool(self.squares) or self.corridor is not None

    def contains(self, lat, lon):
        if self._keys and square_key(lat, lon, self.size) in self._keys:
            return True
        if self.corridor is not None:
            a, b, half = self.corridor
            return _project((lat, lon), a, b)[2] <= half
        return False

    def square_at(self, lat, lon):
        key = square_key(lat, lon, self.size)
        return key if key in self._keys else None

    def bbox(self, pad_m=0.0):
        """(west, south, east, north), grown by pad_m."""
        lats, lons = [], []
        for key in self.squares:
            s, w, n, e = square_box(key, self.size)
            lats += [s, n]
            lons += [w, e]
        if self.corridor is not None:
            a, b, half = self.corridor
            dlat = half / 111320.0
            dlon = half / (111320.0 * max(0.2, math.cos(math.radians(a[0]))))
            lats += [a[0] - dlat, a[0] + dlat, b[0] - dlat, b[0] + dlat]
            lons += [a[1] - dlon, a[1] + dlon, b[1] - dlon, b[1] + dlon]
        if not lats:
            return None
        dlat = pad_m / 111320.0
        dlon = pad_m / (111320.0 * max(0.2, math.cos(math.radians((min(lats) + max(lats)) / 2))))
        return min(lons) - dlon, min(lats) - dlat, max(lons) + dlon, max(lats) + dlat

    def center(self):
        box = self.bbox()
        return ((box[1] + box[3]) / 2, (box[0] + box[2]) / 2) if box else None


class _Edge:
    """A street between two junctions of the planning graph: the street points it runs through, and which ways it
    may be driven. squares: {square: metres} of it inside each square of the area."""
    __slots__ = ("u", "v", "ids", "metres", "fwd", "bwd", "required", "out_f", "in_f", "out_b", "in_b", "inside",
                 "squares")

    def __init__(self, u, v, ids, metres, fwd, bwd):
        self.u, self.v, self.ids, self.metres, self.fwd, self.bwd = u, v, ids, metres, fwd, bwd
        self.required = False
        self.inside = 0.0
        self.squares = None


class Coverage:
    """A drive over every street of an Area, planned on the streets around it as a route-inspection ("Chinese
    postman") tour: each street once where the streets allow it, the fewest metres of driving twice to get between
    them, from the start to the end. One-way streets are driven their own way.

    The streets of the area become a graph of junctions (_build), and tour.Tour makes the drive. Where no drive can
    come back (a one-way street from the start to the end and nothing else), a plainer way of planning is left:
    pieces joined by the shortest links, odd junctions paired nearest first, one unbroken drive read off
    (Hierholzer), and the streets it met the wrong way swapped for the legal way round (_open_tour).

    todo: points of an earlier plan not driven yet ([(lat, lon)], plans.Progress.todo). Given, only the streets of
    the area with one of them within TODO_NEAR_M are to be driven: the rest of a plan. The drive still links them
    by whatever streets are shortest, driven or not."""

    def __init__(self, graph, area, start=None, end=None, finish="end", todo=None, reach=0.0, pad=REGION_PAD_M):
        self.graph = graph
        self.pad = pad
        self.area = area
        self.reach = float(reach or 0.0) if todo is None else 0.0   # the rest of a plan: every street it left
        self.start_pin, self.end_pin = start, end
        self.finish = finish if finish in ("end", "start", "anywhere") else "end"
        self.todo = todo
        self.edges = []
        self.inc = {}
        self.missed = []          # streets of the area no legal drive reaches
        self.missed_m = 0.0
        self.blocked = []         # the metres of each street signed one-way against itself, which none can drive
        self.error = None

    # The planning graph
    def _region(self):
        box = self.area.bbox(self.pad)
        g = self.graph
        cy0, cx0 = _cell(box[1], box[0])
        cy1, cx1 = _cell(box[3], box[2])
        region = set()
        for cy in range(cy0, cy1 + 1):
            for cx in range(cx0, cx1 + 1):
                for i in g.cells.get((cy, cx), ()):
                    if g.adj[i]:
                        region.add(i)
        return region

    def _build(self, region, keep):
        g = self.graph
        nb = {i: [j for j in g.adj[i] if j in region] for i in region}
        junctions = {i for i, n in nb.items() if len(n) != 2 and n} | {k for k in keep if k in region}
        seen = set()

        def walk(j, n):
            ids, prev, cur = [j, n], j, n
            seen.add((j, n))
            seen.add((n, j))
            while cur not in junctions:
                a, b = nb[cur]
                nxt = b if a == prev else a
                if (cur, nxt) in seen:
                    break
                seen.add((cur, nxt))
                seen.add((nxt, cur))
                ids.append(nxt)
                prev, cur = cur, nxt
            return ids

        chains = []
        for j in junctions:
            for n in nb[j]:
                if (j, n) not in seen:
                    chains.append(walk(j, n))
        for i, n in nb.items():           # rings with no junction on them
            for j in n:
                if (i, j) not in seen:
                    junctions.add(i)
                    chains.append(walk(i, j))
        area = self.area
        near = self._near_todo() if self.todo is not None else None
        for ids in [part for whole in chains for part in self._cut(whole)]:
            metres = inside = 0.0
            fwd = bwd = True
            squares = {}
            for a, b in zip(ids, ids[1:]):
                m, _name, _cls, ok = g.adj[a][b]
                fwd = fwd and ok
                bwd = bwd and g.adj[b][a][3]
                metres += m
                pa, pb = g.nodes[a], g.nodes[b]
                mid = ((pa[0] + pb[0]) / 2, (pa[1] + pb[1]) / 2)
                key = area.square_at(*mid)
                if key is not None:
                    inside += m
                    squares[key] = squares.get(key, 0.0) + m
                elif area.corridor is not None and area.contains(*mid):
                    inside += m
            if not (fwd or bwd):
                # One-way from both ends (or to both): no car drives through it. Owned up to, not planned.
                if near is None and metres > 0 and inside / metres >= INSIDE_SHARE:
                    self.blocked.append(metres)
                continue
            e = _Edge(ids[0], ids[-1], ids, metres, fwd, bwd)
            e.inside = inside
            e.squares = squares
            cls = g.adj[ids[0]][ids[1]][2]
            # Motorways are driven to get somewhere, never swept: no turning back on them.
            e.required = metres > 0 and inside / metres >= INSIDE_SHARE and cls != "highway"
            if e.required and near is not None:
                e.required = any(((a, b) if a < b else (b, a)) in near for a, b in zip(ids, ids[1:]))
            pts = [g.nodes[i] for i in ids]
            ahead, back = self._toward(pts), self._toward(pts[::-1])
            e.out_f, e.in_f = bearing(pts[0], ahead), bearing(back, pts[-1])
            e.out_b, e.in_b = bearing(pts[-1], back), bearing(ahead, pts[0])
            eid = len(self.edges)
            self.edges.append(e)
            self.inc.setdefault(e.u, []).append(eid)
            if e.v != e.u:
                self.inc.setdefault(e.v, []).append(eid)

    def _cut(self, ids):
        """A street that is mostly outside the area but has a good stretch inside it, cut where it goes in and out,
        so that the stretch inside is driven. Any other street stays whole: [its nodes]."""
        g, area = self.graph, self.area
        inside, metres, total = [], 0.0, 0.0
        for a, b in zip(ids, ids[1:]):
            pa, pb = g.nodes[a], g.nodes[b]
            inside.append(area.contains((pa[0] + pb[0]) / 2, (pa[1] + pb[1]) / 2))
            total += g.adj[a][b][0]
            metres += g.adj[a][b][0] * inside[-1]
        if metres < INSIDE_LEAST_M or metres >= INSIDE_SHARE * total:
            return [ids]
        out, start = [], 0
        for i in range(1, len(inside)):
            if inside[i] != inside[i - 1]:
                out.append(ids[start:i + 1])
                start = i
        out.append(ids[start:])
        return out

    def _near_todo(self):
        """The street pieces {(a, b), a < b} with a point still to drive within TODO_NEAR_M. Each point looks only
        at the pieces passing through the cells around it (RoadGraph.segs), and a piece found once is not measured
        again: the points of one street mostly find the same few pieces."""
        g = self.graph
        found = set()
        if not self.todo:
            return found
        lat = self.todo[0][0]
        ry = int(TODO_NEAR_M / (GRID * 111320.0)) + 1
        rx = int(TODO_NEAR_M / (GRID * 111320.0 * max(0.05, math.cos(math.radians(lat))))) + 1
        nodes, segs = g.nodes, g.segs
        for p in self.todo:
            cy, cx = _cell(*p)
            for dy in range(-ry, ry + 1):
                for dx in range(-rx, rx + 1):
                    for key in segs.get((cy + dy, cx + dx), ()):
                        if key not in found and _project(p, nodes[key[0]], nodes[key[1]])[2] <= TODO_NEAR_M:
                            found.add(key)
        return found

    @staticmethod
    def _toward(pts, reach=15.0):
        """A point about `reach` metres along the line from its first point, for the street's direction there."""
        total = 0.0
        for a, b in zip(pts, pts[1:]):
            total += distance_m(a, b)
            if total >= reach:
                return b
        return pts[-1]

    # Paths on the planning graph
    def _other(self, eid, u):
        e = self.edges[eid]
        return e.v if e.u == u else e.u

    def _dijkstra(self, sources, goal, directed=False, avoid=None, limit=1e18):
        """(node, metres, [(edge, forward)]) to the nearest node for which goal(node) is true, or None."""
        dist, prev = {}, {}
        for s in sources:
            dist[s] = 0.0
        heap = [(0.0, s) for s in dist]
        heapify(heap)
        starts = set(sources)
        while heap:
            d, u = heappop(heap)
            if d > dist.get(u, 1e18):
                continue
            if u not in starts and goal(u):
                end, steps = u, []
                while u not in starts:
                    eid, fwd, w = prev[u]
                    steps.append((eid, fwd))
                    u = w
                return end, d, steps[::-1]
            if d > limit:
                break
            for eid in self.inc.get(u, ()):
                if eid == avoid:
                    continue
                e = self.edges[eid]
                if e.u == e.v:
                    continue
                fwd = e.u == u
                if directed and not (e.fwd if fwd else e.bwd):
                    continue
                v = e.v if fwd else e.u
                nd = d + e.metres
                if nd < dist.get(v, 1e18):
                    dist[v] = nd
                    prev[v] = (eid, fwd, u)
                    heappush(heap, (nd, v))
        return None

    def _path(self, a, b, directed=True, avoid=None):
        if a == b:
            return []
        found = self._dijkstra([a], lambda n: n == b, directed=directed, avoid=avoid)
        return found[2] if found else None

    # The tour
    def plan(self):
        g = self.graph
        region = self._region()
        if not region:
            return None
        s = self._snap(self.start_pin, region)
        t = self._snap(self.end_pin, region) if self.finish == "end" else None
        self._build(region, {n for n in (s, t) if n is not None})
        required = [i for i, e in enumerate(self.edges) if e.required]
        if not required:
            return None
        all_m = sum(self.edges[i].metres for i in required)
        made = self._tour(required, s, t)
        if made is None:
            made = self._open_tour(required, s, t)
            if made is None:
                self.error = UNAVAILABLE_ROUTE
                return None
        steps, s, required = made
        ids = [s]
        for eid, fwd in steps:
            chain = self.edges[eid].ids if fwd else self.edges[eid].ids[::-1]
            if chain[0] != ids[-1]:
                self.error = UNAVAILABLE_ROUTE
                return None
            ids += chain[1:]
        if len(ids) < 2 or any(v not in g.adj[u] or not g.adj[u][v][3] for u, v in zip(ids, ids[1:])):
            self.error = UNAVAILABLE_ROUTE
            return None
        need = sum(self.edges[i].metres for i in required)
        return {"ids": ids, "street_m": need, "streets": len(required), "missed": len(self.missed) + len(self.blocked),
                "missed_m": self.missed_m + sum(self.blocked), "per_square": self._per_square(required),
                "area_m": all_m + sum(self.blocked),
                "reach": self.reach}

    def _tour(self, required, s, t):
        """(steps, start, the streets driven) on the streets a car can both get to and get away from, or None."""
        g = self.graph
        out = {}
        for e in self.edges:
            if e.fwd:
                out.setdefault(e.u, []).append(e.v)
            if e.bwd:
                out.setdefault(e.v, []).append(e.u)
        part = strong_parts(self.inc, lambda n: out.get(n, ()))
        metres = {}
        for eid in required:
            e = self.edges[eid]
            if part[e.u] == part[e.v]:
                metres[part[e.u]] = metres.get(part[e.u], 0.0) + e.metres
        if not metres:
            return None
        main = max(metres, key=metres.get)
        inside = {n for n, k in part.items() if k == main}
        lead, tail = [], []
        if s is not None and s not in inside:
            found = self._dijkstra([s], inside.__contains__, directed=True)
            if found is not None and self.finish == "start" and found[1] > NEAREST_M:
                return None                     # it could not come back to anywhere near the start
            if found is not None:
                s, _metres, lead = found
            else:
                s = self._closest(s, inside)
                if s is None:
                    return None
        if self.finish == "end" and t is not None and t not in inside:
            back = self._way_out(inside, t)
            if back is None:
                return None
            t, tail = back
        keep = [eid for eid in required if part[self.edges[eid].u] == main == part[self.edges[eid].v]]
        lost = set(required) - set(keep) - {eid for eid, _f in lead + tail}
        all_kept = keep
        if self.reach > 0:
            keep = self._thin(keep)
        finish = self.finish
        if finish == "end" and t is None:
            finish = "anywhere"                 # an end pin that is on no street here
        if s is None and finish != "anywhere":
            c = self.area.center()
            s = min({n for i in keep for n in (self.edges[i].u, self.edges[i].v)},
                    key=lambda n: distance_m(g.nodes[n], c))
        made = Tour(self.edges, inside).drive(keep, s, t, finish)
        if made is None:
            for eid in all_kept:
                self.edges[eid].required = True
            return None
        steps, s = made
        self.missed = sorted(lost)
        self.missed_m = sum(self.edges[eid].metres for eid in lost)
        steps = lead + steps + tail
        if lead:
            e = self.edges[lead[0][0]]
            s = e.u if lead[0][1] else e.v
        driven = {eid for eid, _f in lead + tail}
        return steps, s, keep + [eid for eid in required if eid in driven and eid not in keep]

    def _closest(self, node, inside):
        """The junction of `inside` nearest a pin that is on a street cut off from the others, or None (too far)."""
        at = self.graph.nodes[node]
        best = min(inside, key=lambda n: distance_m(self.graph.nodes[n], at))
        return best if distance_m(self.graph.nodes[best], at) <= NEAREST_M else None

    def _way_out(self, inside, t):
        """(junction, steps) of the shortest legal way from one of `inside` to t, or None."""
        dist, came = {t: 0.0}, {}
        heap = [(0.0, t)]
        while heap:
            d, u = heappop(heap)
            if d > dist[u]:
                continue
            if u in inside:
                steps, n = [], u
                while n != t:
                    eid, fwd, n = came[n]
                    steps.append((eid, fwd))
                return u, steps
            for eid in self.inc.get(u, ()):
                e = self.edges[eid]
                fwd = e.v == u                  # driven toward u
                if e.u == e.v or not (e.fwd if fwd else e.bwd):
                    continue
                v = e.u if fwd else e.v
                if d + e.metres < dist.get(v, 1e18):
                    dist[v] = d + e.metres
                    came[v] = (eid, fwd, u)
                    heappush(heap, (d + e.metres, v))
        return None

    def _open_tour(self, required, s, t):
        """_tour for streets no drive can come back over: (steps, start, the streets driven) or None."""
        g = self.graph
        if self.reach > 0:
            required = self._thin(required)
        if s is not None and s not in self.inc or t is not None and t not in self.inc:
            return None
        if s is None:
            c = self.area.center()
            ends = {self.edges[i].u for i in required} | {self.edges[i].v for i in required}
            s = min(ends, key=lambda n: distance_m(g.nodes[n], c))
        if self.finish == "start":
            t = s
        mult = {i: 1 for i in required}
        self._connect(mult, s, t)
        self._pair(mult, s, t)
        steps = self._legal(self._euler(mult, s), s)
        if steps is None:
            return None
        steps = self._catch_up(steps, s, set(required))
        # Pairing is an undirected heuristic. Its output must still reach the requested finish using allowed
        # directions; an unmatched junction must never silently turn a return trip into an open drive.
        last = self.edges[steps[-1][0]] if steps else None
        here = (last.v if steps[-1][1] else last.u) if last is not None else s
        if t is not None and here != t:
            tail = self._path(here, t, directed=True)
            if tail is None:
                return None
            steps += tail
        self.missed_m = sum(self.edges[eid].metres for eid in set(self.missed))
        gone = set(self.missed)
        return steps, s, [eid for eid in required if eid not in gone]

    def _thin(self, required):
        """The streets to drive when not every one has to be: as few as leave no street point of the area further
        than `reach` from a street driven. Streets are judged whole (the pieces of one named street joined end to
        end), so what is kept is long runs side by side that link up into a sweep, not scattered blocks. Points
        every reach/3 metres along each street; each point counts the streets with a point within reach of it.
        Streets are let go shortest first (dead ends and short side streets before long through streets, main roads
        last) while every point near them is still near another street kept. The streets let go that are needed to
        link the rest up are driven anyway (_connect)."""
        g = self.graph
        reach = self.reach
        step = max(15.0, reach / 3.0)
        lat0 = math.radians(self.area.center()[0])
        kx, ky = 111320.0 * math.cos(lat0), 111320.0
        # Whole streets: pieces with one name that meet
        parent = {eid: eid for eid in required}

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        by_end = {}
        for eid in required:
            e = self.edges[eid]
            name = g.adj[e.ids[0]][e.ids[1]][1]
            if name:
                for n in (e.u, e.v):
                    by_end.setdefault((n, name), []).append(eid)
        for group in by_end.values():
            for other in group[1:]:
                parent[find(other)] = find(group[0])
        streets = {}
        for eid in required:
            streets.setdefault(find(eid), []).append(eid)
        xs, ys, owner = [], [], []
        for sid, eids in streets.items():
            for eid in eids:
                pts = [g.nodes[i] for i in self.edges[eid].ids]
                left = 0.0
                for a, b in zip(pts, pts[1:]):
                    ax, ay, bx, by = a[1] * kx, a[0] * ky, b[1] * kx, b[0] * ky
                    seg = math.hypot(bx - ax, by - ay)
                    at = left
                    while at <= seg:
                        t = at / seg if seg else 0.0
                        xs.append(ax + (bx - ax) * t)
                        ys.append(ay + (by - ay) * t)
                        owner.append(sid)
                        at += step
                    left = at - seg
                xs.append(pts[-1][1] * kx)
                ys.append(pts[-1][0] * ky)
                owner.append(sid)
        cells = {}
        for n, (x, y) in enumerate(zip(xs, ys)):
            cells.setdefault((int(x // reach), int(y // reach)), []).append(n)
        near_street = {sid: [] for sid in streets}          # street -> the points it is within reach of
        count = [0] * len(xs)
        r2 = reach * reach
        for (cx, cy), members in cells.items():
            around = [q for dx in (-1, 0, 1) for dy in (-1, 0, 1) for q in cells.get((cx + dx, cy + dy), ())]
            for n in members:
                x, y = xs[n], ys[n]
                seen = set()
                for q in around:
                    sid = owner[q]
                    if sid not in seen and (xs[q] - x) ** 2 + (ys[q] - y) ** 2 <= r2:
                        seen.add(sid)
                count[n] = len(seen)
                for sid in seen:
                    near_street[sid].append(n)

        def order(sid):
            eids = streets[sid]
            e = self.edges[eids[0]]
            major = any(g.adj[self.edges[i].ids[0]][self.edges[i].ids[1]][2] == "major" for i in eids)
            return (major, sum(self.edges[i].metres for i in eids), e.u)

        kept = set(required)
        for sid in sorted(streets, key=order):
            near = near_street[sid]
            if all(count[n] >= 2 for n in near):
                for n in near:
                    count[n] -= 1
                for eid in streets[sid]:
                    kept.discard(eid)
                    self.edges[eid].required = False
        return [eid for eid in required if eid in kept]

    def _per_square(self, required):
        """{square: metres of street to drive in it}: each street's metres shared among the squares its pieces are
        in, by how much of it is in each (the bit outside every square shared the same way), so they add up to the
        street_m of the whole plan. Empty for an area of no squares."""
        out = {}
        for i in required:
            e = self.edges[i]
            inside = sum(e.squares.values()) if e.squares else 0.0
            if inside <= 0:
                continue
            for key, m in e.squares.items():
                out[key] = out.get(key, 0.0) + e.metres * m / inside
        return out

    def _snap(self, pin, region):
        if pin is None:
            return None
        n = self.graph.nearest(*pin)
        return n if n in region else None

    def _degree(self, mult):
        deg = {}
        for eid, k in mult.items():
            if k <= 0:
                continue
            e = self.edges[eid]
            deg[e.u] = deg.get(e.u, 0) + k
            deg[e.v] = deg.get(e.v, 0) + k
        return deg

    def _add(self, mult, steps):
        for eid, _fwd in steps:
            mult[eid] = mult.get(eid, 0) + 1

    def _connect(self, mult, s, t):
        """Joins the pieces of the area's streets (and the start and end) that do not touch, by the shortest links."""
        parent = {}

        def find(x):
            parent.setdefault(x, x)
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(a, b):
            parent[find(a)] = find(b)

        nodes = set()
        for eid, k in mult.items():
            if k > 0:
                e = self.edges[eid]
                nodes.update((e.u, e.v))
                union(e.u, e.v)
        for n in (s, t):
            if n is not None:
                nodes.add(n)
                find(n)
        while True:
            root = find(s)
            mine = {n for n in nodes if find(n) == root}
            if len(mine) == len(nodes):
                return
            found = self._dijkstra(list(mine), lambda n: n in nodes and find(n) != root)
            if found is None:                      # out of reach along these streets: left out
                for n in nodes - mine:
                    for eid in self.inc.get(n, ()):
                        if mult.get(eid):
                            self.missed.append(eid)
                            mult[eid] = 0
                nodes = mine
                return
            end, _d, steps = found
            self._add(mult, steps)
            for eid, _fwd in steps:
                e = self.edges[eid]
                nodes.update((e.u, e.v))
                union(e.u, e.v)
            union(end, s)

    def _pair(self, mult, s, t):
        """Repeats the shortest streets that make every junction even, so one drive can take each street."""
        deg = self._degree(mult)
        odd = {n for n, k in deg.items() if k % 2}
        if t is not None and t != s:
            odd ^= {s, t}
        elif t is None:
            odd ^= {s}                               # the drive may end anywhere: one junction stays odd
        free = set(odd)
        heap = []

        def nearest(u):
            found = self._dijkstra([u], lambda n: n in free and n != u, limit=20000.0)
            if found is not None:
                heappush(heap, (found[1], u, found[0], found[2]))

        for u in sorted(free):
            nearest(u)
        while heap and len(free) > 1:
            d, u, v, steps = heappop(heap)
            if u not in free:
                continue
            if v not in free:
                nearest(u)
                continue
            free.discard(u)
            free.discard(v)
            self._add(mult, steps)
        # Anything left could not be paired within reach. _legal must bridge any resulting gaps or reject the tour.

    def _euler(self, mult, s):
        """One drive using each street as many times as mult says, starting at s (Hierholzer). At each junction:
        a legal way first, then the one that turns least."""
        left = dict(mult)
        stack = [(s, None, None)]
        out = []
        edges = self.edges
        while stack:
            u, head, step = stack[-1]
            best = None
            for eid in self.inc.get(u, ()):
                if left.get(eid, 0) <= 0:
                    continue
                e = edges[eid]
                for fwd in ((True, False) if e.u == e.v else ((e.u == u),)):
                    ok = e.fwd if fwd else e.bwd
                    out_b = e.out_f if fwd else e.out_b
                    turn = 0.0 if head is None else abs((out_b - head + 540.0) % 360.0 - 180.0)
                    score = (0 if ok else 1, turn)
                    if best is None or score < best[0]:
                        best = (score, eid, fwd)
            if best is None:
                stack.pop()
                if step is not None:
                    out.append(step)
                continue
            _, eid, fwd = best
            left[eid] -= 1
            e = edges[eid]
            stack.append((e.v if fwd else e.u, e.in_f if fwd else e.in_b, (eid, fwd)))
        out.reverse()
        return out

    def _legal(self, steps, s):
        """A one-way street the tour would drive the wrong way is swapped for the legal way around it. Any gap
        (junctions that could not be paired within reach) is bridged the same way. None means no allowed connection
        exists for this tour; an undirected fallback would draw an impossible drive."""
        out = []
        here = s
        for eid, fwd in steps:
            e = self.edges[eid]
            begin = e.u if fwd else e.v
            if begin != here:
                gap = self._path(here, begin, directed=True)
                if gap is None:
                    return None
                out += gap
            here = e.v if fwd else e.u
            if e.fwd if fwd else e.bwd:
                out.append((eid, fwd))
                continue
            a, b = (e.u, e.v) if fwd else (e.v, e.u)
            around = self._path(a, b, directed=True, avoid=eid)
            if around is None:
                return None
            out += around
        return out

    def _catch_up(self, steps, s, required):
        """Streets of the area not driven yet (one-way streets the tour met the wrong way) get a short loop from
        where the drive passes nearest."""
        driven = {eid for eid, _ in steps}
        todo = [eid for eid in required if eid not in driven and eid not in self.missed]
        for eid in todo:
            e = self.edges[eid]
            fwd = e.fwd
            a, b = (e.u, e.v) if fwd else (e.v, e.u)
            at = [s]
            for x, f in steps:
                ex = self.edges[x]
                at.append(ex.v if f else ex.u)
            back = self._path(b, a, directed=True)
            if a in at and back is not None:
                i = at.index(a)
                steps = steps[:i] + [(eid, fwd)] + back + steps[i:]
                continue
            if b in at and back is not None:
                i = at.index(b)
                steps = steps[:i] + back + [(eid, fwd)] + steps[i:]
                continue
            # From the nearest junction of the drive: there, along it, and back.
            here = min(set(at), key=lambda n: distance_m(self.graph.nodes[n], self.graph.nodes[a]))
            go, ret = self._path(here, a, directed=True), self._path(b, here, directed=True)
            if go is None or ret is None:
                self.missed.append(eid)
                continue
            i = at.index(here)
            steps = steps[:i] + go + [(eid, fwd)] + ret + steps[i:]
        return steps


def cover_area(graph, area, start=None, end=None, finish="end", todo=None, reach=0.0, pad=REGION_PAD_M):
    """(node ids, facts) of a drive over every street of the area (with todo, only those still to drive), or
    (None, why)."""
    with graph.lock:
        tour = Coverage(graph, area, start, end, finish, todo, reach, pad)
        result = tour.plan()
    if result is None:
        if tour.error is not None:
            return None, tour.error
        if todo is not None:
            return None, "No street of the plan is left to drive here."
        return None, "No streets were found in that area on the map."
    return result["ids"], result


def best_order(table, ends=False):
    """The cheapest order through all of 0..n-1 from 0 (to n-1 with ends), table[i][j] being the way from i to j.
    Exact up to 10 stops; past that the nearest next one, then stops and runs of stops moved while it helps."""
    n = len(table)
    middle = list(range(1, n - 1 if ends else n))
    last = [n - 1] if ends else []
    if len(middle) <= 9:
        best = {(1 << k, i): (table[0][i], (i,)) for k, i in enumerate(middle)}
        for _ in range(len(middle) - 1):
            step = {}
            for (seen, i), (cost, way) in best.items():
                for k, j in enumerate(middle):
                    if seen >> k & 1:
                        continue
                    key, total = (seen | 1 << k, j), cost + table[i][j]
                    if key not in step or total < step[key][0]:
                        step[key] = (total, way + (j,))
            best = step
        way = min(best.values(), key=lambda b: b[0] + (table[b[1][-1]][last[0]] if last else 0.0))[1]
        return [0] + list(way) + last
    way, left = [0], set(middle)
    while left:
        nearest = min(left, key=lambda j: (table[way[-1]][j], j))
        left.discard(nearest)
        way.append(nearest)
    way += last

    def cost(w):
        return sum(table[a][b] for a, b in zip(w, w[1:]))

    now, better = cost(way), True
    while better:
        better = False
        for size in (1, 2, 3):
            for i in range(1, len(way) - len(last) - size + 1):
                run, rest = way[i:i + size], way[:i] + way[i + size:]
                for j in range(1, len(rest) - len(last) + 1):
                    for piece in (run, run[::-1]):
                        new = rest[:j] + piece + rest[j:]
                        total = cost(new)
                        if total < now - 0.5:
                            way, now, better = new, total, True
                            break
                    if better:
                        break
                if better:
                    break
            if better:
                break
    return way


class RoadNetwork:
    """The streets of every offline map file, and of the online street map where there is none (when it is allowed),
    read tile by tile as plans need them. Online tiles are kept on disk, so a plan made at home works on the road."""

    def __init__(self, library=None, online="auto"):
        self.library = library
        self._online = online
        self.graph = RoadGraph()
        self.loaded = set()
        self.failed = 0
        self.lock = threading.Lock()

    def online(self):
        """The online street source, or None (offline mode, or no network allowed)."""
        if self._online != "auto":
            return self._online
        import os
        from . import tilemap
        if tilemap.SOURCE.get("mode") == "offline" or os.environ.get("QMDESK_OFFLINE") == "1":
            return None
        from .onlinemap import source
        return source()

    def _zoom(self, lat, lon):
        if self.library is not None:
            for z in (ROAD_ZOOM, 14, 13):
                x0, y0, _, _ = tile_range((lon, lat, lon, lat), z)
                f = self.library.pick(z, x0, y0)
                if f is not None and f.vector:
                    return min(z, f.maxzoom), "offline"
        if self.online() is not None:
            return self.online().maxzoom, "online"
        return None, None

    def covers(self, lat, lon):
        """True when the streets of this place can be read (an offline map file, or the online map)."""
        return self._zoom(lat, lon)[0] is not None

    def _tile(self, where, z, x, y):
        if where == "offline":
            f = self.library.pick(z, x, y)
            return f.tile(z, x, y) if f is not None and f.vector else None
        return self.online().fetch_now(z, x, y)

    def ensure(self, points=None, pad_m=600.0, bbox=None, progress=None, most=900, along=False):
        """Reads the streets around and between these points (or in bbox, (west, south, east, north)). False when
        no map has them, or the area is far too big to read at once. along: when the ground between the first and
        the last point is too big, the streets near the line between them are read instead."""
        if bbox is None:
            if not points:
                return False
            lats, lons = [p[0] for p in points], [p[1] for p in points]
            dlat = pad_m / 111320.0
            dlon = pad_m / (111320.0 * max(0.2, math.cos(math.radians(sum(lats) / len(lats)))))
            bbox = (min(lons) - dlon, min(lats) - dlat, max(lons) + dlon, max(lats) + dlat)
        z, where = self._zoom((bbox[1] + bbox[3]) / 2, (bbox[0] + bbox[2]) / 2)
        if z is None:
            return False
        x0, y0, x1, y1 = tile_range(bbox, z)
        if (x1 - x0 + 1) * (y1 - y0 + 1) <= most:
            tiles = [(x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)]
        elif along and points:
            tiles = self._strip(points[0], points[-1], z, most)
        else:
            tiles = None
        if not tiles:
            return False
        with self.lock:
            todo = [(z, x, y) for x, y in tiles if (z, x, y) not in self.loaded]
            read = len(tiles) - len(todo)
            if where != "online" or len(todo) < 2:
                for n, key in enumerate(todo):
                    if progress is not None:
                        progress(read + n, len(tiles))
                    self._read(key, self._piece(where, key), where)
                return True
            # Several at once: most of the time goes on waiting for the map server.
            pool = ThreadPoolExecutor(READERS, thread_name_prefix="streets")
            try:
                for n, (key, data) in enumerate(zip(todo, pool.map(lambda k: self._piece(where, k), todo))):
                    if progress is not None:
                        progress(read + n, len(tiles))
                    self._read(key, data, where)
            finally:
                pool.shutdown(wait=False, cancel_futures=True)      # a newer plan does not wait for the old one
        return True

    def _piece(self, where, key):
        try:
            return self._tile(where, *key)
        except Exception:  # a damaged tile leaves a gap, not a crash
            return None

    def _read(self, key, data, where):
        """A tile's streets into the graph."""
        if not data:
            # Asked again next time: the internet may be back, or the area downloaded by then.
            self.failed += where == "online"
            return
        self.loaded.add(key)
        try:
            self.graph.add_lines(tile_lines(data, *key))
        except Exception:
            return

    @staticmethod
    def _strip(a, b, z, most):
        """The tiles along the line from a to b, as wide a strip of them as `most` allows, or None (too far)."""
        ax, ay, _x, _y = tile_range((a[1], a[0], a[1], a[0]), z)
        bx, by, _x, _y = tile_range((b[1], b[0], b[1], b[0]), z)
        n = max(abs(bx - ax), abs(by - ay), 1)
        wide = min(8, (most // (n + 1) - 1) // 2)
        if wide < 2:
            return None
        flat = abs(bx - ax) >= abs(by - ay)
        out = {(ax + i, ay + j) for i in range(-wide, wide + 1) for j in range(-wide, wide + 1)}
        out |= {(bx + i, by + j) for i in range(-wide, wide + 1) for j in range(-wide, wide + 1)}
        for k in range(n + 1):
            x, y = round(ax + (bx - ax) * k / n), round(ay + (by - ay) * k / n)
            out.update((x, y + j) if flat else (x + j, y) for j in range(-wide, wide + 1))
        top = 1 << z
        return sorted((x, y) for x, y in out if 0 <= x < top and 0 <= y < top)

    def route(self, a, b, progress=None):
        """(points, names, junctions) along the streets from a to b, or None to go straight."""
        if not self.ensure([a, b], progress=progress, along=True):
            return None
        g = self.graph
        na, nb = g.nearest(*a), g.nearest(*b)
        if na is None or nb is None:
            return None
        ids = g.path(na, nb, limit_m=max(60000.0, 3.0 * distance_m(a, b)))
        if ids is None:
            return None
        return g.leg(ids)

    def order(self, stops, ends=False, progress=None):
        """The order to visit the stops in for the shortest drive, as indexes: the first stays first, and with ends
        the last stays last. Along the streets where the map has them, else as the crow flies."""
        n = len(stops)
        if n < 3 or (ends and n < 4):
            return list(range(n))
        nodes = [None] * n
        if self.ensure(stops, progress=progress):
            nodes = [self.graph.nearest(*p) for p in stops]
        known = [i for i in nodes if i is not None]
        table = []
        for i in range(n):
            row = self.graph.reach(nodes[i], known) if nodes[i] is not None else {}
            # Where the streets give no way, longer than any that they do
            table.append([0.0 if i == j else row.get(nodes[j], 3.0 * distance_m(stops[i], stops[j]))
                          for j in range(n)])
        return best_order(table, ends)

    def cover(self, area, start=None, end=None, finish="end", progress=None, todo=None, reach=0.0):
        """(points, names, junctions, facts) of a drive over every street of the area, or (None, None, None, why).
        A start or end pin away from the area is joined to it by the quickest way. todo: the points of an earlier
        plan not driven yet: only the streets they lie on are to be driven (Coverage)."""
        if not area:
            return None, None, None, "Pick at least one square, or set a start and an end pin."
        if todo is not None and not todo:
            return None, None, None, "Every street of the plan is driven already."
        if len(area.squares) > MAX_SQUARES:
            return None, None, None, "That is more than %d squares: plan them a few at a time." % MAX_SQUARES
        box = area.bbox(REGION_PAD_M + 150)
        self.failed = 0
        if not self.ensure(bbox=box, progress=progress, most=1600):
            if self._zoom(*area.center())[0] is None:
                return None, None, None, ("There is no street map here. Download this area in Settings > Offline "
                                          "maps (or allow the online map) and plan again.")
            return None, None, None, "That area is too big to plan at once: pick fewer squares."
        g = self.graph
        west, south, east, north = area.bbox(REGION_PAD_M)

        def away(p):
            return p is not None and not (west <= p[1] <= east and south <= p[0] <= north)

        far_start = start if away(start) else None
        far_end = end if away(end) and finish == "end" else None
        if finish == "start" and far_start is not None:
            far_end = far_start
        tour_start = start if far_start is None else self._edge_point(area, start)
        tour_end = end if far_end is None else self._edge_point(area, far_end)
        ids, facts = cover_area(g, area, tour_start, tour_end, finish, todo, reach)
        if ids is None or facts["missed_m"] > CUT_OFF_SHARE * facts["area_m"]:
            # The way back from a one-way street, or to a street cut off by a river, may be further out.
            if self.ensure(bbox=area.bbox(WIDE_PAD_M + 150), progress=progress, most=1600):
                wide = cover_area(g, area, tour_start, tour_end, finish, todo, reach, WIDE_PAD_M)
                if wide[0] is not None and (ids is None or wide[1]["missed_m"] < facts["missed_m"]):
                    ids, facts = wide
        if ids is None:
            return None, None, None, facts
        if facts["street_m"] > MAX_STREETS_M:
            return None, None, None, "That is far too much street for one drive: pick fewer squares."
        if far_start is not None:
            lead = self._join(far_start, g.nodes[ids[0]])
            if not lead or lead[-1] != ids[0]:
                return None, None, None, ("No allowed street route connects the start pin to this area. "
                                          "Move the start pin closer or choose another approach.")
            ids = lead[:-1] + ids
        if far_end is not None:
            tail = self._join(g.nodes[ids[-1]], far_end)
            if not tail or tail[0] != ids[-1]:
                return None, None, None, ("No allowed street route connects this area to the finish pin. "
                                          "Move the finish pin or choose Finish anywhere.")
            ids = ids + tail[1:]
        points, names, junctions = g.leg(ids)
        facts = dict(facts)
        facts["failed_tiles"] = self.failed
        return points, names, junctions, facts

    def _edge_point(self, area, pin):
        """Where a pin outside the area meets it: the nearest street point of the area."""
        box = area.bbox()
        return (min(max(pin[0], box[1]), box[3]), min(max(pin[1], box[0]), box[2]))

    def _join(self, a, b):
        if not self.ensure([a, b], pad_m=800.0):
            return None
        g = self.graph
        na, nb = g.nearest(*a), g.nearest(*b)
        if na is None or nb is None:
            return None
        return g.path(na, nb, limit_m=120000.0)


_network = None


def network():
    """The one street network every plan shares: streets read once are kept while the app runs."""
    global _network
    from .tilemap import renderer
    library = renderer().library        # the same map files the maps draw, so a new download is seen at once
    if _network is None or _network.library is not library:
        _network = RoadNetwork(library)
    return _network
