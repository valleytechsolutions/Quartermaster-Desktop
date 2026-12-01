"""Turn-by-turn guidance for a planned drive, the way a phone gives it: the next turn, how far away it is, the
street to turn onto, and what comes after it, spoken at the right moments. Leaving the plan is noticed, and the way
back to it is found.

No Qt here: the controller runs it on every GPS fix, whatever page is open.
"""

import time

from .core import bearing, distance_m
from .roads import _project

LOOK_M = 18.0            # how far before and after a point the road's direction is measured
TURN_DEG = 32.0          # sharper than this at a junction is a turn
BEND_DEG = 55.0          # sharper than this anywhere (no junction known) is a turn too
MERGE_TURN_M = 22.0      # turns closer together than this are one turn
WRONG_WAY_M = 45.0       # a pass of the plan heading the other way counts as this much further from the car
SKIP_AHEAD_M = 2500.0    # off the line, the car is found further along the plan only this far ahead
ON_ROUTE_M = 35.0        # nearer than this to the plan line is on the plan
OFF_ROUTE_M = 55.0       # further than this, for OFF_FIXES fixes in a row, is off the plan
OFF_FIXES = 3
ARRIVE_M = 25.0
PLAN_SPEED = 30 / 3.6    # m/s used for times before the car moves: a slow wardriving pace
LEFT, RIGHT = "left", "right"


def turn_angle(a, b):
    """Signed change of direction from bearing a to bearing b, -180..180, positive to the right."""
    return (b - a + 540.0) % 360.0 - 180.0


