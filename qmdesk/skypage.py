"""Aircraft: a live map of the planes an RTL-SDR stick hears, each one pointing where it flies, with its trail, and
a list beside it. It shares the wardrive's receiver when a wardrive is listening, as on the CardputerZero."""

import threading

from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QHBoxLayout, QSplitter, QVBoxLayout

from . import theme
from .pages import cell, fit_columns, table
from .tilemap import TileMap
from .widgets import EmptyHint, Chip, ElideLabel, Page, button, card, label

FEET_COLORS = tuple(zip((2000, 10000, 20000, 30000, 40000, 99999), theme.ALTITUDE))


def altitude_color(feet):
    if feet is None:
        return theme.MUTED
    return next(color for top, color in FEET_COLORS if feet <= top)


def plane_path(size):
    """A plane seen from above, nose up, centred on its middle."""
    s = size / 20.0
    pts = [(0, -10), (1.6, -7), (1.6, -2.5), (9, 2), (9, 3.8), (1.6, 1.8), (1.2, 6.5), (3.6, 8.6), (3.6, 9.8),
           (0, 8.8), (-3.6, 9.8), (-3.6, 8.6), (-1.2, 6.5), (-1.6, 1.8), (-9, 3.8), (-9, 2), (-1.6, -2.5),
           (-1.6, -7)]
    path = QPainterPath(QPointF(pts[0][0] * s, pts[0][1] * s))
    for x, y in pts[1:]:
        path.lineTo(x * s, y * s)
    path.closeSubpath()
    return path


class SkyMap(TileMap):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.zoom = 9
        self.planes = []          # [(code, lat, lon, heading, feet, name, trail [(lat, lon)])]
        self.selected = None
        self.icon = plane_path(26)

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        labels = []
        for code, lat, lon, heading, feet, name, trail in self.planes:
            color = QColor(altitude_color(feet))
            if len(trail) > 1:
                pts = [self.to_screen(a, b) for a, b in trail]
                path = QPainterPath(pts[0])
                for pt in pts[1:]:
                    path.lineTo(pt)
                trail_color = QColor(color)
                trail_color.setAlpha(150 if code == self.selected else 90)
                p.setPen(QPen(trail_color, 2.5 if code == self.selected else 1.6))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawPath(path)
            pt = self.to_screen(lat, lon)
            p.save()
            p.translate(pt)
            p.rotate(heading or 0)
            p.setPen(QPen(QColor(0, 0, 0, 220), 1.4))
            p.setBrush(color)
            p.drawPath(self.icon)
            p.restore()
            if code == self.selected:
                p.setPen(QPen(QColor(theme.TEXT), 2))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(pt, 20, 20)
            labels.append((code == self.selected, pt, name, feet, color))
        # Labels last, the chosen plane's first, and never one over another.
        drawn = []
        for chosen, pt, name, feet, color in sorted(labels, key=lambda item: not item[0]):
            p.setFont(theme.ui_font(8.5, QFont.Weight.Bold))
            box = p.fontMetrics().boundingRect(name).translated(int(pt.x() + 14), int(pt.y() - 8))
            box = box.adjusted(-2, -1, 2, 15)
            if not chosen and any(box.intersects(other) for other in drawn):
                continue
            drawn.append(box)
            p.setPen(theme.qcolor(theme.MAP["halo"], 220))
            p.drawText(QPointF(pt.x() + 15, pt.y() - 7), name)
            p.setPen(QColor(theme.TEXT))
            p.drawText(QPointF(pt.x() + 14, pt.y() - 8), name)
            if feet is not None:
                p.setFont(theme.ui_font(7.5))
                p.setPen(color)
                p.drawText(QPointF(pt.x() + 14, pt.y() + 5), "%s ft" % "{:,}".format(int(feet)))
        p.end()


COLUMNS = ("Flight", "Type", "Operator", "Altitude", "Speed", "Away", "Heading", "Squawk", "Reg")


