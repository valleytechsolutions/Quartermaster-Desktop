"""Plan a drive, then drive it with turn-by-turn directions.

Made for taking ground on WDGWars: tap one or more territory squares and the app plans one drive down every street
in them (a route-inspection tour on the streets of the map, roads.Coverage), from a start pin to an end pin, or back
to where it began. With no squares, a start and an end pin plan a sweep of every street along the way between them.
Stops tapped on the map plan the quickest drive through them instead.

"Start drive" saves the plan, starts the wardrive and gives spoken turn-by-turn directions on the Wardrive map,
where the plan's squares fill in as their streets are driven. Streets come from the offline map files (and from
the online street map where there is none and it is allowed), so a plan made at home drives with no signal.
Plans save as GeoJSON with their turns, and export as GPX for other apps.
"""

import json
import math
import re
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainterPath, QPen
from PySide6.QtWidgets import (QButtonGroup, QComboBox, QFrame, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem,
                               QScrollArea, QVBoxLayout, QWidget)

from . import pins, roads, theme, wars
from .core import distance_m
from .guidance import Plan, describe, fmt_distance, fmt_duration
from .roads import SQUARE, Area, square_box, square_corner, square_key
from .tilemap import TileMap
from .widgets import EmptyHint, Page, button, label, side_by_side

PLAN_COLOR = theme.PLAN
COVERED_M = 40.0
CELL_LAT, CELL_LON = 0.0004, 0.0016     # covered() grid cells: each wider than COVERED_M up to 77° north or south
WARDRIVE_SPEED = 25 / 3.6               # m/s: a steady wardriving pace through town, for the time a plan takes
SWEEPS = ((200, "Narrow sweep"), (400, "Medium sweep"), (800, "Wide sweep"))
FINISHES = (("start", "Finish back at the start"), ("end", "Finish at the end pin"), ("anywhere", "Finish anywhere"))
MODES = (("squares", "Squares", "Tap squares: every street in them is driven"),
         ("start", "Start", "Tap where the drive starts"),
         ("end", "End", "Tap where the drive ends"),
         ("stops", "Stops", "Tap stops: the quickest way through them"))


# Files
def plans_dir(root):
    path = Path(root) / "plans"
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def safe_name(name):
    return re.sub(r"[^A-Za-z0-9 _.-]", "", name).strip()[:60] or time.strftime("Plan %Y-%m-%d %H%M")


