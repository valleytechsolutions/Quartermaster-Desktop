"""The Analyze page: everything a finished wardrive found, as a report you can read in a minute and dig into for an
hour. The route driven, what was where, security, the most seen networks, vendors, and every alert on the map.

Shows one drive report at a time. The Alerts map can still show alerts across the whole library.
"""

from pathlib import Path
from types import SimpleNamespace
import html
import threading
import time

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPointF, QRectF, QSize, QSortFilterProxyModel, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QPainter, QPainterPath, QPalette, QPen
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFrame, QGridLayout, QHBoxLayout,
                               QHeaderView, QLabel, QLineEdit, QMenu, QScrollArea, QSizePolicy, QSplitter, QStackedWidget,
                               QTableView, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

from . import analysis, importlogs, popups, theme
from .analysis import BLE, BT, SECURITY_NOTES, WIFI
from .charts import (Bars, Columns, Curve, GradeBadge, Ring, RouteSketch, Timeline, category_color, heat_color,
                     security_color)
from .oui import RANDOM, UNKNOWN, VENDORS
from .tilemap import TileMap
from .widgets import BackgroundRead, Page, Reflow, WorkerInbox, button, card, filling, fmt_time, label

LATEST = "latest"
COLOR_MODES = ("Band", "Security", "Signal")
FINDING_COLORS = theme.Tokens({"bad": "RED", "warn": "AMBER", "ok": "GREEN", "info": "BLUE"})
FINDING_MARKS = {"bad": "▲", "warn": "●", "ok": "✓", "info": "•"}


def when(epoch, fmt="%H:%M:%S"):
    return time.strftime(fmt, time.localtime(epoch)) if epoch else ""


def metres(m):
    return "%.1f km" % (m / 1000.0) if m >= 1000 else "%d m" % round(m)


# The map
class AnalyzeMap(TileMap):
    """The drive on the map: the route as a heat line, every device where it most likely was, alert pins, and the
    one thing picked, with every place it was heard from."""

    picked = Signal(object)
    own_pins = True
    route_on_top = True           # over the dots, so the way you drove always reads

    def __init__(self, parent=None):
        super().__init__(parent)
        self.following = False
        self.pins = []            # alert groups
        self.show_pins = True
        self.selection = None     # {"lat", "lon", "color", "trail": [(lat, lon)], "title"}
        self.items = []           # [(lat, lon, item)] for picking
        self.clicked.connect(self._pick)

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        s = self.selection
        if s:
            trail = [self.to_screen(lat, lon) for lat, lon in s.get("trail", ())]
            if trail:
                p.setPen(QPen(QColor(s["color"]), 1.4, Qt.PenStyle.DashLine))
                for pt in trail:
                    p.drawLine(pt, self.to_screen(s["lat"], s["lon"]))
                p.setPen(QPen(QColor(0, 0, 0, 200), 1.5))
                p.setBrush(QColor(s["color"]))
                for pt in trail:
                    p.drawEllipse(pt, 3.5, 3.5)
            c = self.to_screen(s["lat"], s["lon"])
            for r, alpha in ((22, 60), (14, 120)):
                p.setPen(QPen(theme.qcolor(theme.GOLD, alpha + 60), 2))
                p.setBrush(theme.qcolor(theme.GOLD, alpha // 3))
                p.drawEllipse(c, r, r)
            p.setPen(QPen(QColor(theme.MARK_EDGE), 2))
            p.setBrush(QColor(theme.GOLD))
            p.drawEllipse(c, 6, 6)
        if self.show_pins:
            self._draw_pins(p)
        p.end()

    def clusters(self):
        """Alert pins that would sit on top of each other, as one group each: [(point, [alerts])]."""
        w, h = self.width(), self.height()
        groups = []
        for a in sorted(self.pins, key=lambda a: (not a["alert"], a["first"] or 0)):
            if a["lat"] is None:
                continue
            pt = self.to_screen(a["lat"], a["lon"])
            if not (-30 < pt.x() < w + 30 and -40 < pt.y() < h + 30):
                continue
            for g in groups:
                if (g[0].x() - pt.x()) ** 2 + (g[0].y() - pt.y()) ** 2 < 22 ** 2:
                    g[1].append(a)
                    break
            else:
                groups.append((pt, [a]))
        return groups

    def _draw_pins(self, p):
        groups = self.clusters()
        boxes = []
        for pt, members in groups:
            lead = members[0]
            self._pin(p, pt, category_color(lead["category"]), lead["alert"], len(members))
            boxes.append(QRectF(pt.x() - 11, pt.y() - 31, 22, 31))
        if self.zoom < 15:
            return
        # Labels last, and only where they cover no pin and no other label.
        p.setFont(theme.ui_font(8, QFont.Weight.Bold))
        for pt, members in groups:
            labels = {m["label"] for m in members}
            text = members[0]["label"] if len(labels) == 1 else "%d detections" % len(members)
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
    def _pin(p, pt, color, strong, count=1):
        path = QPainterPath(QPointF(pt.x(), pt.y()))
        path.cubicTo(pt.x() - 3, pt.y() - 8, pt.x() - 10, pt.y() - 12, pt.x() - 10, pt.y() - 20)
        path.arcTo(QRectF(pt.x() - 10, pt.y() - 30, 20, 20), 180, -180)
        path.cubicTo(pt.x() + 10, pt.y() - 12, pt.x() + 3, pt.y() - 8, pt.x(), pt.y())
        p.setPen(QPen(QColor(0, 0, 0, 210), 2))
        p.setBrush(QColor(color) if strong else theme.qcolor(color, 150))
        p.drawPath(path)
        center = QPointF(pt.x(), pt.y() - 20)
        if count > 1:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(theme.BG))
            p.drawEllipse(center, 7, 7)
            p.setPen(QColor(theme.TEXT))
            p.setFont(theme.ui_font(7.5 if count < 10 else 6.5, QFont.Weight.Bold))
            p.drawText(QRectF(center.x() - 8, center.y() - 7, 16, 14), Qt.AlignmentFlag.AlignCenter,
                       str(count) if count < 100 else "99+")
        else:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(theme.BG))
            p.drawEllipse(center, 3.5, 3.5)

    def _pick(self, lat, lon):
        here = self.to_screen(lat, lon)
        if self.show_pins:
            for pt, members in self.clusters():
                if (pt.x() - here.x()) ** 2 + (pt.y() - 18 - here.y()) ** 2 < 15 ** 2:
                    if len(members) > 1 and self.zoom < 18:
                        # Several in one place: come closer so each gets its own pin.
                        self.zoom_by(2, here)
                        self.center = (members[0]["lat"], members[0]["lon"])
                        self.update()
                        return
                    self.picked.emit(("alert", members[0]))
                    return
        best, best_d = None, 12.0 ** 2
        if self.show_points:
            for plat, plon, item in self.items:
                pt = self.to_screen(plat, plon)
                d = (pt.x() - here.x()) ** 2 + (pt.y() - here.y()) ** 2
                if d < best_d:
                    best, best_d = ("device", item), d
        self.picked.emit(best)


