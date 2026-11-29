"""Aircraft: a live map of the planes an RTL-SDR stick hears, each one pointing where it flies, with its trail, and
a list beside it. It shares the wardrive's receiver when a wardrive is listening, as on the CardputerZero."""

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QHBoxLayout, QSplitter, QVBoxLayout, QWidget

from . import theme
from .pages import cell, fit_columns, table
from .tilemap import TileMap
from .widgets import Chip, ElideLabel, Page, button, card, label

FEET_COLORS = ((2000, "#2fd27a"), (10000, "#b7e34a"), (20000, "#ffd400"), (30000, "#ff9a1f"), (40000, "#ff5ad1"),
               (99999, "#a77bff"))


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
            p.setFont(theme.ui_font(8.5, QFont.Weight.Bold))
            p.setPen(QColor(0, 0, 0, 200))
            p.drawText(QPointF(pt.x() + 15, pt.y() - 7), name)
            p.setPen(QColor(theme.TEXT))
            p.drawText(QPointF(pt.x() + 14, pt.y() - 8), name)
            if feet is not None:
                p.setFont(theme.ui_font(7.5))
                p.setPen(color)
                p.drawText(QPointF(pt.x() + 14, pt.y() + 5), "%s ft" % "{:,}".format(int(feet)))
        p.end()


class AircraftPage(Page):
    title = "Aircraft"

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
        # The altitude colours: beside the state on a laptop, on a line of their own on a portrait screen.
        self.legend = label("", None, 8.5, QFont.Weight.Bold, wrap=True)
        self.legend.setTextFormat(Qt.TextFormat.RichText)
        self.legend.setText(" &nbsp; ".join(
            '<span style="color:%s; white-space:nowrap">▲ %s</span>' % (
                color, "{:,} ft".format(feet) if feet < 99999 else "higher") for feet, color in FEET_COLORS))
        top.addWidget(self.legend)
        self.top_row = top
        root.addLayout(top)
        self.legend_row = QHBoxLayout()
        root.addLayout(self.legend_row)
        split = QSplitter(Qt.Orientation.Horizontal)
        self.split = split
        self.map = SkyMap()
        split.addWidget(self.map)
        side, sl = card()
        sl.addWidget(label("IN VIEW", "section", 9))
        self.table = table(("Flight", "Altitude", "Speed", "Away", "Heading", "Squawk"))
        self.table.cellClicked.connect(self._picked)
        # Flight, how far, altitude first; the squawk code is the first to go when the list is narrow.
        fit_columns(self.table, (0, 3, 1, 2, 4, 5))
        sl.addWidget(self.table, 1)
        self.detail = label("Pick a plane to follow it.", "help", 9.5, wrap=True)
        sl.addWidget(self.detail)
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
        if narrow == (self.legend_row.indexOf(self.legend) >= 0):
            return
        (self.top_row if narrow else self.legend_row).removeWidget(self.legend)
        if narrow:
            self.legend_row.addWidget(self.legend)
            self.legend_row.addStretch(1)
        else:
            while self.legend_row.count():
                self.legend_row.takeAt(0)
            self.top_row.addWidget(self.legend)
        self.split.setOrientation(Qt.Orientation.Vertical if narrow else Qt.Orientation.Horizontal)
        self.side.setMinimumWidth(0 if narrow else (300 if shape == "short" else 440))
        total = max(400, (self.split.height() if narrow else self.split.width()))
        self.split.setSizes([total * 3 // 5, total * 2 // 5])

    def actions(self):
        self.b_listen = button("Listen", "primary", self.toggle)
        return [self.b_listen]

    def toggle(self):
        if self.ctl.sky is None:
            self.ctl.sky_open()
        else:
            self.ctl.sky_close()
            self.map.planes = []
            self.map.update()
        self.refresh()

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
        rows = sky.planes("near", here)
        self.count.setText("%d aircraft" % len(rows))
        planes = []
        for seen, km, angle in rows:
            if seen.lat is None:
                continue
            trail = [(pt[1], pt[2]) for pt in sky.track(seen.hex)[-200:]]
            planes.append((seen.hex, seen.lat, seen.lon, seen.heading, seen.altitude, seen.name, trail))
        self.map.planes = planes
        self.map.update()
        self.codes = [seen.hex for seen, _, _ in rows]
        self.table.setRowCount(len(rows))
        for i, (seen, km, angle) in enumerate(rows):
            feet = seen.altitude
            self.table.setItem(i, 0, cell(seen.name, theme.GOLD if seen.hex == self.map.selected else None, mono=True))
            self.table.setItem(i, 1, cell("{:,} ft".format(int(feet)) if feet is not None else "—",
                                          altitude_color(feet)))
            self.table.setItem(i, 2, cell("%d kt" % seen.gs if seen.gs is not None else "—"))
            self.table.setItem(i, 3, cell("%.1f km" % km if km is not None else "—"))
            self.table.setItem(i, 4, cell("%03d°" % seen.heading if seen.heading is not None else "—"))
            self.table.setItem(i, 5, cell(seen.squawk or "—", theme.RED if seen.squawk in ("7500", "7600", "7700")
                                          else None, mono=True))
        chosen = next(((s, km) for s, km, _ in rows if s.hex == self.map.selected), None)
        if chosen is not None:
            seen, km = chosen
            rate = seen.rate
            self.detail.setText("%s  ·  hex %s  ·  %s  ·  %s" % (
                seen.name, seen.hex.upper(),
                "climbing %d ft/min" % rate if rate and rate > 64 else (
                    "descending %d ft/min" % -rate if rate and rate < -64 else "level"),
                "%.1f km away" % km if km is not None else "distance unknown"))
            if not self.map.following:
                self.map.center = (seen.lat, seen.lon) if seen.lat is not None else self.map.center
        if here is None and planes and self.map.following:
            self.map.fit([(p[1], p[2]) for p in planes])
        elif here is not None and planes and self.map.selected is None and self.map.following:
            self.map.fit([here] + [(p[1], p[2]) for p in planes], max_zoom=11)

