"""The Analyze page: everything a finished wardrive found, as a report you can read in a minute and dig into for an
hour. The route driven, what was where, security, the most seen networks, vendors, and every alert on the map.

Opens the app's own logs (the newest drive by default), any WiGLE CSV from another device, or every log at once.
"""

from pathlib import Path
import subprocess
import threading
import time

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPointF, QRectF, QSortFilterProxyModel, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout,
                               QHeaderView, QLineEdit, QScrollArea, QSplitter, QStackedWidget, QTableView,
                               QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

from . import analysis, theme
from .analysis import BLE, BT, SECURITY_NOTES, SECURITY_RISK, WIFI
from .charts import Bars, Columns, Ring, Timeline, category_color, security_color
from .oui import RANDOM, UNKNOWN, VENDORS
from .tilemap import TileMap
from .widgets import Page, StatCard, button, card, fmt_time, label

LATEST, EVERY = "latest", "every"
COLOR_MODES = ("Band", "Security", "Signal")
FINDING_COLORS = {"bad": theme.RED, "warn": theme.AMBER, "ok": theme.GREEN, "info": theme.BLUE}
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
        if self.show_route and self.show_points:
            self._draw_route(p)          # over the dots, so the way you drove always reads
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
            p.setPen(QPen(QColor("#1a1300"), 2))
            p.setBrush(QColor(theme.GOLD))
            p.drawEllipse(c, 6, 6)
        if self.show_pins:
            taken = []
            w, h = self.width(), self.height()
            for a in sorted(self.pins, key=lambda a: not a["alert"]):
                if a["lat"] is None:
                    continue
                pt = self.to_screen(a["lat"], a["lon"])
                if not (-20 < pt.x() < w + 20 and -40 < pt.y() < h + 20):
                    continue
                self._pin(p, pt, category_color(a["category"]), a["alert"], a["label"] if self.zoom >= 15 else "",
                          taken)
        p.end()

    @staticmethod
    def _pin(p, pt, color, strong, text, taken):
        path = QPainterPath(QPointF(pt.x(), pt.y()))
        path.cubicTo(pt.x() - 3, pt.y() - 8, pt.x() - 10, pt.y() - 12, pt.x() - 10, pt.y() - 20)
        path.arcTo(QRectF(pt.x() - 10, pt.y() - 30, 20, 20), 180, -180)
        path.cubicTo(pt.x() + 10, pt.y() - 12, pt.x() + 3, pt.y() - 8, pt.x(), pt.y())
        p.setPen(QPen(QColor(0, 0, 0, 210), 2))
        p.setBrush(QColor(color) if strong else theme.qcolor(color, 150))
        p.drawPath(path)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#0b0d12"))
        p.drawEllipse(QPointF(pt.x(), pt.y() - 20), 3.5, 3.5)
        if text:
            p.setFont(theme.ui_font(8, QFont.Weight.Bold))
            w = p.fontMetrics().horizontalAdvance(text) + 10
            box = QRectF(pt.x() + 12, pt.y() - 30, w, 16)
            if any(box.intersects(other) for other in taken):
                return
            taken.append(box)
            p.setBrush(QColor(0, 0, 0, 170))
            p.drawRoundedRect(box, 4, 4)
            p.setPen(QColor(color))
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, text)

    def _pick(self, lat, lon):
        here = self.to_screen(lat, lon)
        best, best_d = None, 16.0 ** 2
        if self.show_pins:
            for a in self.pins:
                if a["lat"] is None:
                    continue
                pt = self.to_screen(a["lat"], a["lon"])
                d = (pt.x() - here.x()) ** 2 + (pt.y() - 20 - here.y()) ** 2
                if d < best_d * 1.5:
                    best, best_d = ("alert", a), d
        if best is None and self.show_points:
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

    def __init__(self):
        super().__init__()
        self.rows = []

    def set_rows(self, devices):
        self.beginResetModel()
        self.rows = devices
        self.endResetModel()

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
            return (analysis.KIND_NAMES.get(d.kind, d.kind),
                    d.name or ("(hidden)" if d.kind == WIFI else "—"), d.mac, d.vendor, d.security,
                    str(d.channel or ""), ("%s GHz" % d.band) if d.band else "",
                    "%d dBm" % d.best if d.best is not None else "", "%d×" % d.count, when(d.first), when(d.last),
                    metres(d.spread) if d.spread >= 50 else "")[col]
        if role == Qt.ItemDataRole.UserRole:
            return (d.kind, (d.name or "").lower(), d.mac, d.vendor, d.security, d.channel or 0, d.band,
                    d.best if d.best is not None else -999, d.count, d.first or 0, d.last or 0, d.spread)[col]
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
        self.kinds = None
        self.flagged = False

    def lessThan(self, left, right):
        return (self.sourceModel().data(left, Qt.ItemDataRole.UserRole) <
                self.sourceModel().data(right, Qt.ItemDataRole.UserRole))

    def filterAcceptsRow(self, row, parent):
        d = self.sourceModel().rows[row]
        if self.kinds is not None and d.kind not in self.kinds:
            return False
        if self.flagged and not (d.detection or d.travelled or d.security in ("Open", "WEP", "WPA")
                                 or d.flags.get("wps")):
            return False
        text = self.filterRegularExpression().pattern()
        if not text:
            return True
        text = text.lower()
        return any(text in (s or "").lower() for s in (d.name, d.mac, d.vendor, d.security, d.auth))


