"""The log analyzer on the Logs page: one log (or several, merged) with every kind of radio in its own section.

Overview first, then Alerted, Wi-Fi, Bluetooth, Cell, LoRa and Aircraft. Each section is a sortable list that never
scrolls sideways (the least important columns step aside on a narrow or portrait screen), a search box, filters
built from what is actually in the log, the details of whatever is picked, and a map of everything that passed the
filters. The list, the map and the details sit side by side on a wide screen and stack on a tall one.
"""

from pathlib import Path
import threading
import time

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSize, QSortFilterProxyModel, QTimer, Qt, Signal
from PySide6.QtGui import (QAction, QColor, QFont, QFontMetrics, QGuiApplication, QKeySequence, QPainter, QPen,
                           QShortcut)
from PySide6.QtWidgets import (QAbstractItemView, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QMenu, QPushButton, QScrollArea, QSplitter, QStackedWidget, QStyle, QStyleOptionButton,
                               QTableView, QVBoxLayout, QWidget)

from . import logbook, theme
from .analyzepage import Elide
from .charts import category_color, security_color
from .logbook import FLAG, MONO, NUM, RSSI, TIME
from .tilemap import TileMap
from .widgets import button, label

SECTION_COLORS = {"alert": theme.RED, "wifi": theme.WIFI_COLOR, "ble": theme.BLE_COLOR, "cell": theme.AMBER,
                  "lora": theme.GREEN, "air": theme.CYAN}
SECTION_MARKS = {"overview": "◎", "alerted": "▲", "wifi": "◉", "bluetooth": "ᛒ", "cell": "▮", "lora": "≋",
                 "aircraft": "✈"}
COLUMN_CAP = {MONO: 160, NUM: 90, RSSI: 70, TIME: 130, FLAG: 200}
LEVEL_COLORS = {"bad": theme.RED, "warn": theme.AMBER, "ok": theme.GREEN, "info": theme.BLUE}
FLAG_COLORS = {"Open": theme.RED, "WEP": theme.RED, "Old WPA": theme.RED, "WPS": theme.AMBER, "Alert": theme.RED,
               "Following": theme.RED, "Emergency": theme.RED, "Hijack": theme.RED, "Radio failure": theme.RED,
               "Recon match": theme.AMBER, "Travelled with you": theme.AMBER, "Likely military": theme.AMBER,
               "Detection": theme.AMBER}
EMPTY_TEXT = {"lora": "No LoRa nodes in this log. Plug in a LoRa radio to hear Meshtastic, MeshCore and LoRaWAN.",
              "aircraft": "No aircraft in this log. Plug in an RTL-SDR to hear ADS-B.",
              "alerted": "Nothing flagged. Drive Alerts and Recon found nothing on this drive.",
              "cell": "No cell towers in this log.",
              "wifi": "No Wi-Fi networks in this log.",
              "bluetooth": "No Bluetooth devices in this log."}
PORTRAIT_RATIO = 1.0      # taller than wide: stack the list over the map
NARROW = 640              # narrower than this: stack too


def row_color(section, row):
    """The colour of one row's dot on the map and its mark in the list."""
    if section.key == "wifi":
        return theme.BAND_COLORS.get(row.get("band_key"), theme.WIFI_COLOR)
    if section.key == "bluetooth":
        return theme.BT_COLOR if row.get("kind") == "BT" else theme.BLE_COLOR
    if section.key == "alerted":
        return category_color(row.get("category"))
    return SECTION_COLORS.get(section.color, theme.TEXT)


def stamp(epoch):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(epoch)) if epoch else ""


def short_stamp(epoch, today=None):
    if not epoch:
        return ""
    t = time.localtime(epoch)
    return time.strftime("%H:%M:%S" if time.strftime("%Y%m%d", t) == today else "%b %d %H:%M", t)


def show_value(key, value):
    if value is None or value == "" or value == []:
        return ""
    if key in ("first", "last") and isinstance(value, (int, float)):
        return stamp(value)
    if key in ("best", "weakest") and isinstance(value, (int, float)):
        return "%d dBm" % round(value)
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, (list, tuple)):
        return ", ".join(str(v) for v in value)
    if isinstance(value, float):
        return ("%.1f" % value).rstrip("0").rstrip(".")
    if isinstance(value, int):
        return "{:,}".format(value)
    return str(value)


# The list
class RowsModel(QAbstractTableModel):
    def __init__(self):
        super().__init__()
        self.section = None
        self.rows = []
        self.columns = []
        self._today = time.strftime("%Y%m%d")

    def set_section(self, section):
        self.beginResetModel()
        self.section = section
        self.rows = section.rows if section else []
        self.columns = section.columns if section else []
        self._today = time.strftime("%Y%m%d")
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.columns)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and 0 <= section < len(self.columns):
            if role == Qt.ItemDataRole.DisplayRole:
                return self.columns[section].title
            if role == Qt.ItemDataRole.TextAlignmentRole and self.columns[section].type in (NUM, RSSI):
                return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        row = self.rows[index.row()]
        col = self.columns[index.column()]
        value = row.get(col.key)
        if role == Qt.ItemDataRole.DisplayRole:
            if col.type == TIME:
                return short_stamp(value, self._today)
            if col.type == RSSI:
                return "" if value is None else "%d" % round(value)
            if col.type == FLAG:
                return " · ".join(value or ())
            if col.key in ("name", "callsign") and not value:
                return "(hidden)" if self.section.key == "wifi" else "(none)"
            return show_value(col.key, value)
        if role == Qt.ItemDataRole.UserRole:      # sorting
            if col.type == FLAG:
                return len(value or ())
            if value is None:
                return float("-inf") if col.type in (NUM, RSSI, TIME) else ""
            if col.type in (NUM, RSSI, TIME):
                return value if isinstance(value, (int, float)) else float("-inf")
            return str(value).lower()
        if role == Qt.ItemDataRole.ForegroundRole:
            if col.type == RSSI:
                return QColor(theme.rssi_color(value))
            if col.key == "security":
                return QColor(security_color(value))
            if col.key == "band":
                return QColor(theme.BAND_COLORS.get(row.get("band_key"), theme.TEXT))
            if col.type == FLAG and value:
                for f in value:
                    if f in FLAG_COLORS:
                        return QColor(FLAG_COLORS[f])
                return QColor(theme.MUTED)
            if col.key == "label":
                return QColor(category_color(row.get("category")))
            if col.key in ("name", "callsign") and not value:
                return QColor(theme.FAINT)
            if index.column() == 0 and row.get("level"):
                return QColor(LEVEL_COLORS[row["level"]])
            if col.type in (TIME, MONO):
                return QColor(theme.MUTED)
            return None
        if role == Qt.ItemDataRole.FontRole and col.type == MONO:
            return theme.mono_font(9)
        if role == Qt.ItemDataRole.TextAlignmentRole and col.type in (NUM, RSSI):
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        if role == Qt.ItemDataRole.ToolTipRole and col.type in (FLAG, logbook.TEXT) and value:
            return show_value(col.key, value)
        return None


