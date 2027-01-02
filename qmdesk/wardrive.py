"""The Wardrive page: live counters on top, the map of where you have been with its heat in the middle, and what is
being found right now underneath.

Made for a small screen first (960x600 on an 8" laptop): the counters shrink instead of being cut off, the map tools
are short, and the live list drops its least useful columns when it is narrow."""

from collections import deque
import time
from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QEvent, QModelIndex, QRectF, QSortFilterProxyModel, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QFont, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMenu,
                               QSplitter, QSplitterHandle, QStyle, QStyledItemDelegate, QTableView, QVBoxLayout,
                               QWidget)

from quartermaster.tracker import BLE, BT, WIFI

from . import drivefeeds, pins, theme, units, wars
from . import bandlanes
from .bandlanes import BandLanes
from .core import distance_m
from .drivefeeds import MESH, SKY, FeedBar, FeedRow, WardriveMap
from .navview import NavBanner
from .signalstrip import SignalStrip
from .widgets import BandCard, Chip, Page, Reflow, StatCard, button, fmt_time, label

KINDS = {"Wi-Fi + BLE": None, "Wi-Fi": (WIFI,), "Bluetooth": (BLE, BT)}
SCREEN_KINDS = {"all": "Wi-Fi + BLE", "wifi": "Wi-Fi", "ble": "Bluetooth"}
NEW_FOR = 20                 # seconds a device stays marked new in the live list
RATE_BUCKET = 30             # seconds per step of the finds-per-minute line
RATE_STEPS = 20              # steps shown: ten minutes
MILESTONES = (100, 250, 500, 1000, 2500, 5000, 10000, 25000, 50000, 100000)

# Live list columns: (name, width, priority). The lowest priorities go first when the list is narrow.
COLUMNS = (("Type", 62, 8), ("Name", 150, 10), ("Address", 140, 6), ("Vendor", 130, 1), ("Ch", 38, 3),
           ("Band", 66, 7), ("Security", 76, 5), ("Signal", 100, 9), ("Best", 46, 0), ("Seen", 50, 2),
           ("Last", 58, 4))
COL = {name: i for i, (name, _w, _p) in enumerate(COLUMNS)}


def vendor(mac):
    """The maker of a device from its address, quietly empty when no list is installed."""
    from . import oui
    try:
        name = oui.VENDORS.name(mac)
    except Exception:
        return ""
    if name == oui.UNKNOWN:
        return ""
    return "Private address" if name == oui.RANDOM else name