def small_table(columns, stretch=1):
    t = QTableWidget(0, len(columns))
    t.setHorizontalHeaderLabels(columns)
    t.verticalHeader().hide()
    t.verticalHeader().setDefaultSectionSize(26)
    t.setShowGrid(False)
    t.setAlternatingRowColors(True)
    t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    h = t.horizontalHeader()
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


def section(title, widget=None, hint=""):
    box, lay = card(QVBoxLayout, spacing=8)
    head = QHBoxLayout()
    head.addWidget(label(title.upper(), "section", 9))
    head.addStretch(1)
    if hint:
        head.addWidget(label(hint, "muted", 8.5))
    lay.addLayout(head)
    if widget is not None:
        lay.addWidget(widget)
    return box, lay


def scroller(inner):
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setWidget(inner)
    return area


class AnalyzePage(Page):
    title = "Analyze"
    loaded = Signal(object, object)   # report, error
    vendors_ready = Signal(str)

    def __init__(self, ctl, parent=None):
        super().__init__(ctl, parent)
        self.report = None
        self.choice = LATEST
        self.extra = []                # files opened from elsewhere
        self._files_sig = None
        self._loading = False
        self._pending = None
        self._loaded_sig = None
        self.color_mode = "Band"
        self.loaded.connect(self._loaded)
        self.vendors_ready.connect(self._vendors_done)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 12)
        root.setSpacing(10)

        # Which logs
        bar = QHBoxLayout()
        bar.setSpacing(8)
        bar.addWidget(label("LOG", "section", 9))
        self.picker = QComboBox()
        self.picker.setMinimumWidth(320)
        self.picker.activated.connect(self._picked_log)
        bar.addWidget(self.picker, 1)
        bar.addWidget(button("Open file…", None, self.open_files))
        self.state = label("", "muted", 9)
        bar.addWidget(self.state, 2)
        root.addLayout(bar)

        # Counters
        stats = QHBoxLayout()
        stats.setSpacing(10)
        self.s_wifi = StatCard("Wi-Fi networks", theme.WIFI_COLOR)
        self.s_bt = StatCard("Bluetooth", theme.BLE_COLOR)
        self.s_alerts = StatCard("Alerts", theme.RED)
        self.s_open = StatCard("Weak or open", theme.AMBER)
        self.s_dist = StatCard("Driven", theme.TEXT)
        self.s_time = StatCard("Drive time", theme.TEXT)
        for s in (self.s_wifi, self.s_bt, self.s_alerts, self.s_open, self.s_dist, self.s_time):
            stats.addWidget(s, 1)
        root.addLayout(stats)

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

    # Header buttons, shown by the main window
    def actions(self):
        self.b_reload = button("Reload", None, lambda: self.load(force=True))
        self.b_export = button("Export report", "primary", lambda: self.export())
        self.b_export.setEnabled(False)
        return [self.b_reload, self.b_export]

    # Tabs
    def _overview_tab(self):
        inner = QWidget()
        grid = QGridLayout(inner)
        grid.setContentsMargins(0, 10, 0, 0)
        grid.setSpacing(10)
        self.findings_box, fl = section("What this drive found")
        self.findings = QVBoxLayout()
        self.findings.setSpacing(6)
        fl.addLayout(self.findings)
        fl.addStretch(1)
        grid.addWidget(self.findings_box, 0, 0, 2, 1)
        self.ov_ring = Ring()
        self.ov_ring.picked.connect(lambda name: self._goto_devices(name))
        box, _ = section("Security", self.ov_ring, "click to list")
        grid.addWidget(box, 0, 1)
        self.ov_bands = Bars()
        box, _ = section("Bands and Bluetooth", self.ov_bands)
        grid.addWidget(box, 1, 1)
        self.ov_time = Timeline()
        self.ov_time.picked.connect(self._time_picked)
        box, lay = section("New devices over the drive", self.ov_time, "click a minute to see where you were")
        self.ov_legend = label("■ Wi-Fi   ■ Bluetooth   ● alert", "muted", 8.5)
        self.ov_legend.setTextFormat(Qt.TextFormat.RichText)
        self.ov_legend.setText('<span style="color:%s">■</span> Wi-Fi &nbsp; <span style="color:%s">■</span> '
                               'Bluetooth &nbsp; <span style="color:%s">●</span> alert' %
                               (theme.WIFI_COLOR, theme.BLE_COLOR, theme.RED))
        lay.addWidget(self.ov_legend)
        grid.addWidget(box, 2, 0, 1, 2)
        self.ov_meta = label("", "muted", 8.5, wrap=True)
        grid.addWidget(self.ov_meta, 3, 0, 1, 2)
        grid.setColumnStretch(0, 3)
        grid.setColumnStretch(1, 2)
        grid.setRowStretch(4, 1)
        return scroller(inner)

    def _map_tab(self):
        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)
        holder = QWidget()
        hl = QVBoxLayout(holder)
        hl.setContentsMargins(0, 10, 0, 0)
        self.map = AnalyzeMap()
        self.map.picked.connect(self._map_picked)
        hl.addWidget(self.map)
        tools = QHBoxLayout(self.map)
        tools.setContentsMargins(10, 10, 10, 10)
        col = QVBoxLayout()
        row = QHBoxLayout()
        self.layer = {}
        for name in ("Route", "Wi-Fi", "Bluetooth", "Alerts", "Heat"):
            b = button(name, "filter", self._layers, checkable=True)
            b.setChecked(name != "Heat")
            self.layer[name] = b
            row.addWidget(b)
        row.addSpacing(12)
        row.addWidget(label("Colour by", "muted", 8.5))
        self.colors = {}
        for name in COLOR_MODES:
            b = button(name, "filter", lambda _=False, n=name: self._set_colors(n), checkable=True)
            b.setChecked(name == self.color_mode)
            self.colors[name] = b
            row.addWidget(b)
        row.addStretch(1)
        col.addLayout(row)
        self.map_key = label("", None, 8.5)
        self.map_key.setTextFormat(Qt.TextFormat.RichText)
        self.map_key.setStyleSheet("background: rgba(0,0,0,150); border-radius: 8px; padding: 4px 8px;")
        key_row = QHBoxLayout()
        key_row.addWidget(self.map_key)
        key_row.addStretch(1)
        col.addLayout(key_row)
        col.addStretch(1)
        zoom = QHBoxLayout()
        zoom.addStretch(1)
        zoom.addWidget(button("Whole drive", None, self.fit_map))
        zoom.addWidget(button("−", None, lambda: self.map.zoom_by(-1)))
        zoom.addWidget(button("+", None, lambda: self.map.zoom_by(1)))
        col.addLayout(zoom)
        col.addSpacing(16)
        tools.addLayout(col)
        split.addWidget(holder)

        side = QWidget()
        side.setMinimumWidth(260)
        side.setMaximumWidth(360)
        sl = QVBoxLayout(side)
        sl.setContentsMargins(10, 10, 0, 0)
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
        sl.addWidget(self.detail_box, 1)
        split.addWidget(side)
        split.setStretchFactor(0, 4)
        split.setStretchFactor(1, 1)
        self._update_key()
        return split

    def _security_tab(self):
        inner = QWidget()
        grid = QGridLayout(inner)
        grid.setContentsMargins(0, 10, 0, 0)
        grid.setSpacing(10)
        self.sec_ring = Ring()
        self.sec_ring.picked.connect(lambda name: self._goto_devices(name))
        box, lay = section("Security of every Wi-Fi network", self.sec_ring, "click to list")
        self.sec_notes = label("", "help", 9, wrap=True)
        self.sec_notes.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(self.sec_notes)
        grid.addWidget(box, 0, 0)
        self.sec_kinds = Bars(empty="No telling names")
        box, lay = section("What the names say", self.sec_kinds, "from the network name, so a hint")
        self.sec_extra = Bars(empty="None")
        lay.addWidget(label("FLAGS", "statLabel", 8))
        lay.addWidget(self.sec_extra)
        lay.addStretch(1)
        grid.addWidget(box, 0, 1)
        self.risky = small_table(("Name", "Address", "Security", "Why", "Best", "Vendor"), 0)
        self.risky.cellClicked.connect(lambda r, c: self._show_device(self.risky.item(r, 0).data(
            Qt.ItemDataRole.UserRole)))
        self.risky.setMinimumHeight(260)
        box, _ = section("Networks worth a look", self.risky, "no password, broken encryption or WPS on")
        grid.addWidget(box, 1, 0, 1, 2)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        return scroller(inner)

    def _networks_tab(self):
        inner = QWidget()
        grid = QGridLayout(inner)
        grid.setContentsMargins(0, 10, 0, 0)
        grid.setSpacing(10)
        self.top_names = Bars(label_width=0.45)
        self.top_names.picked.connect(self._name_picked)
        box, _ = section("Most common network names", self.top_names, "access points each")
        grid.addWidget(box, 0, 0)
        self.top_seen = Bars(label_width=0.45)
        self.top_seen.picked.connect(lambda i: self._show_device(self._seen[i]))
        box, _ = section("Most seen devices", self.top_seen, "times logged")
        grid.addWidget(box, 0, 1)
        self.top_strong = Bars(label_width=0.45)
        self.top_strong.picked.connect(lambda i: self._show_device(self._strong[i]))
        box, _ = section("Strongest networks", self.top_strong, "closest to the road")
        grid.addWidget(box, 1, 0)
        self.top_travel = Bars(label_width=0.45, empty="Nothing stayed with you")
        self.top_travel.picked.connect(lambda i: self._show_device(self._travel[i]))
        box, _ = section("Travelled with you", self.top_travel, "heard this far apart")
        grid.addWidget(box, 1, 1)
        chans = QWidget()
        cl = QHBoxLayout(chans)
        cl.setContentsMargins(0, 0, 0, 0)
        self.ch = {}
        for band in ("2.4", "5", "6"):
            c = Columns("%s GHz channels" % band)
            self.ch[band] = c
            cl.addWidget(c, {"2.4": 2, "5": 4, "6": 4}[band])
        box, _ = section("Channels", chans, "how many networks on each")
        grid.addWidget(box, 2, 0, 1, 2)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        return scroller(inner)

    def _vendors_tab(self):
        inner = QWidget()
        grid = QGridLayout(inner)
        grid.setContentsMargins(0, 10, 0, 0)
        grid.setSpacing(10)
        self.vendor_state = label("", "help", 9.5, wrap=True)
        self.b_vendors = button("Get vendor list", None, self.get_vendors)
        row = QHBoxLayout()
        row.addWidget(self.vendor_state, 1)
        row.addWidget(self.b_vendors)
        grid.addLayout(row, 0, 0, 1, 2)
        self.v_wifi = Bars(label_width=0.5, empty="No vendors known: get the vendor list above")
        self.v_wifi.picked.connect(lambda i: self._goto_devices(self.v_wifi.rows[i][0]))
        box, _ = section("Wi-Fi makers (OUI)", self.v_wifi, "access points")
        grid.addWidget(box, 1, 0)
        self.v_bt = Bars(label_width=0.5, empty="No vendors known")
        self.v_bt.picked.connect(lambda i: self._goto_devices(self.v_bt.rows[i][0]))
        box, lay = section("Bluetooth makers", self.v_bt, "devices")
        self.v_private = label("", "muted", 9, wrap=True)
        lay.addWidget(self.v_private)
        grid.addWidget(box, 1, 1)
        self.v_oui = small_table(("OUI", "Vendor", "Wi-Fi", "Bluetooth", "Most common name"), 1)
        self.v_oui.setMinimumHeight(240)
        self.v_oui.cellClicked.connect(lambda r, c: self._goto_devices(self.v_oui.item(r, 0).text()))
        box, _ = section("Address blocks (OUI) seen most", self.v_oui)
        grid.addWidget(box, 2, 0, 1, 2)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        return scroller(inner)

    def _alerts_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 10, 0, 0)
        top = QHBoxLayout()
        self.al_kinds = Bars(empty="No alerts or detections on this drive")
        self.al_kinds.picked.connect(self._alert_kind_picked)
        box, bl = section("By kind", self.al_kinds)
        top.addWidget(box, 1)
        self.al_note = label("", "help", 9, wrap=True)
        box2, b2 = section("How to read this")
        b2.addWidget(self.al_note)
        b2.addStretch(1)
        top.addWidget(box2, 1)
        lay.addLayout(top)
        bar = QHBoxLayout()
        self.al_only = button("Alerts only", "filter", self._fill_alerts, checkable=True)
        bar.addWidget(self.al_only)
        self.al_kind = None
        self.al_clear = button("All kinds", "filter", lambda: self._alert_kind_picked(None))
        self.al_clear.hide()
        bar.addWidget(self.al_clear)
        bar.addStretch(1)
        bar.addWidget(label("Click a row to see it on the map", "muted", 8.5))
        lay.addLayout(bar)
        self.al_table = small_table(("Time", "Kind", "Name", "Address", "Confidence", "Seen", "Best", "Where",
                                     "From", "Evidence"), 9)
        self.al_table.cellClicked.connect(lambda r, c: self._show_alert(self.al_table.item(r, 0).data(
            Qt.ItemDataRole.UserRole)))
        lay.addWidget(self.al_table, 1)
        return w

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
        self.dev_count = label("", "muted", 9)
        bar.addWidget(self.dev_count)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter by name, address, vendor or security")
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(300)
        self.search.textChanged.connect(self._search)
        bar.addWidget(self.search)
        lay.addLayout(bar)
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
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for i, width in enumerate((76, 200, 140, 150, 90, 40, 70, 70, 56, 70, 70, 76)):
            if i != 1:
                header.resizeSection(i, width)
        self.table.doubleClicked.connect(lambda index: self._show_device(
            self.model.rows[self.proxy.mapToSource(index).row()]))
        lay.addWidget(self.table, 1)
        lay.addWidget(label("Double-click a row to see it on the map.", "muted", 8.5))
        return w

    # Loading
    def wifi_logs(self):
        return [f for f in self.ctl.log_files() if f["kind"] == "Wi-Fi + BT"]

    def _fill_picker(self):
        files = self.wifi_logs()
        sig = [(f["name"], f["size"]) for f in files] + [str(p) for p in self.extra]
        if sig == self._files_sig:
            return False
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
        for p in self.extra:
            self.picker.addItem("%s  (opened)" % Path(p).name, str(p))
        if len(files) > 1:
            self.picker.addItem("Every drive together (%d logs)" % len(files), EVERY)
        index = self.picker.findData(self.choice)
        self.picker.setCurrentIndex(max(0, index))
        self.picker.blockSignals(False)
        return True

    def _paths(self):
        if self.choice == LATEST:
            files = self.wifi_logs()
            done = [f for f in files if not f["active"]] or files
            return [done[0]["path"]] if done else []
        if self.choice == EVERY:
            return [f["path"] for f in self.wifi_logs()]
        if isinstance(self.choice, list):
            return [Path(p) for p in self.choice]
        return [Path(self.choice)]

    def _picked_log(self, index):
        self.choice = self.picker.itemData(index)
        self.load()

    def open_files(self):
        start = str(self.ctl.logs_dir if self.ctl.logs_dir.exists() else Path.home())
        paths, _ = QFileDialog.getOpenFileNames(self, "Open WiGLE logs", start,
                                                "WiGLE CSV logs (*.csv *.csv.gz *.gz);;All files (*)")
        if paths:
            self.open_paths(paths)

    def open_paths(self, paths):
        """Analyze these files, which can come from anywhere (another wardriver, a phone, a friend)."""
        paths = [str(p) for p in paths]
        inside = {str(f["path"]) for f in self.wifi_logs()}
        for p in paths:
            if p not in inside and Path(p) not in self.extra:
                self.extra.append(Path(p))
        self.choice = paths[0] if len(paths) == 1 else paths
        self._files_sig = None
        self._fill_picker()
        self.load(force=True)

    def load(self, force=False):
        paths = self._paths()
        sig = [(str(p), self._size(p)) for p in paths]
        if not force and sig == self._loaded_sig:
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
        self.state.setText("Reading %s…" % (Path(paths[0]).name if len(paths) == 1 else "%d logs" % len(paths)))
        root = self.ctl.root

        def work():
            try:
                report, error = analysis.analyze(paths, root=root), None
            except Exception as exc:     # a broken file must never take the window down
                report, error = None, exc
            self.loaded.emit(report, error)

        threading.Thread(target=work, daemon=True, name="analyze").start()

    def load_now(self, paths=None):
        """The same as load(), on this thread: for tests and the screenshot script."""
        if paths is not None:
            self.choice = [str(p) for p in paths]
        paths = self._paths()
        self._loaded_sig = [(str(p), self._size(p)) for p in paths]
        self._loaded(analysis.analyze(paths, root=self.ctl.root), None)

    @staticmethod
    def _size(path):
        try:
            return Path(path).stat().st_size
        except OSError:
            return None

    def _loaded(self, report, error):
        self._loading = False
        if error is not None:
            self.state.setText("Could not read it: %s" % error)
            self.state.setStyleSheet("color: %s;" % theme.RED)
        else:
            self.state.setStyleSheet("")
            self.report = report
            self._show()
        if self._pending:
            self._pending = None
            self.load()

    # Showing a report
    def _show_empty(self):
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
        self.stack.setCurrentIndex(1)
        if hasattr(self, "b_export"):
            self.b_export.setEnabled(True)
        wifi, bt = r.wifi, r.bluetooth
        sec = dict(r.security())
        weak = sec.get("Open", 0) + sec.get("WEP", 0) + sec.get("WPA", 0)
        alerts = [a for a in r.alerts if a["alert"]]
        self.s_wifi.set(len(wifi), "%s" % "  ·  ".join("%s GHz %d" % (b, n) for b, n in r.bands() if b != "?"))
        rnd = sum(d.random for d in bt)
        self.s_bt.set(len(bt), "%d private address%s" % (rnd, "" if rnd == 1 else "es"))
        self.s_alerts.set(len(alerts), "%d more detection%s" % (len(r.alerts) - len(alerts),
                                                                "" if len(r.alerts) - len(alerts) == 1 else "s"))
        self.s_open.set(weak, "%d%% of Wi-Fi" % round(100.0 * weak / len(wifi)) if wifi else "")
        speed = r.distance_m / r.moving_s * 3.6 if r.moving_s else 0
        self.s_dist.set(metres(r.distance_m), ("avg %.0f km/h" % speed if speed else "") +
                        (" · top %.0f" % (r.top_speed * 3.6) if r.top_speed else ""))
        self.s_time.set(fmt_time(r.duration), "%s – %s" % (when(r.started, "%H:%M"), when(r.ended, "%H:%M")))
        names = ", ".join(p.name for p in r.files[:2]) + (" and %d more" % (len(r.files) - 2) if len(r.files) > 2
                                                         else "")
        self.state.setText("{:,} rows · {:,} devices · {}".format(r.rows, len(r.devices), names))
        self._fill_overview()
        self._fill_map()
        self._fill_security()
        self._fill_networks()
        self._fill_vendors()
        self._fill_alerts()
        self.model.set_rows(sorted(r.devices.values(), key=lambda d: -d.count))
        self._count()

    def _fill_overview(self):
        r = self.report
        while self.findings.count():
            item = self.findings.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for level, text in r.findings():
            row = label('<span style="color:%s; font-weight:700">%s</span>&nbsp;&nbsp;%s' % (
                FINDING_COLORS[level], FINDING_MARKS[level], text), None, 10, wrap=True)
            row.setTextFormat(Qt.TextFormat.RichText)
            self.findings.addWidget(row)
        total = len(r.wifi)
        self.ov_ring.set([(name, n, security_color(name)) for name, n in r.security()], "{:,}".format(total),
                         "networks")
        rows = [("%s GHz Wi-Fi" % b if b != "?" else "Wi-Fi, band unknown", n, theme.BAND_COLORS.get(b, theme.MUTED))
                for b, n in r.bands()]
        ble = len(r.of(BLE))
        classic = len(r.of(BT))
        if ble:
            rows.append(("Bluetooth LE", ble, theme.BLE_COLOR))
        if classic:
            rows.append(("Bluetooth classic", classic, theme.BT_COLOR))
        cell_n = len(r.of("CELL"))
        if cell_n:
            rows.append(("Cell towers", cell_n, theme.MUTED))
        self.ov_bands.set(rows)
        self.ov_time.set(r.timeline)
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
            parts = [dot(theme.GREEN, "-55 or better"), dot(theme.GOLD, "-67"), dot(theme.AMBER, "-78"),
                     dot(theme.RED, "weaker")]
        else:
            parts = [dot(theme.BAND_COLORS[b], "%s GHz" % b) for b in ("2.4", "5", "6")]
        parts.append(dot(theme.BLE_COLOR, "Bluetooth"))
        self.map_key.setText("&nbsp;&nbsp; ".join(parts))

    def _layers(self):
        self.map.show_route = self.layer["Route"].isChecked()
        self.map.show_pins = self.layer["Alerts"].isChecked()
        self.map.show_heat = self.layer["Heat"].isChecked()
        self._paint_points()
        self.map.update()

    def _set_colors(self, name):
        self.color_mode = name
        for n, b in self.colors.items():
            b.setChecked(n == name)
        self._paint_points()

    def _tab_changed(self, index):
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
        self.sec_ring.set([(n, v, security_color(n)) for n, v in r.security()], "{:,}".format(len(r.wifi)),
                          "networks")
        notes = []
        for name, n in r.security():
            risk = SECURITY_RISK[name]
            color = theme.RED if risk == "high" else theme.GREEN if risk == "good" else theme.GOLD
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
        for i, (d, why) in enumerate(risky):
            self.risky.setItem(i, 0, cell(d.name or "(hidden)", data=d))
            self.risky.setItem(i, 1, cell(d.mac, mono=True))
            self.risky.setItem(i, 2, cell(d.security, security_color(d.security)))
            self.risky.setItem(i, 3, cell(why, theme.AMBER))
            self.risky.setItem(i, 4, cell("%d dBm" % d.best if d.best is not None else "",
                                          theme.rssi_color(d.best), True))
            self.risky.setItem(i, 5, cell(d.vendor, theme.FAINT if d.vendor in (RANDOM, UNKNOWN) else None))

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
                              "%s over %s · %s" % (metres(d.spread), fmt_time(d.seconds),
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
        for i, (key, b) in enumerate(rows):
            top = max(b["names"], key=b["names"].get) if b["names"] else ""
            self.v_oui.setItem(i, 0, cell(key, mono=True))
            self.v_oui.setItem(i, 1, cell(b["vendor"], theme.FAINT if b["vendor"] == UNKNOWN else None))
            self.v_oui.setItem(i, 2, cell(b["wifi"] or "", theme.WIFI_COLOR))
            self.v_oui.setItem(i, 3, cell(b["bt"] or "", theme.BLE_COLOR))
            self.v_oui.setItem(i, 4, cell(top))

    def get_vendors(self):
        self.b_vendors.setEnabled(False)
        self.b_vendors.setText("Getting it…")

        def work():
            try:
                VENDORS.download()
                self.vendors_ready.emit("")
            except Exception as exc:
                self.vendors_ready.emit(str(exc) or exc.__class__.__name__)

        threading.Thread(target=work, daemon=True, name="oui").start()

    def _vendors_done(self, error):
        self.b_vendors.setEnabled(True)
        self.b_vendors.setText("Get vendor list")
        if error:
            self.vendor_state.setText("Could not get the vendor list: %s. Installing Wireshark, nmap or arp-scan "
                                      "also gives one." % error)
            return
        self.load(force=True)

    def _fill_alert_summary(self):
        r = self.report
        groups = {}
        for a in r.alerts:
            g = groups.setdefault(a["category"], [a["label"], 0, 0])
            g[1] += 1
            g[2] += a["alert"]
        self._alert_kinds = sorted(groups, key=lambda k: -groups[k][1])
        self.al_kinds.set([(groups[k][0], groups[k][1], category_color(k),
                            "%d raised an alert" % groups[k][2]) for k in self._alert_kinds])
        live = sum(1 for a in r.alerts if a["source"] == "live")
        found = len(r.alerts) - live
        text = []
        if r.alert_files:
            text.append("%d came from the Drive Alerts and Recon logs of this drive, with where you were each time "
                        "it was heard." % live)
        else:
            text.append("No Drive Alerts or Recon log matches this drive, so only what the log itself shows is "
                        "checked.")
        if found:
            text.append("%d more were found by running the Recon signatures over every name and address in the "
                        "log; these are placed where the signal was strongest." % found)
        text.append("An alert is a detection that passed your Drive Alerts settings. Confidence says how strong the "
                    "evidence is: a name match is a hint, a full signature is strong.")
        self.al_note.setText("\n\n".join(text))

    def _fill_alerts(self, *_):
        if self.report is None:
            return
        self._fill_alert_summary()
        self._fill_alerts_table()

    def _alert_kind_picked(self, i):
        self.al_kind = None if i is None else self._alert_kinds[i]
        self.al_clear.setVisible(self.al_kind is not None)
        self._fill_alerts_table()

    def _fill_alerts_table(self):
        r = self.report
        rows = [a for a in r.alerts if (a["alert"] or not self.al_only.isChecked()) and
                (self.al_kind is None or a["category"] == self.al_kind)]
        self.al_table.setRowCount(len(rows))
        conf_color = {"high": theme.RED, "medium": theme.AMBER, "low": theme.MUTED}
        for i, a in enumerate(rows):
            self.al_table.setItem(i, 0, cell(when(a["first"]), theme.RED if a["alert"] else None, data=a))
            self.al_table.setItem(i, 1, cell(a["label"] + ("  ⚠ following" if a["following"] else ""),
                                             category_color(a["category"])))
            self.al_table.setItem(i, 2, cell(a["name"] or "—"))
            self.al_table.setItem(i, 3, cell(a["address"], mono=True))
            self.al_table.setItem(i, 4, cell(a["confidence"], conf_color.get(a["confidence"])))
            self.al_table.setItem(i, 5, cell("%d×" % a["count"]))
            self.al_table.setItem(i, 6, cell("%d dBm" % a["best"] if a["best"] is not None else "",
                                             theme.rssi_color(a["best"]), True))
            self.al_table.setItem(i, 7, cell("%.5f, %.5f" % (a["lat"], a["lon"]) if a["lat"] is not None else "—",
                                             mono=True))
            self.al_table.setItem(i, 8, cell("Live" if a["source"] == "live" else "Log signatures",
                                             theme.GREEN if a["source"] == "live" else theme.MUTED))
            self.al_table.setItem(i, 9, cell(a["evidence"], theme.MUTED))

    # Picking and jumping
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
        self.dev_count.setText("{:,} shown".format(self.proxy.rowCount()))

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
        new = [d for d in r.devices.values() if d.first is not None and epoch <= d.first < epoch + 60]
        self._detail_lines("You were here at %s" % when(epoch, "%H:%M"),
                           "%d devices were first heard in that minute" % len(new),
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
            lines.append(("Heard over", "%s in %s%s" % (metres(d.spread), fmt_time(d.seconds),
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
                item.widget().deleteLater()
        for i, (k, v) in enumerate(lines):
            self.detail_grid.addWidget(label(k, "muted", 8.5), i, 0, Qt.AlignmentFlag.AlignTop)
            value = label(str(v), None, 9, wrap=True)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.detail_grid.addWidget(value, i, 1)
        self.detail_grid.setColumnStretch(1, 1)

    # Report file
    def export(self, open_after=True):
        """Save the report as one HTML file in the data folder's reports/, and open it in the browser."""
        if self.report is None:
            return None
        from .report import write_report
        folder = self.ctl.root / "reports"
        picture = None
        try:
            self.fit_map()
            picture = self.map.grab().toImage()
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
            try:
                subprocess.Popen(["xdg-open", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except OSError:
                pass
        return path

    # Page life
    def shown(self):
        changed = self._fill_picker()
        if self.report is None or changed:
            self.load()

    def refresh(self):
        # A finished drive appears by itself when "Latest drive" is picked.
        if self._fill_picker() and self.choice in (LATEST, EVERY):
            self.load()