class RowsFilter(QSortFilterProxyModel):
    """Search words (all must match) and the filters picked (field -> set of values; any value matches)."""

    def __init__(self):
        super().__init__()
        self.words = []
        self.facets = {}
        self.mapped_only = False
        self.setSortRole(Qt.ItemDataRole.UserRole)
        self.setDynamicSortFilter(False)

    def set_search(self, text):
        self.words = [w for w in text.lower().split() if w]
        self.invalidateFilter()

    def set_facets(self, facets, mapped_only=False):
        self.facets = {k: set(v) for k, v in facets.items() if v}
        self.mapped_only = mapped_only
        self.invalidateFilter()

    def filterAcceptsRow(self, source_row, parent):
        row = self.sourceModel().rows[source_row]
        if self.mapped_only and row.get("lat") is None:
            return False
        for field, wanted in self.facets.items():
            v = row.get(field)
            if isinstance(v, (list, tuple)):
                if not wanted.intersection(v):
                    return False
            elif v not in wanted:
                return False
        if self.words:
            text = row.get("_search", "")
            return all(w in text for w in self.words)
        return True

    def lessThan(self, left, right):
        a, b = left.data(self.sortRole()), right.data(self.sortRole())
        try:
            return a < b
        except TypeError:
            return str(a) < str(b)

    def source_rows(self):
        m = self.sourceModel()
        return [m.rows[self.mapToSource(self.index(i, 0)).row()] for i in range(self.rowCount())]