def save_plan(root, name, points, plan=None, extra=None):
    """A GeoJSON LineString, which other map apps open too. The street names, junctions and stops ride along in
    its properties, so the turns come back the same when it is opened again."""
    path = plans_dir(root) / (safe_name(name) + ".geojson")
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
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def load_plan(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return [(lat, lon) for lon, lat in data["geometry"]["coordinates"]]


def load_plan_full(path):
    """{"points", "plan" (guidance.Plan), "props", "squares" [(row, col)]} of a saved plan."""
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
    squares = []
    for corner in props.get("squares") or ():
        try:
            squares.append(square_key(float(corner[0]) + SQUARE / 2, float(corner[1]) + SQUARE / 2))
        except (TypeError, ValueError, IndexError):
            continue
    return {"points": points, "props": props, "squares": squares,
            "plan": Plan(points, names, junctions, stop_index, props.get("name") or Path(path).stem)}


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


class Progress:
    """How much of a plan's streets is driven, as a whole and square by square, fed the drive's route as it grows.

    The plan is cut into points every 20 m, once each place (a street driven twice by the plan counts once); a
    point is done when the route passes within COVERED_M. Each new route point only looks at the plan points near
    it, so this stays cheap however long the drive. What was driven stays done when a wardrive is stopped and
    another started on the same plan."""

    def __init__(self, points, squares=(), size=SQUARE):
        self.size = size
        self.squares = list(squares)
        keys = set(self.squares)
        seen, self.samples, self.square_of = set(), [], []
        for p in densify(points):
            k = (round(p[0] / 0.00012), round(p[1] / 0.00016))    # about 13 m: the same place, passed again
            if k in seen:
                continue
            seen.add(k)
            sq = square_key(p[0], p[1], size)
            if keys and sq not in keys:
                sq = None           # the way to and between the squares: not what the squares need
            self.samples.append(p)
            self.square_of.append(sq)
        self.grid = {}
        for i, p in enumerate(self.samples):
            self.grid.setdefault((int(p[0] // CELL_LAT), int(p[1] // CELL_LON)), []).append(i)
        self.done = set()
        self.total = {}
        for sq in self.square_of:
            self.total[sq] = self.total.get(sq, 0) + 1
        self.got = {sq: 0 for sq in self.total}
        self._route = None
        self._fed = 0

    def feed(self, route):
        if route is not self._route or len(route) < self._fed:
            self._route, self._fed = route, 0
        if self._fed:
            self._fed -= 1        # the last point may have moved on since
        for r in route[self._fed:]:
            gy, gx = int(r[0] // CELL_LAT), int(r[1] // CELL_LON)
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    for i in self.grid.get((gy + dy, gx + dx), ()):
                        if i not in self.done and distance_m(self.samples[i], r[:2]) < COVERED_M:
                            self.done.add(i)
                            self.got[self.square_of[i]] += 1
        self._fed = len(route)

    def share(self):
        """Share of what the plan is for that is driven: the squares' streets when it has squares, else all of it."""
        if self.squares:
            total = sum(n for sq, n in self.total.items() if sq is not None)
            return sum(n for sq, n in self.got.items() if sq is not None) / total if total else 0.0
        return len(self.done) / len(self.samples) if self.samples else 0.0

    def by_square(self):
        """{square: share driven} of each square the plan sweeps."""
        return {sq: self.got.get(sq, 0) / self.total[sq] if self.total.get(sq) else 1.0 for sq in self.squares}


def length_km(points):
    return sum(distance_m(a, b) for a, b in zip(points, points[1:])) / 1000.0


def square_overlays(squares, progress=None, picked=(), wars_layer=None):
    """TileMap.squares entries for a plan's squares: each edged in the plan's colour, filled as it is driven,
    labelled with its share done (or its holder, while planning)."""
    out = []
    mine = wars_layer.me.get("team") if wars_layer is not None else None
    for key in squares:
        s, w, n, e = square_box(key)
        label_text = ""
        color = theme.PLAN
        fill = 45
        if progress is not None:
            share = progress.get(key, 0.0)
            label_text = "%d%%" % int(share * 100)
            color = theme.GREEN if share >= 0.95 else theme.PLAN
            fill = 25 + int(70 * share)
        elif wars_layer is not None:
            held = wars_layer.tile_at((s + n) / 2, (w + e) / 2)
            team = (held or {}).get("team") or ""
            if team:
                label_text = "Yours" if mine and team == mine else team
        out.append({"box": (s, w, n, e), "color": color, "fill": fill, "width": 3.0 if key in picked else 2.2,
                    "label": label_text})
    return out


# Planning, away from the window
def run_job(job, net, progress=None):
    """Plans one drive. job: {"kind": "cover", "squares", "start", "end", "finish", "sweep"} or
    {"kind": "route", "stops"}. Returns {"ok", "why", "points", "names", "junctions", "stops", "facts"}."""
    if job["kind"] == "cover":
        corridor = None
        if not job["squares"] and job.get("start") and job.get("end"):
            corridor = (job["start"], job["end"], float(job.get("sweep") or 400))
        area = Area(job["squares"], corridor)
        points, names, junctions, facts = net.cover(area, job.get("start"), job.get("end"), job.get("finish", "start"),
                                                    progress=progress)
        if points is None:
            return {"ok": False, "why": facts}
        return {"ok": True, "points": points, "names": names, "junctions": junctions, "stops": [], "facts": facts}
    stops = job["stops"]
    points, names, junctions, index, straight = [stops[0]], [], [None], [], 0
    for a, b in zip(stops, stops[1:]):
        leg = None
        try:
            leg = net.route(a, b)
        except Exception:
            leg = None
        if leg is None or len(leg[0]) < 2:
            leg = ([a, b], [""], [None, None])
            straight += 1
        lp, ln, lj = leg
        if distance_m(points[-1], lp[0]) > 1.0:
            names.append("")
            points.append(lp[0])
            junctions.append(lj[0])
        names += list(ln)
        points += list(lp[1:])
        junctions += list(lj[1:])
        index.append(len(points) - 1)
    return {"ok": True, "points": points, "names": names, "junctions": junctions, "stops": index[:-1],
            "facts": {"straight": straight, "legs": len(stops) - 1}}


class Planner(QObject):
    """Plans in a thread of its own, newest request first: tapping another square while one plan is being made
    starts again with the newer choice instead of waiting for the old one."""

    done = Signal(int, object)        # request number, run_job's answer
    step = Signal(int, str)           # request number, what it is doing

    def __init__(self, net=None, parent=None):
        super().__init__(parent)
        self.net = net
        self._lock = threading.Lock()
        self._wake = threading.Condition(self._lock)
        self._job = None
        self.number = 0
        self._thread = None

    def ask(self, job):
        with self._lock:
            self.number += 1
            self._job = (self.number, job)
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, daemon=True, name="planner")
                self._thread.start()
            self._wake.notify()
            return self.number

    def _run(self):
        while True:
            with self._lock:
                while self._job is None:
                    self._wake.wait()
                number, job = self._job
                self._job = None
            net = self.net or roads.network()

            def progress(done, total, number=number):
                if total > 8 and done % 4 == 0:
                    self.step.emit(number, "Reading the streets: %d of %d map pieces" % (done, total))

            try:
                answer = run_job(job, net, progress)
            except Exception as exc:   # never take the window down with it
                answer = {"ok": False, "why": "The plan could not be made (%s)." % exc}
            self.done.emit(number, answer)


class PlanMap(TileMap):
    """The planning map: the squares picked, the drive, and its start, end and stops."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.start_pin = None
        self.end_pin = None
        self.stops = []
        self.grid = False           # the WDGWars square grid, while squares are being picked

    def _draw_overlays(self, p):
        if self.grid and self.zoom >= 11:
            self._draw_grid(p)
        super()._draw_overlays(p)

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
        self.stops = []
        self.result = None          # the planned drive: run_job's answer, plus "plan" (guidance.Plan)
        self.points = []            # its line
        self._asked = 0
        self.pending = False        # a plan is asked for and not back yet
        self._listed = None
        self._centered = False
        self._pins_seen = 0
        self.planner = Planner(parent=self)
        self.planner.done.connect(self._planned)
        self.planner.step.connect(self._step)
        self._soon = QTimer(self)    # a plan follows a moment after the last tap, not after every tap
        self._soon.setSingleShot(True)
        self._soon.setInterval(650)
        self._soon.timeout.connect(self._plan)

        root = QHBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(12)
        self.root = root

        # The panel: the plan made, how it ends, and the plans kept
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
        sl = QVBoxLayout(body)
        sl.setContentsMargins(14, 12, 14, 12)
        sl.setSpacing(8)
        self.side = side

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
        self.b_go = button("▶  Start drive", "primary", self._start_drive)
        self.b_go.setToolTip("Save the plan, start the wardrive and give turn-by-turn directions on the Wardrive map")
        self.b_go.setMinimumHeight(40)
        self.b_go.setEnabled(False)
        sl.addWidget(self.b_go)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.b_save = button("Save", None, self._save)
        self.b_gpx = button("GPX", None, self._gpx)
        self.b_gpx.setToolTip("Export the drive and its turns as GPX for other apps")
        for b in (self.b_save, self.b_gpx):
            b.setEnabled(False)
            row.addWidget(b)
        sl.addLayout(row)
        self.name = QLineEdit()
        self.name.setPlaceholderText("Name this plan")
        sl.addWidget(self.name)

        sl.addSpacing(4)
        sl.addWidget(label("HOW IT GOES", "section", 9))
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
        sl.addWidget(self.sweep)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(button("Undo", None, self._undo))
        row.addWidget(button("Clear", None, self._clear))
        sl.addLayout(row)

        sl.addSpacing(4)
        sl.addWidget(label("YOUR PLANS", "section", 9))
        self.list = QListWidget()
        self.list.setMinimumHeight(110)
        self.list_hint = EmptyHint(self.list, "No plans yet. Plan a drive and press Save or Start drive.")
        self.list.itemClicked.connect(self._open)
        sl.addWidget(self.list)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.b_use = button("Show on Wardrive", None, self._use)
        self.b_use.setToolTip("Show this plan on the Wardrive map without directions")
        row.addWidget(self.b_use)
        row.addWidget(button("Delete", "danger", self._delete))
        sl.addLayout(row)
        sl.addStretch(1)
        root.addWidget(side)

        # The map, with what a tap does on top
        self.map = PlanMap()
        self.map.follow(False)
        self.map.clicked.connect(self._tap)
        self.map.grid = True
        tools = QVBoxLayout(self.map)
        tools.setContentsMargins(8, 8, 8, 8)
        tools.setSpacing(6)
        bar = QHBoxLayout()
        bar.setSpacing(5)
        self.modes = {}
        group = QButtonGroup(self)
        group.setExclusive(True)
        for key, text, tip in MODES:
            b = button(text, "mapTool", lambda _=False, k=key: self.set_mode(k), checkable=True)
            b.setToolTip(tip)
            group.addButton(b)
            self.modes[key] = b
            bar.addWidget(b)
        self.modes["squares"].setChecked(True)
        bar.addSpacing(6)
        self.b_wars = button("Wars", "mapTool", self._wars_toggle, checkable=True)
        self.b_wars.setToolTip("WDGWars: who holds each square, and the White Rabbit targets")
        bar.addWidget(self.b_wars)
        bar.addStretch(1)
        tools.addLayout(bar)
        self.hint = label(MODES[0][2], None, 8.5)
        self.hint.setWordWrap(True)
        tools.addWidget(self.hint, 0, Qt.AlignmentFlag.AlignLeft)
        self.wars_note = label("", None, 8.5)
        self.wars_note.setWordWrap(True)
        self.wars_note.hide()
        tools.addWidget(self.wars_note, 0, Qt.AlignmentFlag.AlignLeft)
        tools.addStretch(1)
        self.wars = wars.for_controller(ctl)
        self.map.wars = self.wars
        self.pins = pins.for_controller(ctl)       # spots pinned on the Wardrive map
        self.map.pins = self.pins.items
        self.map.show_wars = bool(ctl.prefs.get("wars_layer"))
        self.b_wars.setChecked(self.map.show_wars)
        self.wars.changed.connect(self._wars_changed)
        root.addWidget(self.map, 1)
        self._glass()
        self._describe()

    def set_shape(self, shape):
        """Portrait: the map on top and the panel under it."""
        super().set_shape(shape)
        side_by_side(self.root, self.side, shape, 300, 330)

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
        self.hint.setText(dict((k, tip) for k, _t, tip in MODES)[mode])
        self.map.grid = mode == "squares"
        self.map.update()

    def _tap(self, lat, lon):
        if self.mode == "squares":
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
        elif self.mode == "start":
            self.start = (lat, lon)
            self.stops = []
            if self.end is None:
                self.set_mode("end")
        elif self.mode == "end":
            self.end = (lat, lon)
            self.stops = []
            if self.finish.currentData() != "end":
                self.finish.setCurrentIndex(1)     # an end pin means finishing there
        else:
            self.stops.append((lat, lon))
        self._changed()

    def _undo(self):
        if self.mode == "stops" and self.stops:
            self.stops.pop()
        elif self.mode == "end" and self.end is not None:
            self.end = None
        elif self.mode == "start" and self.start is not None:
            self.start = None
        elif self.squares:
            self.squares.pop()
        elif self.stops:
            self.stops.pop()
        self._changed()

    def _clear(self):
        self.squares, self.stops, self.start, self.end = [], [], None, None
        self.name.clear()
        self._changed()

    def _finish_changed(self):
        self.ctl.prefs.set("plan_finish", self.finish.currentData())
        self._changed()

    def _sweep_changed(self):
        self.ctl.prefs.set("plan_sweep", int(self.sweep.currentData()))
        self._changed()

    def _job(self):
        if self.mode == "stops" or (self.stops and not self.squares):
            stops = ([self.start] if self.start else []) + self.stops + ([self.end] if self.end else [])
            return {"kind": "route", "stops": stops} if len(stops) >= 2 else None
        if self.squares or (self.start and self.end):
            finish = self.finish.currentData()
            if finish == "end" and self.end is None:
                finish = "start"
            start = self.start
            if start is None:
                fix = self.ctl.gps_fix()
                if fix.get("valid"):
                    start = (fix["latitude"], fix["longitude"])
            return {"kind": "cover", "squares": list(self.squares), "start": start, "end": self.end,
                    "finish": finish, "sweep": int(self.sweep.currentData())}
        return None

    def _changed(self):
        """Something picked changed: show it, and plan again in a moment."""
        self.map.start_pin, self.map.end_pin, self.map.stops = self.start, self.end, list(self.stops)
        self.map.squares = square_overlays(self.squares, None, self.squares[-1:],
                                           self.wars if self.map.show_wars else None)
        self.sweep.setVisible(not self.squares and self.start is not None and self.end is not None)
        self._describe()
        self.map.update()
        if self._job() is None:
            self._soon.stop()
            self._asked = self.planner.number + 1      # whatever is being planned now is no longer wanted
            self.pending = False
            self.status.hide()
            self._set_result(None)
            return
        self.pending = True
        for b in (self.b_go, self.b_save, self.b_gpx):
            b.setEnabled(False)          # the drive shown is for the old choice until the new one is planned
        self._busy("Planning…")
        self._soon.start()

    def _describe(self):
        bits = []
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
        if not answer.get("ok"):
            self._set_result(None)
            self.status.setText(answer.get("why") or "No plan")
            self.status.setStyleSheet("color: %s;" % theme.AMBER)
            self.status.show()
            return
        self.status.hide()
        answer["plan"] = Plan(answer["points"], answer["names"], answer["junctions"], answer["stops"],
                              self.name.text())
        answer["kind"] = "cover" if "street_m" in answer["facts"] else "route"
        self._set_result(answer)
        if not self.map.rect().contains(self.map.to_screen(*answer["points"][0]).toPoint()):
            self.map.fit(answer["points"])

    def _set_result(self, answer):
        self.result = answer
        self.points = list(answer["points"]) if answer else []
        on = answer is not None
        for b in (self.b_go, self.b_save, self.b_gpx):
            b.setEnabled(on)
        self.map.overlays = [(self.points, theme.PLAN, False, [], True)] if on else []
        self.map.update()
        if not on:
            self.headline.setText("Nothing planned yet")
            self.facts.setText("Tap one or more squares on the map. Every street in them is planned into one drive, "
                               "to take the whole square." if self.mode == "squares" else
                               "Set a start and an end pin to sweep every street between them, or tap stops.")
            return
        miles = self._miles()
        plan = answer["plan"]
        self.headline.setText("%s  ·  about %s" % (fmt_distance(plan.length, miles),
                                                   fmt_duration(plan.length / WARDRIVE_SPEED)))
        facts = answer["facts"]
        lines = []
        if answer["kind"] == "cover":
            street = facts["street_m"]
            lines.append("%d streets (%s) %s" % (facts["streets"], fmt_distance(street, miles),
                                                 "in %d square%s" % (len(self.squares), "" if len(self.squares) == 1
                                                                     else "s") if self.squares else
                                                 "between the pins"))
            again = max(0.0, plan.length - street)
            lines.append("%d%% of the driving goes over a street a second time, to link them up"
                         % round(100 * again / plan.length) if plan.length else "")
            if facts.get("missed"):
                lines.append("%d street%s cannot be reached by a legal drive and are left out" % (
                    facts["missed"], "" if facts["missed"] == 1 else "s"))
            if facts.get("failed_tiles"):
                lines.append("Some streets could not be read (no internet for the online map): plan again "
                             "later, or download this area in Settings > Offline maps.")
        elif facts.get("straight"):
            lines.append("%d of %d legs are straight lines: there is no street map there." % (
                facts["straight"], facts["legs"]))
        turns = describe(plan, miles).split("  ·  ")[-1]
        lines.append(turns)
        self.facts.setText("\n".join(t for t in lines if t))

    def _miles(self):
        from . import units
        return units.imperial(self.ctl.cfg, self.ctl.prefs)

    # Keeping and driving a plan
    def _default_name(self):
        if self.squares:
            what = "Sweep of %d square%s" % (len(self.squares), "" if len(self.squares) == 1 else "s")
        elif self.result and self.result["kind"] == "cover":
            what = "Sweep"
        else:
            what = "Drive"
        return "%s %s" % (what, time.strftime("%Y-%m-%d %H%M"))

    def _save(self, quiet=False):
        if self.result is None:
            return self._toast("Plan a drive first", theme.AMBER)
        name = self.name.text().strip() or self._default_name()
        extra = {"kind": self.result["kind"], "finish": self.finish.currentData(),
                 "squares": [list(square_corner(k)) for k in self.squares]}
        for key, pin in (("start", self.start), ("end", self.end)):
            if pin is not None:
                extra[key] = [pin[1], pin[0]]
        if self.stops:
            extra["stops"] = [[lon, lat] for lat, lon in self.stops]
        facts = self.result["facts"]
        if "street_m" in facts:
            extra.update(street_m=round(facts["street_m"]), streets=facts["streets"])
        path = save_plan(self.ctl.root, name, self.points, self.result["plan"], extra)
        self.name.setText(path.stem)
        self._listed = None
        self._fill()
        self._select(path)
        if not quiet:
            self._toast("Plan saved")
        return path

    def _select(self, path):
        for i in range(self.list.count()):
            if self.list.item(i).data(256) == str(path):
                self.list.setCurrentRow(i)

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

    def _paths(self):
        return sorted(plans_dir(self.ctl.root).glob("*.geojson"), key=lambda p: -p.stat().st_mtime)

    def _fill(self):
        try:
            paths = self._paths()
        except OSError:
            paths = []
        if paths == self._listed:
            return
        self._listed = paths
        current = self._current_path()
        self.list.clear()
        active = self.ctl.prefs.get("plan")
        for path in paths:
            item = QListWidgetItem(("● " if str(path) == active else "") + path.stem)
            item.setData(256, str(path))
            item.setToolTip("Shown on the Wardrive map" if str(path) == active else "Tap to open")
            self.list.addItem(item)
        if current:
            self._select(current)

    def _open(self, item):
        path = item.data(256)
        try:
            full = load_plan_full(path)
        except (OSError, ValueError, KeyError, TypeError):
            return self._toast("That plan could not be read", theme.RED)
        props = full["props"]
        self.squares = full["squares"]

        def pin(key):
            v = props.get(key)
            return (float(v[1]), float(v[0])) if isinstance(v, list) and len(v) == 2 else None
        self.start, self.end = pin("start"), pin("end")
        self.stops = [(lat, lon) for lon, lat in props.get("stops") or []]
        finish = props.get("finish")
        if finish in dict(FINISHES):
            self.finish.blockSignals(True)
            self.finish.setCurrentIndex([k for k, _ in FINISHES].index(finish))
            self.finish.blockSignals(False)
        self._soon.stop()
        self._asked = self.planner.number + 1
        self.pending = False
        self.map.start_pin, self.map.end_pin, self.map.stops = self.start, self.end, list(self.stops)
        self.map.squares = square_overlays(self.squares, None, (), self.wars if self.map.show_wars else None)
        self._describe()
        plan = full["plan"]
        facts = {"street_m": props["street_m"], "streets": props.get("streets", 0)} if "street_m" in props else {}
        self._set_result({"ok": True, "points": plan.points, "names": plan.names, "junctions": plan.junctions,
                          "stops": plan.stops, "facts": facts, "plan": plan,
                          "kind": props.get("kind") or ("cover" if facts else "route")})
        self.status.hide()
        self.name.setText(Path(path).stem)
        if plan.points:
            self.map.fit(plan.points)

    def _current_path(self):
        item = self.list.currentItem()
        return item.data(256) if item is not None else None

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
        Path(path).unlink(missing_ok=True)
        if self.ctl.prefs.get("plan") == path:
            self.ctl.prefs.set("plan", "")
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

    def _wars_changed(self):
        self.wars_note.setVisible(self.map.show_wars)
        self.wars_note.setText(self.wars.words())
        self._glass()
        if self.squares:
            self.map.squares = square_overlays(self.squares, None, self.squares[-1:],
                                               self.wars if self.map.show_wars else None)
        self.map.update()

    def refresh(self):
        self._fill()
        on = bool(self.ctl.prefs.get("wars_layer"))
        if on != self.map.show_wars:            # turned on or off on the Wardrive map
            self.map.show_wars = on
            self.b_wars.setChecked(on)
            self._wars_changed()
        if on:
            self.wars.poll(self.map.center, self.map.geo_bounds(), self.map.zoom)
        if self.map.pins is not self.pins.items or self._pins_seen != len(self.pins.items):
            self.map.pins = self.pins.items
            self._pins_seen = len(self.pins.items)
            self.map.update()
        fix = self.ctl.gps_fix()
        if fix.get("valid"):
            self.map.set_position(fix["latitude"], fix["longitude"], self.ctl.heading(), center=False)
            if not self._centered and not self.points and not self.squares:
                self._centered = True
                self.map.center = (fix["latitude"], fix["longitude"])
                self.map.zoom = 14


__all__ = ["PlanPage", "Planner", "Progress", "covered", "densify", "export_gpx", "load_plan", "load_plan_full",
           "run_job", "save_plan", "square_overlays"]