# Tables
class DeviceModel(QAbstractTableModel):
    COLUMNS = ("Type", "Name", "Address", "Vendor", "Security", "Ch", "Band", "Best", "Seen", "First", "Last",
               "Heard over")

    # Compute each sort key once per device instead of crossing the Qt/Python boundary per comparison.
    KEYS = (lambda d: d.kind, lambda d: (d.name or "").lower(), lambda d: d.mac, lambda d: d.vendor,
            lambda d: d.security, lambda d: d.channel or 0, lambda d: d.band,
            lambda d: d.best if d.best is not None else -999, lambda d: d.count, lambda d: d.first or 0,
            lambda d: d.last or 0, lambda d: d.spread)
    DISPLAY = (lambda d: analysis.KIND_NAMES.get(d.kind, d.kind),
               lambda d: d.name or ("(hidden)" if d.kind == WIFI else "—"), lambda d: d.mac, lambda d: d.vendor,
               lambda d: d.security, lambda d: str(d.channel or ""), lambda d: ("%s GHz" % d.band) if d.band else "",
               lambda d: "%d dBm" % d.best if d.best is not None else "", lambda d: "%d×" % d.count,
               lambda d: when(d.first), lambda d: when(d.last), lambda d: metres(d.spread) if d.spread >= 50 else "")

    def __init__(self):
        super().__init__()
        self.rows = []
        self.order = (8, True)

    def set_rows(self, devices):
        column, descending = self.order
        rows = sorted(devices, key=self.KEYS[column], reverse=descending)
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def sort(self, column, order=Qt.SortOrder.AscendingOrder):
        descending = order == Qt.SortOrder.DescendingOrder
        if column < 0:
            column, descending = 8, True
        if self.order == (column, descending):
            return
        self.order = column, descending
        if not self.rows:
            return
        self.layoutAboutToBeChanged.emit()
        old = self.persistentIndexList()
        selected = {id(self.rows[index.row()]): None for index in old}
        keys = [(id(self.rows[index.row()]), index.column()) for index in old]
        self.rows.sort(key=self.KEYS[column], reverse=descending)
        if old:
            for row, device in enumerate(self.rows):
                if id(device) in selected:
                    selected[id(device)] = row
            self.changePersistentIndexList(old, [self.index(selected[key], col) for key, col in keys])
        self.layoutChanged.emit()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return len(self.COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.COLUMNS[section]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        d = self.rows[index.row()]
        col = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            return self.DISPLAY[col](d)
        if role == Qt.ItemDataRole.UserRole:
            return self.KEYS[col](d)
        if role == Qt.ItemDataRole.ForegroundRole:
            if col == 0:
                return QColor(theme.device_color(d.kind, d.band))
            if col == 4:
                return QColor(security_color(d.security))
            if col == 7:
                return QColor(theme.rssi_color(d.best))
            if col == 6 and d.band:
                return QColor(theme.BAND_COLORS.get(d.band, theme.TEXT))
            if col == 1 and d.detection:
                return QColor(category_color(d.detection["category"]))
            if col == 3 and d.vendor in (RANDOM, UNKNOWN):
                return QColor(theme.FAINT)
            if col == 11 and d.travelled:
                return QColor(theme.AMBER)
        if role == Qt.ItemDataRole.FontRole and col in (2, 7):
            return theme.mono_font(9.5)
        if role == Qt.ItemDataRole.ToolTipRole and col == 1 and d.detection:
            return "%s: %s" % (d.detection["label"], d.detection["evidence"])
        return None


class SortProxy(QSortFilterProxyModel):
    def __init__(self):
        super().__init__()
        self.query = ""
        self.kinds = None
        self.flagged = False
        self.name_kind = None

    def sort(self, column, order=Qt.SortOrder.AscendingOrder):
        self.sourceModel().sort(column, order)

    def setFilterFixedString(self, text):
        self.query = text.lower()
        super().setFilterFixedString(text)

    def filterAcceptsRow(self, row, parent):
        d = self.sourceModel().rows[row]
        if self.kinds is not None and d.kind not in self.kinds:
            return False
        if self.name_kind and (d.kind != WIFI or analysis.name_kind(d.name) != self.name_kind):
            return False
        if self.flagged and not (d.detection or d.travelled or d.security in ("Open", "WEP", "WPA")
                                 or d.flags.get("wps")):
            return False
        text = self.query
        if not text:
            return True
        return any(text in (s or "").lower() for s in (d.name, d.mac, d.vendor, d.security, d.auth))


TABLE_STYLE = "QTableView::item { padding-left: 6px; padding-right: 10px; }"


def small_table(columns, stretch=1):
    t = QTableWidget(0, len(columns))
    t.setHorizontalHeaderLabels(columns)
    t.verticalHeader().hide()
    t.verticalHeader().setDefaultSectionSize(26)
    t.setShowGrid(False)
    t.setAlternatingRowColors(True)
    t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    t.setStyleSheet(TABLE_STYLE)
    h = t.horizontalHeader()
    h.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    h.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    h.setSectionResizeMode(stretch, QHeaderView.ResizeMode.Stretch)
    return t


def cell(text, color=None, mono=False, data=None):
    item = QTableWidgetItem(str(text))
    if color:
        item.setForeground(QColor(color))
    if mono:
        item.setFont(theme.mono_font(9.5))
    if data is not None:
        item.setData(Qt.ItemDataRole.UserRole, data)
    return item


class Elide(QLabel):
    """One line of text that ends in … when it does not fit, with the whole text in its tooltip."""

    def __init__(self, text="", name=None, size=9, weight=QFont.Weight.Normal,
                 align=Qt.AlignmentFlag.AlignLeft):
        super().__init__()
        if name:
            self.setObjectName(name)
        self.setFont(theme.ui_font(size, weight))
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(10)
        self._align = align
        self.setText(text)

    def setText(self, text):
        self._full = text or ""
        super().setText(self._full)
        self.update()

    def text(self):
        return self._full

    def sizeHint(self):
        return QSize(self.fontMetrics().horizontalAdvance(self._full) + 4, self.fontMetrics().height() + 2)

    def minimumSizeHint(self):
        return QSize(10, self.fontMetrics().height() + 2)

    def paintEvent(self, event):
        p = QPainter(self)
        shown = self.fontMetrics().elidedText(self._full, Qt.TextElideMode.ElideRight, self.width())
        self.setToolTip(self._full if shown != self._full else "")
        p.setPen(self.palette().color(QPalette.ColorRole.WindowText))
        p.setFont(self.font())
        p.drawText(self.rect(), int(self._align | Qt.AlignmentFlag.AlignVCenter), shown)
        p.end()


class Stat(QFrame):
    """A compact counter: the analysis needs the room below for itself. A click opens the tab with the details."""

    clicked = Signal()

    def __init__(self, title, color=theme.TEXT, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        accent = QFrame()
        accent.setFixedWidth(3)
        accent.setStyleSheet("background: %s; border-top-left-radius: 12px; border-bottom-left-radius: 12px;"
                             % color)
        outer.addWidget(accent)
        lay = QVBoxLayout()
        lay.setContentsMargins(10, 6, 10, 7)
        lay.setSpacing(0)
        outer.addLayout(lay, 1)
        self.title = Elide(title.upper(), "statLabel", 7.5, QFont.Weight.DemiBold)
        self.value = Elide("—", "statValue", 17, QFont.Weight.Bold)
        self.value.setStyleSheet("color: %s;" % color)
        self.sub = Elide("", "statSub", 8)
        for w in (self.title, self.value, self.sub):
            lay.addWidget(w)
        self.setMinimumWidth(80)

    def set(self, value, sub=None):
        self.value.setText(value if isinstance(value, str) else "{:,}".format(value))
        if sub is not None:
            self.sub.setText(sub)

    def link(self, tip, on_click):
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(tip)
        self.clicked.connect(on_click)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(event)


class Flow(QWidget):
    """Cards in two columns, or in one when the page is narrow, so nothing is ever cut or squeezed."""

    def __init__(self, narrow=820, ratio=(1, 1), parent=None):
        super().__init__(parent)
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 10, 0, 0)
        self.grid.setSpacing(10)
        self.narrow = narrow
        self.ratio = ratio
        self.items = []
        self.roomy = []
        self.cols = None

    def add(self, widget, wide=False, roomy=False):
        """wide: across both columns. roomy: only shown when there is room for two columns."""
        self.items.append((widget, wide))
        if roomy:
            self.roomy.append(widget)
        self._place(self.cols or 2)
        return widget

    def _place(self, cols):
        self.cols = cols
        for w, _ in self.items:
            self.grid.removeWidget(w)
        for r in range(self.grid.rowCount()):
            self.grid.setRowStretch(r, 0)
        row = col = 0
        for w in self.roomy:
            w.setVisible(cols == 2)
        for w, wide in self.items:
            if cols == 1 and w in self.roomy:
                continue
            if wide or cols == 1:
                if col:
                    row, col = row + 1, 0
                self.grid.addWidget(w, row, 0, 1, cols, Qt.AlignmentFlag.AlignTop)
                row += 1
                continue
            self.grid.addWidget(w, row, col)        # cards side by side share the row's height
            col += 1
            if col == cols:
                row, col = row + 1, 0
        self.grid.setRowStretch(row + 1, 1)
        self.grid.setColumnStretch(0, self.ratio[0])
        self.grid.setColumnStretch(1, self.ratio[1] if cols == 2 else 0)

    def resizeEvent(self, event):
        cols = 1 if self.width() < self.narrow else 2
        if cols != self.cols:
            self._place(cols)
        super().resizeEvent(event)


FINDING_NAMES = {"bad": "HIGH", "warn": "MEDIUM", "ok": "GOOD", "info": "INFO"}


class Finding(QFrame):
    """One thing the drive found: a severity stripe and badge, the sentence, and the tab with the details.
    Clicking it opens that tab."""

    clicked = Signal()

    def __init__(self, level, text, tab, parent=None):
        super().__init__(parent)
        color = FINDING_COLORS[level]
        self.setObjectName("finding")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setStyleSheet(
            "QFrame#finding { background: %s; border: 1px solid %s; border-left: 3px solid %s; border-radius: 7px; }"
            "QFrame#finding:hover { border-color: %s; border-left: 3px solid %s; }"
            % (theme.mix(color, theme.PANEL, 0.1), theme.LINE, color, theme.FAINT, color))
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 5, 8, 5)
        lay.setSpacing(8)
        badge = QLabel(FINDING_NAMES[level])
        badge.setFont(theme.ui_font(6.5, QFont.Weight.Bold))
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setFixedWidth(50)
        badge.setStyleSheet("color: %s; border: 1px solid %s; border-radius: 4px; padding: 1px 0; "
                            "background: transparent;" % (color, color))
        lay.addWidget(badge, 0, Qt.AlignmentFlag.AlignTop)
        words = QLabel(text)
        words.setWordWrap(True)
        words.setFont(theme.ui_font(9.5))
        words.setStyleSheet("background: transparent; border: none;")
        lay.addWidget(words, 1)
        where = QLabel("%s  ›" % tab)
        where.setFont(theme.ui_font(8, QFont.Weight.DemiBold))
        where.setStyleSheet("color: %s; background: transparent; border: none;" % theme.FAINT)
        lay.addWidget(where, 0, Qt.AlignmentFlag.AlignTop)
        self.level = level

    def mousePressEvent(self, event):
        self.clicked.emit()


def section(title, widget=None, hint=""):
    box, lay = card(QVBoxLayout, spacing=8)
    head = QHBoxLayout()
    head.setSpacing(10)
    head.addWidget(label(title.upper(), "section", 9))
    if hint:
        head.addWidget(Elide(hint, "muted", 8.5, align=Qt.AlignmentFlag.AlignRight), 1)
    else:
        head.addStretch(1)
    lay.addLayout(head)
    if widget is not None:
        lay.addWidget(widget)
    return box, lay


def fit_table(t, max_rows=12):
    """Tall enough for its rows, up to max_rows; the rest scroll inside it."""
    rows = max(3, min(max_rows, t.rowCount()))
    t.setFixedHeight(t.horizontalHeader().height() + rows * t.verticalHeader().defaultSectionSize() + 6)


def scroller_frameless(inner):
    area = scroller(inner)
    area.setStyleSheet("QScrollArea { background: transparent; }")
    return area


def scroller(inner):
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setWidget(inner)
    return area


def overview_data(report):
    """Compute the small chart inputs and counters in the reader, before the Qt handoff."""
    if report is None or not report.devices:
        return None
    return SimpleNamespace(summary=report.summary(), findings=report.findings(), grade=report.grade(),
                           security=report.security(), bands=report.bands(), discovery=report.discovery(),
                           spread=report.signal_spread(), days=report.days() if report.duration > 86400 else 1)


