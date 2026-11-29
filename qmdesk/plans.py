"""Plan a drive, then drive it with turn-by-turn directions.

Two ways to plan: tap stops on the map and the drive follows the streets between them, or pick an area and the app
plans a drive down every street in it. Streets and their names come from the offline map files, so planning works
with no signal; with no map file for the place, stops join in straight lines. The plan shows its directions as a
list, saves as GeoJSON (and GPX for other apps), and "Drive it" starts guidance on the Wardrive map.
"""

import json
import re
import threading
import time
import xml.etree.ElementTree as ET
from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPen
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QFileDialog, QHBoxLayout, QLineEdit, QListWidget,
                               QListWidgetItem, QStackedWidget, QTabWidget, QVBoxLayout, QWidget)

from . import theme
from .core import distance_m
from .guidance import Plan, describe, fmt_distance
from .navview import turn_pixmap
from .tilemap import TileMap
from .widgets import Page, button, card, label

PLAN_COLOR = "#c38bff"
DONE_COLOR = "#5b5470"
COVERED_M = 40.0
AREAS_M = (400.0, 800.0, 1600.0, 3200.0)


def plans_dir(root):
    path = Path(root) / "plans"
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def safe_name(name):
    return re.sub(r"[^A-Za-z0-9 _.-]", "", name).strip()[:60] or time.strftime("Plan %Y-%m-%d %H%M")