class AircraftPage(Page):
    title = "Aircraft"
    types_ready = Signal(str)

    def __init__(self, ctl, parent=None):
        super().__init__(ctl, parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)
        top = QHBoxLayout()
        self.state = Chip("Not listening")
        top.addWidget(self.state)
        self.count = ElideLabel("")
        self.count.setObjectName("muted")
        self.count.setFont(theme.ui_font(10))
        top.addWidget(self.count, 1)
        # The altitude colours, on a line of their own under the state.
        self.legend = label("", None, 8.5, QFont.Weight.Bold, wrap=True)
        self.legend.setTextFormat(Qt.TextFormat.RichText)
        self.legend.setText(" &nbsp; ".join(
            '<span style="color:%s; white-space:nowrap">▲ %s</span>' % (
                color, "{:,} ft".format(feet) if feet < 99999 else "higher") for feet, color in FEET_COLORS))
        root.addLayout(top)
        root.addWidget(self.legend)
        split = QSplitter(Qt.Orientation.Horizontal)
        self.split = split
        self.map = SkyMap()
        split.addWidget(self.map)
        side, sl = card()
        sl.addWidget(label("IN VIEW", "section", 9))
        self.table = table(COLUMNS)
        self.table_hint = EmptyHint(self.table, lambda: "Listening. Planes show here as soon as they are heard." if self.ctl.sky is not None else "Plug in an RTL-SDR stick and press Listen to see the planes around you.")
        self.table.cellClicked.connect(self._picked)
        # Flight, type, how far, altitude first; the squawk code is the first to go when the list is narrow.
        fit_columns(self.table, (0, 1, 5, 3, 2, 4, 8, 6, 7))
        sl.addWidget(self.table, 1)
        self.detail = label("Pick a plane to follow it and see everything it says.", "help", 9.5, wrap=True)
        sl.addWidget(self.detail)
        # The exact type of each plane comes from a free list of registered aircraft, saved once.
        types = QHBoxLayout()
        self.types_note = ElideLabel("")
        self.types_note.setObjectName("muted")
        self.types_note.setFont(theme.ui_font(8.5))
        self.b_types = button("Get aircraft types", None, self.get_types)
        self.b_types.setToolTip("Download the free list of registered aircraft (about 10 MB), so each plane shows its "
                                "exact type, registration, owner and year. Works offline after.")
        types.addWidget(self.types_note, 1)
        types.addWidget(self.b_types)
        sl.addLayout(types)
        self.types_ready.connect(self._types_done)
        self._show_types()
        split.addWidget(side)
        side.setMinimumWidth(440)
        self.side = side
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        split.setSizes([760, 460])
        root.addWidget(split, 1)
        self.codes = []

    def set_shape(self, shape):
        """Portrait: the sky map on top, the list of planes under it."""
        super().set_shape(shape)
        narrow = shape == "narrow"
        self.side.setMinimumWidth(0 if narrow else (300 if shape == "short" else 440))
        if (self.split.orientation() == Qt.Orientation.Vertical) == narrow:
            return
        self.split.setOrientation(Qt.Orientation.Vertical if narrow else Qt.Orientation.Horizontal)
        self.side.setMinimumWidth(0 if narrow else (300 if shape == "short" else 440))
        total = max(400, (self.split.height() if narrow else self.split.width()))
        self.split.setSizes([total * 3 // 5, total * 2 // 5])

    def actions(self):
        self.b_listen = button("Listen", "primary", self.toggle)
        return [self.b_listen]

    def toggle(self):
        if self.ctl.sky is None:
            self.stopped = False
            self.ctl.sky_open()
        else:
            self.ctl.sky_close(by_user=True)
            self.stopped = True
            self.map.planes = []
            self.map.update()
        self.refresh()

    stopped = False             # Stop listening was pressed: not started again by itself

    def showEvent(self, event):
        super().showEvent(event)
        self.listen_if_plugged()

    def listen_if_plugged(self):
        """Opening the page with an RTL-SDR stick plugged in starts listening by itself."""
        ctl = self.ctl
        # Aircraft turned Off in Settings stays off (the demo turns it off for its drives, but has its own sky).
        if ctl.sky is not None or self.stopped or (ctl.cfg.get("adsb", "auto") is False and not ctl.demo):
            return False
        try:
            sticks = len(ctl.sensor_dongles())
        except OSError:
            sticks = 0
        if sticks > (1 if ctl.sensors_running() else 0) or ctl.wardriving and ctl.drive is not None and \
                getattr(ctl.drive, "aircraft", None) is not None:
            ctl.sky_open()
            self.refresh()
            return True
        return False

    # The aircraft list
    def _show_types(self):
        from .acdb import AIRCRAFT
        if AIRCRAFT.available():
            self.types_note.setText("Aircraft types: {:,} aircraft listed".format(AIRCRAFT.count))
            self.b_types.setText("Update types")
        else:
            self.types_note.setText("Exact types (Boeing 737-800, Cessna 172) need the aircraft list")
            self.b_types.setText("Get aircraft types")

    def get_types(self):
        from .acdb import AIRCRAFT
        self.b_types.setEnabled(False)
        self.b_types.setText("Getting it…")
        self.types_note.setText("Downloading and sorting the aircraft list. This takes a minute.")

        def work():
            try:
                count = AIRCRAFT.download()
                self.types_ready.emit("{:,}".format(count))
            except Exception as exc:
                self.types_ready.emit("!" + (str(exc) or exc.__class__.__name__))

        threading.Thread(target=work, daemon=True, name="aircraft-types").start()

    def _types_done(self, result):
        self.b_types.setEnabled(True)
        self._show_types()
        if result.startswith("!"):
            self.types_note.setText("Could not get the aircraft list: %s" % result[1:])
            self.types_note.setToolTip("Or save aircraft.csv.gz (tar1090) or the OpenSky aircraft database as "
                                       "aircraft.csv in ~/.local/share/quartermaster-desktop and restart.")

    def _picked(self, row, _col):
        if 0 <= row < len(self.codes):
            self.map.selected = self.codes[row]
            self.map.follow(False)
            for code, lat, lon, *_ in self.map.planes:
                if code == self.map.selected:
                    self.map.center = (lat, lon)
            self.refresh()

    def refresh(self):
        ctl, sky = self.ctl, self.ctl.sky
        if hasattr(self, "b_listen"):
            self.b_listen.setText("Stop listening" if sky is not None else "Listen")
            self.b_listen.setObjectName("danger" if sky is not None else "primary")
            self.b_listen.style().unpolish(self.b_listen)
            self.b_listen.style().polish(self.b_listen)
        fix = ctl.gps_fix()
        here = (fix["latitude"], fix["longitude"]) if fix.get("valid") else None
        if here is not None:
            self.map.set_position(here[0], here[1], ctl.heading(), center=self.map.selected is None)
        if sky is None:
            self.state.set("Not listening")
            self.count.setText("Plug in an RTL-SDR stick and press Listen.")
            self.table.setRowCount(0)
            return
        st = sky.status()
        self.state.set(st.get("detail") or st.get("state", ""), "ok" if st.get("listening") else "warn")
        from . import units
        from .drivefeeds import feet_words, plane_detail, sky_planes
        miles = units.imperial(ctl.cfg, ctl.prefs)
        clock = getattr(sky, "mono", None)
        rows = sky_planes(sky, here, clock() if callable(clock) else None)
        placed = sum(1 for r in rows if r["lat"] is not None)
        self.count.setText("%d aircraft  ·  %d on the map" % (len(rows), placed))
        planes = []
        for r in rows:
            if r["lat"] is None:
                continue
            label = r["info"]["name"]
            if r["info"]["what"]:
                label += "  " + r["info"]["what"]
            planes.append((r["code"], r["lat"], r["lon"], r["heading"], r["feet"] if r["feet"] != "ground" else 0,
                           label, r["trail"][-200:]))
        self.map.planes = planes
        self.map.update()
        self.codes = [r["code"] for r in rows]
        self.table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            info, feet = r["info"], r["feet"]
            values = (
                cell(info["name"], theme.RED if info["emergency"] else theme.GOLD if r["code"] == self.map.selected
                     else None, mono=True),
                cell(info["model"] or info["type_code"] or info["kind"] or "—"),
                cell(info["military"] or info["operator"] or info["owner"] or "—",
                     theme.AMBER if info["military"] else None),
                cell(feet_words(feet) or "—", altitude_color(feet if feet != "ground" else 0)),
                cell("%d kt" % r["gs"] if r["gs"] is not None else "—"),
                cell(units.distance(r["km"] * 1000.0, miles) if r["km"] is not None else "—"),
                cell("%03d°" % r["heading"] if r["heading"] is not None else "—"),
                cell(r["squawk"] or "—", theme.RED if info["emergency"] else None, mono=True),
                cell(info["registration"] or "—", None, mono=True))
            for col, item in enumerate(values):
                item.setToolTip(plane_detail(r, miles))
                self.table.setItem(i, col, item)
        if hasattr(self.table, "_fitter"):
            self.table._fitter.fit()
        chosen = next((r for r in rows if r["code"] == self.map.selected), None)
        if chosen is not None:
            self.detail.setText(plane_detail(chosen, miles))
            if not self.map.following and chosen["lat"] is not None:
                self.map.center = (chosen["lat"], chosen["lon"])
        if here is None and planes and self.map.following:
            self.map.fit([(p[1], p[2]) for p in planes])
        elif here is not None and planes and self.map.selected is None and self.map.following:
            self.map.fit([here] + [(p[1], p[2]) for p in planes], max_zoom=11)