class RowsTable(QTableView):
    """The list. Columns step aside by priority when there is not room for all of them, so it never scrolls
    sideways; the name column takes what is left."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setAlternatingRowColors(True)
        self.setShowGrid(False)
        self.setSortingEnabled(True)
        self.setWordWrap(False)
        self.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(26)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.horizontalHeader().setHighlightSections(False)
        self.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.horizontalHeader().setStretchLastSection(False)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.columns = []
        self.hidden_keys = set()

    def set_columns(self, columns):
        self.columns = columns
        self._widths = self._measure()
        self.fit()

    def _measure(self):
        """How wide each column needs to be for what is actually in it: a sample of its cells and its title."""
        model = self.model()
        # A little on the big side, so a different system font never cuts a value or a title.
        header = QFontMetrics(theme.ui_font(10.5, QFont.Weight.Bold))
        cells = QFontMetrics(theme.ui_font(10.5))
        mono = QFontMetrics(theme.mono_font(9))
        n = min(model.rowCount(), 300) if model is not None else 0
        out = []
        for i, c in enumerate(self.columns):
            title = header.horizontalAdvance(c.title) + 34
            fm = mono if c.type == MONO else cells
            sizes = sorted(fm.horizontalAdvance(str(model.index(r, i).data() or "")) for r in range(n))
            usual = sizes[int(0.9 * (len(sizes) - 1))] + 22 if sizes else 60
            out.append(max(title, min(usual, COLUMN_CAP.get(c.type, 200))))
        return out

    def fit(self):
        if not self.columns:
            return
        widths = getattr(self, "_widths", None) or [120] * len(self.columns)
        room = max(200, self.viewport().width() - 2)
        order = sorted(range(len(self.columns)), key=lambda i: (self.columns[i].priority, i))
        stretch = order[0]
        name_min = min(widths[stretch], 140)
        shown, used = [], 0
        for i in order:
            need = name_min if i == stretch else widths[i]
            if shown and used + need > room:
                continue
            shown.append(i)
            used += need
        self.hidden_keys = {self.columns[i].key for i in range(len(self.columns)) if i not in shown}
        rest = room - sum(widths[i] for i in shown if i != stretch)
        for i in range(len(self.columns)):
            self.setColumnHidden(i, i not in shown)
            if i in shown:
                self.setColumnWidth(i, max(name_min, rest) if i == stretch else widths[i])

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()


# The map
class LogMap(TileMap):
    """Every row that passed the filters as a dot; the one picked with a gold ring and the places it was heard."""

    picked = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent, online=True)
        self.following = False
        self.rows = []
        self.trace = []
        self.selection = None
        self.clicked.connect(self._pick)

    def _draw_route(self, p):
        """The drive as a thin line under the dots: where you were, without hiding what was found."""
        for piece in self.trace:
            if len(piece) < 2:
                continue
            pts = [self.to_screen(lat, lon) for lat, lon in piece]
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(theme.qcolor(theme.GOLD, 110), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                          Qt.PenJoinStyle.RoundJoin))
            for a, b in zip(pts, pts[1:]):
                p.drawLine(a, b)

    def set_trace(self, route):
        self.trace = [[(lat, lon) for lat, lon, _ in piece] for piece in route]
        self.route = [(0, 0, 0)] * 2 if self.trace else []     # so the base class calls _draw_route
        self.update()

    def show_rows(self, rows, colors, base=3.6):
        """base: the dot size. Small for the thousands of Wi-Fi networks, bigger for the few aircraft or nodes."""
        self.rows = [r for r in rows if r.get("lat") is not None]
        pts = []
        for r in self.rows:
            radius = base * (1.5 if r.get("level") == "bad" else 1.2 if r.get("level") == "warn" else 1.0)
            pts.append((r["lat"], r["lon"], QColor(colors(r)), radius))
        pts.sort(key=lambda p: p[3])          # the important ones on top
        self.set_points(pts)

    def paintEvent(self, event):
        if getattr(self, "_fit_wanted", False) and getattr(self, "_fit_size", None) != self.size():
            self._fit_now()
        super().paintEvent(event)
        s = self.selection
        if not s or s.get("lat") is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = self.to_screen(s["lat"], s["lon"])
        trail = [self.to_screen(lat, lon) for lat, lon in (s.get("trail") or ())[:80] if lat is not None]
        if trail:
            p.setPen(QPen(theme.qcolor(theme.GOLD, 170), 1.3, Qt.PenStyle.DashLine))
            for pt in trail:
                p.drawLine(pt, c)
            p.setPen(QPen(QColor(0, 0, 0, 200), 1.2))
            p.setBrush(theme.qcolor(theme.GOLD, 200))
            for pt in trail:
                p.drawEllipse(pt, 3, 3)
        for r, alpha in ((20, 70), (12, 140)):
            p.setPen(QPen(theme.qcolor(theme.GOLD, alpha + 60), 2))
            p.setBrush(theme.qcolor(theme.GOLD, alpha // 3))
            p.drawEllipse(c, r, r)
        p.setPen(QPen(QColor(theme.MARK_EDGE), 2))
        p.setBrush(QColor(theme.GOLD))
        p.drawEllipse(c, 5.5, 5.5)
        p.end()

    def select(self, row, center=True):
        self.selection = row
        if row and row.get("lat") is not None and center:
            pt = self.to_screen(row["lat"], row["lon"])
            if not (40 < pt.x() < self.width() - 40 and 40 < pt.y() < self.height() - 40):
                self.center = (row["lat"], row["lon"])
        self.update()

    def fit_rows(self, route=()):
        """Everything shown, in view. Done again when the map changes size, until it is dragged or zoomed."""
        self._fit_route = route
        self._fit_wanted = True
        self._fit_now()

    def _fit_now(self):
        pts = [(r["lat"], r["lon"]) for r in self.rows]
        if not pts:
            pts = [(lat, lon) for piece in self._fit_route for lat, lon, _ in piece]
        if pts and self.width() > 50 and self.height() > 50:
            self.fit(pts, margin=36, max_zoom=17)
            self._fit_size = self.size()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if getattr(self, "_fit_wanted", False):
            self._fit_now()

    def user_moved(self):
        self._fit_wanted = False        # dragged, zoomed or pinched: leave the view where the person put it

    def _pick(self, lat, lon):
        here = self.to_screen(lat, lon)
        best, best_d = None, 14.0 ** 2
        for r in self.rows:
            pt = self.to_screen(r["lat"], r["lon"])
            d = (pt.x() - here.x()) ** 2 + (pt.y() - here.y()) ** 2
            if d < best_d:
                best, best_d = r, d
        if best is not None:
            self.picked.emit(best)


# The details
class Details(QScrollArea):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inner = QWidget()
        inner.setObjectName("detailsInner")
        self.lay = QVBoxLayout(inner)
        self.lay.setContentsMargins(14, 12, 14, 12)
        self.lay.setSpacing(6)
        self.title = label("", None, 13, QFont.Weight.Bold, wrap=True)
        self.title.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.sub = label("", "muted", 9, wrap=True)
        self.flags = QLabel()
        self.flags.setWordWrap(True)
        self.flags.setTextFormat(Qt.TextFormat.RichText)
        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(12)
        self.grid.setVerticalSpacing(5)
        self.grid.setColumnStretch(1, 1)
        buttons = QHBoxLayout()
        buttons.setSpacing(6)
        self.b_copy = button("Copy", None, self.copy)
        self.b_center = button("Show on map", None, lambda: self.locate.emit(self.row))
        buttons.addWidget(self.b_copy)
        buttons.addWidget(self.b_center)
        buttons.addStretch(1)
        self.empty = label("Pick a row to see everything the log kept about it.", "muted", 9.5, wrap=True)
        for w in (self.title, self.sub, self.flags):
            self.lay.addWidget(w)
        self.lay.addLayout(self.grid)
        self.lay.addLayout(buttons)
        self.lay.addWidget(self.empty)
        self.lay.addStretch(1)
        self.setWidget(inner)
        self.section = None
        self.row = None
        self._cells = []
        self.stacked = False
        self.show_row(None, None)

    locate = Signal(object)

    def show_row(self, section, row):
        self.section, self.row = section, row
        for w in self._cells:
            self.grid.removeWidget(w)
            w.hide()
            w.setParent(None)
            w.deleteLater()
        self._cells = []
        has = row is not None
        for w in (self.title, self.sub, self.flags, self.b_copy, self.b_center):
            w.setVisible(has)
        self.empty.setVisible(not has)
        if not has:
            return
        color = row_color(section, row)
        self.title.setText(row.get("name") or row.get("label") or row.get("mac") or "(no name)")
        self.title.setStyleSheet("color: %s;" % color)
        kind = row.get("label") if section.key == "alerted" else row.get("type") or row.get("network") or section.title
        self.sub.setText("  ·  ".join(x for x in (kind, row.get("mac")) if x))
        chips = []
        for f in row.get("flags") or ():
            c = FLAG_COLORS.get(f, theme.MUTED)
            chips.append('<span style="color:%s; background:%s;">&nbsp;%s&nbsp;</span>' % (c, theme.RAISED, f))
        self.flags.setText("&nbsp; ".join(chips))
        self.flags.setVisible(bool(chips))
        r = 0
        for key, title in section.detail:
            text = show_value(key, row.get(key))
            if not text or key == "flags":
                continue
            k = label(title.upper() if self.stacked else title, "muted", 7.5 if self.stacked else 8.5)
            k.setAlignment((Qt.AlignmentFlag.AlignLeft if self.stacked else Qt.AlignmentFlag.AlignRight) |
                           Qt.AlignmentFlag.AlignTop)
            v = label(text, None, 9.5, wrap=True)
            v.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            if key in ("mac", "public_key", "auth", "place"):
                v.setFont(theme.mono_font(9))
            if key == "security":
                v.setStyleSheet("color: %s;" % security_color(row.get(key)))
            elif key in ("best", "weakest"):
                v.setStyleSheet("color: %s;" % theme.rssi_color(row.get(key)))
            if self.stacked:
                # Narrow: each name above its value, so long values get the whole width.
                self.grid.addWidget(k, r, 0, 1, 2)
                self.grid.addWidget(v, r + 1, 0, 1, 2)
                r += 2
            else:
                self.grid.addWidget(k, r, 0)
                self.grid.addWidget(v, r, 1)
                r += 1
            self._cells += [k, v]
        self.b_center.setEnabled(row.get("lat") is not None)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        stacked = self.width() < 380
        if stacked != self.stacked:
            self.stacked = stacked
            if self.row is not None:
                self.show_row(self.section, self.row)

    def text(self):
        if not self.row:
            return ""
        lines = [self.title.text()]
        for key, title in self.section.detail:
            text = show_value(key, self.row.get(key))
            if text:
                lines.append("%s: %s" % (title, text))
        return "\n".join(lines)

    def copy(self):
        QGuiApplication.clipboard().setText(self.text())


# Section picker
class SectionButton(QPushButton):
    def __init__(self, key, title, parent=None):
        super().__init__(parent)
        self.key, self.name = key, title
        self.count = None
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setObjectName("filter")
        self.set_count(None)

    def set_count(self, n):
        self.count = n
        mark = SECTION_MARKS.get(self.key, "•")
        self.setText("%s  %s%s" % (mark, self.name, "" if n is None else "  %s" % "{:,}".format(n)))
        # Nothing of this kind in the log: still there, so you know it exists, but quiet.
        self.setStyleSheet("QPushButton#filter:!checked { color: %s; }" % theme.FAINT if n == 0 else "")


class Strip(QWidget):
    """The section buttons, in rows: on a narrow screen they wrap to a second line, so none is hidden off the side."""

    def __init__(self, parent=None):
        super().__init__(parent)
        from .flow import FlowLayout
        self.row = FlowLayout(self, 6, 6)
        sp = self.sizePolicy()
        sp.setHeightForWidth(True)
        self.setSizePolicy(sp)


# Overview
class Card(QFrame):
    clicked = Signal(str)

    def __init__(self, section, parent=None):
        super().__init__(parent)
        self.key = section.key
        self.setObjectName("card")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        color = SECTION_COLORS.get(section.color, theme.TEXT)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 12)
        lay.setSpacing(3)
        head = QHBoxLayout()
        name = label("%s  %s" % (SECTION_MARKS.get(section.key, ""), section.title.upper()), "statLabel", 8,
                     QFont.Weight.DemiBold)
        name.setStyleSheet("color: %s;" % color)
        head.addWidget(name)
        head.addStretch(1)
        go = label("Open ›", "muted", 8.5)
        head.addWidget(go)
        lay.addLayout(head)
        big = label("{:,}".format(len(section)), "statValue", 22, QFont.Weight.Bold)
        big.setStyleSheet("color: %s;" % (color if len(section) else theme.FAINT))
        lay.addWidget(big)
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(1)
        facts = section.facts[1:] if section.facts else []
        if not len(section):
            facts = [("", EMPTY_TEXT.get(section.key, "Nothing in this log."))]
        for r, (k, v) in enumerate(facts[:5]):
            if k:
                grid.addWidget(Elide(k, "muted", 8.5), r, 0)
                val = label(v, None, 9, QFont.Weight.DemiBold)
                val.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                grid.addWidget(val, r, 1)
            else:
                grid.addWidget(label(v, "muted", 8.5, wrap=True), r, 0, 1, 2)
        grid.setColumnStretch(0, 1)
        lay.addLayout(grid)
        lay.addStretch(1)
        self.setMinimumWidth(200)

    def mousePressEvent(self, event):
        self.clicked.emit(self.key)


class Overview(QScrollArea):
    open_section = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.inner = QWidget()
        self.lay = QVBoxLayout(self.inner)
        self.lay.setContentsMargins(0, 4, 0, 8)
        self.lay.setSpacing(10)
        self.summary = label("", "muted", 9.5, wrap=True)
        self.lay.addWidget(self.summary)
        self.cards_box = QWidget()
        self.grid = QGridLayout(self.cards_box)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(10)
        self.lay.addWidget(self.cards_box)
        self.hl_title = label("WORTH A LOOK", "section", 9)
        self.lay.addWidget(self.hl_title)
        self.hl_box = QVBoxLayout()
        self.hl_box.setSpacing(2)
        self.lay.addLayout(self.hl_box)
        self.files = label("", "muted", 8.5, wrap=True)
        self.files.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.lay.addWidget(self.files)
        self.lay.addStretch(1)
        self.setWidget(self.inner)
        self.cards = []
        self._cols = None

    def show_book(self, book):
        for c in self.cards:
            self.grid.removeWidget(c)
            c.deleteLater()
        self.cards = []
        while self.hl_box.count():
            w = self.hl_box.takeAt(0).widget()
            if w:
                w.deleteLater()
        span = ""
        if book.started:
            span = "%s to %s" % (stamp(book.started), time.strftime("%H:%M", time.localtime(book.ended))
                                 if time.localtime(book.started)[:3] == time.localtime(book.ended)[:3]
                                 else stamp(book.ended))
        dist = ""
        if book.report is not None and book.report.distance_m:
            m = book.report.distance_m
            dist = "%.1f km driven" % (m / 1000.0) if m >= 1000 else "%d m driven" % m
        self.summary.setText("  ·  ".join(x for x in ("{:,} things found".format(book.total), span, dist,
                                                      "%d file%s" % (len(book.files),
                                                                     "" if len(book.files) == 1 else "s")) if x))
        for s in book.order:
            card = Card(s)
            card.clicked.connect(self.open_section.emit)
            self.cards.append(card)
        self._cols = None
        self._place()
        hl = logbook.highlights(book)
        self.hl_title.setVisible(bool(hl))
        for level, text, key in hl[:12]:
            line = QPushButton("%s  %s" % ({"bad": "▲", "warn": "●"}.get(level, "•"), text))
            line.setFlat(True)
            line.setCursor(Qt.CursorShape.PointingHandCursor)
            line.setStyleSheet("QPushButton { text-align: left; border: none; padding: 4px 6px; color: %s; "
                               "background: transparent; font-weight: 500; } QPushButton:hover { background: %s; }"
                               % (LEVEL_COLORS.get(level, theme.TEXT), theme.RAISED))
            line.clicked.connect(lambda _=False, k=key: self.open_section.emit(k))
            self.hl_box.addWidget(line)
        names = [p.name for p in book.files]
        text = "Read: " + ", ".join(names) if names else ""
        if book.missing:
            text += "\nCould not read: " + ", ".join("%s (%s)" % (p.name, why) for p, why in book.missing)
        self.files.setText(text)

    def _place(self):
        cols = max(1, min(3, (self.viewport().width() + 10) // 260))
        if cols == self._cols:
            return
        self._cols = cols
        for c in self.cards:
            self.grid.removeWidget(c)
        for i, c in enumerate(self.cards):
            self.grid.addWidget(c, i // cols, i % cols)
        for i in range(3):
            self.grid.setColumnStretch(i, 1 if i < cols else 0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place()


# The whole analyzer
class LogAnalyzer(QWidget):
    back = Signal()
    report = Signal(list)          # open these WiGLE logs on the Analyze page
    upload = Signal(list)          # send these logs (the ones open, with the rest of their drive) to the upload sites
    history = Signal(list, str, str)  # exact protocol/address across the local history index
    loaded = Signal(int, object, object)

    def __init__(self, root=None, toast=None, parent=None):
        super().__init__(parent)
        self.root = root
        self.toast = toast or (lambda text, *a, **k: None)
        self.book = None
        self.paths = []
        self.current = "overview"
        self.facets = {}             # section key -> {field: set(values)}
        self.mapped_only = {}
        self.view = "both"
        self._generation = 0
        self._history_pick = None
        self.loaded.connect(self._loaded)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        head = QHBoxLayout()
        head.setSpacing(8)
        self.b_back = button("‹  All logs", None, self.back.emit)
        head.addWidget(self.b_back)
        self.title = Elide("", None, 11, QFont.Weight.Bold)
        pal = self.title.palette()
        pal.setColor(pal.ColorRole.WindowText, QColor(theme.TEXT))
        self.title.setPalette(pal)
        head.addWidget(self.title, 1)
        self.b_report = button("Drive report", None, self._report)
        self.b_report.setToolTip("Open one Wi-Fi log for its full drive report")
        self.b_history = button("Device history", None, self._history)
        self.b_history.setToolTip("Find this log's Wi-Fi and Bluetooth identifiers in other local wardrives")
        self.b_export = button("Export CSV", None, self.export)
        self.b_export.setToolTip("Save the rows on screen, with every field, as a CSV file")
        self.b_upload = button("Upload", None, self._upload)
        self.b_upload.setToolTip("Send these logs, and the rest of their drive, to every site with a key that does "
                                 "not have them yet")
        head.addWidget(self.b_upload)
        head.addWidget(self.b_report)
        head.addWidget(self.b_history)
        head.addWidget(self.b_export)
        lay.addLayout(head)
        self.head = head
        self.history_row = QHBoxLayout()
        self.history_row.addStretch(1)
        lay.addLayout(self.history_row)

        self.strip = Strip()
        self.buttons = {}
        for key, title in (("overview", "Overview"),) + tuple((k, t) for k, t in (
                ("alerted", "Alerted"), ("wifi", "Wi-Fi"), ("bluetooth", "Bluetooth"), ("cell", "Cell"),
                ("lora", "LoRa"), ("aircraft", "Aircraft"))):
            b = SectionButton(key, title)
            b.clicked.connect(lambda _=False, k=key: self.open_section(k))
            self.buttons[key] = b
            self.strip.row.addWidget(b)
        lay.addWidget(self.strip)

        self.stack = QStackedWidget()
        lay.addWidget(self.stack, 1)
        self.state = label("", "muted", 11)
        self.state.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.state.setWordWrap(True)
        self.stack.addWidget(self.state)
        self.overview = Overview()
        self.overview.open_section.connect(self.open_section)
        self.stack.addWidget(self.overview)

        # A section: filters, then the list, the map and the details
        page = QWidget()
        pl = QVBoxLayout(page)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.setSpacing(6)
        bar = QHBoxLayout()
        bar.setSpacing(6)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search names, addresses, makers…")
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(120)
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(180)
        self._search_timer.timeout.connect(self._apply_search)
        self.search.textChanged.connect(lambda _: self._search_timer.start())
        bar.addWidget(self.search, 3)
        self.b_filter = button("Filter ▾", None)
        self.b_filter.setStyleSheet("QPushButton::menu-indicator { width: 0; image: none; }")
        self.filter_menu = QMenu(self)
        self.filter_menu.aboutToShow.connect(self._build_filter_menu)
        self.b_filter.setMenu(self.filter_menu)
        bar.addWidget(self.b_filter)
        self.views = {}
        for key, text, tip in (("list", "List", "The list only"), ("both", "Split", "The list and the map"),
                               ("map", "Map", "The map only, with the details")):
            b = button(text, "filter", lambda _=False, k=key: self.set_view(k), checkable=True)
            b.setToolTip(tip)
            self.views[key] = b
            bar.addWidget(b)
        self.count = Elide("", "muted", 9, align=Qt.AlignmentFlag.AlignRight)
        self.count.setMinimumWidth(90)
        bar.addWidget(self.count, 1)
        pl.addLayout(bar)
        # A narrow screen moves the views and the count to a line of their own under the search.
        self.bar, self.bar2 = bar, QHBoxLayout()
        self.bar2.setSpacing(6)
        pl.addLayout(self.bar2)
        self.chips = QHBoxLayout()
        self.chips.setSpacing(6)
        self.chips_box = QWidget()
        self.chips_box.setLayout(self.chips)
        self.chips.setContentsMargins(0, 0, 0, 0)
        pl.addWidget(self.chips_box)

        self.model = RowsModel()
        self.proxy = RowsFilter()
        self.proxy.setSourceModel(self.model)
        self.table = RowsTable()
        self.table.setModel(self.proxy)
        self.table.selectionModel().currentRowChanged.connect(self._row_changed)
        self.table.customContextMenuRequested.connect(self._row_menu)
        self.map = LogMap()
        self.map.picked.connect(self._map_picked)
        self.details = Details()
        self.details.locate.connect(self._locate)

        self.side = QSplitter(Qt.Orientation.Vertical)
        self.side.setChildrenCollapsible(False)
        self.side.addWidget(self.map)
        self.side.addWidget(self.details)
        self.side.setStretchFactor(0, 3)
        self.side.setStretchFactor(1, 2)
        self.body = QSplitter(Qt.Orientation.Horizontal)
        self.body.setChildrenCollapsible(False)
        self.body.addWidget(self.table)
        self.body.addWidget(self.side)
        self.body.setStretchFactor(0, 3)
        self.body.setStretchFactor(1, 2)
        self.body_stack = QStackedWidget()
        self.body_stack.addWidget(self.body)
        none = QWidget()
        nl = QVBoxLayout(none)
        nl.addStretch(1)
        self.none_title = label("", None, 13, QFont.Weight.Bold)
        self.none_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.none_text = label("", "muted", 10, wrap=True)
        self.none_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.b_none = button("Clear search and filters", "primary", self._clear_all)
        nl.addWidget(self.none_title)
        nl.addWidget(self.none_text)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.b_none)
        row.addStretch(1)
        nl.addLayout(row)
        nl.addStretch(2)
        self.body_stack.addWidget(none)
        pl.addWidget(self.body_stack, 1)
        self.stack.addWidget(page)
        QShortcut(QKeySequence(QKeySequence.StandardKey.Find), self, activated=self._find)
        self.section_page = page
        self._orientation = None
        self.set_view("both")

    # Opening logs
    def release_book(self):
        """Drop the closed log, including references held by the table and map."""
        self._generation += 1
        self.book = None
        self.paths = []
        self.facets, self.mapped_only = {}, {}
        self.b_report.setEnabled(False)
        self.b_export.setEnabled(False)
        self.model.set_section(None)
        self.details.show_row(None, None)
        self.map.selection = None
        self.map.rows = []
        self.map.set_points([])
        self.map.set_trace([])
        self.map._release_hidden()

    def open(self, paths, wait=False, identity=None):
        paths = [Path(p) for p in paths]
        self.release_book()
        self._history_pick = identity
        generation = self._generation
        self.paths = paths
        self.title.setText(self._title())
        self.state.setText("Reading %s…" % (self.paths[0].name if len(self.paths) == 1 else
                                            "%d logs" % len(self.paths)))
        self.stack.setCurrentWidget(self.state)
        for b in self.buttons.values():
            b.set_count(None)
        root = self.root

        def work():
            try:
                book, error = logbook.open_logs(paths, root=root), None
            except Exception as exc:       # a broken file must never take the window down
                book, error = None, exc
            if wait:
                return book, error
            self.loaded.emit(generation, book, error)

        if wait:
            self._loaded(generation, *work())
        else:
            threading.Thread(target=work, daemon=True, name="log-analyzer").start()

    def _title(self):
        if not self.paths:
            return ""
        if len(self.paths) == 1:
            return self.paths[0].name
        return "%d logs merged: %s" % (len(self.paths), ", ".join(p.name for p in self.paths))

    def _loaded(self, generation, book, error):
        if generation != self._generation:
            return
        if error is not None:
            self.state.setText("Could not read it: %s" % error)
            self.state.setStyleSheet("color: %s;" % theme.RED)
            return
        self.state.setStyleSheet("")
        self.book = book
        for key, b in self.buttons.items():
            s = book.section(key)
            b.setVisible(key == "overview" or s is not None)
            b.set_count(len(s) if s is not None else None)
        self.b_report.setEnabled(book.report is not None and len(book.report.files) == 1)
        self.overview.show_book(book)
        self.map.set_trace(book.route)
        self.open_section(self.current if (self.current == "overview" or book.section(self.current)) else "overview")
        if self._history_pick:
            kind, address = self._history_pick
            self._history_pick = None
            section = "wifi" if kind == "WIFI" else "bluetooth"
            if book.section(section) is not None:
                self.open_section(section)
                self.search.setText(address)
                self.proxy.set_search(address)
                self._filtered()
                for row in self.model.rows:
                    row_kind = "WIFI" if section == "wifi" else row.get("kind")
                    if row_kind == kind and row.get("mac", "").upper() == address.upper():
                        self._map_picked(row)
                        break

    # Sections
    def open_section(self, key):
        if self.book is None:
            return
        self.current = key
        for k, b in self.buttons.items():
            b.setChecked(k == key)
        if key == "overview":
            self.stack.setCurrentWidget(self.overview)
            self.b_export.setEnabled(False)
            return
        s = self.book.section(key)
        self.stack.setCurrentWidget(self.section_page)
        self.b_export.setEnabled(True)
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        self.proxy.set_search("")
        self.model.set_section(s)
        self.table.set_columns(s.columns)
        self.proxy.set_facets(self.facets.get(key, {}), self.mapped_only.get(key, False))
        first_sort = next((i for i, c in enumerate(s.columns) if c.type == RSSI), 0)
        if key == "alerted":
            first_sort = next((i for i, c in enumerate(s.columns) if c.key == "first"), 0)
            self.table.sortByColumn(first_sort, Qt.SortOrder.AscendingOrder)
        else:
            self.table.sortByColumn(first_sort, Qt.SortOrder.DescendingOrder)
        self.details.show_row(s, None)
        self.map.selection = None
        self._filtered()
        self._refit()

    def _section(self):
        return self.book.section(self.current) if self.book and self.current != "overview" else None

    def _filtered(self):
        s = self._section()
        if s is None:
            return
        rows = self.proxy.source_rows()
        self.map.show_rows(rows, lambda r: row_color(s, r), 3.0 if s.key in ("wifi", "bluetooth", "cell") else 6.0)
        shown, total = len(rows), len(s)
        mapped = sum(1 for r in rows if r.get("lat") is not None)
        self.count.setText(("{:,} of {:,}".format(shown, total) if shown != total else "{:,}".format(total)) +
                           ("  ·  {:,} on map".format(mapped) if mapped != shown else ""))
        self._show_chips()
        # Nothing to list: say why, and how to get something back, instead of an empty table.
        if shown:
            self.body_stack.setCurrentIndex(0)
        else:
            self.body_stack.setCurrentIndex(1)
            if total:
                self.none_title.setText("Nothing matches")
                self.none_text.setText("None of the %s %s in this log match the search and filters." % (
                    "{:,}".format(total), s.title))
            else:
                self.none_title.setText("No %s" % s.title)
                self.none_text.setText(EMPTY_TEXT.get(s.key, "Nothing of this kind in this log."))
            self.b_none.setVisible(bool(total))

    def _clear_all(self):
        self.search.clear()
        self.proxy.set_search("")
        self.clear_filters()

    def _find(self):
        if self.book is not None and self.current != "overview":
            self.search.setFocus()
            self.search.selectAll()

    def _refit(self):
        """Bring everything that passed the filters into view, once the map has its size."""
        QTimer.singleShot(0, self.map, lambda: self.map.fit_rows(self.book.route if self.book else ()))

    def _apply_search(self):
        self.proxy.set_search(self.search.text())
        self._filtered()

    # Filters
    def _build_filter_menu(self):
        m = self.filter_menu
        m.clear()
        s = self._section()
        if s is None:
            return
        picked = self.facets.setdefault(s.key, {})
        for field, title in s.facets:
            values = s.facet_values(field)
            if not values:
                continue
            sub = m.addMenu(title)
            for value, n in values[:40]:
                a = QAction("%s   (%s)" % (value, "{:,}".format(n)), sub)
                a.setCheckable(True)
                a.setChecked(value in picked.get(field, ()))
                a.toggled.connect(lambda on, f=field, v=value: self.toggle_facet(f, v, on))
                sub.addAction(a)
        m.addSeparator()
        a = QAction("Only what has a place on the map", m)
        a.setCheckable(True)
        a.setChecked(self.mapped_only.get(s.key, False))
        a.toggled.connect(self.set_mapped_only)
        m.addAction(a)
        if any(picked.values()) or self.mapped_only.get(s.key):
            m.addAction("Clear filters", self.clear_filters)

    def toggle_facet(self, field, value, on=True):
        s = self._section()
        if s is None:
            return
        picked = self.facets.setdefault(s.key, {}).setdefault(field, set())
        (picked.add if on else picked.discard)(value)
        self.proxy.set_facets(self.facets[s.key], self.mapped_only.get(s.key, False))
        self._filtered()
        self._refit()

    def set_mapped_only(self, on):
        s = self._section()
        if s is None:
            return
        self.mapped_only[s.key] = on
        self.proxy.set_facets(self.facets.get(s.key, {}), on)
        self._filtered()

    def clear_filters(self):
        s = self._section()
        if s is None:
            return
        self.facets[s.key] = {}
        self.mapped_only[s.key] = False
        self.proxy.set_facets({}, False)
        self._filtered()
        self._refit()

    def _show_chips(self):
        while self.chips.count():
            w = self.chips.takeAt(0).widget()
            if w:
                w.deleteLater()
        s = self._section()
        titles = dict(s.facets) if s else {}
        n = 0
        for field, values in (self.facets.get(self.current) or {}).items():
            for v in sorted(values, key=str):
                b = button("%s: %s  ✕" % (titles.get(field, field), v), "filter")
                b.clicked.connect(lambda _=False, f=field, v=v: self.toggle_facet(f, v, False))
                self.chips.addWidget(b)
                n += 1
        if self.mapped_only.get(self.current):
            b = button("On the map  ✕", "filter", lambda: self.set_mapped_only(False))
            self.chips.addWidget(b)
            n += 1
        self.chips.addStretch(1)
        self.chips_box.setVisible(n > 0)
        self.b_filter.setText("Filter (%d) ▾" % n if n else "Filter ▾")

    # Picking
    def _row_changed(self, current, _previous):
        s = self._section()
        if s is None or not current.isValid():
            self.details.show_row(s, None) if s else None
            return
        row = self.model.rows[self.proxy.mapToSource(current).row()]
        self.details.show_row(s, row)
        self.map.select(row)

    def _map_picked(self, row):
        self.select_row(row)

    def select_row(self, row):
        try:
            i = self.model.rows.index(row)
        except ValueError:
            return
        index = self.proxy.mapFromSource(self.model.index(i, 0))
        if index.isValid():
            self.table.setCurrentIndex(index)
            self.table.scrollTo(index, QAbstractItemView.ScrollHint.PositionAtCenter)

    def _locate(self, row):
        if row and row.get("lat") is not None:
            if self.view == "list":
                self.set_view("both")
            self.map.center = (row["lat"], row["lon"])
            self.map.zoom = max(self.map.zoom, 16)
            self.map.select(row, center=False)

    def _row_menu(self, pos):
        index = self.table.indexAt(pos)
        if not index.isValid():
            return
        row = self.model.rows[self.proxy.mapToSource(index).row()]
        s = self._section()
        m = QMenu(self)
        if s.key in ("wifi", "bluetooth") and row.get("mac"):
            m.addAction("History across all logs", lambda: self._history(row))
            window = self.window()
            if hasattr(window, "mark_action"):
                window.mark_action(m, row.get("kind") or ("WIFI" if s.key == "wifi" else "BLE"), row["mac"],
                                   row.get("name") or "")
        if row.get("mac"):
            m.addAction("Copy address", lambda: QGuiApplication.clipboard().setText(row["mac"]))
        if row.get("name"):
            m.addAction("Copy name", lambda: QGuiApplication.clipboard().setText(row["name"]))
        m.addAction("Copy all details", lambda: (self.details.show_row(s, row), self.details.copy()))
        if row.get("lat") is not None:
            m.addAction("Show on map", lambda: self._locate(row))
        m.addSeparator()
        for field, title in s.facets[:3]:
            v = row.get(field)
            values = v if isinstance(v, (list, tuple)) else [v]
            for value in [x for x in values if x][:3]:
                m.addAction("Only %s: %s" % (title.lower(), value),
                            lambda f=field, x=value: self.toggle_facet(f, x, True))
        m.exec(self.table.viewport().mapToGlobal(pos))

    def _history(self, row=None):
        section = self._section()
        if not isinstance(row, dict):
            index = self.table.currentIndex()
            row = self.model.rows[self.proxy.mapToSource(index).row()] if index.isValid() and section else None
        kind = ("WIFI" if section and section.key == "wifi" else row.get("kind", "")) if row else ""
        if kind not in ("WIFI", "BLE", "BT"):
            kind, row = "", None
        self.history.emit(list(self.paths), kind, row.get("mac", "") if row else "")

    # Layout
    def set_view(self, view):
        self.view = view
        for k, b in self.views.items():
            b.setChecked(k == view)
        self.table.setVisible(view != "map")
        self.side.setVisible(view != "list")
        self.details.setVisible(True)
        if view == "map":
            # The map alone still shows the details of what is picked, below or beside it.
            self.side.setOrientation(Qt.Orientation.Horizontal if not self.portrait() else Qt.Orientation.Vertical)
        else:
            self._arrange(force=True)
        if self.book is not None and view != "list":
            self._refit()

    def portrait(self):
        w, h = self.width(), self.height()
        # A narrow landscape window can still be too short to stack the table
        # above a usable map. Keep those panes alongside each other in that case.
        return h > w * PORTRAIT_RATIO or (w < NARROW and h >= 480)

    def _arrange(self, force=False):
        tall = self.portrait()
        if tall == self._orientation and not force:
            return
        self._orientation = tall
        if self.view == "map":
            self.side.setOrientation(Qt.Orientation.Vertical if tall else Qt.Orientation.Horizontal)
            return
        if tall:
            # Portrait: the list on top, the map and the details side by side below it.
            self.body.setOrientation(Qt.Orientation.Vertical)
            self.side.setOrientation(Qt.Orientation.Horizontal)
            h = max(300, self.body.height())
            self.body.setSizes([int(h * 0.55), int(h * 0.45)])
            w = max(300, self.body.width())
            self.side.setSizes([int(w * 0.55), int(w * 0.45)])
        else:
            self.body.setOrientation(Qt.Orientation.Horizontal)
            self.side.setOrientation(Qt.Orientation.Vertical)
            w = max(600, self.body.width())
            self.body.setSizes([int(w * 0.58), int(w * 0.42)])
            h = max(300, self.body.height())
            self.side.setSizes([int(h * 0.55), int(h * 0.45)])

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.set_narrow(self.width() < 640)
        self._arrange()

    def set_narrow(self, narrow, width=None):
        """Short labels when space is tight, so the bars always fit. The Logs page calls this on a turn too, as a
        hidden analyzer is not resized until it is shown and would hold the page wide meanwhile. Width is the
        space its parent will provide; measure the actual fonts before deciding which controls need another row."""
        width = self.width() if width is None else max(0, width)
        titles = ((self.b_back, "‹  All logs", "‹"), (self.b_report, "Drive report", "Report"),
                  (self.b_history, "Device history", "History"), (self.b_export, "Export CSV", "CSV"))
        actions = (self.b_back, self.b_upload, self.b_report, self.b_history, self.b_export)

        def text_width(b, text):
            b.ensurePolished()
            option = QStyleOptionButton()
            b.initStyleOption(option)
            option.text = text
            fm = b.fontMetrics()
            return b.style().sizeFromContents(QStyle.ContentsType.CT_PushButton, option,
                                             QSize(fm.horizontalAdvance(text), fm.height()), b).width()

        full_need = (sum(text_width(b, full) for b, full, _ in titles) + self.b_upload.sizeHint().width()
                     + self.title.minimumSizeHint().width() + self.head.spacing() * len(actions))
        compact = narrow or full_need > width
        changed = False
        for b, full, short in titles:
            text = short if compact else full
            if b.text() != text:
                b.setText(text)
                changed = True

        def header_width():
            return (sum(b.sizeHint().width() for b in actions) + self.title.minimumSizeHint().width()
                    + self.head.spacing() * len(actions))

        separate_history = header_width() > width
        if separate_history and self.head.indexOf(self.b_history) >= 0:
            self.head.removeWidget(self.b_history)
            self.history_row.addWidget(self.b_history)
            changed = True
        elif not separate_history and self.history_row.indexOf(self.b_history) >= 0:
            self.history_row.removeWidget(self.b_history)
            self.head.insertWidget(4, self.b_history)
            changed = True
        filters = (self.search, self.b_filter, *self.views.values(), self.count)
        filter_width = (sum(max(w.minimumWidth(), w.minimumSizeHint().width()) for w in filters)
                        + self.bar.spacing() * (len(filters) - 1))
        separate_views = filter_width > width
        moved = self.bar2.indexOf(self.count) >= 0
        if separate_views != moved:
            for w in list(self.views.values()) + [self.count]:
                (self.bar if separate_views else self.bar2).removeWidget(w)
            for w in self.views.values():
                (self.bar2 if separate_views else self.bar).addWidget(w)
            (self.bar2 if separate_views else self.bar).addWidget(self.count, 1)
            changed = True
        if changed:
            # Hidden stacked pages do not receive the usual geometry update.
            # Invalidate from the changed row outwards so the old wide minimum
            # cannot keep the visible log list wider than its window.
            for layout in (self.head, self.history_row, self.bar, self.bar2, self.section_page.layout(),
                           self.stack.layout(), self.layout()):
                layout.invalidate()
            self.section_page.updateGeometry()
            self.stack.updateGeometry()
            self.layout().invalidate()
            self.updateGeometry()
            holder = self.parentWidget()
            if holder is not None and holder.layout() is not None:
                holder.layout().invalidate()
                holder.updateGeometry()

    # Actions
    def _report(self):
        if self.book is not None and self.book.report is not None and len(self.book.report.files) == 1:
            self.report.emit([str(self.book.report.files[0])])

    def _upload(self):
        files = list(self.book.files) if self.book is not None and getattr(self.book, "files", None) else self.paths
        if files:
            self.upload.emit([str(p) for p in files])

    def export(self):
        s = self._section()
        if s is None:
            return None
        rows = self.proxy.source_rows()
        folder = Path(self.root) / "reports" if self.root else Path.home()
        folder.mkdir(parents=True, exist_ok=True)
        base = self.paths[0].name.split(".")[0] if self.paths else "log"
        path = folder / ("%s-%s.csv" % (base, s.key))
        path.write_text(logbook.to_csv(s, rows), encoding="utf-8")
        self.toast("Saved %d %s rows to %s" % (len(rows), s.title, path))
        return path
