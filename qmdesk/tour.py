"""The drive over a set of streets, put together from the junction graph roads.Coverage builds.

A mixed route inspection ("Chinese postman") tour, in the usual steps, each legal for one-way streets by itself, so
no street of a town can spoil the whole plan:

1. only streets a car can both get to and get away from are planned on (the strongly connected part with most of
   the area's streets); the few others are left out and counted;
2. pieces that do not touch are joined by the shortest links (one search for all of them, then a spanning tree);
3. junctions with an odd number of streets are paired, nearest first, then partners are swapped while that saves
   driving;
4. streets are given a direction: a street the tour would drive against its one-way sign is turned round and the
   drive balanced again by the cheapest change (turning two-way streets round costs nothing);
5. at every junction the ways in and the ways out are matched for the straightest driving, and the loops that makes
   are joined where it costs the least turning. A U-turn is what is left when nothing else works.

No Qt and no map here: edges have u, v, metres, fwd, bwd and the four bearings (roads._Edge).
"""

from heapq import heapify, heappop, heappush
from itertools import permutations

NEAR_ODD = 10           # partners looked at for each odd junction
ONE_WAY = 2.0            # a one-way street counts this many times its length when streets are linked or repeated
NOT_LATER_M = 60.0      # changes to the drive about as cheap as the cheapest one are made together
U_TURN = 6.0            # turning round costs as much as this many right angles
SHARP = 150.0           # degrees: turns past this are as awkward as turning round


class Union:
    def __init__(self):
        self.parent = {}

    def find(self, x):
        parent = self.parent
        root = x
        while parent.setdefault(root, root) != root:
            root = parent[root]
        while parent[x] != root:
            parent[x], x = root, parent[x]
        return root

    def join(self, a, b):
        a, b = self.find(a), self.find(b)
        self.parent[a] = b
        return a != b


def strong_parts(nodes, out):
    """{node: part number}: nodes with the same number can each be driven to from the others (Tarjan, without
    recursion). out: node -> nodes one legal street away."""
    index, low, part, stack, on = {}, {}, {}, [], set()
    parts = 0
    for root in nodes:
        if root in index:
            continue
        index[root] = low[root] = len(index)
        stack.append(root)
        on.add(root)
        work = [(root, iter(out(root)))]
        while work:
            u, todo = work[-1]
            for v in todo:
                if v not in index:
                    index[v] = low[v] = len(index)
                    stack.append(v)
                    on.add(v)
                    work.append((v, iter(out(v))))
                    break
                if v in on:
                    low[u] = min(low[u], index[v])
            else:
                work.pop()
                if work:
                    low[work[-1][0]] = min(low[work[-1][0]], low[u])
                if low[u] == index[u]:
                    while True:
                        v = stack.pop()
                        on.discard(v)
                        part[v] = parts
                        if v == u:
                            break
                    parts += 1
    return part


def turn_cost(edges, a, b):
    """How awkward going from step a on to step b is, in right angles. None: the start or the end of the drive."""
    if a is None or b is None:
        return 0.0
    ea, eb = edges[a[0]], edges[b[0]]
    turn = abs(((eb.out_f if b[1] else eb.out_b) - (ea.in_f if a[1] else ea.in_b) + 540.0) % 360.0 - 180.0)
    if a[0] == b[0] and a[1] != b[1]:
        return U_TURN
    return U_TURN * 0.75 if turn > SHARP else turn / 90.0