class AnalyzePage(Page):
    title = "Analyze"

    def __init__(self, ctl, parent=None):
        super().__init__(ctl, parent)
        self.report = None
        self._filled = set()
        self._overview = None
        self.choice = LATEST
        self.extra = []                # files opened from elsewhere
        self._files_sig = None
        self._latest = None
        self._listing = BackgroundRead(self)
        self._next_check = 0.0
        self._listing.ready.connect(self._update_picker)
        self._loading = False
        self._pending = None
        self._loaded_sig = None
        self.color_mode = "Band"
        self._result = WorkerInbox(self, self._loaded)
        self._imports = WorkerInbox(self, self._import_result)
        self._vendors = WorkerInbox(self, self._vendors_done)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 12)
        root.setSpacing(10)

        # Which logs
        bar = QHBoxLayout()
        bar.setSpacing(8)
        bar.addWidget(label("LOG", "section", 9))
        self.picker = QComboBox()
        self.picker.setMinimumWidth(220)
        self.picker.setMaximumWidth(420)
        self.picker.activated.connect(self._picked_log)
        bar.addWidget(self.picker, 1)
        self.b_open_file = button("Open file…", None, self.open_files)
        self.b_open_file.setToolTip("Analyze a log from anywhere: WiGLE CSV, Kismet, NetStumbler, GPX, KML, a "
                                    "Biscuit backup … (other formats are imported into your logs first)")
        bar.addWidget(self.b_open_file)
        self.state = Elide("", "muted", 9)
        bar.addWidget(self.state, 2)
        root.addLayout(bar)

        # Counters
        stats = self.counters = self.stats_row = Reflow(min_width=112)
        self.s_wifi = Stat("Wi-Fi", theme.WIFI_COLOR)
        self.s_bt = Stat("Bluetooth", theme.BLE_COLOR)
        self.s_alerts = Stat("Detections", theme.RED)
        self.s_open = Stat("At risk", theme.AMBER)
        self.s_dist = Stat("Driven", theme.TEXT)
        self.s_time = Stat("Time", theme.TEXT)
        for s in (self.s_wifi, self.s_bt, self.s_alerts, self.s_open, self.s_dist, self.s_time):
            stats.add(s)
        root.addWidget(self.stats_row)
        self.s_wifi.link("List every Wi-Fi network", lambda: self._list_kind("Wi-Fi", (WIFI,)))
        self.s_bt.link("List every Bluetooth device", lambda: self._list_kind("Bluetooth", (BLE, BT)))
        self.s_alerts.link("See them on the map, over every drive", lambda: self.show_alerts())
        self.s_open.link("Open the security details", lambda: self.open_tab("Security"))
        self.s_dist.link("Show the route", lambda: self.open_tab("Map", busiest=False))
        self.s_time.link("Show the route", lambda: self.open_tab("Map", busiest=False))

        # The empty state, then the tabs
        self.stack = QStackedWidget()
        root.addWidget(self.stack, 1)
        empty = QWidget()
        el = QVBoxLayout(empty)
        el.addStretch(1)
        self.empty_title = label("No wardrive to analyze yet", None, 15, QFont.Weight.Bold)
        self.empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        el.addWidget(self.empty_title)
        self.empty_text = label("Drive with Wardrive on, or open a WiGLE CSV log from any device. Analyze shows the "
                                "route, what was found where, its security, the most seen networks, vendors and every "
                                "alert on the map.", "help", 10, wrap=True)
        self.empty_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_text.setMaximumWidth(560)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.empty_text)
        row.addStretch(1)
        el.addLayout(row)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(button("Open a WiGLE log…", "primary", self.open_files))
        row.addStretch(1)
        el.addLayout(row)
        el.addStretch(2)
        self.stack.addWidget(empty)

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().setDrawBase(False)
        self.stack.addWidget(self.tabs)
        self.tabs.addTab(self._overview_tab(), "Overview")
        self.tabs.addTab(self._map_tab(), "Map")
        self.tabs.addTab(self._security_tab(), "Security")
        self.tabs.addTab(self._networks_tab(), "Most seen")
        self.tabs.addTab(self._vendors_tab(), "Vendors")
        self.tabs.addTab(self._alerts_tab(), "Alerts")
        self.tabs.addTab(self._devices_tab(), "Devices")
        self._fit_pending = False
        self.tabs.currentChanged.connect(self._tab_changed)

    def set_shape(self, shape):
        """Portrait: the map tab puts the map on top and what is picked under it."""
        super().set_shape(shape)
        narrow = shape == "narrow"
        self.picker.setMinimumWidth(120 if narrow else 220)
        self.b_open_file.setText("Open…" if narrow else "Open file…")
        self.map_split.setOrientation(Qt.Orientation.Vertical if narrow else Qt.Orientation.Horizontal)
        self.map_side.setMinimumWidth(0 if narrow else 236)
        self.map_side.setMaximumWidth(16777215 if narrow else 340)
        self.map_side.setMaximumHeight(380 if narrow else 16777215)
        self.map_side.layout().setContentsMargins(0 if narrow else 10, 10, 0, 0)
        self.alerts_view.set_narrow(narrow)
        self._place_hero(narrow)
        # Seven tabs across a turned screen, without scroll arrows.
        self.tabs.tabBar().setStyleSheet("QTabBar::tab { padding: 8px 7px; }" if narrow else "")
        # The device filter gets a line of its own under the kind buttons.
        if narrow != (self.dev_find.indexOf(self.search) >= 0):
            for w in (self.dev_count, self.search):
                (self.dev_bar if narrow else self.dev_find).removeWidget(w)
            target = self.dev_find if narrow else self.dev_bar
            if narrow:
                target.addWidget(self.search, 1)
                target.addWidget(self.dev_count)
            else:
                target.addWidget(self.dev_count)
                target.addWidget(self.search)

    # Header buttons, shown by the main window
    def actions(self):
        self.b_reload = button("Reload", None, lambda: self.load(force=True))
        self.b_export = button("Export report", "primary", lambda: self.export())
        self.b_export.setEnabled(False)
        return [self.b_reload, self.b_export]

    # Tabs
    def _overview_tab(self):
        flow = Flow(narrow=660, ratio=(1, 1))
        # The drive at a glance: its grade, its shape and its pace.
        hero, hl = card(QGridLayout, margins=(12, 10, 12, 10), spacing=14)
        self.ov_hero = hl
        self.ov_grade = GradeBadge()
        self.ov_grade.setMinimumWidth(220)
        self.ov_sketch = RouteSketch()
        self.ov_sketch.setFixedSize(150, 104)
        self.ov_sketch.setCursor(Qt.CursorShape.PointingHandCursor)
        self.ov_sketch.setToolTip("Open the map")
        self.ov_sketch.mousePressEvent = lambda event: self.open_tab("Map", busiest=False)
        facts = QGridLayout()
        facts.setHorizontalSpacing(14)
        facts.setVerticalSpacing(2)
        self.ov_facts = {}
        for i, (key, name) in enumerate((("pace", "Average speed"), ("top", "Top speed"), ("per_km", "Found per km"),
                                         ("per_min", "Found per minute"))):
            facts.addWidget(Elide(name.upper(), "statLabel", 7), (i // 2) * 2, i % 2)
            value = Elide("—", None, 12, QFont.Weight.Bold)
            facts.addWidget(value, (i // 2) * 2 + 1, i % 2)
            self.ov_facts[key] = value
        self.ov_pace = QWidget()
        facts.setContentsMargins(0, 0, 0, 0)
        self.ov_pace.setLayout(facts)
        self._place_hero(False)
        flow.add(hero, wide=True)

        self.findings_box, fl = section("What this drive found", hint="click a line for the details")
        self.findings = QVBoxLayout()
        self.findings.setSpacing(5)
        fl.addLayout(self.findings)
        flow.add(self.findings_box, wide=True)

        self.ov_alerts = Bars(empty="Nothing a Recon signature knows was heard on this drive")
        self.ov_alerts.picked.connect(lambda i: self.show_alerts(self._ov_alert_kinds[i]))
        self.ov_alerts_box, lay = section("Alerts on this drive", self.ov_alerts, "click to see them on the map")
        self.ov_alerts_more = label("", "muted", 8.5, wrap=True)
        lay.addWidget(self.ov_alerts_more)
        self._ov_alert_kinds = []
        flow.add(self.ov_alerts_box, wide=True)

        self.ov_ring = Ring()
        self.ov_ring.picked.connect(lambda name: self._goto_devices(name))
        box, _ = section("Security", self.ov_ring, "click to list")
        flow.add(box)
        self.ov_bands = Bars()
        box, _ = section("Bands and Bluetooth", self.ov_bands)
        flow.add(box)

        self.ov_curve = Curve()
        box, lay = section("Found over the drive", self.ov_curve, "running total")
        lay.addWidget(self._legend_label([(theme.WIFI_COLOR, "Wi-Fi"), (theme.BLE_COLOR, "Bluetooth, stacked")]))
        flow.add(box)
        self.ov_signal = Bars(label_width=0.36)
        box, lay = section("Signal strength", self.ov_signal, "best reading of each network, in dBm")
        self.ov_signal_note = label("", "muted", 8.5, wrap=True)
        lay.addWidget(self.ov_signal_note)
        flow.add(box)

        self.ov_time = Timeline()
        self.ov_time.picked.connect(self._time_picked)
        box, lay = section("New devices over the drive", self.ov_time, "click a bar to see where you were")
        lay.addWidget(self._legend_label([(theme.WIFI_COLOR, "Wi-Fi"), (theme.BLE_COLOR, "Bluetooth"),
                                          (theme.RED, "alert", "●")]))
        flow.add(box, wide=True)
        self.ov_meta = label("", "muted", 8.5, wrap=True)
        flow.add(self.ov_meta, wide=True)
        return scroller(flow)

    def _place_hero(self, narrow):
        """The grade, the route sketch and the pace in a row; on a turned screen the pace goes under the other two."""
        hl = self.ov_hero
        for item in (self.ov_grade, self.ov_sketch, self.ov_pace):
            hl.removeWidget(item)
        if narrow:
            hl.addWidget(self.ov_grade, 0, 0, 1, 2)
            hl.addWidget(self.ov_sketch, 1, 0, Qt.AlignmentFlag.AlignVCenter)
            hl.addWidget(self.ov_pace, 1, 1)
        else:
            hl.addWidget(self.ov_grade, 0, 0)
            hl.addWidget(self.ov_sketch, 0, 1, Qt.AlignmentFlag.AlignVCenter)
            hl.addWidget(self.ov_pace, 0, 2)
        for col, stretch in enumerate((0, 1, 0) if narrow else (5, 0, 4)):
            hl.setColumnStretch(col, stretch)

    @staticmethod
    def _legend_label(items):
        w = label("", "muted", 8.5)
        w.setTextFormat(Qt.TextFormat.RichText)
        w.setText(" &nbsp; ".join('<span style="color:%s">%s</span> %s' % (i[0], i[2] if len(i) > 2 else "■",
                                                                         html.escape(i[1])) for i in items))
        return w

    def _map_tab(self):
        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)
        self.map_split = split
        holder = QWidget()
        hl = QVBoxLayout(holder)
        hl.setContentsMargins(0, 10, 0, 0)
        self.map = AnalyzeMap()
        self.map.picked.connect(self._map_picked)
        hl.addWidget(self.map)
        tools = QVBoxLayout(self.map)
        tools.setContentsMargins(10, 10, 10, 10)
        self.map_key = label("", None, 8.5)
        self.map_key.setTextFormat(Qt.TextFormat.RichText)
        self.map_key.setStyleSheet("background: rgba(%s,205); border-radius: 8px; padding: 4px 9px;" % theme.BG_RGB)
        key_row = QHBoxLayout()
        key_row.addWidget(self.map_key)
        key_row.addStretch(1)
        tools.addLayout(key_row)
        tools.addStretch(1)
        zoom = QHBoxLayout()
        zoom.addStretch(1)
        zoom.addWidget(button("Whole drive", None, self.fit_map))
        zoom.addWidget(button("−", None, lambda: self.map.zoom_by(-1)))
        zoom.addWidget(button("+", None, lambda: self.map.zoom_by(1)))
        tools.addLayout(zoom)
        tools.addSpacing(18)
        split.addWidget(holder)

        side = QWidget()
        side.setMinimumWidth(236)
        side.setMaximumWidth(340)
        self.map_side = side
        sl = QVBoxLayout(side)
        sl.setContentsMargins(10, 10, 0, 0)
        sl.setSpacing(10)
        show, shl = section("Show")
        show.setStyleSheet("QPushButton#filter { padding: 4px 8px; }")
        grid = QGridLayout()
        grid.setSpacing(6)
        self.layer = {}
        for i, name in enumerate(("Route", "Alerts", "Wi-Fi", "Bluetooth", "Heat")):
            b = button(name, "filter", self._layers, checkable=True)
            b.setChecked(name != "Heat")
            self.layer[name] = b
            grid.addWidget(b, i // 2, i % 2)
        shl.addLayout(grid)
        row = QHBoxLayout()
        row.addWidget(label("Colour dots by", "muted", 9))
        self.color_box = QComboBox()
        self.color_box.addItems(COLOR_MODES)
        self.color_box.currentTextChanged.connect(self._set_colors)
        row.addWidget(self.color_box, 1)
        shl.addLayout(row)
        sl.addWidget(show)
        self.detail_box, dl = section("Picked")
        self.detail_title = label("Click anything on the map", None, 12, QFont.Weight.Bold, wrap=True)
        self.detail_sub = label("", "muted", 9, wrap=True)
        self.detail_grid = QGridLayout()
        self.detail_grid.setHorizontalSpacing(10)
        self.detail_grid.setVerticalSpacing(4)
        dl.addWidget(self.detail_title)
        dl.addWidget(self.detail_sub)
        dl.addLayout(self.detail_grid)
        dl.addStretch(1)
        sl.addWidget(scroller_frameless(self.detail_box), 1)
        split.addWidget(side)
        split.setStretchFactor(0, 4)
        split.setStretchFactor(1, 1)
        self._update_key()
        return split

    def _security_tab(self):
        flow = Flow()
        box, lay = card(QHBoxLayout, margins=(12, 8, 12, 8), spacing=16)
        self.sec_grade = GradeBadge()
        lay.addWidget(self.sec_grade, 1)
        self.sec_scores = Bars(row_height=19, label_width=0.42)
        self.sec_scores.setMinimumWidth(260)
        lay.addWidget(self.sec_scores, 1)
        flow.add(box, wide=True)
        self.sec_ring = Ring()
        self.sec_ring.picked.connect(lambda name: self._goto_devices(name))
        box, lay = section("Security of every Wi-Fi network", self.sec_ring, "click to list")
        self.sec_notes = label("", "help", 9, wrap=True)
        self.sec_notes.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(self.sec_notes)
        flow.add(box)
        self.sec_kinds = Bars(empty="No telling names")
        self.sec_kinds.picked.connect(lambda i: self._goto_kind(self.sec_kinds.rows[i][0]))
        box, lay = section("What the names say", self.sec_kinds, "from the name only, so a hint")
        self.sec_extra = Bars(empty="None")
        lay.addWidget(label("FLAGS", "statLabel", 7.5))
        lay.addWidget(self.sec_extra)
        flow.add(box)
        self.risky = small_table(("Name", "Address", "Security", "Why", "Best", "Vendor"), 5)
        self.risky.cellClicked.connect(lambda r, c: self._show_device(self.risky.item(r, 0).data(
            Qt.ItemDataRole.UserRole)))
        self.risky_box, _ = section("Networks worth a look", self.risky, "no password, broken encryption or WPS on")
        flow.add(self.risky_box, wide=True)
        return scroller(flow)

    def _networks_tab(self):
        flow = Flow()
        self.top_names = Bars(label_width=0.45)
        self.top_names.picked.connect(self._name_picked)
        box, _ = section("Most common network names", self.top_names, "access points each")
        flow.add(box)
        self.top_seen = Bars(label_width=0.45)
        self.top_seen.picked.connect(lambda i: self._show_device(self._seen[i]))
        box, _ = section("Most seen devices", self.top_seen, "times logged")
        flow.add(box)
        self.top_strong = Bars(label_width=0.45)
        self.top_strong.picked.connect(lambda i: self._show_device(self._strong[i]))
        box, _ = section("Strongest networks", self.top_strong, "closest to the road")
        flow.add(box)
        self.top_travel = Bars(label_width=0.45, empty="Nothing stayed with you on this drive.")
        self.top_travel.picked.connect(lambda i: self._show_device(self._travel[i]))
        box, lay = section("Travelled with you", self.top_travel, "heard this far apart")
        lay.addWidget(label("Heard over more than %d m for more than %d minutes. Mostly buses, other cars and "
                            "phones; a tracker here is worth a look." % (analysis.TRAVEL_MIN_M,
                                                                         analysis.TRAVEL_MIN_S // 60),
                            "muted", 8.5, wrap=True))
        flow.add(box)
        chans = QWidget()
        cl = QHBoxLayout(chans)
        cl.setContentsMargins(0, 0, 0, 0)
        self.ch = {}
        for band in ("2.4", "5", "6"):
            c = Columns("%s GHz channels" % band)
            self.ch[band] = c
            cl.addWidget(c, {"2.4": 2, "5": 4, "6": 4}[band])
        box, _ = section("Channels", chans, "networks on each")
        flow.add(box, wide=True)
        return scroller(flow)

    def _vendors_tab(self):
        flow = Flow()
        top = QWidget()
        row = QHBoxLayout(top)
        row.setContentsMargins(0, 0, 0, 0)
        self.vendor_state = label("", "help", 9.5, wrap=True)
        self.b_vendors = button("Get vendor list", None, self.get_vendors)
        row.addWidget(self.vendor_state, 1)
        row.addWidget(self.b_vendors, 0, Qt.AlignmentFlag.AlignTop)
        flow.add(top, wide=True)
        self.v_wifi = Bars(label_width=0.5, empty="No vendors known: get the vendor list above")
        self.v_wifi.picked.connect(lambda i: self._goto_devices(self.v_wifi.rows[i][0]))
        box, _ = section("Wi-Fi makers (OUI)", self.v_wifi, "access points")
        flow.add(box)
        self.v_bt = Bars(label_width=0.5, empty="No vendors known")
        self.v_bt.picked.connect(lambda i: self._goto_devices(self.v_bt.rows[i][0]))
        box, lay = section("Bluetooth makers", self.v_bt, "devices")
        self.v_private = label("", "muted", 9, wrap=True)
        lay.addWidget(self.v_private)
        flow.add(box)
        self.v_oui = small_table(("OUI", "Vendor", "Wi-Fi", "Bluetooth", "Most common name"), 1)
        self.v_oui.cellClicked.connect(lambda r, c: self._goto_devices(self.v_oui.item(r, 0).text()))
        box, _ = section("Address blocks (OUI) seen most", self.v_oui, "click to list")
        flow.add(box, wide=True)
        return scroller(flow)

    def _alerts_tab(self):
        """Every alert on one map, over the way every past drive went (alertatlas.py)."""
        from .alertatlas import AlertAtlas
        self.alerts_view = AlertAtlas(self.ctl)
        return self.alerts_view

    def _devices_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 10, 0, 0)
        bar = QHBoxLayout()
        self.kind_filters = {}
        for name, kinds in (("Everything", None), ("Wi-Fi", (WIFI,)), ("Bluetooth", (BLE, BT)),
                            ("Flagged", "flagged")):
            b = button(name, "filter", lambda _=False, n=name, k=kinds: self._kind_filter(n, k), checkable=True)
            b.setChecked(name == "Everything")
            self.kind_filters[name] = b
            bar.addWidget(b)
        bar.addStretch(1)
        self.dev_bar = bar
        self.dev_find = QHBoxLayout()
        self.dev_count = label("", "muted", 9)
        bar.addWidget(self.dev_count)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter by name, address, vendor or security")
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(160)
        self.search.textChanged.connect(self._search)
        bar.addWidget(self.search)
        lay.addLayout(bar)
        lay.addLayout(self.dev_find)
        self.model = DeviceModel()
        self.proxy = SortProxy()
        self.proxy.setSourceModel(self.model)
        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(26)
        self.table.setShowGrid(False)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(8, Qt.SortOrder.DescendingOrder)
        self.table.setStyleSheet(TABLE_STYLE)
        header = self.table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        widths = (76, 200, 140, 150, 90, 40, 70, 74, 60, 74, 74, 96)
        for i, width in enumerate(widths):
            if i != 1:
                header.resizeSection(i, width)
        # The columns that fit, the most telling first, so the list never scrolls sideways.
        from .pages import fit_columns          # here, not at the top: pages imports the log analyzer, which imports this
        fit_columns(self.table, (1, 0, 2, 4, 7, 6, 3, 8, 5, 10, 9, 11), {**dict(enumerate(widths)), 1: 160})
        self.table.doubleClicked.connect(lambda index: self._show_device(
            self.model.rows[self.proxy.mapToSource(index).row()]))
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._device_menu)
        lay.addWidget(self.table, 1)
        footer = QHBoxLayout()
        footer.addWidget(label("Double-click for the map, or explore this identifier's history across all logs.",
                               "muted", 8.5, wrap=True), 1)
        self.b_device_history = button("Device history", None, self._device_history)
        self.b_device_history.setEnabled(False)
        self.table.selectionModel().currentRowChanged.connect(
            lambda current, previous: self.b_device_history.setEnabled(current.isValid()))
        footer.addWidget(self.b_device_history)
        lay.addLayout(footer)
        return w

    def _device_history(self, device=None):
        if device is None or isinstance(device, bool):
            index = self.table.currentIndex()
            if not index.isValid():
                return
            device = self.model.rows[self.proxy.mapToSource(index).row()]
        if hasattr(self.window(), "device_history"):
            self.window().device_history(list(self.report.files) if self.report else (), device.kind, device.mac)

    def _device_menu(self, pos):
        index = self.table.indexAt(pos)
        if not index.isValid():
            return
        device = self.model.rows[self.proxy.mapToSource(index).row()]
        menu = QMenu(self)
        menu.addAction("History across all logs", lambda: self._device_history(device))
        if hasattr(self.window(), "mark_action"):
            self.window().mark_action(menu, device.kind, device.mac, device.name or "")
        menu.addAction("Show on map", lambda: self._show_device(device)).setEnabled(device.where is not None)
        menu.exec(self.table.viewport().mapToGlobal(pos))

    # Loading
    def in_library(self, path):
        """True for a log already in this computer's library: its own logs folder or the imported ones."""
        try:
            where = Path(path).resolve().parent
        except OSError:
            return False
        own = Path(self.ctl.logs_dir).resolve()
        return where == own or where == own / "imported"

    def _fill_picker(self, opened=(), logs=None):
        if logs is None:
            self._listing.discard = True
            logs = self.ctl.log_files()
        logs = [f for f in logs if f["kind"] == "Wi-Fi + BT"]
        files = [f for f in logs if f.get("imported") is None]
        imported = sorted((f for f in logs if f.get("imported") is not None),
                          key=lambda f: f["mtime"], reverse=True)
        known = {f["path"] for f in logs} if opened else set()
        for path in opened:
            if path not in known and path not in self.extra:
                self.extra.append(path)
        latest = next((f for f in files if not f["active"]), None)
        if latest is None:
            latest = files[0] if files else imported[0] if imported else None
        self._latest = latest["path"] if latest else None
        # File growth can change the report without changing any of the picker labels.
        sig = ([(f["path"], f["active"]) for f in files],
               [(f["path"], f["imported"]) for f in imported], list(self.extra))
        if sig == self._files_sig:
            return
        self._files_sig = sig
        self.picker.blockSignals(True)
        self.picker.clear()
        self.picker.addItem("Latest drive", LATEST)
        for f in files:
            name = f["name"].replace("quartermaster_", "").replace(".wigle.csv", "")
            try:
                stamp = time.strftime("%a %d %b %Y, %H:%M", time.strptime(name[:15], "%Y%m%d-%H%M%S"))
            except ValueError:
                stamp = name
            self.picker.addItem("%s%s" % (stamp, "  (recording)" if f["active"] else ""), str(f["path"]))
        # Imported drives, newest first, each on its own: a friend's drive or one from the Biscuit can be read alone.
        for f in imported:
            m = f.get("imported") or {}
            when = time.strftime("%a %d %b %Y, %H:%M", time.localtime(m["start"])) if m.get("start") else f["name"]
            source = m.get("device") or m.get("app") or m.get("format") or "another device"
            self.picker.addItem("%s  (imported, %s)" % (when, source), str(f["path"]))
            self.picker.setItemData(self.picker.count() - 1, "Imported from %s" % source, Qt.ItemDataRole.ToolTipRole)
        for p in self.extra:
            self.picker.addItem("%s  (opened)" % Path(p).name, str(p))
        index = self.picker.findData(self.choice)
        if index < 0:
            self.choice = LATEST
        self.picker.setCurrentIndex(max(0, index))
        self.picker.blockSignals(False)

    def _paths(self):
        path = self._latest if self.choice == LATEST else Path(self.choice)
        return [path] if path else []

    def _picked_log(self, index):
        self.choice = self.picker.itemData(index)
        self.load()

    def open_files(self):
        start = str(self.ctl.logs_dir if self.ctl.logs_dir.exists() else Path.home())
        path, _ = popups.open_file(self, "Open a wardrive log", start, importlogs.FILE_FILTER)
        if not path:
            return
        # Anything from outside the log library (a friend's WiGLE CSV, Kismet, NetStumbler, a Biscuit backup …) goes
        # into it first, so the drive also feeds the Alerts map and Sightings, then it is analyzed from there.
        # Imported logs are never uploaded (sendlogs.py).
        if self.in_library(path):
            self.open_paths([path])
            return
        self.state.setText("Importing %s…" % Path(path).name)
        self.state.setStyleSheet("")

        send = self._imports.begin()
        ctl = self.ctl

        def work():
            try:
                result = ctl.import_logs([path], progress=lambda text, f: send(text, final=False))
                got = [str(l["path"]) for l in result.logs] + [str(p) for p in result.already_paths]
                error = None if got else result.words()
            except Exception as exc:
                got, error = [], str(exc) or exc.__class__.__name__
            send(got, error or "")

        threading.Thread(target=work, daemon=True, name="import").start()

    def _import_result(self, value, error=None):
        if error is None:
            self._working(value)
        else:
            self._imported(value, error)

    def _imported(self, paths, error):
        if error:
            self.state.setText("Could not open it: %s" % error)
            self.state.setStyleSheet("color: %s;" % theme.RED)
            return
        self._files_sig = None
        self.open_paths(paths)

    def _working(self, text):
        if self._loading or text:
            self.state.setText(text)

    def open_paths(self, paths):
        """Archives and sessions can contain several logs. List them separately and open just the first."""
        paths = [Path(p) for p in paths]
        if not paths:
            return
        self._fill_picker(paths)
        self.choice = str(paths[0])
        self.picker.setCurrentIndex(self.picker.findData(self.choice))
        if len(paths) > 1 and hasattr(self.window(), "toast"):
            self.window().toast("Showing the first of %d drives. Pick another from the Log list." % len(paths))
        self.load(force=True)

    def load(self, force=False):
        paths = self._paths()
        sig = [(str(p), self._stamp(p)) for p in paths]
        if not force and sig == self._loaded_sig:
            if self._loading:
                self._pending = None     # the user returned to the drive already being read
            return
        if self._loading:
            self._pending = True
            return
        if not paths:
            self.report = None
            self._loaded_sig = sig
            self._show_empty()
            return
        self._loading = True
        self._loaded_sig = sig
        self.state.setText("Reading %s…" % paths[0].name)
        if hasattr(self, "b_export"):
            self.b_export.setEnabled(False)
        root = self.ctl.root
        result = self._result.begin()

        def work():
            try:
                report = analysis.analyze(paths, root=root)
                overview, error = overview_data(report), None
            except Exception as exc:     # a broken file must never take the window down
                report, error, overview = None, exc, None
            result(report, error, overview)

        threading.Thread(target=work, daemon=True, name="analyze").start()

    def load_now(self, paths=None):
        """The same as load(), on this thread: for tests and the screenshot script."""
        if paths:
            self.choice = str(paths[0])
        elif self.choice == LATEST:
            self._fill_picker()
        paths = self._paths()
        self._loaded_sig = [(str(p), self._stamp(p)) for p in paths]
        self._loaded(analysis.analyze(paths, root=self.ctl.root), None)

    @staticmethod
    def _stamp(path):
        try:
            st = path.stat()
            return st.st_size, st.st_mtime_ns
        except OSError:
            return None

    def _loaded(self, report, error, overview=None):
        self._loading = False
        if self._pending:
            self._pending = None
            self.load(force=True)       # skip drawing the superseded report
            return
        if error is not None:
            self.report = None
            self._show_empty()
            self.state.setText("Could not read it: %s" % error)
            self.state.setStyleSheet("color: %s;" % theme.RED)
        else:
            self.state.setStyleSheet("")
            self.report = report
            self._overview = overview or overview_data(report)
            self._show()
            left = getattr(report, "unreadable", None)
            if left and report.devices:
                self.state.setText("%s  ·  left out %s: %s" % (self.state.text(),
                    left[0][0].name if len(left) == 1 else "%d unreadable logs" % len(left), left[0][1]))
                self.state.setStyleSheet("color: %s;" % theme.AMBER)

    # Showing a report
    def _clear_details(self):
        # Drop references to the preceding drive even if its detail tabs are never opened again.
        self._filled.clear()
        self.map.set_route([])
        self.map.set_points([])
        self.map.set_heat([])
        self.map.items, self.map.pins, self.map.selection = [], [], None
        self._names, self._seen, self._strong, self._travel = [], [], [], []
        self.risky.setRowCount(0)
        if self.model.rows:
            self.model.set_rows([])

    def _show_empty(self):
        self._clear_details()
        self._overview = None
        self.stack.setCurrentIndex(0)
        self.state.setText("")
        for s in (self.s_wifi, self.s_bt, self.s_alerts, self.s_open, self.s_dist, self.s_time):
            s.set("—", "")
        if hasattr(self, "b_export"):
            self.b_export.setEnabled(False)

    def _show(self):
        r = self.report
        if r is None or not r.devices:
            self._show_empty()
            if r is not None:
                self.empty_title.setText("Nothing usable in this log")
                self.state.setText("%d rows had no position" % r.skipped if r.skipped else "")
            return
        self._clear_details()
        self.stack.setCurrentIndex(1)
        if hasattr(self, "b_export"):
            self.b_export.setEnabled(True)
        sm = self._overview.summary
        self.s_wifi.set(sm["wifi"], "%d on 5 or 6 GHz" % (sm["band_5"] + sm["band_6"]))
        self.s_bt.set(sm["bluetooth"], "%d private" % sm["private_bt"])
        self.s_alerts.set(sm["detections"], "%d raised an alert" % sm["alerts"] if sm["alerts"] else
                          "none raised an alert" if sm["detections"] else "nothing flagged")
        self.s_open.set(sm["at_risk"], "%d%% of Wi-Fi" % round(100.0 * sm["at_risk"] / sm["wifi"]) if sm["wifi"]
                        else "")
        self.s_dist.set(metres(r.distance_m), ("avg %.0f km/h" % sm["avg_kmh"] if sm["avg_kmh"] else "") +
                        (" · top %.0f" % sm["top_kmh"] if sm["top_kmh"] else ""))
        days = self._overview.days
        if days > 1:
            # Many drives over weeks or years: the time spent driving, not the calendar between the first and last.
            self.s_time.set(fmt_time(r.moving_s), "driving, over %d days" % days)
            self.s_time.setToolTip("%s to %s" % (when(r.started, "%d %b %Y"), when(r.ended, "%d %b %Y")))
        else:
            self.s_time.set(fmt_time(r.duration), "%s – %s" % (when(r.started, "%H:%M"), when(r.ended, "%H:%M")))
            self.s_time.setToolTip("")
        name = r.files[0].name if r.files else ""
        self.state.setText("{:,} rows · {:,} devices · {}".format(r.rows, len(r.devices), name))
        self._fill_overview()
        self._fill_alerts()             # the historical map keeps its own scope and filter state
        self._ensure_tab(self.tabs.currentIndex())

    def _ensure_tab(self, index):
        if index in self._filled or not self.report or not self.report.devices:
            return
        build = {1: self._fill_map, 2: self._fill_security, 3: self._fill_networks,
                 4: self._fill_vendors, 6: self._fill_devices}.get(index)
        if build is not None:
            build()
            self._filled.add(index)

    def _fill_devices(self):
        self.model.set_rows(self.report.devices.values())
        self._count()

    def _fill_overview(self):
        r = self.report
        sm = self._overview.summary
        while self.findings.count():
            item = self.findings.takeAt(0)
            if item.widget():
                item.widget().hide()         # gone from sight now, not when the event loop gets round to it
                item.widget().deleteLater()
        for level, text, tab in self._overview.findings:
            row = Finding(level, text, tab)
            row.clicked.connect(lambda t=tab: self.open_tab(t))
            self.findings.addWidget(row)
        self.ov_grade.set(self._overview.grade)
        self.ov_sketch.set(r.route, r.route_heat, r.alerts)
        self.ov_facts["pace"].setText("%.0f km/h" % sm["avg_kmh"] if sm["avg_kmh"] else "—")
        self.ov_facts["top"].setText("%.0f km/h" % sm["top_kmh"] if sm["top_kmh"] else "—")
        self.ov_facts["per_km"].setText("{:,.0f}".format(sm["per_km"]) if sm["per_km"] else "—")
        self.ov_facts["per_min"].setText("{:,.0f}".format(sm["per_min"]) if sm["per_min"] else "—")
        total = sm["wifi"]
        self.ov_ring.set([(name, n, security_color(name)) for name, n in self._overview.security], "{:,}".format(total),
                         "networks")
        rows = [("%s GHz Wi-Fi" % b if b != "?" else "Wi-Fi, band unknown", n, theme.BAND_COLORS.get(b, theme.MUTED))
                for b, n in self._overview.bands]
        if sm["ble"]:
            rows.append(("Bluetooth LE", sm["ble"], theme.BLE_COLOR))
        if sm["classic"]:
            rows.append(("Bluetooth classic", sm["classic"], theme.BT_COLOR))
        if sm["cells"]:
            rows.append(("Cell towers", sm["cells"], theme.MUTED))
        self.ov_bands.set(rows)
        self.ov_curve.set(self._overview.discovery)
        spread = self._overview.spread
        self.ov_signal.set([(name, n, theme.rssi_color(floor + 5 if floor > -999 else -95),
                             "%d network%s with a best reading of %s dBm" % (n, "" if n == 1 else "s", name))
                            for name, n, floor in spread])
        near = sum(n for _, n, floor in spread if floor >= -60)
        self.ov_signal_note.setText("%d network%s within about a house or two of the road (-60 dBm or better)." % (
            near, "" if near == 1 else "s") if total else "")
        self.ov_time.set(r.timeline, r.bin_seconds)
        meta = r.meta
        bits = []
        if meta.get("appRelease"):
            bits.append("Logged by %s" % meta["appRelease"])
        if meta.get("model"):
            bits.append("on %s" % meta["model"])
        bits.append("{:,} rows from {} log{}".format(r.rows, len(r.files), "" if len(r.files) == 1 else "s"))
        if r.alert_files:
            bits.append("alerts from %s" % ", ".join(p.name for p in r.alert_files[:3]))
        if r.skipped:
            bits.append("{:,} rows without a position left out".format(r.skipped))
        self.ov_meta.setText(" · ".join(bits))

    def _fill_map(self):
        r = self.report
        self.map.set_route(r.route_heat)
        self.map.pins = r.alerts
        self.map.selection = None
        self._paint_points()
        self._fit_pending = True
        if self.map.isVisible():
            self.fit_map()
        self._detail(None)

    def _paint_points(self):
        r = self.report
        if r is None:
            return
        pts, items = [], []
        show_wifi, show_bt = self.layer["Wi-Fi"].isChecked(), self.layer["Bluetooth"].isChecked()
        for d in sorted(r.devices.values(), key=lambda d: d.kind == WIFI):
            if (d.kind == WIFI and not show_wifi) or (d.kind != WIFI and not show_bt) or d.kind == "CELL":
                continue
            where = d.where
            if not where:
                continue
            if self.color_mode == "Security" and d.kind == WIFI:
                color = security_color(d.security)
            elif self.color_mode == "Signal":
                color = theme.rssi_color(d.best)
            else:
                color = theme.device_color(d.kind, d.band)
            pts.append((where[0], where[1], QColor(color), 4.5 if d.kind == WIFI else 3.0))
            items.append((where[0], where[1], d))
        self.map.set_points(pts)
        self.map.items = items
        self.map.set_heat([(lat, lon, 1.0) for lat, lon, _ in items] if self.layer["Heat"].isChecked() else [])
        self._update_key()

    def _update_key(self):
        def dot(color, text):
            return '<span style="color:%s">●</span>&nbsp;%s' % (color, text)
        if self.color_mode == "Security":
            parts = [dot(security_color(s), s) for s in analysis.SECURITY_ORDER]
        elif self.color_mode == "Signal":
            parts = [dot(theme.GREEN, "-55 or better"), dot(theme.SIG_MID, "-67"), dot(theme.AMBER, "-78"),
                     dot(theme.RED, "weaker")]
        else:
            parts = [dot(theme.BAND_COLORS[b], "%s GHz" % b) for b in ("2.4", "5", "6")]
        parts.append(dot(theme.BLE_COLOR, "Bluetooth"))
        if self.layer["Route"].isChecked() if hasattr(self, "layer") else True:
            ramp = "".join('<span style="color:%s">▬</span>' % heat_color(k / 5.0) for k in range(6))
            parts.append("Route: quiet&nbsp;%s&nbsp;busy" % ramp)
        self.map_key.setText("&nbsp;&nbsp; ".join(parts))

    def _layers(self):
        self.map.show_route = self.layer["Route"].isChecked()
        self.map.show_pins = self.layer["Alerts"].isChecked()
        self.map.show_heat = self.layer["Heat"].isChecked()
        self._paint_points()
        self._update_key()
        self.map.update()

    def _set_colors(self, name):
        self.color_mode = name
        if self.color_box.currentText() != name:
            self.color_box.setCurrentText(name)
        self._paint_points()

    def _fit_header(self):
        """The counters show on the Overview, and on the chart tabs when the screen is tall enough. The map, the
        alerts map and the device list always get the room: the counters are on the Overview a tap away."""
        roomy = self.height() >= 700
        big = self.tabs.currentWidget() in (self.tabs.widget(1), self.alerts_view, self.tabs.widget(6))
        self.stats_row.setVisible(self.stack.currentIndex() == 0 or self.tabs.currentIndex() == 0 or
                                  (roomy and not big))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_header()

    def _tab_changed(self, index):
        self._ensure_tab(index)
        self._fit_header()
        if self.tabs.widget(index) is self.alerts_view:
            self.alerts_view.shown()
        # The map can only fit the drive once it has its real size.
        if index == 1 and self._fit_pending and self.map.selection is None:
            self.layout().activate()
            self.fit_map()

    def fit_map(self):
        self._fit_pending = False
        r = self.report
        if r is None:
            return
        pts = r.bounds
        if pts:
            if self.map.width() < 300:
                self.map.resize(900, 520)
            self.map.fit(pts, margin=50, max_zoom=17)

    def _fill_security(self):
        r = self.report
        self.sec_grade.set(self._overview.grade)
        counts = dict(self._overview.security)
        self.sec_scores.set([(n, analysis.SECURITY_SCORE[n], security_color(n),
                              "%s scores %d · %d network%s" % (n, analysis.SECURITY_SCORE[n], counts[n],
                                                                "" if counts[n] == 1 else "s"),
                              "%d pts" % analysis.SECURITY_SCORE[n]) for n in analysis.SECURITY_ORDER if counts.get(n)])
        self.sec_ring.set([(n, v, security_color(n)) for n, v in self._overview.security], "{:,}".format(len(r.wifi)),
                          "networks")
        notes = []
        for name, n in self._overview.security:
            color = security_color(name)
            notes.append('<b style="color:%s">%s</b> &nbsp;%s' % (color, name, SECURITY_NOTES[name]))
        self.sec_notes.setText("<br>".join(notes))
        self.sec_kinds.set([(k, n, theme.AMBER if k == "Factory name" else theme.BLUE,
                             "Matched from the network name only") for k, n in r.name_kinds()])
        wifi = r.wifi
        flags = [("Hidden name", sum(1 for d in wifi if not d.name), theme.MUTED),
                 ("WPS on", sum(1 for d in wifi if d.flags.get("wps")), theme.AMBER),
                 ("TKIP only", sum(1 for d in wifi if d.flags.get("tkip")), theme.RED),
                 ("Ad hoc", sum(1 for d in wifi if d.flags.get("adhoc")), theme.CYAN),
                 ("Private (random) BSSID", sum(1 for d in wifi if d.random), theme.VIOLET)]
        self.sec_extra.set([f for f in flags if f[1]])
        risky = r.risky()[:500]
        self.risky.setRowCount(len(risky))
        with filling(self.risky):
            for i, (d, why) in enumerate(risky):
                self.risky.setItem(i, 0, cell(d.name or "(hidden)", data=d))
                self.risky.setItem(i, 1, cell(d.mac, mono=True))
                self.risky.setItem(i, 2, cell(d.security, security_color(d.security)))
                self.risky.setItem(i, 3, cell(why, theme.AMBER))
                self.risky.setItem(i, 4, cell("%d dBm" % d.best if d.best is not None else "",
                                              theme.rssi_color(d.best), True))
                self.risky.setItem(i, 5, cell(d.vendor, theme.FAINT if d.vendor in (RANDOM, UNKNOWN) else None))
        fit_table(self.risky, 14)
        self.risky_box.setVisible(bool(risky))

    def _fill_networks(self):
        r = self.report
        self._names = r.top_names(15)
        self.top_names.set([(n["name"], n["aps"], security_color(n["security"]),
                             "%d access points · seen %d× · mostly %s" % (n["aps"], n["seen"], n["security"]))
                            for n in self._names])
        self._seen = r.most_seen(limit=15)
        self.top_seen.set([(self._label(d), d.count, theme.device_color(d.kind, d.band),
                            "%s · %s" % (d.mac, d.vendor)) for d in self._seen])
        self._strong = r.strongest(limit=15)
        self.top_strong.set([(self._label(d), 100 + d.best, theme.rssi_color(d.best),
                              "%d dBm · %s" % (d.best, d.mac), "%d dBm" % d.best) for d in self._strong])
        self._travel = r.travelled(15)
        self.top_travel.set([(self._label(d), int(d.spread), theme.RED if d.detection else theme.AMBER,
                              "%s over %s · %s" % (metres(d.spread), analysis.clock(d.seconds),
                                                   d.detection["label"] if d.detection else d.vendor),
                              metres(d.spread)) for d in self._travel])
        for band, chart in self.ch.items():
            chart.set([(ch, n, theme.BAND_COLORS[band]) for ch, n in r.channels(band)])

    @staticmethod
    def _label(d):
        return d.name or ("(hidden) %s" % d.mac[-8:] if d.kind == WIFI else d.mac)

    def _fill_vendors(self):
        r = self.report
        if VENDORS.available:
            self.vendor_state.setText("Vendors come from %s." % VENDORS.source)
            self.b_vendors.hide()
        else:
            self.vendor_state.setText("No vendor list on this computer yet. Get the IEEE list once (about 6 MB) to "
                                      "name the maker behind each address. Bluetooth makers known from the log are "
                                      "shown already.")
            self.b_vendors.show()
        self.v_wifi.set([(v, n, theme.WIFI_COLOR) for v, n in r.vendors((WIFI,), 15)])
        self.v_bt.set([(v, n, theme.BLE_COLOR) for v, n in r.vendors((BLE, BT), 15)])
        rnd, total = r.random_share((BLE, BT))
        wr, wt = r.random_share((WIFI,))
        self.v_private.setText("%d of %d Bluetooth devices (%d%%) and %d of %d Wi-Fi access points used a private "
                               "address, which hides the maker on purpose." % (
                                   rnd, total, round(100.0 * rnd / total) if total else 0, wr, wt))
        blocks = {}
        for d in r.devices.values():
            if d.random or d.kind == "CELL":
                continue
            key = d.mac.upper()[:8]
            b = blocks.setdefault(key, {"vendor": d.vendor, "wifi": 0, "bt": 0, "names": {}})
            b["wifi" if d.kind == WIFI else "bt"] += 1
            if d.name:
                b["names"][d.name] = b["names"].get(d.name, 0) + 1
        rows = sorted(blocks.items(), key=lambda kv: -(kv[1]["wifi"] + kv[1]["bt"]))[:100]
        self.v_oui.setRowCount(len(rows))
        with filling(self.v_oui):
            for i, (key, b) in enumerate(rows):
                top = max(b["names"], key=b["names"].get) if b["names"] else ""
                self.v_oui.setItem(i, 0, cell(key, mono=True))
                self.v_oui.setItem(i, 1, cell(b["vendor"], theme.FAINT if b["vendor"] == UNKNOWN else None))
                self.v_oui.setItem(i, 2, cell(b["wifi"] or "", theme.WIFI_COLOR))
                self.v_oui.setItem(i, 3, cell(b["bt"] or "", theme.BLE_COLOR))
                self.v_oui.setItem(i, 4, cell(top))
        fit_table(self.v_oui, 14)

    def get_vendors(self):
        self.b_vendors.setEnabled(False)
        self.b_vendors.setText("Getting it…")

        send = self._vendors.begin()

        def work():
            try:
                VENDORS.download()
                send("")
            except Exception as exc:
                send(str(exc) or exc.__class__.__name__)

        threading.Thread(target=work, daemon=True, name="oui").start()

    def _vendors_done(self, error):
        self.b_vendors.setEnabled(True)
        self.b_vendors.setText("Get vendor list")
        if error:
            self.vendor_state.setText("Could not get the vendor list: %s. Installing Wireshark, nmap or arp-scan "
                                      "also gives one." % error)
            return
        self.load(force=True)

    def _fill_alerts(self, *_):
        r = self.report
        if r is None:
            return
        self.alerts_view.set_report(r)
        groups = {}
        for a in r.alerts:
            g = groups.setdefault(a["category"], [a["label"], 0, 0])
            g[1] += 1
            g[2] += a["alert"]
        self._ov_alert_kinds = sorted(groups, key=lambda k: (-groups[k][2], -groups[k][1]))
        self.ov_alerts.set([(groups[k][0], groups[k][1], category_color(k),
                             "%d raised an alert · click to see them on the map" % groups[k][2])
                            for k in self._ov_alert_kinds])
        live = sum(1 for a in r.alerts if a["source"] == "live")
        bits = []
        if r.alerts:
            bits.append("%d from the Drive Alerts and Recon logs, where you were when each was heard; %d found by "
                        "running the Recon signatures over the log." % (live, len(r.alerts) - live))
        bits.append("The Alerts tab puts them on the map with every other drive you have logged under them.")
        self.ov_alerts_more.setText(" ".join(bits))

    def show_alerts(self, category=None, scope=None):
        """The Alerts tab: this drive's alerts (or one kind of them) on the map of every drive."""
        from .alertatlas import DRIVE
        view = self.alerts_view
        self.open_tab("Alerts")
        if category is not None or scope is not None:
            view.focus(category, scope or DRIVE)

    def _list_kind(self, name, kinds):
        self.search.clear()
        self._kind_filter(name, kinds)
        self.open_tab("Devices")

    # Picking and jumping
    def open_tab(self, name, busiest=True):
        for i in range(self.tabs.count()):
            if self.tabs.tabText(i) == name:
                self.tabs.setCurrentIndex(i)
                if name == "Map" and not busiest:
                    self.layout().activate()
                    self.fit_map()
                elif name == "Map" and self.report and self.report.busiest():
                    self._time_picked(float(self.report.busiest()[0]))
                return

    def _goto_kind(self, kind):
        """List the networks whose names say this: factory names, phone hotspots and so on."""
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        self.proxy.setFilterFixedString("")
        self._kind_filter("Wi-Fi", (WIFI,))
        self.proxy.name_kind = kind
        self._refilter()
        self.tabs.setCurrentIndex(6)

    def _goto_devices(self, text):
        self.search.setText(text)
        self._kind_filter("Everything", None)
        self.tabs.setCurrentIndex(6)

    def _kind_filter(self, name, kinds):
        for n, b in self.kind_filters.items():
            b.setChecked(n == name)
        if kinds == "flagged":
            self.proxy.kinds = None
            self.proxy.flagged = True
        else:
            self.proxy.kinds = kinds
            self.proxy.flagged = False
        self.proxy.name_kind = None
        self._refilter()

    def _refilter(self):
        if hasattr(self.proxy, "beginFilterChange"):       # Qt 6.9 and later
            self.proxy.beginFilterChange()
            self.proxy.endFilterChange()
        else:
            self.proxy.invalidateFilter()
        self._count()

    def _search(self, text):
        self.proxy.setFilterFixedString(text)
        self._count()

    def _count(self):
        kind = getattr(self.proxy, "name_kind", None)
        self.dev_count.setText("{:,} shown{}".format(self.proxy.rowCount(), "  ·  names: %s" % kind if kind else ""))

    def _name_picked(self, i):
        name = self._names[i]["name"]
        ds = [d for d in self.report.wifi if d.name == name and d.where]
        if not ds:
            return
        self.tabs.setCurrentIndex(1)
        pts = [d.where for d in ds]
        self.map.selection = {"lat": pts[0][0], "lon": pts[0][1], "color": theme.GOLD, "trail": pts[1:]}
        self.map.fit(pts, margin=60, max_zoom=17)
        self._detail_lines(name, "%d access points with this name" % len(ds), [
            ("Security", ", ".join(sorted({d.security for d in ds}))),
            ("Bands", ", ".join(sorted({"%s GHz" % d.band for d in ds if d.band}))),
            ("Seen", "%d×" % sum(d.count for d in ds)),
            ("Vendors", ", ".join(sorted({d.vendor for d in ds}))[:120])])

    def _time_picked(self, epoch):
        r = self.report
        best = None
        for piece in r.route:
            for lat, lon, t in piece:
                if best is None or abs(t - epoch) < abs(best[2] - epoch):
                    best = (lat, lon, t)
        if best is None:
            return
        self.tabs.setCurrentIndex(1)
        self.map.selection = {"lat": best[0], "lon": best[1], "color": theme.GOLD, "trail": []}
        self.map.center = best[:2]
        self.map.zoom = max(self.map.zoom, 15)
        step = r.bin_seconds
        new = [d for d in r.devices.values() if d.first is not None and epoch <= d.first < epoch + step]
        self._detail_lines("You were here at %s" % when(epoch, "%H:%M"),
                           "%d devices were first heard in these %s" % (len(new), analysis.span_name(step).replace(
                               "one ", "")),
                           [("Wi-Fi", str(sum(1 for d in new if d.kind == WIFI))),
                            ("Bluetooth", str(sum(1 for d in new if d.kind != WIFI))),
                            ("Place", "%.5f, %.5f" % best[:2])])
        self.map.update()

    def _map_picked(self, hit):
        if hit is None:
            self.map.selection = None
            self._detail(None)
            self.map.update()
            return
        kind, item = hit
        if kind == "alert":
            self._show_alert(item, jump=False)
        else:
            self._show_device(item, jump=False)

    def _show_device(self, d, jump=True):
        if d is None:
            return
        where = d.where
        if where is None:
            return
        trail = [(d.best_at[0], d.best_at[1])] if d.best_at else []
        if d.start:
            trail.append(d.start[:2])
        if d.far_at:
            trail.append(d.far_at[:2])
        self._ensure_tab(1)
        self.map.selection = {"lat": where[0], "lon": where[1], "color": theme.device_color(d.kind, d.band),
                              "trail": trail}
        if jump:
            self.tabs.setCurrentIndex(1)
            self.map.center = where
            self.map.zoom = max(self.map.zoom, 16)
        self.map.update()
        self._detail(d)

    def _show_alert(self, a, jump=True):
        if a is None:
            return
        self._ensure_tab(1)
        trail = [(s[0], s[1]) for s in a["sightings"][:200]]
        if a["lat"] is not None:
            self.map.selection = {"lat": a["lat"], "lon": a["lon"], "color": category_color(a["category"]),
                                  "trail": trail}
            if jump:
                self.tabs.setCurrentIndex(1)
                if len(trail) > 1:
                    self.map.fit(trail + [(a["lat"], a["lon"])], margin=80, max_zoom=17)
                else:
                    self.map.center = (a["lat"], a["lon"])
                    self.map.zoom = max(self.map.zoom, 16)
        elif jump:
            self.tabs.setCurrentIndex(1)
        self.map.update()
        lines = [("Kind", a["label"]), ("Address", a["address"] or "—"), ("Confidence", a["confidence"]),
                 ("Evidence", a["evidence"]),
                 ("Heard", "%d× from %s to %s" % (a["count"], when(a["first"]), when(a["last"]))
                  if a["count"] > 1 and a["last"] != a["first"] else "at %s" % when(a["first"]))]
        if a["best"] is not None:
            lines.append(("Best", "%d dBm" % a["best"]))
        if a.get("vendor"):
            lines.append(("Vendor", a["vendor"]))
        if a.get("owner"):
            lines.append(("Owner", a["owner"]))
        if a["following"]:
            lines.append(("Following", "Heard at places far apart over a long time"))
        lines.append(("From", "Drive Alerts / Recon log" if a["source"] == "live" else "Recon signatures over the log"))
        if a["lat"] is not None:
            lines.append(("Place", "%.5f, %.5f" % (a["lat"], a["lon"])))
        self._detail_lines(("ALERT  " if a["alert"] else "") + (a["name"] or a["label"]),
                           "Where you were when it was heard" if a["source"] == "live" else
                           "Where its signal was strongest", lines, category_color(a["category"]))

    def _detail(self, d):
        if d is None:
            self._detail_lines("Click anything on the map", "A network, a Bluetooth device or an alert pin. "
                               "The lines show where it was first, strongest and farthest heard.", [])
            return
        lines = [("Type", analysis.KIND_NAMES.get(d.kind, d.kind)), ("Address", d.mac), ("Vendor", d.vendor)]
        if d.kind == WIFI:
            lines += [("Security", "%s  %s" % (d.security, d.auth)), ("Channel", "%s  (%s GHz)" % (d.channel or "?",
                                                                                                d.band or "?"))]
        lines += [("Best", "%d dBm" % d.best if d.best is not None else "—"), ("Seen", "%d×" % d.count),
                  ("First", when(d.first, "%Y-%m-%d %H:%M:%S")), ("Last", when(d.last, "%H:%M:%S"))]
        if d.spread >= 50:
            lines.append(("Heard over", "%s in %s%s" % (metres(d.spread), analysis.clock(d.seconds),
                                                        "  (travelled with you?)" if d.travelled else "")))
        if d.detection:
            lines.append(("Detection", "%s, %s: %s" % (d.detection["label"], d.detection["confidence"],
                                                       d.detection["evidence"])))
        nk = analysis.name_kind(d.name) if d.kind == WIFI else ""
        if nk:
            lines.append(("Name says", nk))
        where = d.where
        lines.append(("Likely place", "%.5f, %.5f" % where if where else "—"))
        color = category_color(d.detection["category"]) if d.detection else theme.device_color(d.kind, d.band)
        self._detail_lines(d.name or ("(hidden network)" if d.kind == WIFI else d.mac), "", lines, color)

    def _detail_lines(self, title, sub, lines, color=theme.TEXT):
        self.detail_title.setText(title)
        self.detail_title.setStyleSheet("color: %s;" % color)
        self.detail_sub.setText(sub)
        self.detail_sub.setVisible(bool(sub))
        while self.detail_grid.count():
            item = self.detail_grid.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        for i, (k, v) in enumerate(lines):
            self.detail_grid.addWidget(label(k, "muted", 8.5), i, 0, Qt.AlignmentFlag.AlignTop)
            value = label(str(v), None, 9, wrap=True)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.detail_grid.addWidget(value, i, 1)
        self.detail_grid.setColumnStretch(1, 1)

    # Report file
    def map_picture(self, size=(1200, 680)):
        """The whole drive on the map, without the buttons and key, for the report."""
        if self.report is None:
            return None
        self._ensure_tab(1)
        saved = (self.map.size(), self.map.center, self.map.zoom, self.map.selection)
        hidden = [w for w in self.map.findChildren(QWidget) if w.parent() is self.map and not w.isHidden()]
        for w in hidden:
            w.hide()
        try:
            self.map.selection = None
            self.map.resize(*size)
            pts = self.report.bounds
            if pts:
                self.map.fit(pts, margin=60, max_zoom=17)
            return self.map.grab().toImage()
        finally:
            for w in hidden:
                w.show()
            self.map.resize(saved[0])
            self.map.center, self.map.zoom, self.map.selection = saved[1], saved[2], saved[3]
            self.map.update()

    def export(self, open_after=True):
        """Save the report as one HTML file in the data folder's reports/, and open it in the browser."""
        if self.report is None:
            return None
        from .report import write_report
        folder = self.ctl.root / "reports"
        try:
            picture = self.map_picture()
        except Exception:
            picture = None
        try:
            path = write_report(self.report, folder, picture)
        except OSError as exc:
            if hasattr(self.window(), "toast"):
                self.window().toast("Could not save the report: %s" % exc, theme.RED)
            return None
        self.last_export = path
        if hasattr(self.window(), "toast"):
            self.window().toast("Report saved: %s" % path, theme.GREEN, 6)
        if open_after:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.resolve())))
        return path

    # Page life
    def shown(self):
        # Paint a previously loaded report without waiting for another directory walk.
        if self.report is not None and self._files_sig is not None:
            if self.choice != LATEST:
                self.load()
            self.refresh(periodic=True)
            return
        self._fill_picker()
        self.load()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._listing.discard = True

    def refresh(self, periodic=False):
        self.alerts_view.tick()
        if periodic:
            if not self._listing.busy and (self.ctl.wardriving or time.monotonic() >= self._next_check):
                self._listing.start(self.ctl.log_files)
                self._next_check = time.monotonic() + (1 if self.ctl.wardriving else 5)
        else:
            self._listing.discard = True
            self._update_picker(self.ctl.log_files())

    def _update_picker(self, logs):
        previous = self.choice
        self._fill_picker(logs=logs)
        if self.choice != previous or (self.choice == LATEST and not self._loading):
            self.load()