def compass(deg):
    return ("north", "northeast", "east", "southeast", "south", "southwest", "west", "northwest")[
        int((deg % 360 + 22.5) // 45) % 8]


def cumulative(points):
    out, total = [0.0], 0.0
    for a, b in zip(points, points[1:]):
        total += distance_m(a, b)
        out.append(total)
    return out


def point_at(points, dist, along):
    """The point `along` metres from the start of the line."""
    if along <= 0:
        return points[0]
    if along >= dist[-1]:
        return points[-1]
    lo, hi = 0, len(dist) - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if dist[mid] <= along:
            lo = mid
        else:
            hi = mid
    seg = dist[hi] - dist[lo]
    k = 0.0 if seg == 0 else (along - dist[lo]) / seg
    a, b = points[lo], points[hi]
    return (a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k)


def kind_of(angle):
    a = abs(angle)
    side = RIGHT if angle > 0 else LEFT
    if a >= 160:
        return "uturn", side
    if a >= 120:
        return "sharp", side
    if a >= 55:
        return "turn", side
    if a >= 20:
        return "slight", side
    return "straight", ""


class Maneuver:
    __slots__ = ("index", "at", "kind", "side", "street", "angle", "lat", "lon", "stop")

    def __init__(self, index, at, kind, side, street, angle, point, stop=None):
        self.index, self.at, self.kind, self.side = index, at, kind, side
        self.street, self.angle = street, angle
        self.lat, self.lon = point
        self.stop = stop

    def instruction(self):
        text = self._instruction()
        if self.stop is not None and self.kind != "stop":
            return "At stop %d, %s" % (self.stop, text[0].lower() + text[1:])
        return text

    def _instruction(self):
        on = (" onto " + self.street) if self.street else ""
        if self.kind == "depart":
            return "Head %s%s" % (compass(self.angle), (" on " + self.street) if self.street else "")
        if self.kind == "arrive":
            return "You have reached the end of the plan"
        if self.kind == "stop":
            return "Stop %d reached" % self.stop
        if self.kind == "uturn":
            return "Make a U-turn" + on
        if self.kind == "sharp":
            return "Turn sharp %s%s" % (self.side, on)
        if self.kind == "turn":
            return "Turn %s%s" % (self.side, on)
        if self.kind == "slight":
            return "Keep %s%s" % (self.side, on)
        return "Continue" + on

    def short(self):
        """For "Then ..." lines."""
        text = self.instruction()
        return text[0].lower() + text[1:]

    def __repr__(self):
        return "<%s %s at %.0f m: %s>" % (self.kind, self.side, self.at, self.instruction())


def maneuvers(points, names=None, junctions=None, stops=()):
    """The turns of a drive along `points`. names[i] is the street from point i to i+1 ('' when unknown);
    junctions[i] says whether point i is where streets meet (None when not known, as on a plan drawn freehand).
    stops are point indexes where a planned stop is."""
    if len(points) < 2:
        return []
    names = list(names or [""] * (len(points) - 1))
    dist = cumulative(points)
    out = [Maneuver(0, 0.0, "depart", "", names[0], bearing(points[0], point_at(points, dist, LOOK_M)),
                    points[0])]
    found = []
    for i in range(1, len(points) - 1):
        before = point_at(points, dist, dist[i] - LOOK_M)
        after = point_at(points, dist, dist[i] + LOOK_M)
        if distance_m(before, points[i]) < 1 or distance_m(points[i], after) < 1:
            continue
        angle = turn_angle(bearing(before, points[i]), bearing(points[i], after))
        renamed = bool(names[i]) and bool(names[i - 1]) and names[i] != names[i - 1]
        at_junction = junctions[i] if junctions is not None else None
        if at_junction is None:
            turn = abs(angle) >= TURN_DEG
        else:
            # A bend of the same street is not a turn; at a junction even a gentle one is, and so is a sharp bend
            # anywhere, since the street could have been drawn without its junction point.
            turn = (at_junction and abs(angle) >= TURN_DEG) or abs(angle) >= 120
        if turn or renamed:
            found.append((i, angle, renamed))
    # Neighbouring points of one turn: keep the sharpest, with its whole angle.
    groups = []
    for item in found:
        if groups and dist[item[0]] - dist[groups[-1][-1][0]] <= MERGE_TURN_M:
            groups[-1].append(item)
        else:
            groups.append([item])
    for group in groups:
        i, _, _ = max(group, key=lambda g: abs(g[1]))
        first, last = group[0][0], group[-1][0]
        before = point_at(points, dist, dist[first] - LOOK_M)
        after = point_at(points, dist, dist[last] + LOOK_M)
        angle = turn_angle(bearing(before, points[first]), bearing(points[last], after))
        kind, side = kind_of(angle)
        street = names[min(last, len(names) - 1)]
        if kind == "straight":
            if not any(g[2] for g in group):
                continue
            kind = "continue"
        out.append(Maneuver(i, dist[i], kind, side, street, angle, points[i]))
    for n, s in enumerate(stops, 1):
        if 0 < s < len(points) - 1:
            # A stop right at a turn is said with the turn: "At stop 2, turn left onto ..."
            turn = min((m for m in out[1:] if abs(m.at - dist[s]) <= MERGE_TURN_M * 1.5), default=None,
                       key=lambda m: abs(m.at - dist[s]))
            if turn is not None and turn.stop is None:
                turn.stop = n
            else:
                out.append(Maneuver(s, dist[s], "stop", "", "", 0.0, points[s], stop=n))
    out.sort(key=lambda m: m.at)
    out.append(Maneuver(len(points) - 1, dist[-1], "arrive", "", "", 0.0, points[-1]))
    return out


# Distances, said the way a person says them
def imperial_default():
    try:
        from PySide6.QtCore import QLocale
        return QLocale().measurementSystem() != QLocale.MeasurementSystem.MetricSystem
    except Exception:
        return False


def fmt_distance(metres, imperial=False):
    if imperial:
        feet = metres * 3.28084
        if feet < 1000:
            step = 10 if feet < 200 else 50
            return "%d ft" % max(step, int(round(feet / step) * step))
        miles = metres / 1609.344
        return ("%.1f mi" % miles) if miles < 10 else ("%d mi" % round(miles))
    if metres < 1000:
        step = 10 if metres < 300 else 50
        return "%d m" % max(step, int(round(metres / step) * step))
    km = metres / 1000.0
    return ("%.1f km" % km) if km < 10 else ("%d km" % round(km))


def spoken_distance(metres, imperial=False):
    number, unit = fmt_distance(metres, imperial).split(" ")
    if number.endswith(".0"):
        number = number[:-2]
    words = {"ft": "feet", "mi": "miles", "km": "kilometres", "m": "metres"}[unit]
    if number == "1":
        words = {"miles": "mile", "kilometres": "kilometre"}.get(words, words)
    return "%s %s" % (number, words)


def fmt_duration(seconds):
    minutes = int(round(seconds / 60.0))
    if minutes < 60:
        return "%d min" % max(1, minutes)
    return "%d h %02d min" % (minutes // 60, minutes % 60)


class Plan:
    """A drive: its line, the street names along it, and its turns."""

    def __init__(self, points, names=None, junctions=None, stops=(), name=""):
        self.points = list(points)
        self.names = list(names) if names else [""] * max(0, len(self.points) - 1)
        self.junctions = list(junctions) if junctions else None
        self.stops = list(stops)
        self.name = name
        self.dist = cumulative(self.points) if self.points else [0.0]
        self.turns = maneuvers(self.points, self.names, self.junctions, self.stops)

    @property
    def length(self):
        return self.dist[-1]

    def project(self, here, start=0, ahead_m=None, behind_m=60.0, heading=None):
        """(along metres, segment index, metres off the line) of the nearest point of the line to `here`,
        looking from `start` back behind_m and ahead ahead_m (all of it when None).

        A drive that covers every street passes some streets twice, once each way (into a dead end and out). With
        the car's heading known, the pass going the other way is held back, so the car is placed on the right one."""
        if len(self.points) < 2:
            return 0.0, 0, distance_m(here, self.points[0]) if self.points else 1e9
        dist = self.dist
        lo = start
        while lo > 0 and dist[start] - dist[lo] < behind_m:
            lo -= 1
        best = (0.0, 0, 1e18)
        for i in range(lo, len(self.points) - 1):
            if ahead_m is not None and dist[i] - dist[start] > ahead_m:
                break
            a, b = self.points[i], self.points[i + 1]
            # Cheap test first: well outside the box around the segment.
            if not (min(a[0], b[0]) - 0.004 < here[0] < max(a[0], b[0]) + 0.004 and
                    min(a[1], b[1]) - 0.005 < here[1] < max(a[1], b[1]) + 0.005):
                continue
            t, _q, d = _project(here, a, b)
            if heading is not None and d < best[2] and distance_m(a, b) > 3.0 and \
                    abs(turn_angle(heading, bearing(a, b))) > 100:
                d += WRONG_WAY_M
            if d < best[2]:
                best = (dist[i] + t * (dist[i + 1] - dist[i]), i, d)
        return best

    def spliced(self, detour, join_at):
        """A new plan: the detour (points, names, junctions) from where the car is, then this plan from
        `join_at` metres on."""
        points, names, junctions = detour
        rest = 0
        while rest < len(self.dist) - 1 and self.dist[rest] < join_at:
            rest += 1
        stops = [s - rest + len(points) for s in self.stops if s > rest]
        jn = None
        if self.junctions is not None or junctions is not None:
            jn = list(junctions or [None] * len(points)) + list((self.junctions or [None] * len(self.points))[rest:])
        return Plan(list(points) + self.points[rest:], list(names) + [""] + self.names[rest:], jn, stops, self.name)


class Navigator:
    """Follows the car along a plan. update() with each fix; the screen reads state(); say() gives what to speak."""

    def __init__(self, plan, imperial=False, clock=time.monotonic, reroute=None):
        self.plan = plan
        self.original = plan
        self.imperial = imperial
        self.clock = clock
        self.reroute = reroute        # (here, plan, along) -> new Plan or None; may run slowly
        self.along = 0.0
        self.seg = 0
        self.off = 0.0
        self.off_count = 0
        self.off_route = False
        self.arrived = False
        self.started = clock()
        self.speed = 0.0
        self.here = None
        self.heading = None
        self.rerouting = False
        self._spoken = set()
        self._queue = []
        self._announced_start = False
        self._last_fix = None

    # Where we are
    def update(self, lat, lon, speed=None, heading=None):
        here = (lat, lon)
        now = self.clock()
        if self._last_fix is not None and speed is None:
            t, p = self._last_fix
            if now > t:
                speed = distance_m(p, here) / (now - t)
        self._last_fix = (now, here)
        if isinstance(speed, (int, float)):
            self.speed = 0.7 * self.speed + 0.3 * float(speed)
        self.here, self.heading = here, heading
        plan = self.plan
        if not self._announced_start:
            self._announced_start = True
            first = plan.turns[1] if len(plan.turns) > 1 else None
            text = plan.turns[0].instruction() if plan.turns else ""
            if first is not None and first.kind not in ("arrive",):
                text += ", then in %s, %s" % (spoken_distance(first.at, self.imperial), first.short())
            self._queue.append(text)
        if self.arrived:
            return
        moving = heading if isinstance(heading, (int, float)) and self.speed >= 2.0 else None
        along, seg, off = plan.project(here, self.seg, ahead_m=600.0, heading=moving)
        if off > ON_ROUTE_M:
            # Maybe the car skipped a little of the plan, or came back to it further on. Not far: a drive over
            # every street comes back by the same streets later, and jumping there would skip all in between.
            far = plan.project(here, self.seg, ahead_m=SKIP_AHEAD_M, behind_m=0.0, heading=moving)
            if far[2] <= ON_ROUTE_M:
                along, seg, off = far
        self.off = off
        if off <= ON_ROUTE_M:
            if self.off_route:
                self._queue.append("Back on the plan")
            self.off_route, self.off_count = False, 0
            if along >= self.along - 30.0:
                self.along, self.seg = max(self.along, along), seg
        elif off > OFF_ROUTE_M:
            self.off_count += 1
            if self.off_count >= OFF_FIXES and not self.off_route:
                self.off_route = True
                self._queue.append("You have left the plan. " + ("Finding the way back."
                                                                  if self.reroute else "Head back to the line."))
                if self.reroute is not None:
                    self.rerouting = True
                    self.reroute(here, plan, self.along)
        if not self.off_route and plan.length - self.along <= ARRIVE_M:
            self.arrived = True
            self._queue.append("You have reached the end of the plan")
            return
        self._announce()

    def rerouted(self, plan):
        """The way back, found by the reroute call. None when there is none: keep pointing at the line."""
        self.rerouting = False
        if plan is None or not self.off_route:
            return
        self.plan = plan
        self.along, self.seg, self.off_count, self.off_route = 0.0, 0, 0, False
        self._spoken = set()
        nxt = self.next_turn()
        if nxt is not None:
            self._queue.append("New way back to the plan. In %s, %s" % (spoken_distance(nxt.at, self.imperial),
                                                                         nxt.short()))

    def next_turn(self, after=0):
        """The next maneuver ahead (after=1: the one after it)."""
        ahead = [m for m in self.plan.turns if m.kind != "depart" and m.at > self.along + 3.0]
        return ahead[after] if len(ahead) > after else None

    def _announce(self):
        m = self.next_turn()
        if m is None:
            return
        left = m.at - self.along
        speed = max(self.speed, 3.0)
        # Far: about 30 s ahead (at least 300 m); near: about 6 s ahead (at least 40 m). As a phone does.
        far, near = max(300.0, speed * 30.0), max(40.0, speed * 6.0)
        key = (m.index, m.kind)
        then = self.next_turn(1)
        soon_after = then is not None and then.at - m.at < max(80.0, speed * 8.0) and then.kind != "stop"
        if left <= near and (key, "now") not in self._spoken:
            self._spoken.update({(key, "now"), (key, "far")})
            text = m.instruction()
            if soon_after:
                text += ", then " + then.short()
            self._queue.append(text)
        elif near < left <= far and (key, "far") not in self._spoken and m.kind not in ("stop", "arrive"):
            self._spoken.add((key, "far"))
            self._queue.append("In %s, %s" % (spoken_distance(left, self.imperial), m.short()))

    def say(self):
        """Lines to speak since the last call."""
        out, self._queue = self._queue, []
        return out

    # What the screen shows
    def remaining(self):
        return max(0.0, self.plan.length - self.along)

    def eta_seconds(self):
        speed = self.speed if self.speed >= 2.0 else PLAN_SPEED
        return self.remaining() / speed

    def done_share(self):
        """How much of the plan is behind the car. A way back adds to what is left, so it lowers this a little."""
        return max(0.0, min(1.0, 1.0 - self.remaining() / (self.original.length or 1.0)))

    def back_to_line(self):
        """(bearing, metres) from the car to the nearest point of the plan line, for when it is off the plan."""
        if self.here is None:
            return None
        _, seg, off = self.plan.project(self.here, self.seg, ahead_m=None, behind_m=200.0)
        a, b = self.plan.points[seg], self.plan.points[min(seg + 1, len(self.plan.points) - 1)]
        _, q, d = _project(self.here, a, b)
        return bearing(self.here, q), d

    def state(self):
        m = self.next_turn()
        then = self.next_turn(1)
        out = {"arrived": self.arrived, "off_route": self.off_route, "rerouting": self.rerouting,
               "remaining": self.remaining(), "eta": self.eta_seconds(), "along": self.along,
               "length": self.plan.length, "done": self.done_share(), "next": m, "then": then,
               "to_next": (m.at - self.along) if m else None, "imperial": self.imperial, "plan": self.plan}
        if self.off_route:
            out["back"] = self.back_to_line()
        return out


def straight_plan(points, stops=None, name=""):
    """A plan drawn with no street map: straight lines between the stops."""
    return Plan(points, None, None, stops if stops is not None else list(range(1, len(points) - 1)), name)


def describe(plan, imperial=False, speed=PLAN_SPEED):
    """One line about a plan: how far, how long, how many turns."""
    turns = sum(1 for m in plan.turns if m.kind not in ("depart", "arrive", "stop", "continue"))
    return "%s  ·  about %s  ·  %d turn%s" % (fmt_distance(plan.length, imperial),
                                              fmt_duration(plan.length / speed), turns, "" if turns == 1 else "s")