class LiveModel(QAbstractTableModel):
    COLUMNS = tuple(name for name, _w, _p in COLUMNS)

    def __init__(self):
        super().__init__()
        self.rows = []
        self.marks = None            # the bookmarks (signalmarks.py), to put a star before a name
        self.mark_new = False        # off for the first half minute of a drive, when everything is new
        self._vendors = {}
        self.sort_column, self.sort_order = None, Qt.SortOrder.AscendingOrder

    def set_rows(self, rows):
        self.beginResetModel()
        self.rows = self._sorted(rows)
        self.endResetModel()

    def _sorted(self, rows):
        """The rows in the order of the column picked in the header. Sorted here, with one key per row, rather than
        by Qt asking for two values for every comparison: that was most of what refilling the list cost each
        second. Equal values keep the order they came in (newest first), as Qt's own sort kept them."""
        col = self.sort_column
        if col is None or not 0 <= col < len(self._SORT):
            return rows
        key = self._SORT[col]
        return sorted(rows, key=lambda row: key(self, row), reverse=self.sort_order == Qt.SortOrder.DescendingOrder)

    def sort(self, column, order=Qt.SortOrder.AscendingOrder):
        self.sort_column, self.sort_order = column, order
        self.layoutAboutToBeChanged.emit()
        self.rows = self._sorted(self.rows)
        self.layoutChanged.emit()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return len(self.COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.COLUMNS[section]
        return None

    def vendor(self, mac):
        found = self._vendors.get(mac)
        if found is None:
            found = self._vendors[mac] = vendor(mac)
        return found

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        row = self.rows[index.row()]
        col = index.column()
        if role == Qt.ItemDataRole.UserRole:  # sorting: asked for twice per comparison, so only this column
            return self._SORT[col](self, row)
        fresh = self.mark_new and row.get("since", 99) < NEW_FOR
        if role == Qt.ItemDataRole.DisplayRole:
            return self._text(row, col)
        if role == Qt.ItemDataRole.UserRole + 1:  # the signal bars
            return row["rssi"]
        if role == Qt.ItemDataRole.BackgroundRole and fresh:
            return theme.qcolor(theme.GOLD, 26)
        if role == Qt.ItemDataRole.ToolTipRole:
            if col == COL["Name"] and not row["name"] and row.get("previous_name"):
                return "Previously observed name for this exact address. Not advertised now; excluded from uploads and detection rules."
            since = row.get("since", 0)
            found = "found %ds ago" % since if since < 120 else "found %dm ago" % (since // 60)
            maker = self.vendor(row["mac"])
            return "%s  ·  %s%s" % (row["name"] or row["mac"], found, ("  ·  " + maker) if maker else "")
        if role == Qt.ItemDataRole.ForegroundRole:
            if col == COL["Type"]:
                return QColor(theme.device_color(row["kind"], row["band"]))
            if col == COL["Name"] and fresh:
                return QColor(theme.GOLD)
            if col == COL["Best"]:
                return QColor(theme.rssi_color(row["best"]))
            if col == COL["Band"] and row["band"]:
                return QColor(theme.BAND_COLORS.get(row["band"], theme.TEXT))
            if col == COL["Security"] and row["security"] in ("OPEN", "WEP"):
                return QColor(theme.AMBER)
            if row["ignored"] or row["age"] > 30:
                return QColor(theme.FAINT)
            if col in (COL["Vendor"], COL["Seen"], COL["Last"], COL["Ch"]):
                return QColor(theme.MUTED)
        if role == Qt.ItemDataRole.FontRole:
            if col in (COL["Address"], COL["Best"]):
                return theme.mono_font(9.5)
            if col == COL["Name"] and fresh:
                return theme.ui_font(10, QFont.Weight.Bold)
            if col == COL["Band"] and row["band"]:
                return theme.ui_font(10, QFont.Weight.Bold)
        if role == Qt.ItemDataRole.TextAlignmentRole and col in (COL["Ch"], COL["Best"], COL["Seen"], COL["Last"]):
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None

    _SORT = (lambda self, row: row["type"], lambda self, row: row["name"].lower(), lambda self, row: row["mac"],
             lambda self, row: self.vendor(row["mac"]).lower(), lambda self, row: row["channel"] or 0,
             lambda self, row: row["band"], lambda self, row: row["security"],
             lambda self, row: row["rssi"] if row["rssi"] is not None else -999,
             lambda self, row: row["best"] if row["best"] is not None else -999,
             lambda self, row: row["sightings"], lambda self, row: -row["age"])

    def _text(self, row, col):
        name = self.COLUMNS[col]
        if name == "Type":
            return row["type"]
        if name == "Name":
            mark = self.marks.items.get((row["kind"], row["mac"])) if self.marks is not None else None
            if mark is not None:
                return "★ " + (mark["label"] or row["name"] or mark["name"] or "—")
            if not row["name"] and row.get("previous_name"):
                return "%s (remembered)" % row["previous_name"]
            return row["name"] or ("(hidden)" if row["kind"] == WIFI else "—")
        if name == "Address":
            return row["mac"]
        if name == "Vendor":
            return self.vendor(row["mac"])
        if name == "Ch":
            return str(row["channel"]) if row["channel"] else ""
        if name == "Band":
            return ("%s GHz" % row["band"]) if row["band"] else ""
        if name == "Security":
            return row["security"]
        if name == "Signal":
            return "%d dBm" % row["rssi"] if row["rssi"] is not None else ""
        if name == "Best":
            return "%d" % row["best"] if row["best"] is not None else ""
        if name == "Seen":
            return "%d×" % row["sightings"]
        if name == "Last":
            age = row["age"]
            return "now" if age < 3 else ("%ds" % age if age < 60 else "%dm" % (age // 60))
        return ""


class SignalDelegate(QStyledItemDelegate):
    """Four bars and the signal in dBm, both in the colour of its strength."""

    def paint(self, painter, option, index):
        style = option.widget.style() if option.widget else QApplication.style()
        opt = option.__class__(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, option.widget)
        rssi = index.data(Qt.ItemDataRole.UserRole + 1)
        if rssi is None:
            return
        color = QColor(theme.rssi_color(rssi))
        lit = 4 if rssi >= -55 else 3 if rssi >= -67 else 2 if rssi >= -78 else 1
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = option.rect
        x, base = r.left() + 8, r.center().y() + 6
        painter.setPen(Qt.PenStyle.NoPen)
        for i in range(4):
            h = 4 + i * 3
            painter.setBrush(color if i < lit else QColor(theme.LINE))
            painter.drawRoundedRect(QRectF(x + i * 5, base - h, 3.2, h), 1, 1)
        painter.setPen(color)
        painter.setFont(theme.mono_font(9.5, True))
        painter.drawText(QRectF(x + 24, r.top(), r.width() - 32, r.height()),
                         int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), "%d" % rssi)
        painter.restore()


class SortProxy(QSortFilterProxyModel):
    """Sorts by the real values, and can keep only open networks."""

    open_only = False

    def __init__(self, parent=None):
        super().__init__(parent)
        # The model gives each column's real value for sorting; Qt compares them itself, much faster than a
        # comparison written in Python, which ran thousands of times a second while driving.
        self.setSortRole(Qt.ItemDataRole.UserRole)

    def sort(self, column, order=Qt.SortOrder.AscendingOrder):
        """The live list's own model sorts (LiveModel.sort): this keeps its order, and only filters."""
        source = self.sourceModel()
        if isinstance(source, LiveModel):
            source.sort(column, order)
        else:
            super().sort(column, order)

    def filterAcceptsRow(self, source_row, source_parent):
        if self.open_only:
            row = self.sourceModel().rows[source_row]
            if row["kind"] != WIFI or row["security"] not in ("OPEN", "WEP"):
                return False
        return super().filterAcceptsRow(source_row, source_parent)


class Rate:
    """New devices per minute: right now, at its best, and over the last ten minutes."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.samples = deque()      # (time, total), one a second at most
        self.peak = 0

    def reset(self):
        self.samples.clear()
        self.peak = 0

    def add(self, total):
        now = self.clock()
        if self.samples and now - self.samples[-1][0] < 0.9:
            return
        self.samples.append((now, total))
        while self.samples and now - self.samples[0][0] > RATE_BUCKET * (RATE_STEPS + 1):
            self.samples.popleft()
        self.per_minute()

    def _at(self, when):
        """The total at a moment: the last sample taken by then (the first one, before the samples start)."""
        last = None
        for t, total in self.samples:
            if t > when:
                break
            last = total
        return self.samples[0][1] if last is None else last

    def per_minute(self):
        """Devices first heard in the last minute: counted, never guessed from a few seconds."""
        if len(self.samples) < 2:
            return 0
        now, total = self.samples[-1]
        found = max(0, total - self._at(now - 60.0))
        if now - self.samples[0][0] >= 60.0:
            self.peak = max(self.peak, found)      # the best full minute
        return found

    def history(self):
        if len(self.samples) < 2:
            return []
        now = self.samples[-1][0]
        first = self.samples[0][0]
        steps = []
        for i in range(RATE_STEPS, 0, -1):
            start, end = now - i * RATE_BUCKET, now - (i - 1) * RATE_BUCKET
            if end < first:
                continue
            steps.append(max(0, self._at(end) - self._at(max(start, first))))
        return steps


def scan_fix(error):
    """A scan error in words, with what to do about it."""
    low = error.lower()
    if "not permitted" in low or "permission" in low or "(-1)" in low:
        return "no permission to scan. Log out and back in once after installing, then start again"
    if "network is down" in low or "(-100)" in low:
        return "the adapter is switched off. Turn Wi-Fi on, or unplug it and plug it in again"
    if "no such device" in low or "(-19)" in low:
        return "unplugged"
    if "busy" in low:
        return "sharing the radio with NetworkManager's scan"
    return error


# The aircraft receiver's states, in the words of a laptop rather than a Cardputer.
DRIVE_SKY_WORDS = {"busy": "The stick is in use by another program", "no_tools": "rtl-sdr is missing: reinstall",
                   "failed": "The receiver stopped. Trying again soon", "denied":
                   "No permission for the stick yet: unplug it and plug it in again", "driver":
                   "The TV driver holds the stick: restart once", "starting": "Starting"}

NOFIX_WARN = 45.0           # seconds a running drive may go without a GPS fix before the page says it logs nothing
LANES_FROM = (450, 400)     # a page smaller than this beside its numbers leaves the channel lanes to the full-screen map
STALL_SECONDS = 25          # a Wi-Fi adapter with no sweep finished this long is said to be stuck
SHORT_MAP = 330             # below this height the map hides its readout at the bottom
FOLLOW_AGAIN = 15           # seconds after the map was last dragged or pinched before it follows you again
FOLLOW_LEAD = 0.2           # while following, you sit this share of the map behind its middle: more road ahead
MAP_SHARE = 0.6             # the map's part of the height under the counters, until the grip is dragged
GRIP = 16                   # the height of the grip between the map and the list: room for a finger


class Grip(QSplitterHandle):
    """The bar between the map and the live list: a line with a handle in the middle, gold while it is held."""

    def __init__(self, orientation, parent):
        super().__init__(orientation, parent)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setToolTip("Drag to make the map bigger or smaller. Double-click: back to the usual size")
        self._held = False

    def mousePressEvent(self, event):
        self._held = True
        self.update()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        self._held = False
        self.update()
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        self.splitter().reset()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        hot = self._held or self.underMouse()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(theme.GOLD_DIM if hot else theme.LINE))
        p.drawRect(QRectF(0, h / 2 - 0.5, w, 1))
        pill = QRectF(w / 2 - 24, h / 2 - 3, 48, 6)
        p.setBrush(QColor(theme.BG))
        p.drawRoundedRect(pill.adjusted(-4, -2, 4, 2), 5, 5)
        p.setBrush(QColor(theme.GOLD if hot else theme.FAINT))
        p.drawRoundedRect(pill, 3, 3)
        p.end()


class MapSplit(QSplitter):
    """The map over the live list, with a grip between them: drag it down for more map, up for more list.

    Keeps the map's share of the height rather than pixels, so the split looks the same after the window or the
    screen turns, and on the next start. share_changed fires once the drag stops, to be remembered."""

    share_changed = Signal(float)

    def __init__(self, share=MAP_SHARE, parent=None):
        super().__init__(Qt.Orientation.Vertical, parent)
        self.setObjectName("mapSplit")
        self.setChildrenCollapsible(False)
        self.setHandleWidth(GRIP)
        self.share = share
        self._settled = QTimer(self)
        self._settled.setSingleShot(True)
        self._settled.setInterval(400)
        self._settled.timeout.connect(lambda: self.share_changed.emit(self.share))
        self.splitterMoved.connect(self._moved)

    def createHandle(self):
        return Grip(self.orientation(), self)

    def reset(self):
        self.share = MAP_SHARE
        self.apply()
        self._settled.start()

    def apply(self):
        """Give the map its share of what there is now. Nothing while the list is hidden (the full-screen map)."""
        if self.count() < 2 or self.widget(1).isHidden():
            return
        total = sum(self.sizes())
        if total <= 0:
            return
        top = round(total * self.share)
        self.setSizes([top, total - top])

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.apply()

    def showEvent(self, event):
        super().showEvent(event)
        self.apply()

    def _moved(self, *_):
        sizes = self.sizes()
        if len(sizes) == 2 and sum(sizes) > 0:
            self.share = sizes[0] / sum(sizes)
            self._settled.start()


def stalled(counts, name, count, now, limit):
    """True once a radio's count of sweeps has stood still for longer than limit seconds. counts remembers."""
    before, since = counts.get(name, (None, now))
    if before != count:
        counts[name] = (count, now)
        return False
    return now - since > limit


def map_share(prefs):
    """The map's part of the split as last left: a share, or the pixel sizes older versions kept."""
    share = prefs.get("wardrive_map_share")
    if isinstance(share, (int, float)) and 0.05 < share < 0.95:
        return float(share)
    sizes = prefs.get("wardrive_split") or []
    if len(sizes) == 2 and all(isinstance(v, int) and v > 80 for v in sizes):
        return sizes[0] / sum(sizes)
    return MAP_SHARE


def glass(widget, radius=8):
    widget.setStyleSheet("background: rgba(%s,210); border: 1px solid %s; border-radius: %dpx; "
                         "padding: 4px 9px;" % (theme.BG_RGB, theme.LINE, radius))


class WardrivePage(Page):
    title = "Wardrive"
    _radio_look = None
    _nofix_since, _nofix_told = None, False
    _lit = False                # the counters glow: a drive runs
    _clock = staticmethod(time.monotonic)

    def __init__(self, ctl, parent=None):
        super().__init__(ctl, parent)
        self._points_from = None
        self._covered_at, self._covered = 0.0, 0.0
        self._progress = None       # plans.Progress of the plan shown: its streets and squares driven
        self._nav_drawn = None      # what the plan lines on the map were drawn for
        self._was_running = False
        self._milestone = 0
        self._last_wifi = 0
        self.rate = Rate()
        self.filter = SCREEN_KINDS.get(ctl.cfg.get("live_list", "all"), "Wi-Fi + BLE")
        self.full = False           # the map over the whole screen, with the counters on top of it
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)
        self.root = root

        # Counters: one row on a laptop, two rows of three on a portrait screen.
        self.stats_box = self.counters = Reflow(min_width=112)
        self.s_wifi = BandCard()
        self.s_ble = StatCard("Bluetooth", theme.BLE_COLOR)
        self.s_rate = StatCard("Last minute", theme.GREEN, spark=True)
        self.s_open = StatCard("Open Wi-Fi", theme.AMBER)
        self.s_alerts = StatCard("Alerts", theme.AMBER)
        self.s_time = StatCard("Drive", theme.TEXT)
        self.s_wifi.setToolTip("Wi-Fi networks found on this drive, each counted once, by band")
        self.s_ble.setToolTip("Bluetooth devices found on this drive: Low Energy and classic")
        self.s_rate.setToolTip("New networks and devices found in the last minute. The line shows each half minute of the last ten.")
        self.s_open.setToolTip("Open and WEP networks: no password, or one that is easily broken")
        self.s_alerts.setToolTip("Drive Alerts: surveillance cameras, trackers and other hardware worth knowing about")
        self.s_time.setToolTip("Time on this drive, distance driven and your speed now")
        self.stats_box.add(self.s_wifi, 2)
        for s in (self.s_ble, self.s_rate, self.s_open, self.s_alerts, self.s_time):
            self.stats_box.add(s)
        root.addWidget(self.stats_box)
        # Every channel of every band, lit as the radios visit it. Only while driving: there is nothing to show before.
        self.lanes = BandLanes(ctl.channel_activity)
        self.lanes.hide()
        self.lanes.clicked.connect(self._resize_lanes)
        root.addWidget(self.lanes)

        self.split = MapSplit(map_share(ctl.prefs))
        self.split.share_changed.connect(lambda share: self.ctl.prefs.set("wardrive_map_share", round(share, 4)))
        root.addWidget(self.split, 1)

        # Map with its own controls on top
        map_box = QWidget()
        mlay = QVBoxLayout(map_box)
        mlay.setContentsMargins(0, 0, 0, 0)
        self.map = WardriveMap()
        self.map.setMinimumHeight(150)
        self.map.show_planes = bool(ctl.prefs.get("drive_map_planes", True))
        self.map.show_trails = bool(ctl.prefs.get("drive_map_trails", True))
        self.map.by_altitude = bool(ctl.prefs.get("sky_by_altitude", False))
        self.map.show_mesh = bool(ctl.prefs.get("drive_map_mesh", True))
        self.map.picked.connect(self._map_picked)
        # Made for driving: the arrow moves smoothly, more of the road ahead is shown, and a map dragged away
        # comes back to you by itself.
        self.map.glide = True
        self.map.lead = FOLLOW_LEAD
        self.map.resume_after = FOLLOW_AGAIN
        mlay.addWidget(self.map)
        tools = QHBoxLayout(self.map)
        tools.setContentsMargins(8, 8, 8, 8)
        self.b_follow = self._map_button("Follow", "Keep the map on you (F)", lambda on: self.map.follow(on))
        self.b_follow.setChecked(True)
        self.map.followChanged.connect(self.b_follow.setChecked)
        self.map.followChanged.connect(lambda _on: self._follow_pill())
        self.b_heat = self._map_button("Heat", "Heat map: where the most was found", self._layers)
        self.b_route = self._map_button("Line", "Heat line: your route, coloured by how much was found on it",
                                        self._layers)
        self.b_points = self._map_button("Dots", "A dot for each network and device where it was heard best",
                                         self._layers)
        for b in (self.b_heat, self.b_route, self.b_points):
            b.setChecked(True)
        self.b_plan = self._map_button("Plan", "Show the planned drive chosen on the Plan page", self._plan_toggle)
        self.b_plan.setChecked(bool(ctl.prefs.get("show_plan")))
        self._plan = (None, [])
        self.b_wars = self._map_button("Wars", "WDGWars: who holds the ground (tap a cell), and the White Rabbit "
                                               "targets",
                                       self._wars_toggle)
        self.wars = wars.for_controller(ctl)
        self.wars.changed.connect(self._wars_changed)
        self.map.wars = self.wars
        self.map.show_wars = bool(ctl.prefs.get("wars_layer"))
        self.b_wars.setChecked(self.map.show_wars)
        self.pins = pins.for_controller(ctl)
        self.map.pins = self.pins.items
        self.b_pin = button("Pin", "mapTool", self.drop_pin)
        self.b_pin.setToolTip("Pin this spot (P): where you are now, kept on the map and in the plan's GPX")
        self._ground = None             # the WDGWars team whose ground you are on, for the heads-up
        col = QVBoxLayout()
        col.setSpacing(6)
        row = QHBoxLayout()
        row.setSpacing(5)
        for b in (self.b_follow, self.b_heat, self.b_route, self.b_points, self.b_plan, self.b_wars, self.b_pin):
            row.addWidget(b)
        self.tools_row = row
        self.tools_more = QHBoxLayout()     # Plan and Wars move down here when the map is too narrow for one line
        self.tools_more.setSpacing(5)
        self.tools_more.addStretch(1)
        self.map.installEventFilter(self)
        row.addStretch(1)
        self.gps_chip = Chip("", "warn")
        self.gps_chip.hide()
        row.addWidget(self.gps_chip, 0, Qt.AlignmentFlag.AlignVCenter)
        self.b_focus = button("⤢", "filter", self.full_screen, checkable=True)
        self.b_focus.setToolTip("Full-screen map, with the counters on top (M)")
        row.addWidget(self.b_focus)
        col.addLayout(row)
        col.addLayout(self.tools_more)
        self.map_tools = col        # the counters join the top of this while the map is full screen
        self.recording_notice = label("", None, 9, QFont.Weight.DemiBold, wrap=True)
        self.recording_notice.setTextFormat(Qt.TextFormat.PlainText)
        self.recording_notice.setStyleSheet("color: %s;" % theme.RED)
        self.recording_notice.hide()
        col.addWidget(self.recording_notice)
        # What each radio is doing, and why one is not. One short line while all is well, every adapter when not.
        self.radio_line = label("", None, 8.5, QFont.Weight.DemiBold)
        self.radio_line.setTextFormat(Qt.TextFormat.PlainText)
        self.radio_line.hide()
        # Beside it, a bar for each other radio plugged in: the aircraft an RTL-SDR stick hears, the LoRa nodes a
        # mesh radio hears. Each shows only while its radio is there. One line when they fit, more when they do not.
        self.feeds = FeedRow()
        self.feeds.add(self.radio_line)
        self.sky_bar = FeedBar(SKY, "AIRCRAFT")
        self.mesh_bar = FeedBar(MESH, "LORA")
        self.sky_bar.clicked.connect(lambda: self._feed_menu(SKY))
        self.mesh_bar.clicked.connect(lambda: self._feed_menu(MESH))
        for bar in (self.sky_bar, self.mesh_bar):
            bar.hide()
            self.feeds.add(bar)
        col.addWidget(self.feeds)
        # The plane or node tapped on the map: who it is, in a few lines. Tap the map elsewhere to close it.
        self.pick_note = label("", None, 8.5)
        self.pick_note.setTextFormat(Qt.TextFormat.PlainText)
        self.pick_note.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pick_note.setToolTip("Tap to close")
        self.pick_note.mousePressEvent = lambda _event: self._map_picked(None, clear=True, remove=True)
        # It lies over the map, which would take a finger on it as a tap on the map (closing the note, and keeping
        # the pin): the map lets it have the touch, and Qt turns the touch into a click.
        self.pick_note.setProperty("map_tap", True)
        self.pick_note.hide()
        col.addWidget(self.pick_note, 0, Qt.AlignmentFlag.AlignLeft)
        # Turn-by-turn, over the top of the map while a plan is driven with directions
        self.nav = NavBanner()
        self.nav.hide()
        self.nav.ended.connect(self._end_guidance)
        self.nav.voice_toggled.connect(lambda on: self.ctl.prefs.set("voice", bool(on)))
        self.nav.rest.connect(self._drive_rest)
        col.insertWidget(0, self.nav)
        # At the end of a plan with streets missed: those streets, planned away from the window, then driven.
        from .plans import Planner
        self.rest_planner = Planner(parent=self)
        self.rest_planner.done.connect(self._rest_planned)
        self._rest_asked = None     # (request number, plan file, its load_plan_full answer, the job)
        self._end = None            # (navigator, {"missed": metres, "share"}) once directions reach the end
        ctl.on_plan_end = self._plan_end
        self._sky_rows, self._mesh_rows = [], []
        self._sky_clock = time.monotonic
        self._emergencies = set()
        self._sweeps = {}           # interface: (sweeps, when that count was first seen)
        col.addStretch(1)
        bottom = QHBoxLayout()
        bottom.setSpacing(5)
        self.hud = QLabel()
        self.hud.setTextFormat(Qt.TextFormat.RichText)
        self.hud.setFont(theme.ui_font(8.5, QFont.Weight.DemiBold))
        glass(self.hud)
        bottom.addWidget(self.hud, 0, Qt.AlignmentFlag.AlignBottom)
        bottom.addStretch(1)
        # Shown while the map is not on you: one tap and it follows again (it also does by itself, soon).
        self.b_back = button("◎  Follow me", "primary", self._recenter)
        self.b_back.setToolTip("Put the map back on you and keep it there (F)")
        self.b_back.setStyleSheet("padding: 5px 14px; border-radius: 15px;")
        self.b_back.hide()
        bottom.addWidget(self.b_back, 0, Qt.AlignmentFlag.AlignBottom)
        self.b_guide = button("▶  Guide me", "primary", self.guide)
        self.b_guide.setToolTip("Turn-by-turn directions along the plan on the map")
        self.b_guide.setStyleSheet("padding: 5px 14px; border-radius: 15px;")
        self.b_guide.hide()
        bottom.addWidget(self.b_guide, 0, Qt.AlignmentFlag.AlignBottom)
        # The banner's Drive the missed, at the end of a plan with streets missed, sits here, where it has room
        # however short the map: the banner is squeezed on a short map, and its last line goes first.
        self.nav.then.removeWidget(self.nav.b_rest)
        self.nav.b_rest.setStyleSheet("padding: 5px 14px; border-radius: 15px;")
        bottom.addWidget(self.nav.b_rest, 0, Qt.AlignmentFlag.AlignBottom)
        bottom.addStretch(1)
        self.b_center = button("◎", None, self._recenter)
        self.b_center.setToolTip("Back to where you are")
        self.b_save = button("⤓", None, self.save_map)
        self.b_save.setToolTip("Save this map, for when there is no internet")
        self.b_save.setAccessibleName("Save this map")
        for b in (self.b_save, self.b_center, button("−", None, lambda: self.map.zoom_by(-1)),
                  button("+", None, lambda: self.map.zoom_by(1))):
            b.setFixedSize(34, 30)
            b.setStyleSheet("padding: 0;")
            bottom.addWidget(b, 0, Qt.AlignmentFlag.AlignBottom)
        col.addLayout(bottom)
        col.addSpacing(18)      # room for the map credit
        tools.addLayout(col)
        self.split.addWidget(map_box)

        # Live list
        self.live_box = QWidget()
        llay = QVBoxLayout(self.live_box)
        llay.setContentsMargins(0, 2, 0, 0)
        llay.setSpacing(6)
        bar = QHBoxLayout()
        bar.setSpacing(6)
        live = label("LIVE", "section", 9)
        bar.addWidget(live)
        self.filters = {}
        for name in KINDS:
            b = button(name, "filter", lambda _=False, n=name: self._set_filter(n), checkable=True)
            b.setChecked(name == self.filter)
            self.filters[name] = b
            bar.addWidget(b)
        self.b_open = button("Open only", "filter", self._open_only, checkable=True)
        self.b_open.setToolTip("Only open and WEP networks")
        bar.addWidget(self.b_open)
        bar.addStretch(1)
        # On a narrow screen the count and the filter box move to a line of their own under the buttons.
        self.find_row = QHBoxLayout()
        self.find_row.setSpacing(6)
        self.live_bar = bar
        self.count = label("", "muted", 8.5)
        bar.addWidget(self.count)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter (Ctrl+F)")
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(110)
        self.search.setMaximumWidth(240)
        self.search.textChanged.connect(self._search)
        bar.addWidget(self.search, 1)
        llay.addLayout(bar)
        llay.addLayout(self.find_row)
        self.model = LiveModel()
        self.model.marks = ctl.marks
        self.proxy = SortProxy()
        self.proxy.setSourceModel(self.model)
        self.proxy.setFilterCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.proxy.setFilterKeyColumn(-1)
        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.table.setWordWrap(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(25)
        self.table.setShowGrid(False)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(COL["Last"], Qt.SortOrder.DescendingOrder)
        self.table.setItemDelegateForColumn(COL["Signal"], SignalDelegate(self.table))
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(False)
        header.setSectionResizeMode(COL["Name"], QHeaderView.ResizeMode.Stretch)
        header.setHighlightSections(False)
        header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        header.customContextMenuRequested.connect(self._column_menu)
        header.setToolTip("Right-click to choose the columns")
        for i, (_name, width, _p) in enumerate(COLUMNS):
            if i != COL["Name"]:
                header.resizeSection(i, width)
        self.user_hidden = {n for n in ctl.prefs.get("live_hidden", []) if n in COL}
        self.table.clicked.connect(self._picked)
        self.table.doubleClicked.connect(self._picked)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._row_menu)
        self.table.activated.connect(self._picked)
        self.strip = SignalStrip(ctl)
        self.strip.mark.connect(self._mark)
        self.strip.history.connect(self._history)
        self.strip.closed.connect(self.table.clearSelection)
        llay.addWidget(self.table)
        llay.addWidget(self.strip)
        self.table.viewport().installEventFilter(self)
        # Said in the middle of the empty list: what to do next.
        self.empty = label("", "muted", 10, wrap=True)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setParent(self.table.viewport())
        self.split.addWidget(self.live_box)
        self.split.setStretchFactor(0, 3)
        self.split.setStretchFactor(1, 2)
        self._fit_columns()

        # Keys, while this page is in view
        for keys, call in (("Ctrl+F", self._find), ("M", lambda: self.full_screen(not self.full)),
                           ("F", lambda: self.b_follow.click()), ("+", lambda: self.map.zoom_by(1)),
                           ("=", lambda: self.map.zoom_by(1)), ("-", lambda: self.map.zoom_by(-1)),
                           ("P", self.drop_pin),
                           ("Escape", self._escape)):
            QShortcut(QKeySequence(keys), self, activated=call,
                      context=Qt.ShortcutContext.WidgetWithChildrenShortcut)

    def set_shape(self, shape):
        """Portrait: the filter gets its own line under the kind buttons."""
        super().set_shape(shape)
        narrow = shape == "narrow"
        # Short words on a narrow screen, so the kind buttons never cut their own names.
        self.filters["Wi-Fi + BLE"].setText("All" if narrow else "Wi-Fi + BLE")
        self.filters["Wi-Fi + BLE"].setToolTip("Wi-Fi and Bluetooth" if narrow else "")
        self.strip.set_narrow(narrow)
        self.b_open.setText("Open" if narrow else "Open only")
        if narrow == (self.find_row.indexOf(self.search) >= 0):
            return
        for w in (self.count, self.search):
            (self.live_bar if narrow else self.find_row).removeWidget(w)
        if narrow:
            self.search.setMaximumWidth(16777215)
            self.find_row.addWidget(self.search, 1)
            self.find_row.addWidget(self.count)
        else:
            self.search.setMaximumWidth(240)
            self.live_bar.addWidget(self.count)
            self.live_bar.addWidget(self.search, 1)

    def save_map(self, *_):
        """Keep what the map shows on this computer."""
        from . import mapsave
        return mapsave.open_for(self, mapsave.shown_on(self.map), "Wardrive map")

    def _map_button(self, text, tip, call):
        b = button(text, "mapTool", call, checkable=True)
        b.setToolTip(tip)
        return b

    # Page header buttons, shown by the main window
    def actions(self):
        self.b_discard = button("Discard", "ghostDanger", self.discard)
        self.b_discard.setToolTip("Stop without saving: this drive's log is deleted and nothing is uploaded")
        self.b_discard.hide()
        self.b_start = button("Start wardrive", "primary", self.toggle)
        self.b_start.setToolTip("Start or stop the wardrive (F5)")
        return [self.b_discard, self.b_start]

    def discard(self, ask=True):
        """Stop the wardrive and delete everything it wrote, after asking."""
        if not self.ctl.wardriving:
            return
        if ask:
            from PySide6.QtWidgets import QMessageBox
            st = self.ctl.status()
            box = QMessageBox(QMessageBox.Icon.Warning, "Stop without saving?",
                              "This drive's log ({:,} Wi-Fi, {:,} Bluetooth, {} long) is deleted, with its aircraft, "
                              "mesh and alert files. Nothing is uploaded. Logs of earlier drives are not touched."
                              .format(st.get("wifi", 0), st.get("ble", 0), fmt_time(st.get("elapsed", 0))),
                              QMessageBox.StandardButton.Cancel, self.window())
            delete = box.addButton("Stop and delete", QMessageBox.ButtonRole.DestructiveRole)
            box.setDefaultButton(QMessageBox.StandardButton.Cancel)
            from . import popups
            popups.run(box)
            if box.clickedButton() is not delete:
                return
        from .devicehistory import DiscardError
        try:
            self.ctl.stop_wardrive(save=False)
        except DiscardError as exc:
            win = self.window()
            if hasattr(win, "toast"):
                win.toast(str(exc), theme.RED, 8)
            self.refresh()
            return
        win = self.window()
        if hasattr(win, "toast"):
            win.toast("Drive stopped. Nothing was saved.", theme.AMBER)
        self.refresh()

    def toggle(self):
        if self.ctl.wardriving:
            self.ctl.stop_wardrive()
        else:
            try:
                self.ctl.start_wardrive()
            except Exception as exc:
                self.window().toast(str(exc), theme.RED)
        self.refresh()

    # Map
    def _layers(self):
        self.map.show_heat = self.b_heat.isChecked()
        self.map.show_route = self.b_route.isChecked()
        self.map.show_points = self.b_points.isChecked()
        self.map.update()

    def _wars_toggle(self, on):
        self.ctl.prefs.set("wars_layer", bool(on))
        self.map.show_wars = bool(on)
        if on:
            self._wars_poll()
            if not self.wars.has_key():
                self.window().toast("Add your WDGWars API key in Settings > API Keys to see the territory",
                                    theme.AMBER, 6)
        self._wars_changed()

    def drop_pin(self):
        """Pin where you are (the map's centre with no GPS fix)."""
        fix = self.ctl.gps_fix()
        if fix.get("valid"):
            lat, lon = fix["latitude"], fix["longitude"]
        else:
            lat, lon = self.map.center
        pin = self.pins.add(lat, lon)
        self.map.pins = self.pins.items
        self.map.update()
        win = self.window()
        if hasattr(win, "toast"):
            win.toast("Pinned %s%s. Tap the pin to see or remove it." % (
                pins.Pins.label(pin), "" if fix.get("valid") else " at the map's centre (no GPS fix)"), theme.PINK, 4)

    def _ground_note(self, fix):
        """A heads-up when you drive onto another team's WDGWars ground, or off it."""
        if not (self.map.show_wars and fix.get("valid") and self.ctl.prefs.get("wars_ground_alerts", True)):
            self._ground = None
            return
        tile = self.wars.tile_at(fix["latitude"], fix["longitude"])
        team = (tile.get("team") or "") if tile else ""
        if team == self._ground:
            return
        first = self._ground is None
        self._ground = team
        if first or not team:
            return
        mine = self.wars.me.get("team", "")
        win = self.window()
        if not hasattr(win, "toast"):
            return
        if mine and team == mine:
            state = tile.get("state")
            words = "Back on your team's ground" + (": this cell is %s" % state if state in
                                                   ("critical", "vulnerable") else "")
            win.toast(words, theme.GOLD if state not in ("critical", "vulnerable") else theme.AMBER, 4)
        else:
            count = tile.get("aps")
            win.toast("Entering %s ground%s" % (team, "  ·  %d networks held" % count if count else ""),
                      tile.get("color") or wars.team_color(team, mine), 5)

    def _wars_poll(self):
        if not self.map.show_wars:
            return
        fix = self.ctl.gps_fix()
        place = (fix["latitude"], fix["longitude"]) if fix.get("valid") else self.map.center
        self.wars.poll(place, self.map.geo_bounds(), self.map.zoom, moving=self.map.moving())
        self._ground_note(fix)

    def _wars_changed(self):
        self.b_wars.setToolTip(self.wars.words() if self.map.show_wars else
                               "WDGWars: who holds the ground (tap a cell), and the White Rabbit targets")
        if self.map.show_wars:
            self.map.update()

    def _plan_toggle(self, on):
        self.ctl.prefs.set("show_plan", bool(on))
        self.refresh()

    def _follow_pill(self):
        """The Follow me button, with how long until the map comes back by itself."""
        off = not self.map.following and self.map.position is not None
        if off:
            wait = self.map.resume_in()
            self.b_back.setText("◎  Follow me" + ("  ·  %d s" % wait if wait else ""))
        self.b_back.setVisible(off)

    def _recenter(self):
        self.map.follow(True)
        fix = self.ctl.gps_fix()
        if fix.get("valid"):
            self.map.set_position(fix["latitude"], fix["longitude"], self.ctl.heading())

    def full_screen(self, on=True):
        """The map over the whole screen: no side bar, header or live list, and the counters (Wi-Fi by band,
        Bluetooth, the last minute, open Wi-Fi, alerts, the drive) on top of the map. M, Esc or ⤡ come back."""
        on = bool(on)
        self.b_focus.setChecked(on)
        if on == self.full:
            return
        self.full = on
        win = self.window()
        if hasattr(win, "map_full_screen"):
            win.map_full_screen(on)
        self.live_box.setVisible(not on)
        if not on:
            self._fill_live()           # left as it was while the map had the screen
        self.root.setContentsMargins(*((0, 0, 0, 0) if on else (14, 12, 14, 12)))
        if on:
            self.root.removeWidget(self.stats_box)
            self.map_tools.insertWidget(0, self.stats_box)
            self.root.removeWidget(self.lanes)
            self.map_tools.insertWidget(1, self.lanes)
        else:
            self.map_tools.removeWidget(self.stats_box)
            self.root.insertWidget(0, self.stats_box)
            self.map_tools.removeWidget(self.lanes)
            self.root.insertWidget(1, self.lanes)
        self.lanes.set_glass(on)
        self._show_lanes(self.ctl.wardriving)
        self.stats_box.show()           # a widget that moves to a new parent is hidden until shown again
        for card in self.stats_box.widgets():
            card.setProperty("overlay", on)
            card.style().unpolish(card)
            card.style().polish(card)
        self.b_focus.setText("⤡  Exit" if on else "⤢")
        self.b_focus.setToolTip("Leave the full-screen map (Esc)" if on else
                                "Full-screen map, with the counters on top (M)")
        if on:
            self.b_focus.setFocus()     # so Esc and the page's keys reach this page
            if hasattr(win, "toast"):
                win.toast("Full-screen map. Esc or Exit to come back", theme.GOLD, 2.5)
        self.split.apply()

    def _show_lanes(self, running):
        # On a screen as low or as narrow as 480 pixels the map needs the height more; its full screen still has them.
        room = self.width() >= LANES_FROM[0] and self.height() - self.stats_box.height() >= LANES_FROM[1]
        if running:
            self.lanes.setFixedHeight(self._lanes_height())
        self.lanes.setVisible(running and (self.full or room))
        if running != self._lit:
            # While a drive runs each counter glows in its own colour. A style sheet pass, so only on the change.
            self._lit = running
            for card, color in ((self.s_wifi, "total"), (self.s_ble, "ble"), (self.s_rate, "green"),
                                (self.s_open, "amber")):
                card.setProperty("lit", color if running else "")
                card.style().unpolish(card)
                card.style().polish(card)

    def _lanes_height(self):
        choice = self.ctl.prefs.get("channel_view", "auto")
        if self.full:
            return bandlanes.PANEL if choice != "strip" and self.height() >= 560 else bandlanes.STRIP
        return bandlanes.height_for(self.height() - self.stats_box.height(), choice)

    def _resize_lanes(self):
        """A click on the channel analyzer: a strip when it is big, as big as the page allows when it is a strip."""
        self.ctl.prefs.set("channel_view", "big" if self.lanes.height() <= bandlanes.STRIP else "strip")
        self._show_lanes(self.ctl.wardriving)

    def _lanes_radios(self, st):
        """The chips of the channel analyzer: every Wi-Fi radio of the drive, and Bluetooth."""
        known = {a["interface"]: a for a in self.ctl.hw.adapters}
        radios = []
        for radio in st.get("adapters") or ():
            if "interface" not in radio or "sweeps" not in radio:
                continue
            name = radio["interface"]
            adapter = known.get(name, {})
            radios.append({"name": name, "label": adapter.get("label", name) if adapter.get("windows") else name,
                           "bands": radio.get("bands"), "sweeps": radio["sweeps"], "error": radio.get("error")})
        blue = {"found": st.get("ble", 0), "error": st.get("ble_error")} if self.ctl.cfg.get("ble", True) else None
        self.lanes.set_radios(radios, blue)

    def hideEvent(self, event):
        super().hideEvent(event)
        if self.full and not event.spontaneous() and self.window().isVisible():
            self.full_screen(False)     # another page opened: the window gets its side bar back

    def _guidance(self, shown, running):
        ctl = self.ctl
        nav = ctl.nav
        full = self._plan_full() if shown or nav is not None else None
        if full and full["points"]:
            self._plan_layers(full, running)
        elif self.map.overlays or self.map.squares:
            self.map.overlays, self.map.squares = [], []
            self._nav_drawn = None
        if full and full["points"] and (running or self._covered):
            self.b_plan.setText("Plan %d%%" % round(self._covered * 100))
        else:
            self.b_plan.setText("Plan")
        if self._end is not None and self._end[0] is not nav:
            self._end = None                    # another plan, or none: its end is no longer the news
        if nav is not None:
            if self.nav.isHidden():
                self.nav.show()
            self.nav.set_compact(self.map.width() < 620)
            self.nav.set_voice(bool(ctl.prefs.get("voice", True)), ctl.voice is None or ctl.voice.available or ctl.demo)
            st = nav.state()
            if st["arrived"] and self._end is not None:
                st.update(self._end[1], rest_busy=self._rest_asked is not None)
            self.nav.show_state(st, ctl.heading())
            m = nav.next_turn()
            marker = [(m.lat, m.lon, theme.GOLD, m.instruction())] if m is not None and not nav.off_route else []
            if marker != self.map.markers:
                self.map.set_markers(marker)
        elif not self.nav.isHidden():
            self.nav.hide()
            self.nav.b_rest.hide()
            self.map.set_markers([])
        self.b_guide.setVisible(bool(full and full["points"]) and nav is None)

    def _escape(self):
        if self.full:
            self.full_screen(False)
        elif self.search.text():
            self.search.clear()

    def _find(self):
        if self.full:
            self.full_screen(False)
        self.search.setFocus()
        self.search.selectAll()

    def _watch_fix(self, fix, running):
        """Times how long a running drive has gone without a GPS fix. Wi-Fi and Bluetooth need a position to be
        logged, so a drive with no fix looks busy and writes nothing: after NOFIX_WARN seconds the page says so in
        red, and once a drive it says so out loud too (a toast), again each time the fix is lost for that long."""
        now = self._clock()
        if not running or fix.get("valid"):
            self._nofix_since, self._nofix_told = None, False
            return
        if self._nofix_since is None:
            self._nofix_since = now
        if not self._nofix_told and now - self._nofix_since >= NOFIX_WARN:
            self._nofix_told = True
            win = self.window()
            if hasattr(win, "toast"):
                local = getattr(getattr(self.ctl, "drive", None), "log_without_fix", "off")
                words = "No GPS fix: observations are saved locally without positions." if local != "off" else \
                    "No GPS fix: this drive is not logging anything. See the Hardware page."
                win.toast(words, theme.AMBER if local != "off" else theme.RED)

    def _nofix_words(self, now):
        if self._nofix_since is None or now - self._nofix_since < NOFIX_WARN:
            return ""
        local = getattr(getattr(self.ctl, "drive", None), "log_without_fix", "off")
        if local != "off":
            return "No GPS fix for %s  ·  saving locally without positions  ·  local records are not uploaded" % fmt_time(
                now - self._nofix_since)
        return "No GPS fix for %s  ·  nothing is being logged  ·  Hardware page shows why" % fmt_time(
            now - self._nofix_since)

    def _radio_line(self, st, running):
        """Each Wi-Fi adapter's state in a few words. All well: one short line, every adapter in its tool tip.
        Trouble: one line per adapter, with the fix."""
        if not running:
            self.radio_line.hide()
            self._sweeps.clear()
            return
        known = {a["interface"]: a for a in self.ctl.hw.adapters}
        lines, trouble, scanning, listening, sweeps = [], False, 0, 0, []
        now = time.monotonic()
        sharing = st.get("channel_sharing") or {}
        sharing_state = sharing.get("state")
        pooled = sharing_state == "pooled"
        for radio in st.get("adapters") or ():
            if "interface" not in radio or "sweeps" not in radio:
                continue
            name = radio["interface"]
            adapter = known.get(name, {})
            label = adapter.get("label", name) if adapter.get("windows") else name
            bands = "/".join(radio.get("bands") or ())
            if radio.get("error"):
                trouble = True
                state = scan_fix(radio["error"])
            elif radio.get("method") == "monitor":
                listening += 1
                name = label = radio.get("original") or name
                state = "monitor mode · listening on %d channels" % radio.get("channels", 0)
            elif radio.get("active_policy") in ("shared-idle", "shared-waiting"):
                state = "idle · channels covered by another adapter" if radio["active_policy"] == "shared-idle" else "waiting for channel handoff"
                self._sweeps.pop(name, None)
            elif radio["sweeps"] and pooled:
                # A turn lasts under a second: how soon every channel comes round again is the number that matters.
                scanning += 1
                mine = (sharing.get("radios") or {}).get(name) or {}
                state = "scanning · %d channels" % mine["channels"] if mine.get("channels") else "scanning"
                if stalled(self._sweeps, name, radio["sweeps"], now, STALL_SECONDS):
                    trouble = True
                    state = "nothing has come from it for %d s: unplug it and plug it in again" % (
                        now - self._sweeps[name][1])
            elif radio["sweeps"]:
                scanning += 1
                seconds = radio.get("sweep_seconds")
                if seconds:
                    sweeps.append(seconds)
                state = "scanning · sweep %d%s" % (radio["sweeps"], " · %.1f s each" % seconds if seconds else "")
                # A sweep that never ends is a gap in what is heard: said, so it is never silent.
                if stalled(self._sweeps, name, radio["sweeps"], now, max(STALL_SECONDS, 4 * (seconds or 0))):
                    trouble = True
                    state = "no sweep has finished for %d s: unplug it and plug it in again" % (
                        now - self._sweeps[name][1])
            else:
                state = "starting"
            display = "%s  %s GHz" % (label, bands) if bands else label
            if radio.get("adaptive"):
                state += " · " + radio["adaptive"]
            if "assigned_channels" in radio:
                state += " · %d assigned channels" % radio["assigned_channels"]
                if radio.get("assigned_bands"):
                    state += " (%s GHz)" % "/".join(radio["assigned_bands"])
            lines.append("%s  ·  %s" % (display, state))
            if adapter.get("six_off") and not (pooled and "6" in (sharing.get("bands") or {})):
                trouble = True
                lines.append("%s  6 GHz is off: %s" % (name, "Linux keeps it off for this adapter. See Hardware"
                                                      if self.ctl.cfg.get("country_set") else
                                                      "set your country in Settings > Country"))
        if not lines:
            lines.append("No Wi-Fi adapter is scanning. Check the Hardware page.")
            trouble = True
        # Bluetooth: every adapter discovering, or why one is not.
        ble = getattr(self.ctl.drive, "ble", None)
        adapters = ble.status() if hasattr(ble, "status") else []
        bt_on = sum(1 for a in adapters if a.get("discovering"))
        for a in adapters:
            if not a.get("discovering"):
                trouble = True
                lines.append("%s  Bluetooth  ·  %s" % (a["name"], a.get("error") or "starting"))
        if st.get("ble_error"):
            trouble = True
            lines.append("Bluetooth  ·  %s" % st["ble_error"])
        elif bt_on:
            lines.append("Bluetooth  ·  %s" % ", ".join(
                "%s %s" % (a["name"], "LE + classic" if a.get("classic") or a.get("turns") else "LE") for a in adapters))
        if st.get("log_without_fix", "off") != "off":
            lines.append("Local recording enabled · %s" % ("summary + %s local rows" % format(st.get("local_rows", 0), ",")
                         if st["log_without_fix"] == "rows" else "summary only"))
        elif st.get("waiting_for_fix") and st.get("skipped_no_fix"):
            lines.append("{:,} sightings heard; counting starts at the GPS fix".format(st["skipped_no_fix"]))
            trouble = True
        nofix = self._nofix_words(self._clock())
        if nofix:
            # First, and never folded into the short line: a drive that writes nothing must say so.
            lines.insert(0, nofix)
            trouble = True
        if pooled:
            for band, row in (sharing.get("bands") or {}).items():
                lines.append("%s GHz  ·  %d channels%s" % (band, row["channels"], "" if row.get("every") is None else
                                                          ", each visited about every %.1f s" % row["every"]))
            if len(sharing.get("radios") or ()) > 1:
                lines.append("The adapters share every channel: no two are ever on the same one")
        elif sharing_state == "active":
            lines.append("USB channel sharing active · %d controlled adapters" % sharing.get("usb_participant_count", 0))
            if sharing.get("internal_background_uncontrolled"):
                lines.append("Built-in Wi-Fi scans independently and can overlap USB channels")
            if sharing.get("independent_participant_count"):
                lines.append("%d radios scan independently" % sharing["independent_participant_count"])
        elif sharing_state and sharing_state != "off":
            lines.append("USB channel sharing · " + (sharing.get("reason") or sharing_state))
            if sharing_state not in ("independent", "incompatible"):
                trouble = True
        if sharing.get("uncovered_channels"):
            independent = sharing.get("uncovered_independent_channels", 0)
            unserved = sharing.get("uncovered_unserved_channels", sharing["uncovered_channels"])
            if independent:
                lines.append("%d channels outside USB shares have recent independent Wi-Fi coverage" % independent)
            if unserved:
                lines.append("%d channels currently have no confirmed coverage" % unserved)
                trouble = True
        if trouble:
            text = "\n".join(lines)
        else:
            text = "●  %d Wi-Fi radio%s" % (scanning, "" if scanning == 1 else "s")
            if sweeps:
                text += "  ·  %.1f s sweeps" % (sum(sweeps) / len(sweeps))
            if bt_on:
                text += ("  ·  Bluetooth ×%d" % bt_on) if bt_on > 1 else "  ·  Bluetooth"
            if not scanning:
                text = "●  Monitor mode" if listening else "●  Radios starting"
            elif listening:
                text += "  ·  %d listening" % listening
            if sharing_state == "active":
                text += "  ·  USB channels shared"
            elif pooled and sharing.get("channels"):
                text += "  ·  %d channels" % len(sharing["channels"])
                if 1 < scanning == len(sharing.get("radios") or ()):
                    text += " shared"
            elif sharing_state == "incompatible":
                text += "  ·  USB sharing off"
        self.radio_line.setText(text)
        self.radio_line.setToolTip("\n".join(lines))
        look = "background: rgba(%s,215); border: 1px solid %s; border-radius: 8px; padding: 4px 9px; color: %s;" % (
            theme.BG_RGB, theme.LINE, theme.AMBER if trouble else theme.GREEN)
        if look != self._radio_look:    # a style sheet pass only when the look changes, not every second
            self._radio_look = look
            self.radio_line.setStyleSheet(look)
        self.radio_line.show()

    def _recording_state(self, st, running):
        pressure = st.get("storage_pressure") or {}
        storage = st.get("alert_storage") or {}
        detection = st.get("alert_detection") or {}
        notices = []
        if running and st.get("storage_paused"):
            if pressure.get("reason") == "restart":
                notices.append("Recording paused: summary recovery requires a restart. Stop recording and review recovery files in Logs.")
            else:
                notices.append("Recording paused: storage could not save earlier observations. Free space or restore access; recording retries automatically.")
        elif st.get("failed"):
            notices.append("Recording warning: some data could not be saved. Review the recording and recovery files in Logs.")
        if pressure.get("skipped", 0):
            notices.append("%s Wi-Fi/Bluetooth observations omitted during storage pauses." % format(pressure["skipped"], ","))
        if detection.get("sweep_dropped", 0):
            notices.append("%s grouped Wi-Fi alert checks skipped under load." % format(detection["sweep_dropped"], ","))
        if storage.get("storage_errors", 0):
            notices.append("Alert log warning: review saved alerts for dropped records or synchronization errors.")
        if storage.get("storage_finishing"):
            pending = storage.get("storage_pending", 0)
            notices.append("Saving %s alert records." % format(pending, ",") if pending else "Finishing alert log synchronization.")
        self.recording_notice.setText(" ".join(notices))
        detail = st.get("failed") or st.get("error") or ""
        if storage.get("storage_dropped", 0) or storage.get("storage_failed", 0):
            detail += ("\n" if detail else "") + "Alert records dropped: %d; write failures: %d." % (
                storage.get("storage_dropped", 0), storage.get("storage_failed", 0))
        self.recording_notice.setToolTip(detail)
        self.recording_notice.setVisible(bool(notices))

    # The other radios on the map
    def _feed_menu(self, kind):
        """What a bar's tap offers: whether its layer is drawn, and its own page."""
        menu = QMenu(self)
        if kind == SKY:
            items = (("Show the aircraft on the map", "drive_map_planes", "show_planes"),
                     ("Show where they flew", "drive_map_trails", "show_trails"))
            page, words = "Aircraft", "Open the Aircraft tab"
        else:
            items = (("Show the LoRa nodes on the map", "drive_map_mesh", "show_mesh"),)
            page, words = "LoRa", "Open the LoRa page"
        for text, key, attr in items:
            act = QAction(text, menu)
            act.setCheckable(True)
            act.setChecked(getattr(self.map, attr))
            act.toggled.connect(lambda on, k=key, a=attr: self._layer(k, a, on))
            menu.addAction(act)
        if kind == SKY and self._sky_rows:
            menu.addAction("Fit the map to the planes", self._fit_planes)
        menu.addSeparator()
        win = self.window()
        menu.addAction(words, lambda: win.open_page(page) if hasattr(win, "open_page") else None)
        bar = self.sky_bar if kind == SKY else self.mesh_bar
        menu.exec(bar.mapToGlobal(bar.rect().bottomLeft()))

    def _layer(self, key, attr, on):
        setattr(self.map, attr, bool(on))
        self.ctl.prefs.set(key, bool(on))
        self.sky_bar.set_dimmed(not self.map.show_planes)
        self.mesh_bar.set_dimmed(not self.map.show_mesh)
        if not on and self.map.selected and self.map.selected[0] in ("plane", "node") and \
                (self.map.selected[0] == "plane") == (attr != "show_mesh"):
            self._map_picked(None, clear=True)
        self.map.set_planes(self._sky_rows)
        self.map.update()

    def _fit_planes(self):
        """A look at the sky around you: the map takes in every plane, and comes back to you by itself."""
        spots = [(p["lat"], p["lon"]) for p in self._sky_rows if p["lat"] is not None]
        if not spots:
            return
        if self.map.position is not None:
            spots.append(self.map.position[:2])
        self.map.follow(False)
        self.map.hold()
        self.map.fit(spots, margin=70, max_zoom=13)
        self.map.update()

    def _map_picked(self, found, clear=False, remove=False):
        if clear:
            if remove and self.map.selected and self.map.selected[0] == "pin":
                self.pins.remove(self.map.selected[1])
                self.map.pins = self.pins.items
                self.window().toast("Pin removed", theme.MUTED, 3)
            self.map.selected = None
            self.map.wars_pick = None
            self.map.pin_pick = None
            self.map.update()
        self._pick_note()

    def _pick_note(self):
        chosen = self.map.chosen()
        if chosen is None:
            self.pick_note.hide()
            return
        miles = units.imperial(self.ctl.cfg, self.ctl.prefs)
        kind = self.map.selected[0]
        fix = self.ctl.gps_fix()
        here = (fix["latitude"], fix["longitude"]) if fix.get("valid") else None
        text = (drivefeeds.plane_detail(chosen, miles) if kind == "plane" else
                wars.detail(chosen, self.wars.me.get("team", "")) if kind == "wars" else
                pins.Pins.detail(chosen, here, miles) if kind == "pin" else
                drivefeeds.node_detail(chosen, miles))
        self.pick_note.setText(text)
        glass(self.pick_note)
        self.pick_note.adjustSize()
        self.pick_note.show()

    def _feeds(self, st, running, miles):
        """The aircraft and LoRa bars, and what the map draws for them."""
        ctl = self.ctl
        self.map.miles = miles
        fix = st.get("gps") or {}
        here = (fix["latitude"], fix["longitude"]) if fix.get("valid") else None
        sky, logged, why = ctl.drive_sky(st)
        clock = getattr(sky, "mono", None)
        self._sky_clock = clock if callable(clock) else time.monotonic
        planes = drivefeeds.sky_planes(sky, here, self._sky_clock())
        self._sky_rows = planes
        self.map.set_planes(planes, self._sky_clock)
        adsb_state = (st.get("adsb") or {}).get("state") if running else None
        show_sky = (sky is not None or (running and st.get("adsb") is not None)) and \
            not (adsb_state == "no_dongle" and not planes)
        if show_sky:
            values, detail, alarm = drivefeeds.sky_bar(planes, logged if running else None, DRIVE_SKY_WORDS.get(
                adsb_state, why), miles)
            chosen = self.map.chosen() if self.map.selected and self.map.selected[0] == "plane" else None
            if chosen is not None and not alarm:
                first, second = drivefeeds.plane_lines(chosen)
                detail = first + ("  ·  " + second if second else "")
            self.sky_bar.set(values, detail, theme.CYAN, alarm)
        self.sky_bar.set_dimmed(not self.map.show_planes)
        self.sky_bar.setVisible(show_sky)
        self._toast_emergencies(planes)

        hub = ctl.lora
        status = {}
        if hub is not None:
            try:
                status = hub.status()
            except Exception:
                status = {}
        show_mesh = bool(status.get("enabled", True) and status.get("radios"))
        nodes = drivefeeds.mesh_nodes(hub) if show_mesh else []
        self._mesh_rows = nodes
        self.map.set_nodes(nodes)
        if show_mesh:
            values, detail, alarm = drivefeeds.mesh_bar(nodes, status, status.get("lines") if running else
                                                         status.get("packets"), miles)
            if not running:
                values[-1] = (values[-1][0], "heard")
            self.mesh_bar.set(values, detail, theme.MESHTASTIC, alarm)
        self.mesh_bar.set_dimmed(not self.map.show_mesh)
        self.mesh_bar.setVisible(show_mesh)
        # A short map (an 8" laptop) keeps its middle for the road: the band counts are on the cards above anyway.
        self.hud.setVisible(self.full or self.map.height() >= SHORT_MAP)
        self._pick_note()
        self._safe_area()

    def _toast_emergencies(self, planes):
        """A plane squawking 7500, 7600 or 7700 is said once, over any page."""
        for plane in planes:
            if plane["info"]["emergency"] and plane["code"] not in self._emergencies:
                self._emergencies.add(plane["code"])
                win = self.window()
                if hasattr(win, "toast"):
                    win.toast("%s is squawking %s: %s" % (plane["info"]["name"], plane["squawk"],
                                                          plane["info"]["emergency"].lower()), theme.RED, 8)

    def _safe_area(self):
        """The part of the map between the controls on top and the readout at the bottom, where planes beyond the
        map are marked at its edge."""
        top = 0
        for w in (self.b_follow, self.b_focus, self.feeds, self.stats_box, self.lanes):
            if w.isVisible() and w.parentWidget() is not None and self.map.isAncestorOf(w):
                top = max(top, w.mapTo(self.map, w.rect().bottomLeft()).y())
        bottom = self.map.height()
        for w in (self.hud, self.b_center):
            if w.isVisible():
                bottom = min(bottom, w.mapTo(self.map, w.rect().topLeft()).y())
        # The WDGWars key sits in the bottom left corner, above the readout when that is there.
        self.map.legend_lift = (self.map.height() - self.hud.mapTo(self.map, self.hud.rect().topLeft()).y() - 4
                                if self.hud.isVisible() else 0)
        if bottom - top > 80:
            self.map.safe = QRectF(0, top + 4, self.map.width(), bottom - top - 8)
        else:
            self.map.safe = None

    def _hud(self, st, fix, miles):
        bands = st.get("bands") or {}
        parts = []
        for band in ("2.4", "5", "6"):
            parts.append("<span style='color:%s'>●</span> %s <b>%s</b>" % (theme.BAND_COLORS[band], band,
                                                                          "{:,}".format(bands.get(band, 0))))
        parts.append("<span style='color:%s'>●</span> BT <b>%s</b>" % (theme.BLE_COLOR, "{:,}".format(st.get("ble", 0))))
        line = "&nbsp;&nbsp;".join(parts)
        if fix.get("valid"):
            heading = self.ctl.heading()
            where = "%s%s  ·  %.5f, %.5f" % (units.speed(fix.get("speed"), miles),
                                            ("  " + units.compass(heading)) if heading is not None else "",
                                            fix["latitude"], fix["longitude"])
            line += "<br><span style='color:%s'>%s</span>" % (theme.MUTED, where)
        self.hud.setText(line)

    def _plan_points(self):
        return self._plan_full()["points"]

    def _plan_full(self):
        """The plan chosen on the Plan page: plans.load_plan_full's answer, read again when its file changes, with
        what of it is driven (self._progress, kept beside the plan file and read back from there)."""
        from .plans import chain_of, load_plan_full, load_progress
        path = self.ctl.prefs.get("plan")
        empty = {"points": [], "squares": [], "per_square": {}, "props": {}, "plan": None}
        stamp = None
        if path:
            try:
                stamp = (path, Path(path).stat().st_mtime)
            except OSError:
                stamp = None
        if stamp is None:
            if self._progress is not None:
                self._set_progress(None)
                self._plan = (None, [])
            return empty
        if self._plan[0] != stamp:
            try:
                full = load_plan_full(path)
            except (OSError, ValueError, KeyError, TypeError, IndexError):
                full = empty
            old = chain_of(self._progress)
            if self._progress is not None:
                # Written first: the plan read now may be the same one saved again, or one it is the rest of.
                self._progress.save(every=0)
            try:
                # The Progress of this drive's plans is used again where the same plan is (saved again, or the one
                # this is the rest of): it knows what the drive did of it, to take back if the drive is thrown away.
                progress = load_progress(path, full, reuse=old + self.ctl.progress_kept) \
                    if len(full["points"]) >= 2 else None
            except (OSError, ValueError, TypeError):    # a damaged plan: shown, with nothing of it counted
                progress = None
            self._set_progress(progress, old)
            self._plan = (stamp, full)
            self._nav_drawn = None
        return self._plan[1]

    def _set_progress(self, progress, old=None):
        """What is driven of the plan on the map is progress (plans.Progress, or None) from now on. old: the Progress
        of the plan on the map until now and of those it is the rest of (as they were before any was used again).
        What the drive now did of a plan off the map now is kept (Controller.progress_kept), to take it back if the
        drive is thrown away."""
        from .plans import chain_of
        ctl = self.ctl
        old = chain_of(self._progress) if old is None else old
        live = chain_of(progress)
        kept = [p for p in ctl.progress_kept if all(p is not q for q in live)]
        for p in old:
            p.save(every=0)
            if all(p is not q for q in live + kept) and p.fed_by(ctl.route) and p.drive:
                p.also = []
                kept.append(p)
        ctl.progress_kept = kept
        self._progress = ctl.progress = progress
        self._covered_at = 0.0
        self._covered = progress.share() if progress is not None else 0.0

    def _feed_progress(self, running):
        """What is driven of the plan chosen on the Plan page, fed the drive's route every few seconds whatever page
        is open, and written beside the plan file at most every half minute while it grows (and when the drive
        stops, and when the app closes: Controller.keep_progress)."""
        ctl = self.ctl
        if not running or not ctl.prefs.get("plan"):
            return
        now = time.monotonic()
        if now - self._covered_at <= 4:
            return
        self._plan_full()           # its file may have changed, and its progress with it
        progress = self._progress
        if progress is None:
            return
        self._covered_at = now
        progress.feed(ctl.route)
        self._covered = progress.share()
        progress.save(now)

    # Turn-by-turn
    def guide(self):
        """Directions along the plan shown on the map."""
        from . import roads
        full = self._plan_full()
        plan = full["plan"]
        if plan is None or len(plan.points) < 2:
            win = self.window()
            if hasattr(win, "toast"):
                win.toast("Pick a plan on the Plan page first", theme.AMBER)
            return
        self.ctl.start_guidance(plan, roads.network() if any(plan.names) else None, self.ctl.prefs.get("plan"))
        self.map.follow(True)
        self.refresh()

    def resume_guidance(self):
        """Picks up the directions of a plan the app was closed in the middle of."""
        path = self.ctl.prefs.get("guiding")
        if not path or self.ctl.nav is not None or not Path(path).is_file():
            return False
        self.ctl.prefs.set("plan", path)
        self.ctl.prefs.set("show_plan", True)
        self.guide()
        return self.ctl.nav is not None

    def _end_guidance(self):
        self.ctl.stop_guidance()
        self._nav_drawn = None
        self._rest_asked = None         # the streets missed, if being planned: not wanted now
        self.refresh()

    def _plan_end(self, nav):
        """Directions reached the end of the plan (Controller.on_plan_end): how much of its streets is driven, for
        the banner, which offers to drive the streets missed. Returns what to say after "the end of the plan"."""
        from .guidance import spoken_distance
        from .plans import DONE_SHARE, kind_of, progress_path, root_of
        ctl = self.ctl
        self._end = (nav, {})
        full = self._plan_full()
        prog = self._progress
        # The rest of a plan is judged on the plan first in the line: the streets that link the ones left are driven
        # already, and leaving them is no street missed.
        judge = root_of(prog)
        if prog is None or not ctl.nav_path or prog.file != progress_path(ctl.nav_path) or \
                kind_of(full["props"]) != "cover" or not (ctl.wardriving or judge.done):
            return ""           # a plan of stops, another plan on the map, or directions with no wardrive
        if ctl.route and (ctl.wardriving or prog.fed_by(ctl.route)):
            prog.feed(ctl.route)
        prog.save(every=0)
        share, missed = judge.share(), judge.missed_m()
        if share >= DONE_SHARE or missed <= 0:
            self._end = (nav, {"missed": 0.0, "share": share})
            return "Every street of the plan is driven"
        self._end = (nav, {"missed": missed, "share": share})
        return "About %s of its streets were missed. Tap Drive the missed to drive them" % spoken_distance(
            missed, nav.imperial)

    def _drive_rest(self):
        """The banner's Drive the missed: a drive over the plan's streets not driven yet (for the rest of a plan, those
        of the plan first in the line), from here, planned away from the window, and kept there as a plan of its own
        (plans.keep_rest). _rest_planned gives directions along it."""
        from functools import partial
        from .plans import keep_rest, progress_path, rest_job, root_of
        ctl = self.ctl
        if self._rest_asked is not None or ctl.nav is None:
            return
        full = self._plan_full()
        prog = self._progress
        job = None
        if prog is not None and prog.file == progress_path(ctl.nav_path):
            fix = ctl.gps_fix()
            job = rest_job(full, root_of(prog), (fix["latitude"], fix["longitude"]) if fix.get("valid") else None)
        if job is None:
            win = self.window()
            if hasattr(win, "toast"):
                win.toast("Every street of this plan is driven", theme.GREEN)
            return
        job["then"] = partial(keep_rest, root=ctl.root, parent=ctl.nav_path, full=full, job=dict(job),
                              route=ctl.route)
        self._rest_asked = (self.rest_planner.ask(job), ctl.nav_path, full, job)
        self.refresh()

    def _rest_planned(self, number, answer):
        """The streets missed, planned and kept as "<plan> (rest)" away from the window, with its turns and what is
        driven of it made there too (plans.keep_rest): here it is only switched to, shown on the map and driven with
        directions."""
        from . import roads
        from .plans import chain_of, settle
        asked = self._rest_asked
        if asked is None or number != asked[0]:
            return
        self._rest_asked = None
        ctl = self.ctl
        win = self.window()
        say = win.toast if hasattr(win, "toast") else (lambda *_args: None)
        if not answer.get("ok"):
            say(answer.get("why") or "The streets missed could not be planned", theme.AMBER, 6)
            self.refresh()
            return
        new, rest = answer["path"], answer["full"]
        old = chain_of(self._progress)
        # The plans it is the rest of keep the Progress this page has of them: fed already, and knowing what this
        # drive did of them.
        progress = settle(answer["progress"], old + ctl.progress_kept, ctl.route, answer.get("route"))
        ctl.prefs.set("plan", str(new))
        ctl.prefs.set("show_plan", True)
        self._set_progress(progress, old)
        try:
            self._plan = ((str(new), new.stat().st_mtime), rest)     # read already: not read again
        except OSError:
            pass
        self._nav_drawn = None
        ctl.start_guidance(rest["plan"], roads.network() if any(rest["plan"].names) else None, new)
        self.map.follow(True)
        say("Directions along the streets missed: %s" % new.stem, theme.GREEN, 5)
        self.refresh()

    def _plan_layers(self, full, running):
        """The plan on the map: while directions are on, the part behind you dimmed and the way ahead bright with
        arrows, and a ring on the next turn; the plan's squares filling in as their streets are driven."""
        ctl = self.ctl
        nav = ctl.nav
        progress = self._progress       # fed by sample(), every few seconds of a drive
        if progress is not None:
            self._covered = progress.share()
        shares = progress.by_square() if progress is not None and full["squares"] else None
        key = (id(full), nav is not None and id(nav.plan), nav.seg // 8 if nav is not None else None,
               tuple(sorted((k, round(v, 2)) for k, v in shares.items())) if shares else None, theme.NAME)
        if key == self._nav_drawn:
            return
        self._nav_drawn = key
        from .plans import square_overlays
        self.map.squares = square_overlays(full["squares"], shares or {}) if full["squares"] else []
        if nav is not None:
            from .guidance import point_at
            plan = nav.plan
            cut = point_at(plan.points, plan.dist, nav.along)
            done = plan.points[:nav.seg + 1] + [cut]
            ahead = [cut] + plan.points[nav.seg + 1:]
            stops = [plan.points[i] for i in plan.stops]
            self.map.overlays = [(done, theme.FAINT, False, []), (ahead, theme.PLAN, False, stops, True)]
        else:
            self.map.overlays = [(full["points"], theme.PLAN, True, [], True)]

    # Live list
    def _set_filter(self, name):
        self.filter = name
        for n, b in self.filters.items():
            b.setChecked(n == name)
        self.refresh()

    def _open_only(self, on):
        self.proxy.open_only = bool(on)
        self.proxy.invalidateFilter()
        self._show_count()

    def _search(self, text):
        self.proxy.setFilterFixedString(text)
        self._show_count()

    def _row(self, index):
        if not index.isValid():
            return None
        source = self.proxy.mapToSource(index).row()
        return self.model.rows[source] if 0 <= source < len(self.model.rows) else None

    def _picked(self, index):
        row = self._row(index)
        window = self.window()
        if row is not None and hasattr(window, "history_index"):
            window.history_index.ensure()
            self.strip.pick(row, window.history_index)
        if row is not None and row["lat"] is not None:
            self.map.follow(False)
            self.map.hold()
            self.map.center = (row["lat"], row["lon"])
            self.map.set_markers([(row["lat"], row["lon"], theme.GOLD, row["name"])])

    def _row_menu(self, point):
        row = self._row(self.table.indexAt(point))
        if row is None:
            return
        menu = QMenu(self)
        where = menu.addAction("Show on the map", lambda: self._picked(self.table.indexAt(point)))
        where.setEnabled(row["lat"] is not None)
        menu.addAction("Foxhunt this device", lambda: self._hunt(row))
        window = self.window()
        if hasattr(window, "mark_action"):
            window.mark_action(menu, row["kind"], row["mac"], row["name"], rssi=row["rssi"], here=True)
            menu.addAction("Every time it was heard before", lambda: self._history(row))
        menu.addSeparator()
        clip = QApplication.clipboard()
        menu.addAction("Copy address", lambda: clip.setText(row["mac"]))
        if row["name"]:
            menu.addAction("Copy name", lambda: clip.setText(row["name"]))
        menu.addAction("Copy row", lambda: clip.setText("\t".join(
            self.model._text(row, c) for c in range(len(COLUMNS)))))
        menu.exec(self.table.viewport().mapToGlobal(point))

    def _mark(self, row):
        self.window().toggle_mark(row["kind"], row["mac"], row["name"], rssi=row["rssi"], here=True, quiet=True)

    def _history(self, row):
        self.window().device_history((), row["kind"], row["mac"])

    def marks_changed(self):
        """A bookmark was made, changed or removed, here or on another page."""
        self.strip.show_mark()
        self.table.viewport().update()

    def _hunt(self, row):
        win = self.window()
        if hasattr(win, "pages") and "Foxhunt" in win.pages:
            win.pages["Foxhunt"].hunt((row["kind"], row["mac"]), row["name"] or row["mac"])
            win.open_page("Foxhunt")

    def _column_menu(self, point):
        menu = QMenu(self)
        for name, _w, _p in COLUMNS:
            if name in ("Name", "Signal"):
                continue
            act = QAction(name, menu)
            act.setCheckable(True)
            act.setChecked(name not in self.user_hidden)
            act.toggled.connect(lambda on, n=name: self._column_shown(n, on))
            menu.addAction(act)
        menu.exec(self.table.horizontalHeader().mapToGlobal(point))

    def _column_shown(self, name, on):
        if on:
            self.user_hidden.discard(name)
        else:
            self.user_hidden.add(name)
        self.ctl.prefs.set("live_hidden", sorted(self.user_hidden))
        self._fit_columns()

    def _fit_columns(self):
        """Show as many columns as fit, the most useful first; the user's choice of columns always wins."""
        room = self.table.viewport().width() or self.table.width()
        wanted = sorted((c for c in COLUMNS if c[0] not in self.user_hidden), key=lambda c: -c[2])
        shown, used = set(), 0
        for name, width, _p in wanted:
            need = 160 if name == "Name" else width
            if used + need <= room or name in ("Name", "Signal"):
                shown.add(name)
                used += need
        for name, _w, _p in COLUMNS:
            self.table.setColumnHidden(COL[name], name not in shown)

    def eventFilter(self, watched, event):
        if watched is self.map and event.type() == QEvent.Type.Resize and hasattr(self, "b_focus"):
            self._fit_tools()
        if hasattr(self, "table") and watched is self.table.viewport() and event.type() == QEvent.Type.Resize:
            self._fit_columns()
            self._place_empty()
        return super().eventFilter(watched, event)

    def _fit_tools(self):
        """The map buttons on one line when they fit beside the full-screen button, else Plan and Wars go on a
        second line, so no button ever cuts its own name."""
        moved = (self.b_plan, self.b_wars, self.b_pin)
        buttons = (self.b_follow, self.b_heat, self.b_route, self.b_points) + moved
        need = sum(b.sizeHint().width() for b in buttons) + 5 * len(buttons) + self.b_focus.sizeHint().width() + 30
        down = need > self.map.width()
        self.b_save.setVisible(self.map.width() >= 420)     # narrower, the bottom row is full: Settings has it too
        if down == (self.tools_more.indexOf(self.b_wars) >= 0):
            return
        for i, b in enumerate(moved):
            (self.tools_row if down else self.tools_more).removeWidget(b)
            if down:
                self.tools_more.insertWidget(i, b)
            else:
                self.tools_row.insertWidget(self.tools_row.indexOf(self.b_points) + 1 + i, b)

    def _place_empty(self):
        vp = self.table.viewport()
        self.empty.setGeometry(24, 8, max(50, vp.width() - 48), max(30, vp.height() - 16))

    def _show_count(self):
        shown, total = self.proxy.rowCount(), self.model.rowCount()
        self.count.setText(("%s shown" % "{:,}".format(shown)) if shown == total else
                           "%s of %s" % ("{:,}".format(shown), "{:,}".format(total)))
        if shown:
            self.empty.hide()
            return
        if total:
            text = "Nothing here matches the filter."
        elif not self.ctl.wardriving:
            text = "Press Start wardrive (F5) to begin.\nNetworks and devices appear here as they are heard."
        elif self.ctl.drive is not None and self.ctl.drive.waiting:
            text = "Waiting for a GPS fix.\nNothing is counted or logged until your position is known."
        else:
            text = "Listening…"
        self.empty.setText(text)
        self._place_empty()
        self.empty.show()

    # Once a second
    def _milestones(self, wifi):
        """A short cheer when the drive passes 100, 250, 500, 1,000… Wi-Fi networks."""
        if wifi < self._last_wifi:
            self._milestone = 0
        self._last_wifi = wifi
        passed = [m for m in MILESTONES if m <= wifi]
        if passed and passed[-1] > self._milestone:
            self._milestone = passed[-1]
            win = self.window()
            if hasattr(win, "toast"):
                win.toast("{:,} Wi-Fi networks on this drive".format(passed[-1]), theme.GREEN, 4)

    def sample(self, st=None):
        """Count finds for the per-minute line, and what is driven of the plan. Runs every second, on any page."""
        running = self.ctl.wardriving
        if running and not self._was_running:
            self.rate.reset()
            self._milestone, self._last_wifi = 0, 0
        self._was_running = running
        if running:
            st = st if st is not None else self.ctl.status()
            self.rate.add(st.get("total", 0))
            self._milestones(st.get("wifi", 0))
        self._feed_progress(running)

    def distance(self):
        """Metres driven on this drive. The route only grows (its last point may gain finds, never move), so
        only the new part is added each second instead of the whole drive again."""
        route = self.ctl.route
        held = getattr(self, "_distance", None)
        if held is None or held[0] is not route or held[1] > len(route) or \
                (held[1] and route[held[1] - 1][:2] != held[3]):
            held = (route, 0, 0.0, None)
        _, done, metres, _ = held
        for a, b in zip(route[max(0, done - 1):], route[max(1, done):]):
            metres += distance_m(a[:2], b[:2])
        self._distance = (route, len(route), metres, route[-1][:2] if route else None)
        return metres

    def refresh(self):
        ctl = self.ctl
        ctl.tick()
        on = bool(ctl.prefs.get("wars_layer"))
        if on != self.map.show_wars:            # turned on or off on the Plan page
            self.map.show_wars = on
            self.b_wars.setChecked(on)
            self._wars_changed()
        self._wars_poll()
        self.map.by_altitude = bool(ctl.prefs.get("sky_by_altitude", False))    # set on the Stick tab
        st = ctl.status()
        running = ctl.wardriving
        self.sample(st)
        if hasattr(self, "b_start"):
            self.b_discard.setVisible(running and self.window() is not None and
                                      getattr(self.window(), "stack", None) is not None and
                                      self.window().stack.currentWidget() is self)
            self.b_start.setText("Stop wardrive" if running else "Start wardrive")
            look = "danger" if running else "primary"
            if self.b_start.objectName() != look:
                # Restyling a button costs a style sheet pass: only when it changes, not every second.
                self.b_start.setObjectName(look)
                self.b_start.style().unpolish(self.b_start)
                self.b_start.style().polish(self.b_start)
        miles = units.imperial(ctl.cfg, ctl.prefs)
        bands = st.get("bands") or {}
        total = st.get("total", 0)
        self.s_wifi.set(st.get("wifi", 0), bands, "{:,} rows".format(st.get("rows", 0)))
        self.s_ble.set(st.get("ble", 0), "{:,} sightings".format(st.get("sightings", 0)))
        per_min = self.rate.per_minute() if running else 0
        self.s_rate.set(per_min, ("best %d" % self.rate.peak) if self.rate.peak else "{:,} found".format(total))
        self.s_rate.spark.set_values(self.rate.history())
        security = st.get("security") or {}
        open_count = security.get("OPEN", 0) + security.get("WEP", 0)
        wifi = st.get("wifi", 0)
        self.s_open.set(open_count, ("%d%% of Wi-Fi" % round(100.0 * open_count / wifi)) if wifi else "No password")
        watch = st.get("watch") or {}
        alerts = watch.get("alerts", 0)
        self.s_alerts.set(alerts, "Drive Alerts on" if ctl.cfg.get("drive_alerts", True) else "Drive Alerts off")
        self.s_alerts.set_color(theme.RED if alerts else theme.MUTED)
        fix = st.get("gps") or {}
        dist = units.distance(self.distance(), miles)
        speed = units.speed(fix.get("speed"), miles) if fix.get("valid") and running else None
        self.s_time.set(fmt_time(st.get("elapsed", 0)), dist + ("  ·  " + speed if speed else ""))

        self._watch_fix(fix, running)
        self._recording_state(st, running)
        if fix.get("valid"):
            self.gps_chip.hide()
            self.map.set_position(fix["latitude"], fix["longitude"], ctl.heading())
        elif running and st.get("storage_paused"):
            self.gps_chip.set("No GPS fix · storage paused", "bad")
            self.gps_chip.setToolTip("Wi-Fi and Bluetooth observation recording is paused until earlier data can be saved.")
            self.gps_chip.show()
        elif running and st.get("log_without_fix", "off") != "off":
            self.gps_chip.set("No GPS fix · recording locally", "warn")
            self.gps_chip.setToolTip("Wi-Fi and Bluetooth are saved without positions. Local records never upload. "
                                     "Positioned recording starts when GPS has a usable fix.")
            self.gps_chip.show()
        elif running and self._nofix_since is not None and self._clock() - self._nofix_since >= NOFIX_WARN:
            self.gps_chip.set("No GPS fix · not logging", "bad")
            self.gps_chip.setToolTip("Wi-Fi and Bluetooth are heard but not written to the log until the GPS has "
                                     "a position. The Hardware page says why the GPS is not reading.")
            self.gps_chip.show()
        elif running and st.get("waiting_for_fix"):
            self.gps_chip.set("Waiting for GPS fix", "warn")
            self.gps_chip.setToolTip("Nothing is counted or logged until your position is known")
            self.gps_chip.show()
        else:
            self.gps_chip.set("No GPS", "bad" if running else "")
            self.gps_chip.show()
        if running:
            self._lanes_radios(st)
        self._show_lanes(running)
        self._radio_line(st, running)
        self._feeds(st, running, miles)
        self._follow_pill()
        self._hud(st, fix, miles)
        self.map.set_route(ctl.route_heat())
        shown = bool(ctl.prefs.get("show_plan"))
        if self.b_plan.isChecked() != shown:
            self.b_plan.blockSignals(True)
            self.b_plan.setChecked(shown)
            self.b_plan.blockSignals(False)
        self._guidance(shown, running)
        self.map.set_heat(ctl.heat)
        if ctl.points is not self._points_from:
            self._points_from = ctl.points
            colors = {}
            for _lat, _lon, kind, band in ctl.points:
                if (kind, band) not in colors:
                    colors[(kind, band)] = QColor(theme.device_color(kind, band))
            self.map.set_points([(lat, lon, colors[(kind, band)], 6.0 if kind == WIFI else 3.5)
                                 for lat, lon, kind, band in sorted(ctl.points, key=lambda p: p[2] == WIFI)])

        if not self.live_box.isHidden():
            self._fill_live()

    def _fill_live(self):
        """The live list, filled and sorted again. Not while the full-screen map hides it: sorting a few hundred rows
        that nobody sees took a fortieth of every second away from the map. It is filled the moment it comes back."""
        ctl = self.ctl
        samples = self.rate.samples
        self.model.mark_new = ctl.wardriving and len(samples) > 1 and samples[-1][0] - samples[0][0] > 30
        # Keep the chosen row chosen while the list refreshes underneath it.
        picked = self._row(self.table.currentIndex())
        self.model.set_rows(ctl.live(KINDS[self.filter]))
        if picked is not None:
            for i, row in enumerate(self.model.rows):
                if row["mac"] == picked["mac"] and row["kind"] == picked["kind"]:
                    index = self.proxy.mapFromSource(self.model.index(i, COL["Name"]))
                    if index.isValid():
                        self.table.selectionModel().setCurrentIndex(
                            index, self.table.selectionModel().SelectionFlag.ClearAndSelect |
                            self.table.selectionModel().SelectionFlag.Rows)
                    break
        self._show_count()
