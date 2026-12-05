"""The Sightings page: every alert and detection from every past drive on one map.

Ring cameras, Flock cameras, trackers, drones and the rest, merged across all your logs, so you can see where each one
is and how often you pass it. Filter by kind, by drive, by time, by alerts only, by what moves and what stays put, or
by name and address. Pick a device to see every place it was heard from and every drive it was on.

Wide windows put the map beside the list; tall ones (a screen turned on its side) put the list under the map.
"""

import math
import threading
import time

import numpy as np

from PySide6.QtCore import QAbstractListModel, QModelIndex, QPointF, QRectF, QSize, QSortFilterProxyModel, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QGuiApplication, QKeySequence, QPainter, QPainterPath, QPen, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFrame, QGridLayout, QHBoxLayout,
                               QLineEdit, QListView, QMenu, QPushButton, QScrollArea, QSizePolicy, QSplitter, QStackedWidget,
                               QStyle, QStyledItemDelegate, QToolButton, QToolTip, QVBoxLayout, QWidget)

from . import sightings, theme
from .charts import category_color
from .flow import FlowLayout
from .sightings import MOVING
from .tilemap import TILE, TileMap, mercator
from .widgets import ElideLabel, Page, button, label

PLACES_SHOWN = 6         # places listed in the details; the rest are on the map
TIMES = (("All time", None), ("Last 24 hours", 1), ("Last 7 days", 7), ("Last 30 days", 30), ("Last 90 days", 90),
         ("Last year", 365))
MOTIONS = (("Fixed and moving", None), ("Stays put", sightings.FIXED), ("Moves", MOVING))
RESCAN_S = 30.0          # while the page is open, look for new or grown logs this often
FIXED_CHIPS = 5          # Alerted only, 2+ drives, New, Hidden and the rule before the kind chips
CLUSTER_PX = 22          # pins closer than this on screen are drawn as one, with a count
TRACK_PX = 3.0           # a past drive's line keeps a point each time it has moved this far on screen
TRACK_CHUNK = 16         # and is drawn this many points at a time


def when(epoch, fmt="%d %b %Y, %H:%M"):
    return time.strftime(fmt, time.localtime(epoch)) if epoch else "—"