def save_plan(root, name, points, plan=None, stops=None, extra=None):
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
        props.update(version=2, names=runs, stop_index=plan.stops)
        if plan.junctions is not None:
            props["junctions"] = [i for i, j in enumerate(plan.junctions) if j]
            props["loose"] = [i for i, j in enumerate(plan.junctions) if j is None]
    if stops:
        props["stops"] = [[lon, lat] for lat, lon in stops]
    props.update(extra or {})
    data = {"type": "Feature", "properties": props,
            "geometry": {"type": "LineString", "coordinates": [[lon, lat] for lat, lon in points]}}
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def load_plan(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return [(lat, lon) for lon, lat in data["geometry"]["coordinates"]]


def load_plan_full(path):
    """{"points", "plan" (guidance.Plan), "stops", "props"} of a saved plan."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    points = [(lat, lon) for lon, lat in data["geometry"]["coordinates"]]
    props = data.get("properties") or {}
    names = None
    if props.get("names"):
        names = [""] * max(0, len(points) - 1)
        runs = props["names"] + [[len(names), None]]
        for (start, name), (end, _) in zip(runs, runs[1:]):
            for i in range(max(0, start), min(end, len(names))):
                names[i] = name
    junctions = None
    if "junctions" in props:
        marked, loose = set(props["junctions"]), set(props.get("loose") or ())
        junctions = [None if i in loose else i in marked for i in range(len(points))]
    stops = [(lat, lon) for lon, lat in props.get("stops") or []]
    if "stop_index" in props:
        stop_index = [i for i in props["stop_index"] if 0 < i < len(points)]
    else:   # a plan from the first version: every point is a stop
        stop_index = list(range(1, len(points) - 1))
        stops = stops or list(points)
    return {"points": points, "stops": stops, "props": props,
            "plan": Plan(points, names, junctions, stop_index, props.get("name") or Path(path).stem)}


def export_gpx(path, name, points, plan=None):
    """The drive as a GPX track, and its turns as a route with each direction, for phones and other apps."""
    esc = lambda t: t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
    route = ""
    if plan is not None and plan.turns:
        route = "<rte><name>%s</name>%s</rte>" % (esc(name), "".join(
            '<rtept lat="%.7f" lon="%.7f"><name>%s</name></rtept>' % (m.lat, m.lon, esc(m.instruction()))
            for m in plan.turns))
    else:
        route = "<rte><name>%s</name>%s</rte>" % (esc(name), "".join(
            '<rtept lat="%.7f" lon="%.7f"/>' % (lat, lon) for lat, lon in points))
    track = "<trk><name>%s</name><trkseg>%s</trkseg></trk>" % (esc(name), "".join(
        '<trkpt lat="%.7f" lon="%.7f"/>' % (lat, lon) for lat, lon in points))
    Path(path).write_text('<?xml version="1.0" encoding="UTF-8"?>\n<gpx version="1.1" creator="Quartermaster Desktop" '
                          'xmlns="http://www.topografix.com/GPX/1/1">%s%s</gpx>\n' % (route, track), encoding="utf-8")


def import_gpx(path):
    """(stops, line) from a GPX or KML file made by another app: its route or waypoints as stops to plan along the
    streets, or its track as a line to drive as it is. Either may be empty."""
    root = ET.parse(str(path)).getroot()
    tag = lambda e: e.tag.rsplit("}", 1)[-1]
    rte, trk, wpt, kml = [], [], [], []
    for e in root.iter():
        t = tag(e)
        if t in ("rtept", "trkpt", "wpt"):
            try:
                p = (float(e.get("lat")), float(e.get("lon")))
            except (TypeError, ValueError):
                continue
            {"rtept": rte, "trkpt": trk, "wpt": wpt}[t].append(p)
        elif t == "coordinates" and e.text:
            for chunk in e.text.split():
                parts = chunk.split(",")
                try:
                    kml.append((float(parts[1]), float(parts[0])))
                except (IndexError, ValueError):
                    continue
    if trk or len(kml) > 30:
        return rte or wpt, trk or kml
    return rte or wpt or kml, []


def densify(points, step=20.0):
    """Points every `step` metres along the plan, to measure how much of it was driven."""
    out = []
    for a, b in zip(points, points[1:]):
        n = max(1, int(distance_m(a, b) // step))
        out += [(a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n) for i in range(n)]
    return out + points[-1:]


def covered(plan, route):
    """Share of the plan driven: its points that have a route point within COVERED_M."""
    if len(plan) < 2 or not route:
        return 0.0
    dense = densify(plan)
    cells = {}
    for r in route:
        cells.setdefault((int(r[0] / 0.0005), int(r[1] / 0.0005)), []).append(r)
    near = 0
    for p in dense:
        cy, cx = int(p[0] / 0.0005), int(p[1] / 0.0005)
        if any(distance_m(p, r[:2]) < COVERED_M for dy in (-1, 0, 1) for dx in (-1, 0, 1)
               for r in cells.get((cy + dy, cx + dx), ())):
            near += 1
    return near / len(dense)


def length_km(points):
    return sum(distance_m(a, b) for a, b in zip(points, points[1:])) / 1000.0


def network():
    """The street network every page shares, read from the offline map files."""
    global _network
    if _network is None:
        from .roads import RoadNetwork
        from .tilemap import renderer
        _network = RoadNetwork(renderer().library)
    elif _network.library is not _library():
        from .roads import RoadNetwork
        _network = RoadNetwork(_library())
    return _network


def _library():
    from .tilemap import renderer
    return renderer().library


_network = None


class PlanMap(TileMap):
    """The planning map: click to add a stop, drag a stop to move it, right-click a stop to take it away, click the
    line between two stops to add one there."""

    stop_added = Signal(float, float, int)      # lat, lon, where in the stop list (-1: at the end)
    stop_moved = Signal(int, float, float)
    stop_removed = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.stops = []
        self.line = []
        self.area = None              # (lat, lon, metres) being planned
        self.highlight = None         # (lat, lon) of a picked direction
        self.allow_stops = True
        self._grab = None

    def _hit_stop(self, pos):
        for i in range(len(self.stops) - 1, -1, -1):
            pt = self.to_screen(*self.stops[i])
            if (pt.x() - pos.x()) ** 2 + (pt.y() - pos.y()) ** 2 <= 14 ** 2:
                return i
        return None

    def _hit_leg(self, pos):
        """Which stop a click on the line would come before, or None."""
        if len(self.stops) < 2 or len(self.line) < 2:
            return None
        best = None
        for i, (a, b) in enumerate(zip(self.line, self.line[1:])):
            pa, pb = self.to_screen(*a), self.to_screen(*b)
            dx, dy = pb.x() - pa.x(), pb.y() - pa.y()
            d2 = dx * dx + dy * dy
            t = 0.0 if d2 == 0 else max(0.0, min(1.0, ((pos.x() - pa.x()) * dx + (pos.y() - pa.y()) * dy) / d2))
            qx, qy = pa.x() + dx * t, pa.y() + dy * t
            d = ((pos.x() - qx) ** 2 + (pos.y() - qy) ** 2) ** 0.5
            if d <= 9 and (best is None or d < best[0]):
                best = (d, i)
        if best is None:
            return None
        # The stop after that piece of line: the first stop further along the line.
        at = best[1]
        for n, stop in enumerate(self.stops[1:], 1):
            idx = min(range(len(self.line)), key=lambda k: distance_m(self.line[k], stop))
            if idx > at:
                return n
        return len(self.stops) - 1

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.RightButton and self.allow_stops:
            i = self._hit_stop(event.position())
            if i is not None:
                self.stop_removed.emit(i)
            return
        if event.button() == Qt.MouseButton.LeftButton and self.allow_stops:
            i = self._hit_stop(event.position())
            if i is not None:
                self._grab = (i, False)
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._grab is not None:
            i, _ = self._grab
            self.stops[i] = self.to_latlon(event.position())
            self._grab = (i, True)
            self.update()
            return
        super().mouseMoveEvent(event)
        if self._drag is None:
            near = self.allow_stops and self._hit_stop(event.position()) is not None
            self.setCursor(Qt.CursorShape.OpenHandCursor if near else Qt.CursorShape.CrossCursor)

    def mouseReleaseEvent(self, event):
        if self._grab is not None:
            i, moved = self._grab
            self._grab = None
            if moved:
                self.stop_moved.emit(i, *self.stops[i])
            return
        if self._drag is not None and not self._drag[2] and self.allow_stops:
            self._drag = None
            lat, lon = self.to_latlon(event.position())
            at = self._hit_leg(event.position())
            self.stop_added.emit(lat, lon, -1 if at is None else at)
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        from PySide6.QtGui import QPainter
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.area is not None:
            lat, lon, metres = self.area
            r = metres / self.metres_per_px(lat)
            p.setPen(QPen(QColor(PLAN_COLOR), 2, Qt.PenStyle.DashLine))
            p.setBrush(theme.qcolor(PLAN_COLOR, 30))
            p.drawEllipse(self.to_screen(lat, lon), r, r)
        if self.highlight is not None:
            pt = self.to_screen(*self.highlight)
            p.setPen(QPen(QColor(theme.GOLD), 3))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(pt, 13, 13)
        p.setFont(theme.ui_font(8.5))
        for n, stop in enumerate(self.stops):
            pt = self.to_screen(*stop)
            last = n == len(self.stops) - 1 and n > 0
            color = theme.GREEN if n == 0 else (theme.RED if last else PLAN_COLOR)
            p.setPen(QPen(QColor(0, 0, 0, 220), 2))
            p.setBrush(QColor(color))
            p.drawEllipse(pt, 10, 10)
            p.setPen(QColor("#0b0d12"))
            text = "S" if n == 0 else ("F" if last else str(n))
            p.drawText(pt.x() - 10, pt.y() - 10, 20, 20, Qt.AlignmentFlag.AlignCenter, text)
        p.end()


class PlanPage(Page):
    title = "Plan a drive"
    routed = Signal(int, object)        # generation, result: from the routing thread

    def __init__(self, ctl, parent=None):
        super().__init__(ctl, parent)
        self.stops = []                  # [(lat, lon)] picked on the map
        self.legs = {}                   # (stop a, stop b) -> (points, names, junctions) or None for straight
        self.line_plan = None            # a drive that is a line, not stops: an area plan or an imported track
        self.plan = None                 # guidance.Plan of what is on the map
        self.area_center = None
        self.area_m = AREAS_M[1]
        self._gen = 0
        self._thread = None
        self._streets = None             # whether the last plan followed streets
        self.routed.connect(self._routed)

        root = QHBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(12)
        side, sl = card(margins=(12, 10, 12, 12))
        side.setFixedWidth(330)
        tabs = QTabWidget()
        tabs.setDocumentMode(True)
        sl.addWidget(tabs, 1)
        root.addWidget(side)

        # Plan tab
        plan_tab = QWidget()
        pl = QVBoxLayout(plan_tab)
        pl.setContentsMargins(0, 10, 0, 0)
        pl.setSpacing(8)
        modes = QHBoxLayout()
        modes.setSpacing(6)
        self.b_stops = button("Stops", "filter", lambda: self._mode(0), checkable=True)
        self.b_area = button("Cover an area", "filter", lambda: self._mode(1), checkable=True)
        group = QButtonGroup(self)
        for b in (self.b_stops, self.b_area):
            group.addButton(b)
            modes.addWidget(b, 1)
        self.b_stops.setChecked(True)
        pl.addLayout(modes)
        self.modes = QStackedWidget()
        # Stops
        stops_box = QWidget()
        st = QVBoxLayout(stops_box)
        st.setContentsMargins(0, 0, 0, 0)
        st.setSpacing(6)
        st.addWidget(label("Tap the map to add stops. The drive follows the streets between them. Drag a stop to "
                           "move it, right-click to remove it, tap the line to add a stop in between.",
                           "help", 9, wrap=True))
        checks = QHBoxLayout()
        self.c_streets = QCheckBox("Follow streets")
        self.c_streets.setChecked(True)
        self.c_streets.toggled.connect(lambda _: self._changed())
        self.c_round = QCheckBox("Round trip")
        self.c_round.toggled.connect(lambda _: self._changed())
        checks.addWidget(self.c_streets)
        checks.addWidget(self.c_round)
        checks.addStretch(1)
        st.addLayout(checks)
        row = QHBoxLayout()
        row.addWidget(button("Undo", None, self._undo))
        row.addWidget(button("Reverse", None, self._reverse))
        row.addWidget(button("Clear", None, self._clear))
        st.addLayout(row)
        self.modes.addWidget(stops_box)
        # Area
        area_box = QWidget()
        ar = QVBoxLayout(area_box)
        ar.setContentsMargins(0, 0, 0, 0)
        ar.setSpacing(6)
        ar.addWidget(label("Tap the middle of the area, pick its size, and the app plans one drive down every "
                           "street in it, from where you are.", "help", 9, wrap=True))
        sizes = QHBoxLayout()
        sizes.setSpacing(4)
        self.size_buttons = []
        sgroup = QButtonGroup(self)
        for metres in AREAS_M:
            b = button("", "filter", lambda _=False, m=metres: self._area_size(m), checkable=True)
            b.setChecked(metres == self.area_m)
            b.setProperty("metres", metres)
            sgroup.addButton(b)
            self.size_buttons.append(b)
            sizes.addWidget(b, 1)
        ar.addLayout(sizes)
        row = QHBoxLayout()
        self.b_cover = button("Plan every street", "primary", self._cover)
        row.addWidget(self.b_cover, 1)
        row.addWidget(button("Clear", None, self._clear))
        ar.addLayout(row)
        self.modes.addWidget(area_box)
        pl.addWidget(self.modes)

        self.summary = label("", None, 11.5)
        self.summary.setStyleSheet("font-weight: 600;")
        pl.addWidget(self.summary)
        self.notice = label("", "help", 9, wrap=True)
        self.notice.setStyleSheet("color: %s;" % theme.AMBER)
        self.notice.hide()
        pl.addWidget(self.notice)
        pl.addWidget(label("DIRECTIONS", "section", 9))
        self.directions = QListWidget()
        self.directions.setIconSize(QSize(22, 22))
        self.directions.itemClicked.connect(self._show_turn)
        pl.addWidget(self.directions, 1)
        self.name = QLineEdit()
        self.name.setPlaceholderText("Name this plan")
        pl.addWidget(self.name)
        row = QHBoxLayout()
        row.addWidget(button("Save", None, self._save))
        self.b_drive = button("Drive it  ▶", "primary", self._drive)
        self.b_drive.setToolTip("Turn-by-turn directions on the Wardrive map")
        row.addWidget(self.b_drive, 1)
        pl.addLayout(row)
        tabs.addTab(plan_tab, "Plan")

        # Saved tab
        saved = QWidget()
        sv = QVBoxLayout(saved)
        sv.setContentsMargins(0, 10, 0, 0)
        sv.setSpacing(8)
        sv.addWidget(label("Tap a plan to open it. ● marks the one shown on the Wardrive map.", "help", 9, wrap=True))
        self.list = QListWidget()
        self.list.itemClicked.connect(self._open)
        sv.addWidget(self.list, 1)
        row = QHBoxLayout()
        row.addWidget(button("Import GPX/KML", None, self._import))
        row.addWidget(button("Export GPX", None, self._gpx))
        sv.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(button("Show on Wardrive", None, self._use))
        row.addWidget(button("Delete", "danger", self._delete))
        sv.addLayout(row)
        tabs.addTab(saved, "Saved")
        self.tabs = tabs

        body = QVBoxLayout()
        self.map = PlanMap()
        self.map.follow(False)
        self.map.stop_added.connect(self._add_at)
        self.map.stop_moved.connect(self._moved)
        self.map.stop_removed.connect(self._removed)
        self.map.clicked.connect(self._area_click)
        body.addWidget(self.map)
        tools = QHBoxLayout(self.map)
        tools.setContentsMargins(10, 10, 10, 10)
        col = QVBoxLayout()
        col.addStretch(1)
        zoom = QHBoxLayout()
        zoom.addStretch(1)
        zoom.addWidget(button("Me", None, self._center_me))
        zoom.addWidget(button("−", None, lambda: self.map.zoom_by(-1)))
        zoom.addWidget(button("+", None, lambda: self.map.zoom_by(1)))
        col.addLayout(zoom)
        col.addSpacing(16)
        tools.addLayout(col)
        root.addLayout(body, 1)
        self._listed = None
        self._centered = False
        self._sizes()
        self._show()

    def actions(self):
        return []

    # Modes
    def _mode(self, i):
        self.modes.setCurrentIndex(i)
        self.b_stops.setChecked(i == 0)
        self.b_area.setChecked(i == 1)
        self.map.allow_stops = i == 0
        if i == 1 and self.area_center is None:
            self.area_center = self.map.center
        self.map.area = (self.area_center[0], self.area_center[1], self.area_m) if i == 1 else None
        self.map.update()

    def _sizes(self):
        imperial = self.ctl.imperial()
        for b in self.size_buttons:
            b.setText(fmt_distance(b.property("metres"), imperial).replace(".0 ", " "))

    def _area_size(self, metres):
        self.area_m = metres
        self._mode(1)

    def _area_click(self, lat, lon):
        if self.modes.currentIndex() != 1:
            return
        self.area_center = (lat, lon)
        self._mode(1)

    # Editing stops
    def _add_at(self, lat, lon, at):
        if self.modes.currentIndex() != 0:
            return
        if self.line_plan is not None:
            self.line_plan = None
        if at is None or at < 0:
            self.stops.append((lat, lon))
        else:
            self.stops.insert(at, (lat, lon))
        self._changed()

    def _add(self, lat, lon):
        self._add_at(lat, lon, -1)

    def _moved(self, i, lat, lon):
        if 0 <= i < len(self.stops):
            self.stops[i] = (lat, lon)
            self._changed()

    def _removed(self, i):
        if 0 <= i < len(self.stops):
            del self.stops[i]
            self._changed()

    def _undo(self):
        if self.line_plan is not None:
            self.line_plan = None
        elif self.stops:
            self.stops.pop()
        self._changed()

    def _reverse(self):
        self.stops.reverse()
        self._changed()

    def _clear(self):
        self.stops = []
        self.line_plan = None
        self.name.clear()
        self.map.highlight = None
        self._changed()

    # Routing
    def _wanted_legs(self):
        stops = list(self.stops)
        if self.c_round.isChecked() and len(stops) >= 2:
            stops.append(stops[0])
        return list(zip(stops, stops[1:]))

    def _changed(self):
        """Plans the legs that changed, in the background so the map stays smooth."""
        self._gen += 1
        gen = self._gen
        legs = self._wanted_legs()
        streets = self.c_streets.isChecked()
        missing = [leg for leg in legs if streets and leg not in self.legs]
        if not missing:
            self._build()
            return
        self._build(partial=True)
        net = network()

        def work():
            out = {}
            for a, b in missing:
                try:
                    out[(a, b)] = net.route(a, b)
                except Exception:
                    out[(a, b)] = None
            self.routed.emit(gen, out)

        self._thread = threading.Thread(target=work, daemon=True, name="plan-route")
        self._thread.start()

    def join(self, timeout=30):
        """Waits for the routing thread (for the tests)."""
        if self._thread is not None:
            self._thread.join(timeout)

    def _routed(self, gen, out):
        if "cover" in out:
            if gen == self._gen:
                self._covered_ready(out["cover"])
            return
        self.legs.update(out)
        if gen == self._gen:
            self._build()

    def _build(self, partial=False):
        if self.line_plan is not None:
            self.plan = self.line_plan
            self._streets = self.line_plan.names and any(self.line_plan.names)
            return self._show()
        legs = self._wanted_legs()
        streets = self.c_streets.isChecked()
        points, names, junctions, stop_index = [], [], [], []
        known = True
        straight_legs = 0
        for n, (a, b) in enumerate(legs):
            leg = self.legs.get((a, b)) if streets else None
            if leg is None:
                if streets and (a, b) not in self.legs:
                    known = False
                straight_legs += 1
                leg = ([a, b], [""], [None, None])
            lp, ln, lj = leg
            if points:
                stop_index.append(len(points) - 1)
                # Join the legs: from the end of the last one to the start of this one, if they are apart.
                if distance_m(points[-1], lp[0]) > 1.0:
                    names.append("")
                    points.append(lp[0])
                    junctions.append(lj[0])
                    stop_index[-1] = len(points) - 1
                names += ln
                points += lp[1:]
                junctions += lj[1:]
            else:
                points, names, junctions = list(lp), list(ln), list(lj)
        if len(points) < 2:
            self.plan = None
        else:
            jn = None if all(j is None for j in junctions) else list(junctions)
            self.plan = Plan(points, names, jn, stop_index, self.name.text())
        self._streets = streets and straight_legs == 0
        self._show(pending=partial and not known, straight=streets and known and straight_legs > 0)

    def _cover(self):
        center = self.area_center or self.map.center
        fix = self.ctl.gps_fix()
        start = (fix["latitude"], fix["longitude"]) if fix.get("valid") and \
            distance_m((fix["latitude"], fix["longitude"]), center) < self.area_m + 3000 else None
        net = network()
        self.summary.setText("Planning every street…")
        self._gen += 1
        gen = self._gen
        metres, round_trip = self.area_m, True

        def work():
            try:
                leg = net.cover(center, metres, start=start, round_trip=round_trip)
            except Exception:
                leg = None
            self.routed.emit(gen, {"cover": leg})

        self._thread = threading.Thread(target=work, daemon=True, name="plan-cover")
        self._thread.start()

    def _covered_ready(self, leg):
        if leg is None:
            self.window().toast("No streets here in the offline maps. Download this area in Settings first.",
                                theme.AMBER, 5)
            return self._show()
        points, names, junctions = leg
        self.stops = []
        self.line_plan = Plan(points, names, junctions, [], self.name.text())
        if not self.name.text():
            self.name.setText(time.strftime("Area %Y-%m-%d %H%M"))
        self._build()
        self.map.fit(points)

    # Showing it
    def _show(self, pending=False, straight=False):
        self.map.stops = list(self.stops)
        plan = self.plan
        self.map.line = plan.points if plan else []
        self.map.overlays = [(plan.points, PLAN_COLOR, False, [])] if plan else []
        self.map.update()
        imperial = self.ctl.imperial()
        self.directions.clear()
        if plan is None:
            self.summary.setText("Add a start and at least one more stop" if self.modes.currentIndex() == 0 else
                                 "Tap the middle of the area")
            self.b_drive.setEnabled(False)
        else:
            self.summary.setText(describe(plan, imperial) + ("  ·  %d stops" % len(self.stops) if self.stops else ""))
            self.b_drive.setEnabled(True)
            for m in plan.turns:
                if m.kind == "depart":
                    text = m.instruction()
                else:
                    text = "%s\n%s from start" % (m.instruction(), fmt_distance(m.at, imperial))
                item = QListWidgetItem(QIcon(turn_pixmap(m.kind, m.side, 22, theme.GOLD if m.kind not in
                                                         ("arrive", "stop") else PLAN_COLOR)), text)
                item.setData(256, (m.lat, m.lon))
                self.directions.addItem(item)
        if pending:
            self.notice.setText("Finding the streets…")
            self.notice.show()
        elif plan is not None and self.c_streets.isChecked() and not self._streets and self.line_plan is None:
            self.notice.setText("No offline street map covers part of this plan, so those stops join in straight "
                                "lines. Download the area in Settings > Offline maps to follow streets and hear "
                                "street names.")
            self.notice.show()
        else:
            self.notice.hide()

    def _show_turn(self, item):
        where = item.data(256)
        if where:
            self.map.highlight = where
            self.map.center = where
            self.map.zoom = max(self.map.zoom, 17)
            self.map.update()

    def _center_me(self):
        fix = self.ctl.gps_fix()
        if fix.get("valid"):
            self.map.center = (fix["latitude"], fix["longitude"])
            self.map.update()

    # Files
    def _paths(self):
        return sorted(plans_dir(self.ctl.root).glob("*.geojson"))

    def _fill(self):
        paths = self._paths()
        if paths == self._listed:
            return
        self._listed = paths
        self.list.clear()
        active = self.ctl.prefs.get("plan")
        for path in paths:
            item = QListWidgetItem(("● " if str(path) == active else "") + path.stem)
            item.setData(256, str(path))
            self.list.addItem(item)

    def _save(self, quiet=False):
        if self.plan is None:
            self.window().toast("Add at least two stops first", theme.AMBER)
            return None
        extra = {"round_trip": self.c_round.isChecked(), "streets": self.c_streets.isChecked()}
        path = save_plan(self.ctl.root, self.name.text() or "", self.plan.points, self.plan, self.stops, extra)
        self.name.setText(path.stem)
        self._listed = None
        self._fill()
        for i in range(self.list.count()):
            if self.list.item(i).data(256) == str(path):
                self.list.setCurrentRow(i)
        if not quiet:
            self.window().toast("Plan saved")
        return path

    def _open(self, item):
        self.open_path(item.data(256))

    def open_path(self, path):
        try:
            full = load_plan_full(path)
        except (OSError, ValueError, KeyError, TypeError):
            return self.window().toast("That plan could not be read", theme.RED)
        props = full["props"]
        self.name.setText(Path(path).stem)
        self._mode(0)
        self.c_round.blockSignals(True)
        self.c_round.setChecked(bool(props.get("round_trip")))
        self.c_round.blockSignals(False)
        self.c_streets.blockSignals(True)
        self.c_streets.setChecked(props.get("streets", True) is not False)
        self.c_streets.blockSignals(False)
        if full["stops"] and props.get("version") == 2:
            # Opened as saved: its stops, and the drive between them as it was planned.
            self.stops = full["stops"]
            self.line_plan = None
            self._seed_legs(full["plan"])
        else:
            self.stops = full["stops"] if props.get("version") != 2 else []
            self.line_plan = None if self.stops else full["plan"]
        self._changed()
        if full["points"]:
            self.map.fit(full["points"])

    def _seed_legs(self, plan):
        """Puts the legs of a saved plan back, so opening it does not plan the streets again."""
        legs = self._wanted_legs()
        cuts = [0] + list(plan.stops) + [len(plan.points) - 1]
        if len(cuts) - 1 != len(legs):
            return
        for (a, b), s, e in zip(legs, cuts, cuts[1:]):
            pts = plan.points[s:e + 1]
            names = plan.names[s:e]
            jn = (plan.junctions[s:e + 1] if plan.junctions is not None else [None] * len(pts))
            self.legs[(a, b)] = (pts, names, jn) if len(pts) > 2 or any(names) else None

    def _current_path(self):
        item = self.list.currentItem()
        return item.data(256) if item is not None else None

    def _use(self):
        path = self._current_path()
        if path is None:
            path = self._save(quiet=True)
            if path is None:
                return
        self.ctl.prefs.set("plan", str(path))
        self.ctl.prefs.set("show_plan", True)
        self._listed = None
        self._fill()
        self.window().toast("The plan shows on the Wardrive map. Turn it off there with Plan.")

    def _drive(self):
        """Save, show it on the Wardrive map and start the directions."""
        path = self._save(quiet=True)
        if path is None:
            return
        self.ctl.prefs.set("plan", str(path))
        self.ctl.prefs.set("show_plan", True)
        self._listed = None
        self._fill()
        self.ctl.start_guidance(self.plan, network() if self._streets else None, path)
        win = self.window()
        if hasattr(win, "open_page"):
            win.open_page("Wardrive")
            win.toast("Guidance on. %s" % ("Start the wardrive when you are ready." if not self.ctl.wardriving
                                           else "Drive safe."))

    def _gpx(self):
        if self.plan is None:
            return
        name = self.name.text() or "plan"
        path = plans_dir(self.ctl.root) / (safe_name(name) + ".gpx")
        export_gpx(path, name, self.plan.points, self.plan)
        self.window().toast("Saved %s" % path)

    def _import(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import a route", str(Path.home()),
                                              "Routes (*.gpx *.kml);;All files (*)")
        if path:
            self.import_path(path)

    def import_path(self, path):
        try:
            stops, line = import_gpx(path)
        except (OSError, ET.ParseError):
            return self.window().toast("That file could not be read", theme.RED)
        self._mode(0)
        self.tabs.setCurrentIndex(0)
        self.name.setText(safe_name(Path(path).stem))
        if line and len(line) >= 2:
            self.stops = []
            self.line_plan = Plan(line, None, None, [], self.name.text())
            self._build()
            self.map.fit(line)
        elif len(stops) >= 2:
            self.line_plan = None
            self.stops = stops[:60]
            self._changed()
            self.map.fit(stops)
        else:
            self.window().toast("No route in that file", theme.AMBER)

    def _delete(self):
        path = self._current_path()
        if path is None:
            return
        Path(path).unlink(missing_ok=True)
        if self.ctl.prefs.get("plan") == path:
            self.ctl.prefs.set("plan", "")
        self._clear()
        self._listed = None
        self._fill()

    def shown(self):
        self._sizes()
        self.refresh()

    def refresh(self):
        self._fill()
        fix = self.ctl.gps_fix()
        if fix.get("valid"):
            self.map.set_position(fix["latitude"], fix["longitude"], self.ctl.heading(), center=False)
            if not self._centered and not self.stops and self.plan is None:
                self._centered = True
                self.map.center = (fix["latitude"], fix["longitude"])
                self.map.zoom = 15