class Tour:
    """edges: every street piece (roads._Edge). inside: the nodes that may be used (one strongly connected part)."""

    def __init__(self, edges, inside):
        self.edges = edges
        self.near = {}              # node -> [(neighbour, metres, edge, forward)], either way
        for eid, e in enumerate(edges):
            if e.u != e.v and e.u in inside and e.v in inside:
                self.near.setdefault(e.u, []).append((e.v, e.metres, eid, True))
                self.near.setdefault(e.v, []).append((e.u, e.metres, eid, False))
        self.links = {n: [(v, m if edges[x].fwd and edges[x].bwd else m * ONE_WAY, x, f) for v, m, x, f in row]
                      for n, row in self.near.items()}

    def allowed(self, eid, fwd):
        e = self.edges[eid]
        return e.fwd if fwd else e.bwd

    def drive(self, required, s=None, t=None, finish="start"):
        """_drive, and to finish anywhere the shorter of ending at an odd junction and of a round trip not driven
        to its end."""
        made = self._drive(required, s, t, finish)
        if finish != "anywhere":
            return made
        other = self._drive(required, s, None, "start", trim=True)
        both = [m for m in (made, other) if m is not None]
        return min(both, key=lambda m: sum(self.edges[eid].metres for eid, _f in m[0])) if both else None

    def _drive(self, required, s, t, finish, trim=False):
        """[(edge, forward)] of a drive over every required edge, and the node it starts at. finish: "start" (back
        where it began), "end" (at t) or "anywhere". s None: wherever suits the drive. None when there is none."""
        must = set(required)
        count = {eid: 1 for eid in required}
        ends = [n for n in (s, t if finish == "end" else None) if n is not None]
        if not self._link(count, ends):
            return None
        s, t = self._even(count, s, t, finish)
        ways = self._directions(count, s, t)
        if ways is None:
            return None
        self._trim(ways, must, ends)
        steps = self._circuit(ways, s, t)
        if steps is None:
            return None
        if trim or finish == "anywhere":
            times = {}
            for eid, _f in steps:
                times[eid] = times.get(eid, 0) + 1
            while steps and (steps[-1][0] not in must or times[steps[-1][0]] > 1):
                times[steps.pop()[0]] -= 1          # the last street still to drive is the end of the drive
        return steps, s

    # 2: one piece
    def _link(self, count, ends):
        """Joins the pieces of the streets to drive by the shortest links. False when some cannot be reached."""
        edges, union = self.edges, Union()
        for eid in count:
            union.join(edges[eid].u, edges[eid].v)
        for n in ends:
            union.find(n)
        nodes = list(union.parent)
        if len({union.find(n) for n in nodes}) < 2:
            return True
        # Every junction gets the nearest piece; where the grounds of two pieces meet is the shortest way between.
        dist, came, home = {n: 0.0 for n in nodes}, {}, {n: n for n in nodes}
        heap = [(0.0, n) for n in nodes]
        heapify(heap)
        while heap:
            d, u = heappop(heap)
            if d > dist[u]:
                continue
            for v, metres, eid, _fwd in self.links.get(u, ()):
                if d + metres < dist.get(v, 1e18):
                    dist[v], came[v], home[v] = d + metres, (u, eid), home[u]
                    heappush(heap, (d + metres, v))
        joins = []
        for u, d in dist.items():
            for v, metres, eid, fwd in self.links.get(u, ()):
                if fwd and v in dist and union.find(home[u]) != union.find(home[v]):
                    joins.append((d + metres + dist[v], eid, u, v))
        joins.sort()
        for _d, eid, u, v in joins:
            if union.join(home[u], home[v]):
                count[eid] = count.get(eid, 0) + 1
                for n in (u, v):
                    while n in came:
                        n, link = came[n]
                        if link not in count:       # two links may share their last streets
                            count[link] = 1
        return len({union.find(n) for n in nodes}) == 1

    # 3: every junction even
    def _paths(self, a, wanted, most, known=None):
        """{node: metres} of the nearest `most` of the wanted nodes from a; with known, stops at that one node and
        gives the edges of the way there instead."""
        dist, came, found, done = {a: 0.0}, {}, {}, set()
        heap = [(0.0, a)]
        near = self.links
        while heap:
            d, u = heappop(heap)
            if u in done:
                continue
            done.add(u)
            if u == known:
                way = []
                while u != a:
                    u, eid = came[u]
                    way.append(eid)
                return way
            if known is None and u != a and u in wanted:
                found[u] = d
                if len(found) >= most:
                    break
            for v, metres, eid, _fwd in near.get(u, ()):
                if d + metres < dist.get(v, 1e18):
                    dist[v] = d + metres
                    came[v] = (u, eid)
                    heappush(heap, (d + metres, v))
        return found if known is None else None

    def _even(self, count, s, t, finish):
        """Repeats the streets that make every junction even but the two ends. Returns the (start, end)."""
        degree = {}
        for eid, k in count.items():
            e = self.edges[eid]
            degree[e.u] = degree.get(e.u, 0) + k
            degree[e.v] = degree.get(e.v, 0) + k
        odd = {n for n, k in degree.items() if k % 2}
        if finish == "end":
            odd ^= {s} ^ {t}
        elif finish == "anywhere" and s is not None:
            odd ^= {s}
        near = {n: self._paths(n, odd, NEAR_ODD) for n in sorted(odd)}
        for a in list(near):                    # known from both sides
            for b, d in near[a].items():
                near[b].setdefault(a, d)
        mate = {}
        for d, a, b in sorted((d, a, b) for a, row in near.items() for b, d in row.items() if a < b):
            if a not in mate and b not in mate:
                mate[a], mate[b] = b, a
        free = {n for n in near if n not in mate}
        while len(free) > 1:                    # far from the others: the nearest one left, however far
            a = min(free)
            free.discard(a)
            row = self._paths(a, free, 1)
            if row:
                (b, d), = row.items()
                free.discard(b)
                mate[a], mate[b] = b, a
                near[a][b] = near[b][a] = d
        self._swap(mate, near, next(iter(free), None))
        single = next((n for n in near if n not in mate), None)
        if finish == "anywhere" and s is None and mate:
            a = max(mate, key=lambda n: (near[n][mate[n]], n))      # not driven back over: where it starts and ends
            b = mate.pop(a)
            mate.pop(b)
            s, t = a, b
        elif finish == "anywhere":
            t = single if single is not None else s
        elif finish == "start":
            t = s
        if s is None:
            s = t = self.edges[next(iter(count))].u
        for a, b in mate.items():
            if a < b:
                for eid in self._paths(a, (), 0, known=b) or ():
                    count[eid] = count.get(eid, 0) + 1
                    if count[eid] > 2:
                        count[eid] -= 2         # a third time over a street is never needed
        return s, t

    @staticmethod
    def _swap(mate, near, single=None):
        """Partners changed while that shortens the driving: a-b and c-d become a-c and b-d; and the one junction
        left odd (where the drive may end) changed for a better one."""
        far = 1e18
        queue = sorted(mate)
        rounds = 0
        while queue and rounds < 12:
            rounds += 1
            again = set()
            for a in queue:
                b = mate.get(a)
                if b is None:
                    continue
                now = near[a].get(b, far)
                best = None
                for c, ac in near[a].items():
                    if ac >= now + 1e-6 and best is None and ac > 2 * now:
                        continue
                    if c == b:
                        continue
                    if c == single:
                        gain = now - ac
                        if gain > 0.01 and (best is None or gain > best[0]):
                            best = (gain, c, None)
                        continue
                    d = mate.get(c)
                    if d is None or d == a:
                        continue
                    gain = now + near[c].get(d, far) - ac - near[b].get(d, far)
                    if gain > 0.01 and (best is None or gain > best[0]):
                        best = (gain, c, d)
                if best is None:
                    continue
                _gain, c, d = best
                mate[a], mate[c] = c, a
                if d is None:
                    del mate[b]
                    single = b
                    again.update((a, c))
                    again.update(n for n in near[b] if n in mate)
                else:
                    mate[b], mate[d] = d, b
                    again.update((a, b, c, d))
            queue = sorted(again)

    # 4: which way each street is driven
    def _directions(self, count, s, t):
        """{(edge, forward): times} with as many ways into every junction as out of it (the drive's end joined to
        its start), one-way streets their own way only."""
        edges = self.edges
        left = dict(count)
        at = {}
        for eid in count:
            e = edges[eid]
            at.setdefault(e.u, []).append(eid)
            if e.v != e.u:
                at.setdefault(e.v, []).append(eid)
        ways, extra = {}, {}            # extra: node -> ways in less ways out
        # Any walk that uses up every street balances the junctions; it need not be in one piece yet.
        for first in [t] + list(at):
            u = first
            if first == t and s != t and not ways:
                u = s                   # the made-up street from the end to the start
            last = None
            while True:
                # Straight on where that is allowed: crossings then get their streets in pairs that go straight over
                pick = min((x for x in at.get(u, ()) if left[x] > 0), default=None, key=lambda x: (
                    not self.allowed(x, edges[x].u == u), turn_cost(edges, last, (x, edges[x].u == u)), x))
                if pick is None:
                    break
                left[pick] -= 1
                e = edges[pick]
                fwd = e.u == u
                last = (pick, fwd)
                v = e.v if fwd else e.u
                if not self.allowed(pick, fwd):
                    fwd = not fwd
                    extra[u] = extra.get(u, 0) + 2
                    extra[v] = extra.get(v, 0) - 2
                ways[pick, fwd] = ways.get((pick, fwd), 0) + 1
                u = v
        return ways if self._balance(ways, extra) else None

    def _balance(self, ways, extra):
        """Puts right the junctions with more ways in than out: the cheapest way from one of them to one with more
        ways out, turning two-way streets of the drive round (free) or driving streets once more each way. All
        differences are even, and so is what each change moves."""
        edges, near = self.edges, self.near
        while True:
            sources = [n for n, k in extra.items() if k > 0]
            if not sources:
                return not any(extra.values())
            # One search from all of them at once. Each finds its own nearest junction to balance with, and what the
            # searches reached never overlaps, so one round puts most of them right.
            dist, root = {n: 0.0 for n in sources}, {n: n for n in sources}
            came, done, ended = {}, set(), {}
            heap = [(0.0, n) for n in sources]
            most = 1e18
            while heap and len(ended) < len(sources):
                d, u = heappop(heap)
                if d > most:
                    break                       # the later ones do better after these changes
                if u in done or root[u] in ended:
                    continue
                done.add(u)
                if extra.get(u, 0) < 0:
                    ended[root[u]] = u
                    most = min(most, max(NOT_LATER_M, 1.25 * d))
                    continue
                for v, metres, eid, fwd in near.get(u, ()):
                    if v in done or not self.allowed(eid, fwd):
                        continue
                    e = edges[eid]
                    turn = e.fwd and e.bwd and ways.get((eid, not fwd), 0) > 0
                    nd = d + (0.001 if turn else 2.0 * metres)
                    if nd < dist.get(v, 1e18):
                        dist[v], root[v] = nd, root[u]
                        came[v] = (u, eid, fwd, turn)
                        heappush(heap, (nd, v))
            if not ended:
                return False
            for first, u in ended.items():
                extra[u] += 2
                extra[first] -= 2
                while u != first:
                    u, eid, fwd, turn = came[u]
                    if turn:
                        ways[eid, not fwd] -= 1
                        ways[eid, fwd] = ways.get((eid, fwd), 0) + 1
                    else:
                        ways[eid, fwd] = ways.get((eid, fwd), 0) + 2

    def _trim(self, ways, must, ends):
        """Streets driven there and back for nothing: taken out while the drive stays in one piece."""
        edges = self.edges
        maybe = []
        for eid in {eid for eid, _f in ways}:
            both = min(ways.get((eid, True), 0), ways.get((eid, False), 0))
            total = ways.get((eid, True), 0) + ways.get((eid, False), 0)
            spare = min(both, (total - 1) // 2)
            if spare > 0:
                ways[eid, True] -= spare
                ways[eid, False] -= spare
                both -= spare
                total -= 2 * spare
            if both and total == 2 and eid not in must:
                maybe.append(eid)
        if not maybe:
            return
        # The longest are left out: the others are joined up first, and only what is still needed comes back.
        union = Union()
        for (eid, _f), k in ways.items():
            if k > 0 and eid not in set(maybe):
                union.join(edges[eid].u, edges[eid].v)
        keep = set(union.parent) | set(ends)
        chosen = [eid for eid in sorted(maybe, key=lambda x: edges[x].metres)
                  if union.join(edges[eid].u, edges[eid].v)]
        # And of those, a link that leads nowhere is not driven either.
        degree = {}
        for eid in chosen:
            for n in (edges[eid].u, edges[eid].v):
                degree.setdefault(n, set()).add(eid)
        loose = [n for n, row in degree.items() if len(row) == 1 and n not in keep]
        gone = set(maybe) - set(chosen)
        while loose:
            n = loose.pop()
            if len(degree[n]) != 1:
                continue
            eid = degree[n].pop()
            gone.add(eid)
            other = edges[eid].v if edges[eid].u == n else edges[eid].u
            degree[other].discard(eid)
            if len(degree[other]) == 1 and other not in keep:
                loose.append(other)
        for eid in gone:
            ways[eid, True] = ways[eid, False] = 0

    # 5: one drive with as little turning as the streets allow
    def _circuit(self, ways, s, t):
        edges = self.edges
        arcs = [None]                           # arc 0: from the end of the drive back to its start
        head, into, out = [s], {t: []}, {t: []}
        into.setdefault(s, []).append(0)
        out.setdefault(t, []).append(0)
        for (eid, fwd), k in sorted(ways.items()):
            e = edges[eid]
            a, b = (e.u, e.v) if fwd else (e.v, e.u)
            for _ in range(k):
                out.setdefault(a, []).append(len(arcs))
                into.setdefault(b, []).append(len(arcs))
                arcs.append((eid, fwd))
                head.append(b)
        follow = [0] * len(arcs)

        def cost(i, j):
            return turn_cost(edges, arcs[i], arcs[j])

        for n, ins in into.items():
            outs = out.get(n, [])
            if len(ins) != len(outs):
                return None
            if len(ins) == 1:
                follow[ins[0]] = outs[0]
                continue
            table = {(i, j): cost(i, j) for i in ins for j in outs}
            if len(ins) <= 4:
                best = min(permutations(outs), key=lambda order: sum(table[i, j] for i, j in zip(ins, order)))
                for i, j in zip(ins, best):
                    follow[i] = j
                continue
            for i, j in zip(ins, outs):
                follow[i] = j
            better = True
            while better:
                better = False
                for x, i in enumerate(ins):
                    for k in ins[x + 1:]:
                        a, b = follow[i], follow[k]
                        if table[i, b] + table[k, a] < table[i, a] + table[k, b] - 1e-9:
                            follow[i], follow[k] = b, a
                            better = True
        # The loops this makes, joined where it costs the least turning
        loop = Union()
        for i, j in enumerate(follow):
            loop.join(i, j)

        def price(i, k):
            a, b = follow[i], follow[k]
            return cost(i, b) + cost(k, a) - cost(i, a) - cost(k, b)

        heap = [(price(i, k), i, k) for ins in into.values() for x, i in enumerate(ins) for k in ins[x + 1:]
                if loop.find(i) != loop.find(k)]
        heapify(heap)
        while heap:
            p, i, k = heappop(heap)
            if loop.find(i) == loop.find(k):
                continue
            now = price(i, k)
            if now > p + 1e-6:
                heappush(heap, (now, i, k))
                continue
            follow[i], follow[k] = follow[k], follow[i]
            loop.join(i, k)
        steps, i = [], follow[0]
        while i != 0:
            steps.append(arcs[i])
            i = follow[i]
        return steps if len(steps) == len(arcs) - 1 else None