def ago(epoch, now=None):
    if not epoch:
        return "—"
    s = max(0, (now or time.time()) - epoch)
    if s < 90:
        return "just now"
    if s < 3600:
        return "%d min ago" % (s // 60)
    if s < 86400 * 2:
        return "%d h ago" % (s // 3600)
    if s < 86400 * 60:
        return "%d days ago" % (s // 86400)
    return when(epoch, "%d %b %Y")


def metres(m):
    return "%.1f km" % (m / 1000.0) if m >= 1000 else "%d m" % round(m)


# The map
class SightingsMap(TileMap):
    """Pins for every device, grouped where they would overlap; the picked one with every place it was heard from.
    Under them, the way every past drive went: the ground those drives covered, so an empty street reads as
    "driven, nothing there" and not as "never driven". Drives in lit are drawn bright: the ones a picked device was
    heard on, or the drive being looked at."""

    picked = Signal(object)          # a Spot, or None
    own_pins = True

    def __init__(self, parent=None):
        super().__init__(parent)
        self.following = False
        self.pins = []
        self._order = []                 # pins, the ones drawn on top first: worked out once per change, not per frame
        self._groups = None              # the clusters of the last frame, for clicks and tool tips
        self.selected = None
        self.show_heat = False
        self.show_tracks = True
        self.lit = frozenset()           # session ids drawn bright
        self.moment = None               # (lat, lon, text): where you were when it was heard, marked on the route
        self._tracks = None              # (mercator x, mercator y, piece starts, owner of each piece)
        self._track_serial = 0
        self.clicked.connect(self._pick)
        self.b_fit = self._tool("⤢", "Show every pin (F)")
        self.b_heat = self._tool("◍", "Heat: where you pass the most of them")
        self.b_heat.setCheckable(True)
        self.b_heat.toggled.connect(self._heat)
        self.b_tracks = self._tool("⟿", "Your past drives under the pins")
        self.b_tracks.setCheckable(True)
        self.b_tracks.setChecked(True)
        self.b_tracks.toggled.connect(self._tracks_on)
        self.b_tracks.hide()             # until there are routes to show

    def _tool(self, text, tip):
        b = QToolButton(self)
        b.setText(text)
        b.setToolTip(tip)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setFixedSize(34, 34)
        b.setStyleSheet("QToolButton { background: rgba(%s,225); border: 1px solid %s; border-radius: 8px; "
                        "color: %s; font-size: 15px; font-weight: 700; }"
                        "QToolButton:hover { border-color: %s; }"
                        "QToolButton:checked { color: %s; border-color: %s; background: %s; }" % (
                            theme.PANEL_RGB, theme.LINE, theme.TEXT, theme.FAINT, theme.GOLD, theme.GOLD_DIM, theme.ACCENT_TINT))
        return b

    def resizeEvent(self, event):
        super().resizeEvent(event)
        x = self.width() - 34 - 10
        self.b_fit.move(x, 10)
        self.b_heat.move(x, 50)
        self.b_tracks.move(x, 90)

    def _heat(self, on):
        self.show_heat = on
        self.update()

    def _tracks_on(self, on):
        self.show_tracks = on
        self.update()

    # Past drives
    def set_tracks(self, tracks):
        """tracks: {session id: [[[lat, lon, epoch], ...], ...]}."""
        lats, lons, starts, owners = [], [], [], []
        for sid, pieces in tracks.items():
            for piece in pieces:
                if len(piece) < 2:
                    continue
                starts.append(len(lats))
                owners.append(sid)
                lats.extend(pt[0] for pt in piece)
                lons.extend(pt[1] for pt in piece)
        starts.append(len(lats))
        if lats:
            mx, my = mercator(np.asarray(lats, dtype=np.float64), np.asarray(lons, dtype=np.float64))
            self._tracks = (mx, my, starts, owners)
        else:
            self._tracks = None
        self._track_serial += 1
        self.b_tracks.setVisible(self._tracks is not None)
        self.update()

    def set_lit(self, sessions):
        lit = frozenset(sessions or ())
        if lit != self.lit:
            self.lit = lit
            self.update()

    def track_bounds(self, sessions=None):
        """(lat, lon) corners of the drives (all, or these session ids), to fit the map to them."""
        if self._tracks is None:
            return []
        mx, my, starts, owners = self._tracks
        keep = [k for k, sid in enumerate(owners) if sessions is None or sid in sessions]
        if not keep:
            return []
        xs = np.concatenate([mx[starts[k]:starts[k + 1]] for k in keep])
        ys = np.concatenate([my[starts[k]:starts[k + 1]] for k in keep])
        out = []
        for x, y in ((xs.min(), ys.min()), (xs.max(), ys.max())):
            lon = x * 360.0 - 180.0
            lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y))))
            out.append((lat, lon))
        return out

    def _track_lines(self, only=None):
        """Screen polylines of the drives (all, or the session ids in only), thinned to what the eye can see: a
        point is kept only once the line has moved TRACK_PX on screen, and only the stretches near the view are
        drawn, so a year of drives draws about as fast as one."""
        mx, my, starts, owners = self._tracks
        n = TILE * (2 ** self.zoom)
        left, top = self._origin()
        x0, y0, x1, y1 = self._view_bounds(20)
        lines = []
        for k, sid in enumerate(owners):
            if only is not None and sid not in only:
                continue
            a, b = starts[k], starts[k + 1]
            xs = mx[a:b] * n - left
            ys = my[a:b] * n - top
            if xs.max() < x0 or xs.min() > x1 or ys.max() < y0 or ys.min() > y1:
                continue
            qx, qy = np.floor(xs / TRACK_PX), np.floor(ys / TRACK_PX)
            keep = np.ones(len(xs), dtype=bool)
            keep[1:] = (qx[1:] != qx[:-1]) | (qy[1:] != qy[:-1])
            keep[-1] = True
            near = (xs > x0) & (xs < x1) & (ys > y0) & (ys < y1)
            near[1:] |= near[:-1].copy()
            near[:-1] |= near[1:].copy()
            idx = np.flatnonzero(keep & near)
            if len(idx) < 2:
                continue
            # Runs of points next to each other on the route; a gap is where the line left the view.
            px, py = xs[idx].tolist(), ys[idx].tolist()
            away = np.cumsum(~near)[idx]          # a step in it: the line left the view between two points
            cuts = (np.flatnonzero(np.diff(away) > 0) + 1).tolist() + [len(idx)]
            start = 0
            for end in cuts:
                # In short pieces: Qt strokes a wide, smooth line much faster a few dozen points at a time.
                for a in range(start, end - 1, TRACK_CHUNK):
                    lines.append([QPointF(px[i], py[i]) for i in range(a, min(end, a + TRACK_CHUNK + 1))])
                start = end
        return lines

    def _stroke(self, p, lines, casing, pen):
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(casing)
        for line in lines:
            p.drawPolyline(line)
        p.setPen(pen)
        for line in lines:
            p.drawPolyline(line)

    def _draw_tracks(self, p):
        # One thin stroke, no casing: these are the ground under the pins, and streets driven often come out
        # brighter where the lines lie on top of each other.
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(theme.qcolor(theme.CYAN, 120), 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap,
                      Qt.PenJoinStyle.BevelJoin))
        for line in self._track_lines():
            p.drawPolyline(line)

    def _draw_lit(self, p):
        self._stroke(p, self._track_lines(self.lit),
                     QPen(QColor(0, 0, 0, 190), 8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                          Qt.PenJoinStyle.RoundJoin),
                     QPen(QColor(theme.CYAN), 4.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                          Qt.PenJoinStyle.RoundJoin))

    def _draw_moment(self, p):
        lat, lon, text = self.moment
        pt = self.to_screen(lat, lon)
        p.setPen(QPen(QColor(theme.MARK_EDGE), 2.5))
        p.setBrush(QColor(theme.TEXT))
        p.drawEllipse(pt, 7, 7)
        p.setBrush(QColor(theme.CYAN))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(pt, 3.5, 3.5)
        if text:
            p.setFont(theme.ui_font(8.5, QFont.Weight.Bold))
            w = p.fontMetrics().horizontalAdvance(text) + 14
            box = QRectF(pt.x() - w / 2, pt.y() + 11, w, 19)
            if box.right() > self.width() - 4:
                box.moveRight(self.width() - 4)
            if box.left() < 4:
                box.moveLeft(4)
            p.setBrush(theme.qcolor(theme.BG, 225))
            p.setPen(QPen(QColor(theme.CYAN), 1))
            p.drawRoundedRect(box, 9, 9)
            p.setPen(QColor(theme.TEXT))
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, text)

    def set_pins(self, pins):
        self.pins = pins
        self._reorder()
        self.set_heat([(p["lat"], p["lon"], float(max(1, p["drives"]))) for p in pins])

    def select(self, spot):
        self.selected = spot
        self._reorder()
        self.update()

    def _reorder(self):
        sel = self.selected
        self._order = sorted(self.pins, key=lambda a: (a["spot"] is not sel, not a["alert"],
                                                       -sightings.PRIORITY.get(a["category"], 0)))
        self._groups = None

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.show_tracks and self._tracks is not None:
            self._draw_layer(p, "tracks", self._draw_tracks, (self._track_serial,))
            if self.lit:
                self._draw_layer(p, "lit", self._draw_lit, (self._track_serial, self.lit))
        s = self.selected
        if s is not None and s.sightings:
            color = QColor(category_color(s.category))
            pts = [self.to_screen(x[0], x[1]) for x in s.sightings]
            if s.motion == MOVING and len(pts) > 1:
                path = QPainterPath(pts[0])
                for pt in pts[1:]:
                    path.lineTo(pt)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(QColor(0, 0, 0, 170), 5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                              Qt.PenJoinStyle.RoundJoin))
                p.drawPath(path)
                p.setPen(QPen(color, 2.2, Qt.PenStyle.DashLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
                p.drawPath(path)
            else:
                centre = self.to_screen(s.lat, s.lon)
                p.setPen(QPen(theme.qcolor(category_color(s.category), 150), 1.2, Qt.PenStyle.DashLine))
                for pt in pts:
                    p.drawLine(pt, centre)
            p.setPen(QPen(QColor(0, 0, 0, 200), 1.4))
            p.setBrush(color)
            for pt in pts:
                p.drawEllipse(pt, 3.5, 3.5)
            for pl in (s.places if s.motion == MOVING else [{"lat": s.lat, "lon": s.lon}]):
                c = self.to_screen(pl["lat"], pl["lon"])
                for r, alpha in ((24, 60), (15, 120)):
                    p.setPen(QPen(theme.qcolor(theme.GOLD, alpha + 60), 2))
                    p.setBrush(theme.qcolor(theme.GOLD, alpha // 3))
                    p.drawEllipse(c, r, r)
        if self.moment is not None:
            self._draw_moment(p)
        self._draw_pins(p)
        p.end()

    def clusters(self):
        """Pins that would sit on top of each other, as one group each: [(point, [pins])].

        Each pin joins the first group within CLUSTER_PX of it. Groups are found through a grid of cells that size,
        so only the nine cells around a pin are looked at: smooth with thousands of pins, even mid-pinch."""
        w, h = self.width(), self.height()
        groups, cells = [], {}
        size = float(CLUSTER_PX)
        reach = CLUSTER_PX ** 2
        for a in self._order:
            pt = self.to_screen(a["lat"], a["lon"])
            x, y = pt.x(), pt.y()
            if not (-30 < x < w + 30 and -40 < y < h + 30):
                continue
            cx, cy = int(x // size), int(y // size)
            found = None
            for gx in (cx - 1, cx, cx + 1):
                for gy in (cy - 1, cy, cy + 1):
                    for g in cells.get((gx, gy), ()):
                        if (g[0].x() - x) ** 2 + (g[0].y() - y) ** 2 < reach and (found is None or g[2] < found[2]):
                            found = g
            if found is not None:
                found[1].append(a)
            else:
                g = (pt, [a], len(groups))
                groups.append(g)
                cells.setdefault((cx, cy), []).append(g)
        out = [(g[0], g[1]) for g in groups]
        self._groups = out
        return out

    def group_at(self, point, reach=16):
        """The pins under a point on the screen (the head of a pin, not its tip), or None."""
        groups = self._groups if self._groups is not None else self.clusters()
        for pt, members in groups:
            if (pt.x() - point.x()) ** 2 + (pt.y() - 18 - point.y()) ** 2 < reach ** 2:
                return pt, members
        return None

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        if event.buttons() != Qt.MouseButton.NoButton:
            return
        hit = self.group_at(event.position())
        if hit is None:
            QToolTip.hideText()
            return
        QToolTip.showText(event.globalPosition().toPoint(), pin_tip(hit[1]), self)

    def _draw_pins(self, p):
        groups = self.clusters()
        boxes = []
        for pt, members in groups:
            lead = members[0]
            self._pin(p, pt, category_color(lead["category"]), lead["alert"], len(members), lead["moving"],
                      lead["spot"] is self.selected)
            boxes.append(QRectF(pt.x() - 11, pt.y() - 31, 22, 31))
        if self.zoom < 15:
            return
        p.setFont(theme.ui_font(8, QFont.Weight.Bold))
        for pt, members in groups:
            kinds = {m["label"] for m in members}
            text = members[0]["label"] if len(kinds) == 1 else "%d devices" % len(members)
            if len(kinds) == 1 and len(members) > 1:
                text = "%d × %s" % (len(members), text)
            width = p.fontMetrics().horizontalAdvance(text) + 10
            for box in (QRectF(pt.x() + 12, pt.y() - 29, width, 16), QRectF(pt.x() - 12 - width, pt.y() - 29, width,
                                                                            16)):
                if all(not box.intersects(o) for o in boxes) and 0 <= box.left() and box.right() <= self.width():
                    boxes.append(box)
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(theme.qcolor(theme.BG, 205))
                    p.drawRoundedRect(box, 4, 4)
                    p.setPen(QColor(category_color(members[0]["category"])))
                    p.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
                    break

    @staticmethod
    def _pin(p, pt, color, strong, count=1, moving=False, picked=False):
        path = QPainterPath(QPointF(pt.x(), pt.y()))
        path.cubicTo(pt.x() - 3, pt.y() - 8, pt.x() - 10, pt.y() - 12, pt.x() - 10, pt.y() - 20)
        path.arcTo(QRectF(pt.x() - 10, pt.y() - 30, 20, 20), 180, -180)
        path.cubicTo(pt.x() + 10, pt.y() - 12, pt.x() + 3, pt.y() - 8, pt.x(), pt.y())
        p.setPen(QPen(QColor(theme.GOLD) if picked else QColor(0, 0, 0, 210), 2.4 if picked else 2))
        p.setBrush(QColor(color) if strong else theme.qcolor(color, 150))
        p.drawPath(path)
        center = QPointF(pt.x(), pt.y() - 20)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(theme.BG))
        if count > 1:
            p.drawEllipse(center, 7, 7)
            p.setPen(QColor(theme.TEXT))
            p.setFont(theme.ui_font(7.5 if count < 10 else 6.5, QFont.Weight.Bold))
            p.drawText(QRectF(center.x() - 8, center.y() - 7, 16, 14), Qt.AlignmentFlag.AlignCenter,
                       str(count) if count < 100 else "99+")
        elif moving:
            # A small ring, not a dot: this one was heard in more than one place.
            p.setPen(QPen(QColor(theme.BG), 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(center, 4, 4)
        else:
            p.drawEllipse(center, 3.5, 3.5)

    def _pick(self, lat, lon):
        here = self.to_screen(lat, lon)
        hit = self.group_at(here)
        if hit is None:
            self.picked.emit(None)
            return
        members = hit[1]
        spots = {id(m["spot"]) for m in members}
        if len(spots) > 1 and self.zoom < 18:
            # Several in one place: come closer so each gets its own pin.
            self.zoom_by(2, here)
            self.center = (members[0]["lat"], members[0]["lon"])
            self._groups = None
            self.update()
            return
        self.picked.emit(members[0]["spot"])


def pin_tip(members):
    """The tool tip of a pin: what it is and how often you passed it, or what a group of pins holds."""
    spots = []
    for m in members:
        if all(m["spot"] is not s for s in spots):
            spots.append(m["spot"])
    if len(spots) == 1:
        s = spots[0]
        lines = ["%s%s" % (s.label, " (alerted)" if s.alert else ""), s.name or s.address or "",
                 "Seen on %d drive%s · last %s" % (s.drives, "" if s.drives == 1 else "s", ago(s.last)),
                 "Click for every place it was heard"]
        return "\n".join(x for x in lines if x)
    kinds = {}
    for s in spots:
        kinds[s.label] = kinds.get(s.label, 0) + 1
    body = ["%d × %s" % (n, k) for k, n in sorted(kinds.items(), key=lambda kv: -kv[1])[:6]]
    if len(kinds) > 6:
        body.append("and %d more kinds" % (len(kinds) - 6))
    return "%d devices here\n%s\nClick to come closer" % (len(spots), "\n".join(body))


# The list
SORTS = (("Most drives", "drives", True), ("Last heard", "last", True), ("Most logged", "seen", True),
         ("Kind", "kind", False), ("Name", "name", False))
SPOT_ROLE = Qt.ItemDataRole.UserRole
SORT_ROLE = Qt.ItemDataRole.UserRole + 1


class SpotModel(QAbstractListModel):
    """One row per device; the delegate draws it as two lines that fit any width."""

    def __init__(self):
        super().__init__()
        self.rows = []
        self.now = time.time()
        self.sort_key = "drives"

    def set_rows(self, rows):
        self.beginResetModel()
        self.rows = rows
        self.now = time.time()
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        s = self.rows[index.row()]
        if role == SPOT_ROLE:
            return s
        if role == Qt.ItemDataRole.DisplayRole:
            return s.title
        if role == SORT_ROLE:
            k = self.sort_key
            if k == "drives":
                return (s.drives, s.alert, len(s.sightings), s.last or 0)
            if k == "last":
                return s.last or 0
            if k == "seen":
                return s.heard
            if k == "kind":
                return (-sightings.PRIORITY.get(s.category, 0), s.label, (s.name or s.address).lower())
            return ((s.name or "~" + s.address).lower(),)
        if role == Qt.ItemDataRole.ToolTipRole:
            return "%s%s%s\n%s\nSeen on %d drive%s, logged %d time%s · %s%s" % (
                s.label, " (alerted)" if s.alert else "", " · new on your last drive" if s.new else "",
                s.address or s.name, s.drives, "" if s.drives == 1 else "s",
                s.heard, "" if s.heard == 1 else "s", "moves" if s.motion == MOVING else "stays put",
                ("\n" + s.evidence) if s.evidence else "")
        return None


class SortProxy(QSortFilterProxyModel):
    def __init__(self):
        super().__init__()
        self.setSortRole(SORT_ROLE)

    def lessThan(self, left, right):
        a, b = left.data(SORT_ROLE), right.data(SORT_ROLE)
        try:
            return a < b
        except TypeError:
            return str(a) < str(b)


class SpotDelegate(QStyledItemDelegate):
    """Two lines per device: its name and how many drives; then its kind, whether it moves, and when it was last
    heard. A bar in the kind's colour down the left, solid when it raised an alert."""

    HEIGHT = 48

    def sizeHint(self, option, index):
        return QSize(200, self.HEIGHT)

    def paint(self, p, option, index):
        s = index.data(SPOT_ROLE)
        if s is None:
            return
        now = index.model().sourceModel().now if hasattr(index.model(), "sourceModel") else time.time()
        r = option.rect
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hover = bool(option.state & QStyle.StateFlag.State_MouseOver)
        p.fillRect(r, QColor(theme.ACCENT_TINT) if selected else QColor(theme.RAISED) if hover else
                   QColor(theme.PANEL if index.row() % 2 == 0 else theme.ALT))
        color = QColor(category_color(s.category))
        bar = QRectF(r.left() + 6, r.top() + 8, 4, r.height() - 16)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color if s.alert else theme.qcolor(category_color(s.category), 90))
        p.drawRoundedRect(bar, 2, 2)
        left = r.left() + 18
        right = r.right() - 10
        top = r.top() + 6
        # Right side first, so the name gets whatever is left.
        f1 = theme.ui_font(9, QFont.Weight.Bold)
        p.setFont(f1)
        drives = "%d drive%s" % (s.drives, "" if s.drives == 1 else "s")
        dw = p.fontMetrics().horizontalAdvance(drives)
        p.setPen(QColor(theme.GOLD if s.drives > 1 else theme.MUTED))
        p.drawText(QRectF(right - dw, top, dw, 18), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, drives)
        if s.new and right - dw - left > 120:
            # First heard on your latest drive: a small badge before the drive count.
            p.setFont(theme.ui_font(7, QFont.Weight.Bold))
            bw = p.fontMetrics().horizontalAdvance("NEW") + 10
            badge = QRectF(right - dw - 8 - bw, top + 2, bw, 14)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.qcolor(theme.GREEN, 50))
            p.drawRoundedRect(badge, 7, 7)
            p.setPen(QColor(theme.GREEN))
            p.drawText(badge, Qt.AlignmentFlag.AlignCenter, "NEW")
            dw += bw + 8
            p.setFont(f1)
        name = s.name or s.address or s.label
        font = theme.ui_font(10, QFont.Weight.DemiBold) if s.name else theme.mono_font(9.5, True)
        p.setFont(font)
        p.setPen(QColor(theme.GOLD if selected else theme.TEXT))
        room = max(0, right - dw - 10 - left)
        p.drawText(QRectF(left, top, room, 18), Qt.AlignmentFlag.AlignVCenter,
                   p.fontMetrics().elidedText(name, Qt.TextElideMode.ElideRight, int(room)))
        # Second line
        y = top + 20
        f2 = theme.ui_font(8.5)
        p.setFont(f2)
        fm = p.fontMetrics()
        last = ago(s.last, now)
        lw = fm.horizontalAdvance(last)
        p.setPen(QColor(theme.MUTED))
        p.drawText(QRectF(right - lw, y, lw, 16), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, last)
        kind = ("● " if s.alert else "○ ") + s.label
        room = max(0, right - lw - 10 - left)
        kind_text = fm.elidedText(kind, Qt.TextElideMode.ElideRight, int(room))
        kw = fm.horizontalAdvance(kind_text)
        p.setPen(color)
        p.drawText(QRectF(left, y, kw + 1, 16), Qt.AlignmentFlag.AlignVCenter, kind_text)
        rest = "  ·  " + ("moves" if s.motion == MOVING else "stays put")
        room2 = room - kw
        if room2 > fm.horizontalAdvance("  ·  moves"):
            p.setPen(QColor(theme.VIOLET if s.motion == MOVING else theme.FAINT))
            p.drawText(QRectF(left + kw, y, room2, 16), Qt.AlignmentFlag.AlignVCenter,
                       fm.elidedText(rest, Qt.TextElideMode.ElideRight, int(room2)))
        p.setPen(QPen(QColor(theme.LINE), 1))
        p.drawLine(r.left(), r.bottom(), r.right(), r.bottom())
        p.restore()


class KindChip(QPushButton):
    """A filter chip with the kind's own colour dot and how many there are."""

    def __init__(self, category, text, parent=None):
        super().__init__(text, parent)
        self.category = category
        self.setObjectName("filter")
        self.setCheckable(True)
        self.setChecked(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.color = category_color(category) if category else theme.GOLD
        self.setFont(theme.ui_font(8.5, QFont.Weight.DemiBold))
        c = QColor(self.color)
        tint = "rgba(%d,%d,%d,%d)" % (c.red(), c.green(), c.blue(), 38)
        edge = "rgba(%d,%d,%d,%d)" % (c.red(), c.green(), c.blue(), 150)
        pad = 22 if category else 10
        self.setStyleSheet(
            "QPushButton#filter { background: %s; border: 1px solid %s; border-radius: 12px;"
            " padding: 3px 10px 3px %dpx; color: %s; }"
            "QPushButton#filter:hover { border-color: %s; }"
            "QPushButton#filter:checked { background: %s; border-color: %s; color: %s; }" % (
                theme.RAISED, theme.LINE, pad, theme.FAINT, theme.FAINT, tint, edge, theme.TEXT))

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.category:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = QColor(self.color)
        if not self.isChecked():
            c.setAlpha(90)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c)
        p.drawEllipse(QPointF(12, self.height() / 2), 4, 4)
        p.end()


class PlaceRow(QFrame):
    """One place a device was heard from: where, and how often. A click (or a tap) shows it up close.
    Two lines that end in … when narrow, so nothing is ever cut off on a turned screen."""

    def __init__(self, first, second, on_click, parent=None):
        super().__init__(parent)
        self.setObjectName("placeRow")
        self.on_click = on_click
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Show this place up close")
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setStyleSheet("QFrame#placeRow { background: %s; border: 1px solid %s; border-radius: 8px; }"
                           "QFrame#placeRow:hover { border-color: %s; }" % (theme.RAISED, theme.LINE, theme.GOLD_DIM))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 5, 10, 5)
        lay.setSpacing(1)
        self.top = ElideLabel(first)
        self.top.setFont(theme.ui_font(9, QFont.Weight.DemiBold))
        self.bottom = ElideLabel(second)
        self.bottom.setFont(theme.ui_font(8.5))
        self.bottom.setStyleSheet("color: %s;" % theme.MUTED)
        for w in (self.top, self.bottom):
            w.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            lay.addWidget(w)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.on_click()
        super().mouseReleaseEvent(event)


class Fact(QFrame):
    """A small number with its name: one cell of the details."""

    def __init__(self, title, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 6, 10, 6)
        lay.setSpacing(0)
        lay.addWidget(label(title.upper(), "statLabel", 7.5, QFont.Weight.DemiBold))
        self.value = label("—", "statValue", 14, QFont.Weight.Bold)
        lay.addWidget(self.value)

    def set(self, text, color=None):
        self.value.setText(str(text))
        self.value.setStyleSheet("color: %s;" % (color or theme.TEXT))


class SightingsPage(Page):
    title = "Sightings"
    built = Signal(object, object)       # atlas, error

    def __init__(self, ctl, parent=None):
        super().__init__(ctl, parent)
        self.atlas = None
        self.view = []                   # the devices that pass the filters
        self.picked_spot = None
        self.only = None                 # set of categories, or None for every kind
        self._loading = False
        self._pending = False
        self._sig = None
        self._checked = 0.0
        self._portrait = None
        self.chips = {}
        self.built.connect(self._built)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 10, 14, 10)
        root.setSpacing(8)

        # Filters: one row on a wide screen, as many as it takes on a narrow one.
        tools = QWidget()
        tools.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        tf = FlowLayout(tools, 6, 6)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find a name, address or vendor")
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(150)
        self.search.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.search.textChanged.connect(lambda _t: self.apply(fit=True))
        tf.addWidget(self.search)
        self.when = QComboBox()
        for text, days in TIMES:
            self.when.addItem(text, days)
        self.when.currentIndexChanged.connect(lambda _i: self.apply(fit=True))
        tf.addWidget(self.when)
        self.drive = QComboBox()
        self.drive.addItem("Every drive", None)
        self.drive.setMaximumWidth(220)
        self.drive.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.drive.setMinimumContentsLength(12)
        self.drive.currentIndexChanged.connect(lambda _i: self.apply(fit=True))
        tf.addWidget(self.drive)
        self.motion = QComboBox()
        for text, value in MOTIONS:
            self.motion.addItem(text, value)
        self.motion.setToolTip("Stays put: a camera, a skimmer. Moves: a tag, a drone, a body camera.")
        self.motion.currentIndexChanged.connect(lambda _i: self.apply(fit=True))
        tf.addWidget(self.motion)
        self.b_alerts = button("Alerted only", "filter", lambda: self.apply(fit=True), checkable=True)
        self.b_alerts.setToolTip("Only what raised an alert on a drive, not everything a signature matched")
        self.b_repeat = button("2+ drives", "filter", lambda: self.apply(fit=True), checkable=True)
        self.b_repeat.setToolTip("Only what was heard on more than one drive: the things you keep passing")
        self.b_new = button("New", "filter", lambda: self.apply(fit=True), checkable=True)
        self.b_new.setToolTip("Only what was first heard on your latest drive")
        self.b_hidden = button("Hidden", "filter", lambda: self.apply(fit=True), checkable=True)
        self.b_hidden.setToolTip("The devices you hid. Pick one and press Show again to put it back on the map.")
        root.addWidget(tools)

        self.kinds = QWidget()
        self.kinds.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self.kind_flow = FlowLayout(self.kinds, 6, 6)
        for b in (self.b_alerts, self.b_repeat, self.b_new, self.b_hidden):
            b.setFont(theme.ui_font(8.5, QFont.Weight.DemiBold))
            b.setStyleSheet("QPushButton#filter { padding: 3px 10px; border-radius: 12px; }")
            self.kind_flow.addWidget(b)
        rule = QFrame()
        rule.setFixedSize(1, 18)
        rule.setStyleSheet("background: %s;" % theme.LINE)
        self.kind_flow.addWidget(rule)
        root.addWidget(self.kinds)

        self.summary = label("", "muted", 9, wrap=True)    # wraps on a narrow screen instead of being cut off
        self.summary.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        root.addWidget(self.summary)

        # Empty state, then the map and the list
        self.stack = QStackedWidget()
        root.addWidget(self.stack, 1)
        empty = QWidget()
        el = QVBoxLayout(empty)
        el.addStretch(1)
        self.empty_title = label("Nothing sighted yet", None, 15, QFont.Weight.Bold)
        self.empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        el.addWidget(self.empty_title)
        self.empty_text = label("Drive with Wardrive or Recon on. Every alert and detection from every drive lands "
                                "here: Flock and Ring cameras, ALPR, trackers, drones and more, each where it was "
                                "heard, and how many drives you passed it on.", "help", 10, wrap=True)
        self.empty_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_text.setMaximumWidth(520)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.empty_text)
        row.addStretch(1)
        el.addLayout(row)
        el.addStretch(2)
        self.stack.addWidget(empty)

        self.split = QSplitter(Qt.Orientation.Horizontal)
        self.split.setChildrenCollapsible(False)
        self.split.setHandleWidth(6)
        self.map = SightingsMap()
        self.map.picked.connect(self._map_picked)
        self.map.b_fit.clicked.connect(self.fit)
        self.split.addWidget(self.map)
        self.side = QStackedWidget()
        self.side.setMinimumWidth(250)
        self.side.addWidget(self._list_panel())
        self.side.addWidget(self._detail_panel())
        self.split.addWidget(self.side)
        self.stack.addWidget(self.split)

        QShortcut(QKeySequence("Ctrl+F"), self, activated=self.search.setFocus)
        QShortcut(QKeySequence("Escape"), self, activated=self.back)
        QShortcut(QKeySequence("F"), self, activated=self.fit)

    # Panels
    def _list_panel(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        top = QHBoxLayout()
        top.setSpacing(6)
        self.count_label = label("", "section", 8.5)
        top.addWidget(self.count_label)
        top.addStretch(1)
        top.addWidget(label("Sort", "muted", 8.5))
        self.sort = QComboBox()
        for text, key, _down in SORTS:
            self.sort.addItem(text, key)
        self.sort.currentIndexChanged.connect(self._resort)
        top.addWidget(self.sort)
        lay.addLayout(top)
        self.model = SpotModel()
        self.proxy = SortProxy()
        self.proxy.setSourceModel(self.model)
        t = self.table = QListView()
        t.setObjectName("spots")
        t.setModel(self.proxy)
        t.setItemDelegate(SpotDelegate(t))
        t.setUniformItemSizes(True)
        t.setMouseTracking(True)
        t.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        t.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        t.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        t.setStyleSheet("QListView#spots { background: %s; border: 1px solid %s; border-radius: 10px; padding: 0; }"
                        % (theme.PANEL, theme.LINE))
        t.selectionModel().currentRowChanged.connect(self._row_changed)
        t.clicked.connect(lambda index: self.open_spot(self._spot_at(index), zoom=False))
        t.activated.connect(lambda index: self.open_spot(self._spot_at(index), zoom=True))
        lay.addWidget(t, 1)
        self._resort()
        return w

    def _resort(self, _index=None):
        key = self.sort.currentData()
        down = next(d for _t, k, d in SORTS if k == key)
        self.model.sort_key = key
        self.proxy.invalidate()
        self.proxy.sort(0, Qt.SortOrder.DescendingOrder if down else Qt.SortOrder.AscendingOrder)

    def _detail_panel(self):
        outer = QWidget()
        ol = QVBoxLayout(outer)
        ol.setContentsMargins(0, 0, 0, 0)
        ol.setSpacing(6)
        top = QHBoxLayout()
        top.addWidget(button("‹  Every device", None, self.back))
        top.addStretch(1)
        self.b_copy = button("Copy address", None, self._copy)
        top.addWidget(self.b_copy)
        ol.addLayout(top)
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(2, 2, 8, 2)
        lay.setSpacing(8)
        self.d_kind = label("", None, 9, QFont.Weight.Bold)
        lay.addWidget(self.d_kind)
        self.d_title = label("", None, 14, QFont.Weight.Bold, wrap=True)
        self.d_title.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(self.d_title)
        self.d_sub = label("", "muted", 9, wrap=True)
        self.d_sub.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(self.d_sub)
        # What it is, in plain words: the first thing to know about a pin on the map.
        self.d_about = label("", "help", 9, wrap=True)
        self.d_about.setObjectName("about")
        self.d_about.setStyleSheet("QLabel#about { background: %s; border: 1px solid %s; border-radius: 8px;"
                                   " padding: 7px 9px; color: %s; }" % (theme.RAISED, theme.LINE, theme.TEXT))
        lay.addWidget(self.d_about)
        acts = QWidget()
        acts.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        af = FlowLayout(acts, 0, 6)
        self.b_where = button("Copy location", None, self._copy_where)
        self.b_where.setToolTip("Copy where it is, as latitude, longitude")
        af.addWidget(self.b_where)
        self.b_hide = button("Hide", None, self._toggle_hidden)
        self.b_hide.setToolTip("Keep it off the map and the list: a neighbour's doorbell you pass every day. "
                               "The Hidden filter shows it again.")
        af.addWidget(self.b_hide)
        lay.addWidget(acts)
        grid = QGridLayout()
        grid.setSpacing(6)
        self.f_drives, self.f_seen = Fact("Drives"), Fact("Times logged")
        self.f_places, self.f_best = Fact("Places"), Fact("Best signal")
        for i, f in enumerate((self.f_drives, self.f_seen, self.f_places, self.f_best)):
            grid.addWidget(f, i // 2, i % 2)
        lay.addLayout(grid)
        self.d_facts = label("", None, 9, wrap=True)
        self.d_facts.setTextFormat(Qt.TextFormat.RichText)
        self.d_facts.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(self.d_facts)
        self.d_places_title = label("PLACES IT WAS HEARD", "section", 8.5)
        lay.addWidget(self.d_places_title)
        self.d_places = QVBoxLayout()
        self.d_places.setSpacing(4)
        lay.addLayout(self.d_places)
        lay.addWidget(label("DRIVES IT WAS ON", "section", 8.5))
        self.d_drives = QVBoxLayout()
        self.d_drives.setSpacing(4)
        lay.addLayout(self.d_drives)
        lay.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(inner)
        ol.addWidget(scroll, 1)
        return outer

    # Header buttons, shown by the main window
    def actions(self):
        self.b_rescan = button("Rescan logs", None, lambda: self.load(force=True))
        self.b_export = button("Export", "primary")
        menu = QMenu(self.b_export)
        menu.addAction("Google Earth (KML)", lambda: self.export("kml"))
        menu.addAction("GeoJSON (QGIS, uMap, geojson.io)", lambda: self.export("geojson"))
        menu.addAction("Spreadsheet (CSV)", lambda: self.export("csv"))
        self.b_export.setMenu(menu)
        self.b_export.setEnabled(False)
        return [self.b_rescan, self.b_export]

    # Loading
    def _signature(self):
        files = sightings.live_logs(self.ctl.root) + sightings.wigle_logs(self.ctl.root)
        return [(str(p), sightings.Cache.stamp(p)) for p in files]

    def load(self, force=False):
        sig = self._signature()
        if not force and sig == self._sig and self.atlas is not None:
            return
        if self._loading:
            self._pending = True
            return
        self._loading = True
        self._sig = sig
        self.summary.setText("Reading %d log%s…" % (len(sig), "" if len(sig) == 1 else "s"))
        root = self.ctl.root

        def work():
            try:
                atlas, error = sightings.shared(root, force=force), None
            except Exception as exc:      # a broken log must never take the window down
                atlas, error = None, exc
            self.built.emit(atlas, error)

        threading.Thread(target=work, daemon=True, name="sightings").start()

    def load_now(self):
        """The same as load(), on this thread: for tests and the screenshot script."""
        self._sig = self._signature()
        self._built(sightings.shared(self.ctl.root), None)

    def _built(self, atlas, error):
        self._loading = False
        if error is not None:
            self.summary.setText("Could not read the logs: %s" % error)
        else:
            first = self.atlas is None
            if atlas is not self.atlas:
                self.map.set_tracks(atlas.tracks)
            self.atlas = atlas
            self._fill_drives()
            self.apply(fit=first)
        if self._pending:
            self._pending = False
            self.load()

    def _fill_drives(self):
        keep = self.drive.currentData()
        self.drive.blockSignals(True)
        self.drive.clear()
        self.drive.addItem("Every drive", None)
        for s in sorted(self.atlas.drives, key=lambda s: -(s.start or 0)):
            self.drive.addItem(("Recon · " if s.kind == "recon" else "") + s.title, s.key)
        i = self.drive.findData(keep)
        self.drive.setCurrentIndex(max(0, i))
        self.drive.blockSignals(False)

    # Filters
    def _filters(self, with_kinds=True):
        days = self.when.currentData()
        key = self.drive.currentData()
        session = self.atlas.session_by_key(key) if key is not None and self.atlas else None
        return {"categories": self.only if with_kinds else None, "alerts_only": self.b_alerts.isChecked(),
                "since": time.time() - days * 86400 if days else None,
                "session": session.id if session is not None else None,
                "search": self.search.text(), "repeat": self.b_repeat.isChecked(),
                "motion": self.motion.currentData(), "hidden": self.b_hidden.isChecked(),
                "new": self.b_new.isChecked()}

    def _fill_kinds(self, counts):
        """One chip per kind there is, with how many pass the other filters; kinds never seen get none."""
        present = set(self.atlas.categories()) if self.atlas else set()
        order = sorted(present, key=lambda c: (-sightings.PRIORITY.get(c, 0), sightings.label_of(c)))
        if list(self.chips) != ["*"] + order:
            while self.kind_flow.count() > FIXED_CHIPS:
                item = self.kind_flow.takeAt(FIXED_CHIPS)
                if item.widget():
                    item.widget().deleteLater()
            self.chips = {}
            everything = KindChip(None, "All")
            everything.clicked.connect(self._all_kinds)
            self.kind_flow.addWidget(everything)
            self.chips["*"] = everything
            for c in order:
                chip = KindChip(c, "")
                chip.clicked.connect(lambda _=False, c=c: self._kind_clicked(c))
                chip.setToolTip("Show %s. With every kind on, a click shows this kind alone." %
                                sightings.plural_of(c).lower())
                self.kind_flow.addWidget(chip)
                self.chips[c] = chip
        total = 0
        for c in order:
            chip = self.chips[c]
            n = counts.get(c, 0)
            total += n
            chip.setText("%s  %d" % (sightings.short_of(c), n))
            chip.setChecked(self.only is None or c in self.only)
            chip.setVisible(n > 0 or (self.only is not None and c in self.only))
        self.chips["*"].setChecked(self.only is None)
        self.chips["*"].setText("All  %d" % total)
        self.kinds.updateGeometry()

    def _all_kinds(self):
        self.only = None
        self.apply(fit=True)

    def _kind_clicked(self, category):
        present = [c for c in self.chips if c != "*"]
        if self.only is None:
            self.only = {category}            # every kind on: show this one alone
        elif category in self.only:
            self.only.discard(category)
            if not self.only:
                self.only = None
        else:
            self.only.add(category)
            if set(present) <= self.only:
                self.only = None
        self.apply(fit=True)

    def set_kinds(self, categories):
        """Show only these kinds (None for every kind)."""
        self.only = set(categories) if categories else None
        self.apply(fit=True)

    def apply(self, fit=False):
        if self.atlas is None:
            return
        if not self.atlas.spots:
            self.stack.setCurrentIndex(0)
            self._fill_kinds({})
            n = len(self.atlas.files)
            self.summary.setText("%d log%s read, nothing sighted in them yet." % (n, "" if n == 1 else "s")
                                 if n else "No logs yet.")
            if hasattr(self, "b_export"):
                self.b_export.setEnabled(False)
            return
        self.stack.setCurrentIndex(1)
        hidden = len(self.atlas.hidden)
        if not hidden and self.b_hidden.isChecked():
            self.b_hidden.setChecked(False)
        self.b_hidden.setText("Hidden  %d" % hidden)
        self.b_hidden.setVisible(bool(hidden))
        has_new = any(s.new for s in self.atlas.spots)
        if not has_new and self.b_new.isChecked():
            self.b_new.setChecked(False)
        self.b_new.setVisible(has_new)
        unkinded = self.atlas.filter(**self._filters(with_kinds=False))
        self._fill_kinds(self.atlas.categories(unkinded))
        self.view = [s for s in unkinded if self.only is None or s.category in self.only]
        self.model.set_rows(self.view)
        self.map.set_pins(self.atlas.pins(self.view))
        if hasattr(self, "b_export"):
            self.b_export.setEnabled(bool(self.view))
        self._summarise()
        if self.picked_spot is not None:
            match = next((s for s in self.view if s.key == self.picked_spot.key), None)
            if match is None:
                self.back()
            else:
                self.open_spot(match, zoom=False)
        if self.picked_spot is None:
            self._light_drive()
        if fit and self.picked_spot is None:
            self.fit()

    def _light_drive(self):
        """The drive picked in the drive filter, lit on the map; none when every drive is shown."""
        key = self.drive.currentData()
        session = self.atlas.session_by_key(key) if key is not None and self.atlas else None
        self.map.moment = None
        self.map.set_lit({session.id} if session is not None else ())

    def _summarise(self):
        a, v = self.atlas, self.view
        alerted = sum(s.alert for s in v)
        repeat = sum(s.drives > 1 for s in v)
        moving = sum(s.motion == MOVING for s in v)
        drives = len({sid for s in v for sid in s.sessions})
        firsts = [s.first for s in v if s.first]
        span = ""
        if firsts:
            span = " · since %s" % when(min(firsts), "%d %b %Y")
        text = "{:,} device{} · {:,} alerted · {:,} on 2+ drives · {:,} moving · from {:,} drive{}{}".format(
            len(v), "" if len(v) == 1 else "s", alerted, repeat, moving, drives, "" if drives == 1 else "s", span)
        new = sum(s.new for s in v)
        if new:
            text += " · {:,} new on your last drive".format(new)
        if a.archived:
            text += " · {:,} deleted log{} kept".format(a.archived, "" if a.archived == 1 else "s")
        if a.errors:
            text += " · %d log%s could not be read" % (len(a.errors), "" if len(a.errors) == 1 else "s")
        self.summary.setText(text)
        self.count_label.setText("{:,} DEVICE{}".format(len(v), "" if len(v) == 1 else "S"))
        self.summary.setToolTip("\n".join("%s: %s" % e for e in a.errors))

    # Picking
    def _spot_at(self, index):
        if not index.isValid():
            return None
        return index.data(SPOT_ROLE)

    def _row_changed(self, current, _previous):
        spot = self._spot_at(current)
        if spot is not None and spot is not self.picked_spot:
            self.map.select(spot)
            self._center_on(spot)

    def _map_picked(self, spot):
        if spot is None:
            if self.picked_spot is not None:
                self.back()
            return
        self.open_spot(spot, zoom=False)

    def _center_on(self, spot):
        pts = [(x[0], x[1]) for x in spot.sightings]
        w, h = self.map.width(), self.map.height()
        inside = all(0 <= p.x() <= w and 0 <= p.y() <= h for p in (self.map.to_screen(*pt) for pt in pts))
        if not inside:
            if len(pts) > 1:
                self.map.fit(pts, margin=70, max_zoom=max(16, self.map.zoom))
            else:
                self.map.center = pts[0]
                self.map.update()

    def open_spot(self, spot, zoom=True):
        if spot is None:
            return
        self.picked_spot = spot
        self.map.select(spot)
        self.map.moment = None
        self.map.set_lit(spot.sessions)
        color = category_color(spot.category)
        self.d_kind.setText(("ALERTED · " if spot.alert else "DETECTED · ") + spot.label.upper())
        self.d_kind.setStyleSheet("color: %s;" % color)
        self.d_title.setText(spot.name or spot.address or spot.label)
        bits = [b for b in (spot.address if spot.name else "", spot.vendor, spot.owner and "Owner %s" % spot.owner,
                            spot.remote_id and "Remote ID %s" % spot.remote_id) if b]
        self.d_sub.setText(" · ".join(bits))
        self.d_sub.setVisible(bool(bits))
        about = spot.about
        if spot.new:
            about = ("New: first heard on your latest drive. " + about).strip()
        self.d_about.setText(about)
        self.d_about.setVisible(bool(about))
        self.b_copy.setEnabled(bool(spot.address))
        self.b_where.setEnabled(spot.lat is not None)
        self.b_hide.setText("Show again" if spot.hidden else "Hide")
        self.f_drives.set(spot.drives, theme.GOLD if spot.drives > 1 else None)
        self.f_seen.set("{:,}".format(spot.heard))
        self.f_places.set(len(spot.places))
        self.f_best.set("%d dBm" % spot.best if spot.best is not None else "—",
                        theme.rssi_color(spot.best) if spot.best is not None else None)
        moving = spot.motion == MOVING
        rows = [("Moves" if moving else "Stays put",
                 ("heard %s apart" % metres(spot.spread)) if moving else
                 ("about here: %.5f, %.5f" % (spot.lat, spot.lon))),
                ("Confidence", sightings.CONFIDENCE_NAMES.get(spot.confidence, spot.confidence)),
                ("Why", spot.evidence or "—"),
                ("First heard", when(spot.first)),
                ("Last heard", "%s (%s)" % (when(spot.last), ago(spot.last))),
                ("Found in", ", ".join({"drive": "Drive Alerts", "recon": "Recon", "log": "WiGLE log"}.get(x, x)
                                        for x in sorted(spot.sources)))]
        if spot.following:
            rows.insert(1, ("Travelled with you", "it was heard for a long way along your route"))
        if spot.security:
            rows.append(("Security", spot.security))
        if spot.channel:
            rows.append(("Channel", str(spot.channel)))
        self.d_facts.setText("<table cellspacing=0 cellpadding=2>%s</table>" % "".join(
            "<tr><td style='color:%s; padding-right:10px'>%s</td><td>%s</td></tr>" % (
                theme.MUTED, k, v.replace("&", "&amp;").replace("<", "&lt;")) for k, v in rows))
        self._fill_spot_places(spot)
        self._fill_spot_drives(spot)
        self.side.setCurrentIndex(1)
        if zoom:
            pts = [(x[0], x[1]) for x in spot.sightings]
            self.map.fit(pts, margin=70, max_zoom=17)
        else:
            self._center_on(spot)

    @staticmethod
    def _clear(layout):
        while layout.count():
            item = layout.takeAt(0)
            if item.widget():
                item.widget().hide()         # gone from sight now, not when the event loop gets round to it
                item.widget().deleteLater()

    def _fill_spot_places(self, spot):
        """Every place it was heard from, most heard first: a click shows that place up close."""
        self._clear(self.d_places)
        places = spot.places or []
        many = len(places) > 1 or spot.motion == MOVING
        self.d_places_title.setVisible(many)
        if not many:
            return
        for i, pl in enumerate(places[:PLACES_SHOWN]):
            drives = len(pl["sessions"])
            first = "%s  ·  %.5f, %.5f" % ("Most heard" if i == 0 else "Place %d" % (i + 1), pl["lat"], pl["lon"])
            second = "%d time%s on %d drive%s%s · last %s" % (
                pl["count"], "" if pl["count"] == 1 else "s", drives, "" if drives == 1 else "s",
                " · best %d dBm" % pl["best"] if pl.get("best") is not None else "", ago(pl["last"]))
            row = PlaceRow(first, second, lambda pl=pl: self._show_place(pl))
            self.d_places.addWidget(row)
        if len(places) > PLACES_SHOWN:
            self.d_places.addWidget(label("and %d more places, all on the map" % (len(places) - PLACES_SHOWN),
                                          "muted", 8.5))

    def _show_place(self, pl):
        self.map.follow(False)
        self.map.center = (pl["lat"], pl["lon"])
        self.map.set_zoom(max(17, round(self.map.zoom)))
        self.map.update()

    def _fill_spot_drives(self, spot):
        self._clear(self.d_drives)
        per = {}
        for lat, lon, t, rssi, sid in spot.sightings:
            e = per.setdefault(sid, [0, None, t, []])
            e[0] += 1
            if rssi is not None and (e[1] is None or rssi > e[1]):
                e[1] = rssi
            e[2] = min(e[2], t)
            e[3].append((lat, lon))
        for sid, (count, best, first, pts) in sorted(per.items(), key=lambda kv: -kv[1][2]):
            session = self.atlas.session(sid) if self.atlas else None
            title = session.title if session else when(first)
            if session is not None and session.kind == "recon":
                title = "Recon · " + title
            if session is not None and session.archived:
                title += "  (log deleted, kept here)"
            row = QWidget()
            rl = QHBoxLayout(row)
            rl.setContentsMargins(0, 0, 0, 0)
            rl.setSpacing(4)
            b = PlaceRow(title, "%d time%s%s" % (count, "" if count == 1 else "s",
                                                 " · best %d dBm" % best if best is not None else ""),
                         lambda pts=pts, sid=sid, first=first: self._show_drive(sid, pts, first))
            b.setToolTip("Show where it was heard on this drive")
            rl.addWidget(b, 1)
            if session is not None and session.wigle_files:
                go = button("Analyze ›", None, lambda _=False, s=session: self._analyze(s))
                go.setToolTip("Open this whole drive on the Analyze page")
                go.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
                rl.addWidget(go)
            self.d_drives.addWidget(row)

    def _show_drive(self, sid, pts, first):
        """This drive lit, and where it was first heard on it marked with the time."""
        self.map.set_lit({sid})
        spot = self.picked_spot
        at = min((x for x in spot.sightings if x[4] == sid), key=lambda x: x[2]) if spot is not None else None
        self.map.moment = (at[0], at[1], "Heard here · %s" % when(first, "%d %b, %H:%M")) if at else None
        self.map.fit(pts, margin=70, max_zoom=17)
        self.map.update()

    def _analyze(self, session):
        w = self.window()
        if hasattr(w, "analyze") and session.wigle_files:
            w.analyze(session.wigle_files)

    def back(self):
        self.picked_spot = None
        self.map.select(None)
        self.side.setCurrentIndex(0)
        self.table.clearSelection()
        if self.atlas is not None:
            self._light_drive()

    def _copy(self):
        if self.picked_spot is not None and self.picked_spot.address:
            QGuiApplication.clipboard().setText(self.picked_spot.address)
            self._toast("Copied %s" % self.picked_spot.address, theme.GREEN)

    def _copy_where(self):
        s = self.picked_spot
        if s is not None and s.lat is not None:
            text = "%.6f, %.6f" % (s.lat, s.lon)
            QGuiApplication.clipboard().setText(text)
            self._toast("Copied %s" % text, theme.GREEN)

    def _toggle_hidden(self):
        s = self.picked_spot
        if s is None or self.atlas is None:
            return
        hide = not s.hidden
        try:
            sightings.set_hidden(self.ctl.root, [s.key], hide)
        except Exception as exc:     # a full or read-only disk: say so, keep the page as it is
            self._toast("Could not save: %s" % exc, theme.RED)
            return
        for spot in self.atlas.spots:
            if spot.key == s.key:
                spot.hidden = hide
        self.back()
        self._toast(("Hid %s. The Hidden filter shows it again." if hide else "%s is back on the map.") %
                    (s.name or s.address or s.label), theme.GOLD if hide else theme.GREEN, 5)
        self.apply()

    def fit(self):
        pts = self.atlas.bounds(self.view) if self.atlas else []
        if pts:
            self.map.fit(pts, margin=50, max_zoom=17)

    # Export
    def export(self, fmt="kml", open_folder=False):
        if not self.view:
            return None
        try:
            path = sightings.export(self.view, self.ctl.root, fmt)
        except OSError as exc:
            self._toast("Could not save: %s" % exc, theme.RED)
            return None
        self.last_export = path
        self._toast("Saved %d device%s: %s" % (len(self.view), "" if len(self.view) == 1 else "s", path),
                    theme.GREEN, 6)
        if open_folder:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent.resolve())))
        return path

    def _toast(self, text, color=theme.GOLD, seconds=3.5):
        w = self.window()
        if hasattr(w, "toast"):
            w.toast(text, color, seconds)

    # Shape: beside on a wide screen, stacked on a tall one
    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._reshape()

    def _reshape(self):
        w, h = self.width(), self.height()
        # A short landscape page (800 x 480) keeps the map beside the list: stacked, the two would not fit its height.
        portrait = w < 560 or w < h * 1.05 or (w < 720 and h >= 480)
        if portrait == self._portrait:
            return
        self._portrait = portrait
        if portrait:
            self.split.setOrientation(Qt.Orientation.Vertical)
            self.side.setMinimumWidth(0)
            self.side.setMinimumHeight(190)
            self.split.setSizes([int(h * 0.55), int(h * 0.45)])
        else:
            self.split.setOrientation(Qt.Orientation.Horizontal)
            self.side.setMinimumHeight(0)
            self.side.setMinimumWidth(300)        # room for "‹  Every device" and "Copy address" side by side
            self.split.setSizes([int(w * 0.6), int(w * 0.4)])

    def minimumSizeHint(self):
        return QSize(360, 420)

    # Page life
    def shown(self):
        self._checked = time.monotonic()
        self.load()

    def refresh(self):
        if time.monotonic() - self._checked >= RESCAN_S:
            self._checked = time.monotonic()
            self.load()
