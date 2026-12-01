"""Plan a drive: click the streets you mean to cover, save the plan, and see it on the Wardrive map while you drive,
with how much of it you have covered. Optional: nothing changes unless a plan is shown."""

import json
import re
import time
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QVBoxLayout

from . import pins, theme, wars
from .core import distance_m
from .tilemap import TileMap
from .widgets import EmptyHint, Page, button, card, label, side_by_side

PLAN_COLOR = theme.PLAN
COVERED_M = 40.0
CELL_LAT, CELL_LON = 0.0004, 0.0016     # covered() grid cells: each wider than COVERED_M up to 77° north or south


def plans_dir(root):
    path = Path(root) / "plans"
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def safe_name(name):
    return re.sub(r"[^A-Za-z0-9 _.-]", "", name).strip()[:60] or time.strftime("Plan %Y-%m-%d %H%M")


def save_plan(root, name, points):
    """A GeoJSON LineString, which other map apps open too."""
    path = plans_dir(root) / (safe_name(name) + ".geojson")
    data = {"type": "Feature", "properties": {"name": name, "app": "Quartermaster Desktop"},
            "geometry": {"type": "LineString", "coordinates": [[lon, lat] for lat, lon in points]}}
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def load_plan(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return [(lat, lon) for lon, lat in data["geometry"]["coordinates"]]


def export_gpx(path, name, points, waypoints=()):
    rows = "".join('<rtept lat="%.7f" lon="%.7f"/>' % (lat, lon) for lat, lon in points)
    Path(path).write_text('<?xml version="1.0" encoding="UTF-8"?>\n<gpx version="1.1" creator="Quartermaster Desktop" '
                          'xmlns="http://www.topografix.com/GPX/1/1">%s<rte><name>%s</name>%s</rte></gpx>\n'
                          % ("".join(waypoints), name.replace("&", "&amp;").replace("<", "&lt;"), rows),
                          encoding="utf-8")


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


def length_km(points):
    return sum(distance_m(a, b) for a, b in zip(points, points[1:])) / 1000.0


class PlanPage(Page):
    title = "Plan a drive"

    def __init__(self, ctl, parent=None):
        super().__init__(ctl, parent)
        self.points = []
        root = QHBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(12)
        side, sl = card()
        side.setFixedWidth(290)
        self.root, self.side = root, side
        sl.addWidget(label("YOUR PLANS", "section", 9))
        self.list = QListWidget()
        self.list_hint = EmptyHint(self.list, "No plans yet. Click the map to add stops, name the plan and press Save.")
        self.list.itemClicked.connect(self._open)
        sl.addWidget(self.list, 1)
        sl.addWidget(label("Click the map to add stops along the streets you want to cover. The plan shows on the "
                           "Wardrive map when you turn on Plan there.", "help", 9, wrap=True))
        self.name = QLineEdit()
        self.name.setPlaceholderText("Name this plan")
        sl.addWidget(self.name)
        row = QHBoxLayout()
        row.addWidget(button("Undo", None, self._undo))
        row.addWidget(button("Clear", None, self._clear))
        sl.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(button("Save", "primary", self._save))
        row.addWidget(button("Use on Wardrive", None, self._use))
        sl.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(button("Export GPX", None, self._gpx))
        row.addWidget(button("Delete", "danger", self._delete))
        sl.addLayout(row)
        self.info = label("", "muted", 9.5)
        sl.addWidget(self.info)
        root.addWidget(side)
        body = QVBoxLayout()
        self.map = TileMap()
        self.map.follow(False)
        self.map.clicked.connect(self._add)
        # WDGWars over the map, as on the Wardrive map: plan the drive through the territory you want.
        self.wars = wars.for_controller(ctl)
        tools = QVBoxLayout(self.map)
        tools.setContentsMargins(8, 8, 8, 8)
        tools.setSpacing(6)
        self.b_wars = button("Wars", "mapTool", self._wars_toggle, checkable=True)
        self.b_wars.setToolTip("WDGWars: shade the territory and show the White Rabbit targets")
        tools.addWidget(self.b_wars, 0, Qt.AlignmentFlag.AlignLeft)
        self.wars_note = label("", None, 8.5)
        self.wars_note.setWordWrap(True)
        self.wars_note.hide()
        tools.addWidget(self.wars_note)
        tools.addStretch(1)
        self.map.wars = self.wars
        self.pins = pins.for_controller(ctl)       # spots pinned on the Wardrive map
        self.map.pins = self.pins.items
        self.map.show_wars = bool(ctl.prefs.get("wars_layer"))
        self.b_wars.setChecked(self.map.show_wars)
        self.wars.changed.connect(self._wars_changed)
        body.addWidget(self.map)
        root.addLayout(body, 1)
        self._listed = None
        self._centered = False
        self._pins_seen = 0

    def set_shape(self, shape):
        """Portrait: the map on top and the plans under it."""
        super().set_shape(shape)
        side_by_side(self.root, self.side, shape, 290, 340)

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

    def _show(self):
        self.map.overlays = [(self.points, PLAN_COLOR, True)]
        self.map.update()
        self.info.setText("%d stops  ·  %.1f km" % (len(self.points), length_km(self.points)) if self.points else "")

    def _add(self, lat, lon):
        self.points.append((lat, lon))
        self._show()

    def _undo(self):
        if self.points:
            self.points.pop()
            self._show()

    def _clear(self):
        self.points = []
        self.name.clear()
        self._show()

    def _save(self):
        if len(self.points) < 2:
            return self.window().toast("Add at least two stops first", theme.AMBER)
        path = save_plan(self.ctl.root, self.name.text() or "", self.points)
        self.name.setText(path.stem)
        self._listed = None
        self._fill()
        for i in range(self.list.count()):
            if self.list.item(i).data(256) == str(path):
                self.list.setCurrentRow(i)
        self.window().toast("Plan saved")

    def _open(self, item):
        path = item.data(256)
        try:
            self.points = load_plan(path)
        except (OSError, ValueError, KeyError):
            return self.window().toast("That plan could not be read", theme.RED)
        self.name.setText(Path(path).stem)
        if self.points:
            self.map.fit(self.points)
        self._show()

    def _current_path(self):
        item = self.list.currentItem()
        return item.data(256) if item is not None else None

    def _use(self):
        path = self._current_path()
        if path is None:
            return self.window().toast("Save or pick a plan first", theme.AMBER)
        self.ctl.prefs.set("plan", path)
        self.ctl.prefs.set("show_plan", True)
        self._listed = None
        self._fill()
        self.window().toast("The plan shows on the Wardrive map. Turn it off there with Plan.")

    def _gpx(self):
        if len(self.points) < 2:
            return
        name = self.name.text() or "plan"
        path = plans_dir(self.ctl.root) / (safe_name(name) + ".gpx")
        pins = self.pins.gpx_points()
        export_gpx(path, name, self.points, pins)
        self.window().toast("Saved %s%s" % (path, "  (with %d pin%s)" % (len(pins), "" if len(pins) == 1 else "s")
                                            if pins else ""))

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

    def _wars_toggle(self, on):
        self.ctl.prefs.set("wars_layer", bool(on))
        self.map.show_wars = bool(on)
        self._wars_changed()
        self.refresh()

    def _wars_changed(self):
        self.wars_note.setVisible(self.map.show_wars)
        self.wars_note.setText(self.wars.words())
        self.wars_note.setStyleSheet("background: rgba(%s,210); border: 1px solid %s; border-radius: 8px; "
                                     "padding: 4px 9px; color: %s;" % (theme.BG_RGB, theme.LINE, theme.TEXT))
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
            if not self._centered and not self.points:
                self._centered = True
                self.map.center = (fix["latitude"], fix["longitude"])
                self.map.zoom = 15
