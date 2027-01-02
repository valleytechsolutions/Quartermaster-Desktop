"""Indexed local device history; files and database queries stay off Qt's thread."""
from pathlib import Path
import gzip
import json
import os
import threading
import time

from PySide6.QtCore import QAbstractTableModel, QDateTime, QEvent, QModelIndex, QRectF, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QKeySequence, QPainter, QPen, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QBoxLayout, QCheckBox, QComboBox, QCompleter, QDateTimeEdit, QDialog,
                               QDoubleSpinBox, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLineEdit,
                               QPlainTextEdit, QProgressBar, QSizePolicy, QSpinBox, QSplitter, QTableView, QVBoxLayout, QWidget)
from . import theme
from .moments import log_name
from .tilemap import TileMap
from .widgets import Page, WorkerInbox, button, label

PAGE_SIZE = 200
TRAIL_LIMIT = 1000
KINDS = {"WIFI": "Wi-Fi", "BLE": "Bluetooth LE", "BT": "Bluetooth classic"}
TYPE_OPTIONS = (("All types", "all"), ("Phones", "phone"), ("Headphones / earbuds", "headphones"),
                ("AirPods", "airpods"), ("Beats", "beats"), ("Tablets", "tablet"),
                ("Computers", "computer"), ("Watches", "watch"), ("Speakers", "speaker"),
                ("Trackers", "tracker"), ("Unknown", "unknown"), ("Conflicting hints", "conflicting"))
TYPE_HELP = "Estimates from recorded Bluetooth names across the archive, not verified hardware or ownership. Headphones includes AirPods and Beats headphones; Beats also includes known Beats speakers."
WIFI_TYPE_HELP = "Wi-Fi SSIDs do not identify physical hardware type. All Wi-Fi history remains available without a type filter."
IDENTITY_NOTE = "An address match is recorded evidence, not proof of one physical device or its owner."
MAP_NOTE = "Reception locations · local map tiles · not measured transmitter positions"
SEARCH_SCOPE_HELP = ("Names are matched across all indexed logs for the same protocol and address. "
                     "Log, time and place limits still require that identity to have been observed there. "
                     "Matching names do not combine different addresses. Selected history always spans the complete archive.")


def type_label(row):
    return row.get("device_type_label") or ("Not estimated for Wi-Fi" if row.get("kind") == "WIFI" else "Unknown type")


def type_evidence(row):
    return row.get("device_type_evidence") or (WIFI_TYPE_HELP if row.get("kind") == "WIFI" else
                                              "No reliable device-type hint is available in the indexed Bluetooth names.")


def plain(text="", role="muted", size=9, bold=False):
    widget = label(text, role, size, QFont.Weight.Bold if bold else QFont.Weight.Normal, wrap=True)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    return widget


def when(value):
    if value is None:
        return "Time not recorded"
    try:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(float(value)))
    except (ValueError, OverflowError, OSError):
        return "Time not recorded"


def record_time(row):
    text = when(row.get("epoch"))
    if row.get("record_type") == "summary":
        text += (" – " + when(row["end_epoch"]) if row.get("end_epoch") is not None else "") + " (range)"
    return text


def record_details(row):
    values = [("Protocol", KINDS.get(row.get("kind"), row.get("kind"))),
              ("Observed address", row.get("address")), ("Recorded name", row.get("name")),
              ("Time (local)", record_time(row)), ("Evidence", row.get("record_type")),
              ("Signal (dBm)", row.get("rssi")), ("Channel", row.get("channel")),
              ("Frequency (MHz)", row.get("frequency")), ("Security", row.get("auth")),
              ("Vendor", row.get("vendor")), ("Receiver latitude", row.get("lat")),
              ("Receiver longitude", row.get("lon")), ("Reported sightings", row.get("reported_count")),
              ("Source", row.get("source")), ("Source record", row.get("line")),
              ("Source state", row.get("source_status")), ("Source copies", row.get("source_count"))]
    text = "\n".join("%s: %s" % (name, value if value is not None and value != "" else "Not recorded")
                     for name, value in values)
    if row.get("details"):
        text += "\n\nAdditional recorded fields\n" + json.dumps(row["details"], ensure_ascii=False, indent=2, default=str)
    if row.get("provenance"):
        text += "\n\nSource references\n" + json.dumps(row["provenance"], ensure_ascii=False, indent=2, default=str)
    return text


def verified_source(store, row, cancel=None):
    """Verify provenance, and return one bounded JSONL source line when Logs cannot render that format."""
    path = row["source"]
    result = store.verify_source(path, cancel=cancel)
    if not result.get("ready") or not path.lower().endswith((".jsonl", ".jsonl.gz")):
        return result
    opener = gzip.open if path.lower().endswith(".gz") else open
    wanted = int(row.get("line") or 0)
    with opener(path, "rt", encoding="utf-8-sig", errors="replace", newline="") as stream:
        number = 1
        while number <= wanted:
            if cancel is not None and cancel.is_set():
                return {"ready": False, "error": "Canceled"}
            part = stream.readline(65537)
            if not part:
                break
            if number == wanted:
                result["source_text"] = part[:65536]
                if len(part) > 65536:
                    result["source_text"] += "\n[Source preview limited to 64 KiB]"
                return result
            while part and not part.endswith("\n"):
                if cancel is not None and cancel.is_set():
                    return {"ready": False, "error": "Canceled"}
                part = stream.readline(65537)
            number += 1
    return {"ready": False, "error": "The referenced source line is unavailable. Update the index."}


class HistoryRows(QAbstractTableModel):
    """Only one bounded database result page, never all archive observations."""
    def __init__(self, columns, parent=None):
        super().__init__(parent)
        self.columns, self.rows = columns, []
        self.marks = None       # the bookmarks (signalmarks.py), to put a star before a signal's name

    def replace(self, rows):
        self.beginResetModel()
        self.rows = list(rows[:PAGE_SIZE])
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.columns)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.columns[section][0]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or index.row() >= len(self.rows):
            return None
        row = self.rows[index.row()]
        if role == Qt.ItemDataRole.ToolTipRole and self.columns[index.column()][0] == "Recorded name / identity":
            return signal_label(row) + "\nThe recorded name may come from another indexed log.\n" + SEARCH_SCOPE_HELP
        if role == Qt.ItemDataRole.ToolTipRole and self.columns[index.column()][0] == "Likely device":
            return type_label(row) + "\n" + type_evidence(row) + "\nAn estimate, not verified hardware identity."
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            value = self.columns[index.column()][1](row)
            if index.column() == 0 and self.marks is not None and (row.get("kind"), row.get("address")) in self.marks:
                value = "★ " + str(value)
            return str(value) if value is not None else "—"
        if role == Qt.ItemDataRole.ForegroundRole and row.get("source_present") is False:
            return QColor(theme.MUTED)
        return None


def signal_label(row):
    # Keep the exact identity visible beside every recorded name; names are
    # not unique and must never become a grouping or selection key.
    name = " ".join(str(row.get("name") or "Unnamed").split())
    return "%s\n%s · %s" % (name, row.get("kind", ""), row.get("address", ""))


DEVICE_COLUMNS = (
    ("Recorded name / identity", signal_label),
    ("Logs", lambda r: format(r.get("sources", 0), ",")),
    ("Observations", lambda r: format(r.get("observations", 0), ",")),
    ("Likely device", type_label),
    ("Last recorded", lambda r: when(r.get("last"))))
CONTEXT_COLUMNS = (DEVICE_COLUMNS[0],
    ("Prior", lambda r: "{:,} logs\n{:,} records".format(r.get("earlier_other_sources", 0), r.get("earlier_other_records", 0))),
    ("Here", lambda r: "{:,} records".format(r.get("context_records", 0))),
    DEVICE_COLUMNS[3])
RECORD_COLUMNS = (
    ("Recorded time (local)", record_time),
    ("Record", lambda r: "Summary (%s reported)" % format(r.get("reported_count") or 0, ",")
     if r.get("record_type") == "summary" else "Summary sample" if r.get("record_type") == "summary_point" else "Observation"),
    ("Source log", lambda r: Path(r.get("source", "")).name +
     (" (missing)" if r.get("source_present") is False else "")),
    ("Signal", lambda r: "%s dBm" % r["rssi"] if r.get("rssi") is not None else "—"),
    ("Latitude", lambda r: "%.6f" % r["lat"] if r.get("lat") is not None else "—"),
    ("Longitude", lambda r: "%.6f" % r["lon"] if r.get("lon") is not None else "—"))


def day(value):
    try:
        return time.strftime("%a %d %b %Y", time.localtime(float(value)))
    except (TypeError, ValueError, OverflowError, OSError):
        return "Day not recorded"


def hours(row):
    """'18:02 – 18:11', with the end's day when the visit went past midnight."""
    try:
        first = time.localtime(float(row["first"]))
        last = time.localtime(float(row["last"] if row.get("last") is not None else row["first"]))
    except (TypeError, ValueError, OverflowError, OSError):
        return "Time not recorded"
    start, end = time.strftime("%H:%M", first), time.strftime("%H:%M", last)
    if first[:3] != last[:3]:
        end = time.strftime("%a %d %b ", last) + end
    return start if start == end else start + " – " + end


def lasted(row):
    if row.get("first") is None:
        return "—"
    seconds = (row["last"] if row.get("last") is not None else row["first"]) - row["first"]
    if seconds < 60:
        return "Under 1 min"
    minutes = int(seconds // 60)
    return "%d min" % minutes if minutes < 60 else "%d h %02d min" % divmod(minutes, 60)


def place(row):
    return "%.5f, %.5f" % (row["lat"], row["lon"]) if row.get("lat") is not None and row.get("lon") is not None else "No GPS"


VISIT_COLUMNS = (
    ("Day", lambda r: day(r.get("first"))),
    ("Time (local)", hours),
    ("For", lasted),
    ("Where you were", place),
    ("Best", lambda r: "%d dBm" % r["rssi"] if r.get("rssi") is not None else "—"),
    ("Records", lambda r: format(r.get("observations") or 0, ",") + (" (summary)" if r.get("record_type") == "summary" else "")),
    ("From log", lambda r: log_name(r["source"]) + (" + %d more" % (r["sources"] - 1) if (r.get("sources") or 1) > 1 else "")
     if r.get("source") else "—"))
VISIT_WIDTHS = (124, 108, 84, 150, 76, 84, 200)


def visit_rows(result):
    """The separate occasions a signal was heard, newest first, from a history() answer.

    A log that kept only a summary of a signal has a time range and a count, but no single observations to group.
    Such ranges are listed when there is nothing better, and say so."""
    if result.get("visits"):
        return [dict(v, epoch=v["first"], record_type="observation") for v in result["visits"]]
    return [dict(r, first=r["epoch"], last=r.get("end_epoch"), observations=r.get("reported_count"))
            for r in result.get("rows", []) if r.get("record_type") == "summary" and r.get("epoch") is not None]


class VisitRows(HistoryRows):
    """The visits of one signal: the database hands out at most VISIT_LIMIT (500) of them."""

    def __init__(self, parent=None):
        super().__init__(VISIT_COLUMNS, parent)

    def replace(self, rows):
        self.beginResetModel()
        self.rows = list(rows)
        self.endResetModel()

    def at(self, first, last):
        """The row of the visit a time range falls in, or -1."""
        if first is None:
            return -1
        last = first if last is None else last
        return next((i for i, r in enumerate(self.rows) if r["first"] <= last and
                     first <= (r["last"] if r.get("last") is not None else r["first"])), -1)


def visit_table(model):
    view = table(model)
    for column, width in enumerate(VISIT_WIDTHS):
        view.setColumnWidth(column, width)
    view.horizontalHeader().setStretchLastSection(True)
    return view


def table(model):
    view = QTableView()
    view.setModel(model)
    view.setMinimumSize(0, 100)
    view.setAlternatingRowColors(True)
    view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    view.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    view.setShowGrid(False)
    view.verticalHeader().hide()
    view.verticalHeader().setDefaultSectionSize(30)
    view.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    view.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
    view.setStyleSheet("QTableView::item { padding-left: 8px; padding-right: 8px; }")
    return view


class EncounterTimeline(QWidget):
    picked = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.visits, self._hits = [], []
        self.setMinimumHeight(64)
        self.setMaximumHeight(76)
        self.setMouseTracking(True)

    def set_visits(self, visits):
        self.visits = [v for v in visits[:500] if v.get("first") is not None]
        self._hits = []
        self.setToolTip("")
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QColor(theme.MUTED))
        painter.setFont(theme.ui_font(8))
        self._hits = []
        if not self.visits:
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No recorded times for a timeline")
            return
        first = min(v["first"] for v in self.visits)
        last = max(v.get("last") or v["first"] for v in self.visits)
        span, width = max(1, last - first), max(1, self.width() - 20)
        painter.drawText(10, 14, when(first))
        text = when(last)
        painter.drawText(max(10, self.width() - painter.fontMetrics().horizontalAdvance(text) - 10), 62, text)
        painter.setPen(QPen(QColor(theme.LINE), 1))
        painter.drawLine(10, 35, self.width() - 10, 35)
        for visit in self.visits:
            start = 10 + width * (visit["first"] - first) / span
            end = 10 + width * ((visit.get("last") or visit["first"]) - first) / span
            rect = QRectF(start - 2, 24, max(4, end - start), 22)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(theme.GOLD))
            painter.drawRoundedRect(rect, 2, 2)
            self._hits.append((rect.adjusted(-3, -4, 3, 4), visit))

    def mouseMoveEvent(self, event):
        visit = next((v for rect, v in reversed(self._hits) if rect.contains(event.position())), None)
        self.setToolTip("%s – %s\n%s observations" % (when(visit["first"]), when(visit.get("last")),
                                                     format(visit.get("observations", 0), ",")) if visit else "")
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            visit = next((v for rect, v in reversed(self._hits) if rect.contains(event.position())), None)
            if visit:
                self.picked.emit(visit)
        super().mouseReleaseEvent(event)


class HistoryMap(TileMap):
    picked = Signal(object)

    def __init__(self):
        super().__init__(online=False)
        self.records = []
        self.following = False
        self.setMinimumHeight(140)
        self.clicked.connect(self._pick)

    def show_records(self, records, fit=True):
        self.records = [r for r in records[:1000] if r.get("lat") is not None and r.get("lon") is not None]
        self.points = [(r["lat"], r["lon"], theme.GOLD, 4) for r in self.records]
        self.markers = []
        if fit:
            # TileMap's ordinary 60px margin can consume the entire short
            # viewport; leave positive fitting space for a compact trail.
            margin = max(8, min(40, min(self.width(), self.height()) // 6))
            self.fit([(r["lat"], r["lon"]) for r in self.records], margin=margin, max_zoom=17)
        self.update()

    def select(self, row, center=True):
        self.markers = []
        if row and row.get("lat") is not None and row.get("lon") is not None:
            self.markers = [(row["lat"], row["lon"], theme.GOLD, record_time(row))]
            if center:
                self.center = row["lat"], row["lon"]
        self.update()

    def _pick(self, lat, lon):
        at = self.to_screen(lat, lon)
        nearby = [(abs(self.to_screen(r["lat"], r["lon"]).x() - at.x()) +
                   abs(self.to_screen(r["lat"], r["lon"]).y() - at.y()), r) for r in self.records]
        if nearby:
            distance, row = min(nearby, key=lambda pair: pair[0])
            if distance < 24:
                self.picked.emit(row)


class DeviceHistoryPage(Page):
    title = "Device History"

    def __init__(self, ctl, parent=None, store=None):
        super().__init__(ctl, parent)
        if store is None:
            from .devicehistory import DeviceHistory
            store = DeviceHistory(ctl.root)
        self.store = store
        self._closed = self._started = self._syncing = False
        self._drive_state = getattr(getattr(ctl, "drive", None), "state", None)
        self._recording_revision = getattr(ctl, "recording_revision", 0)
        self._native_dirty = False
        self._native_revision = self._sync_native_revision = 0
        self._sync_paths = None
        self._pending_context_paths = set()
        self._released = self._resync = False
        self._selected = self._record = None
        self._showing_devices = False
        self._wanted_record_id = self._verify_target = None
        self._auto_record = False
        self._extra_paths = set()
        self._known_sources = set()
        self._context_source = self._pending_identity = None
        self._anchor = self._selected_context = None
        self._trail_source = None
        self._import_revision = getattr(ctl, "import_revision", 0)
        self._sync_import_revision = self._import_revision
        self._device_offset = self._record_offset = 0
        self._device_total = self._record_total = 0
        self._types_pending = False
        self._type_detail = None
        self._sequence = {name: 0 for name in ("devices", "history", "sources", "record", "verify", "trail", "visit")}
        self._busy = dict.fromkeys(self._sequence, False)
        self._pending = dict.fromkeys(self._sequence)
        self._cancel = {name: threading.Event() for name in (*self._sequence, "sync")}
        self._sync_progress = {}
        self._inbox = WorkerInbox(self, self._received)
        cancel = self._cancel
        self.destroyed.connect(lambda: [event.set() for event in cancel.values()])
        self._build()

    def _build(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 4, 16, 12)
        outer.setSpacing(8)
        # Two ways in: a device whose places you want, or a time and place whose devices you want.
        self.tab_row = QFrame()
        self.tab_row.setObjectName("tabRow")
        tabs = QHBoxLayout(self.tab_row)
        tabs.setContentsMargins(0, 0, 0, 0)
        tabs.setSpacing(20)
        self.b_find = button("Find a device", "tab", lambda: self.show_moment_tab(False), checkable=True)
        self.b_find.setToolTip("Look up a name or address, and see every time and place it was recorded")
        self.b_moment = button("Time and place", "tab", lambda: self.show_moment_tab(True), checkable=True)
        self.b_moment.setToolTip("Pick a time, a place or both, and see every device recorded then and there")
        self.b_find.setChecked(True)
        tabs.addWidget(self.b_find)
        tabs.addWidget(self.b_moment)
        tabs.addStretch(1)
        self.tabs_line = tabs
        outer.addWidget(self.tab_row)
        self.find_panel = QWidget()
        outer.addWidget(self.find_panel, 1)
        self.moment = None                  # momentpane.MomentPane, built the first time it is asked for
        layout = QVBoxLayout(self.find_panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.intro = plain("Search Bluetooth or Wi-Fi across your saved and imported logs. Choose a log and a point on its trail to find signals recorded there, then explore their earlier sightings.")
        layout.addWidget(self.intro)
        self.filter_grid = QGridLayout()
        self.filter_grid.setSpacing(8)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Name, model or address — e.g. AirPods, Pixel, AA:BB:CC…")
        self.search.setAccessibleName("Search local signals by recorded name, model or address")
        self.search.setToolTip("Search recorded names or addresses, including historical names. Model names only match when present in a log. " +
                               SEARCH_SCOPE_HELP + " Ctrl+F focuses this field; Enter searches immediately.")
        self.search.setAccessibleDescription(SEARCH_SCOPE_HELP)
        self.search.setClearButtonEnabled(True)
        self.search.setMaxLength(256)
        self.search.setMinimumWidth(80)
        self.search_box = QWidget()
        search_row = QHBoxLayout(self.search_box)
        search_row.setContentsMargins(0, 0, 0, 0)
        self.search_label = plain("Search", role=None)
        self.search_label.setBuddy(self.search)
        self.b_search = button("Search", "primary", self.search_now)
        search_row.addWidget(self.search_label)
        search_row.addWidget(self.search, 1)
        search_row.addWidget(self.b_search)
        self.search_shortcut = QShortcut(QKeySequence.StandardKey.Find, self)
        self.search_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.search_shortcut.activated.connect(self.focus_search)
        self.source = QComboBox()
        self.source.setMinimumWidth(80)
        self.source.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.source.setEditable(True)
        self.source.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.source.setMaxVisibleItems(12)
        self.source.completer().setFilterMode(Qt.MatchFlag.MatchContains)
        self.source.completer().setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.source.completer().setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self.source.lineEdit().editingFinished.connect(self._restore_source_label)
        self.source.addItem("All indexed logs", "")
        self.source.setAccessibleName("Search and select an indexed log")
        self.source.setToolTip("Type part of a log filename and select a match to find identities observed in that log. " + SEARCH_SCOPE_HELP)
        self.protocol = QComboBox()
        for text, kind in (("All signals", ""), ("Wi-Fi", "WIFI"), ("Bluetooth", "bluetooth"),
                           ("Bluetooth LE", "BLE"), ("Bluetooth classic", "BT")):
            self.protocol.addItem(text, kind)
        self.protocol.setCurrentIndex(self.protocol.findData("bluetooth"))
        self.protocol.setToolTip("Bluetooth includes LE and classic. Choose Wi-Fi or All signals to search those records.")
        self.b_filters = button("More filters", None, self._toggle_filters, checkable=True)
        self.source_box = QWidget()
        source_row = QHBoxLayout(self.source_box)
        source_row.setContentsMargins(0, 0, 0, 0)
        self.source_label = plain("Log", role=None)
        self.source_label.setBuddy(self.source)
        self.b_all_logs = button("All logs", None, self.all_logs)
        self.b_all_logs.setToolTip("Search all indexed logs and clear point, time and place limits. Keep the search text, protocol and likely-device filter; selected history remains complete.")
        source_row.addWidget(self.source_label)
        source_row.addWidget(self.source, 1)
        source_row.addWidget(self.b_all_logs)
        for index, field in enumerate((self.search_box, self.source_box, self.protocol, self.b_filters)):
            self.filter_grid.addWidget(field, 0, index)
        self.filter_grid.setColumnStretch(0, 3)
        self.filter_grid.setColumnStretch(1, 2)
        layout.addLayout(self.filter_grid)
        self.type_filters = QWidget()
        type_row = self.type_row = QHBoxLayout(self.type_filters)
        type_row.setContentsMargins(0, 0, 0, 0)
        self.type_label = plain("Likely device", role=None)
        self.type_label.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
        self.device_type = QComboBox()
        self.device_type.setAccessibleName("Likely device")
        self.device_type.setMinimumWidth(100)
        self.device_type.setMaximumWidth(220)
        self.device_type.setMinimumContentsLength(12)
        self.device_type.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        for text, key in TYPE_OPTIONS:
            self.device_type.addItem(text, key)
        self.type_label.setBuddy(self.device_type)
        self.type_note = plain("Bluetooth name estimates · not verified hardware", size=8.5)
        type_row.addWidget(self.type_label)
        type_row.addWidget(self.device_type, 1)
        type_row.addWidget(self.type_note, 2)
        type_row.addStretch()
        layout.addWidget(self.type_filters)
        self._update_type_filter()
        self._build_filters(layout)
        self.status = plain("The local history index has not been opened yet.")
        self.index_status = QWidget()
        status_row = QHBoxLayout(self.index_status)
        status_row.setContentsMargins(0, 0, 0, 0)
        status_row.addWidget(self.status, 1)
        self.b_import = button("Import logs…", None, self.import_logs)
        status_row.addWidget(self.b_import)
        self.find_lines = layout
        layout.addWidget(self.index_status)
        self.progress = QProgressBar()
        self.progress.setMaximumHeight(5)
        self.progress.setTextVisible(False)
        self.progress.hide()
        layout.addWidget(self.progress)
        self.b_index = button("Update index", "primary", self.update_index)
        self.b_cancel = button("Cancel indexing", None, self.cancel_index)
        self.b_cancel.setEnabled(False)
        self._build_body(layout)
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(220)
        self._search_timer.timeout.connect(self._filters_changed)
        self.search.textChanged.connect(self._search_edited)
        self.search.returnPressed.connect(self.search_now)
        self.source.currentIndexChanged.connect(self._source_changed)
        self.protocol.currentIndexChanged.connect(self._protocol_changed)
        self.device_type.currentIndexChanged.connect(self._filters_changed)
        for field in (self.time_enabled, self.place_enabled):
            field.toggled.connect(self._filters_changed)
        for field in (self.since, self.until):
            field.dateTimeChanged.connect(lambda _: self._search_timer.start())
        for field in (self.latitude, self.longitude, self.radius):
            field.valueChanged.connect(lambda _: self._search_timer.start())
        for field in (self.trail_radius, self.trail_window):
            field.valueChanged.connect(self._trail_scope_changed)
        self._progress_timer = QTimer(self)
        self._progress_timer.setInterval(200)
        self._progress_timer.timeout.connect(self._show_progress)
        self._idle = QTimer(self)
        self._idle.setSingleShot(True)
        self._idle.setInterval(30000)
        self._idle.timeout.connect(self._release_hidden)
        self._set_paging()

    def _build_filters(self, layout):
        self.advanced = QFrame()
        self.advanced.setObjectName("card")
        advanced = QGridLayout(self.advanced)
        self.advanced_grid = advanced
        self.time_enabled = QCheckBox("Local time")
        self.since = QDateTimeEdit(QDateTime.currentDateTime().addDays(-30))
        self.until = QDateTimeEdit(QDateTime.currentDateTime())
        for field in (self.since, self.until):
            field.setCalendarPopup(True)
            field.setDisplayFormat("yyyy-MM-dd HH:mm")
            field.setMinimumWidth(100)
            field.setToolTip("Local time on this computer; converted to an exact timestamp for the query.")
        advanced.addWidget(self.time_enabled, 0, 0)
        advanced.addWidget(self.since, 0, 1)
        self.to_label = plain("to")
        self.radius_label = plain("Radius")
        self.radius_label.hide()
        advanced.addWidget(self.to_label, 0, 2)
        advanced.addWidget(self.until, 0, 3)
        self.place_enabled = QCheckBox("Near coordinates")
        self.latitude, self.longitude, self.radius = QDoubleSpinBox(), QDoubleSpinBox(), QDoubleSpinBox()
        for field, low, high, decimals in ((self.latitude, -90, 90, 5), (self.longitude, -180, 180, 5),
                                         (self.radius, .05, 10000, 2)):
            field.setRange(low, high)
            field.setDecimals(decimals)
            field.setMinimumWidth(60)
        self.latitude.setPrefix("Lat ")
        self.longitude.setPrefix("Lon ")
        self.radius.setSuffix(" km")
        self.radius.setValue(1)
        advanced.addWidget(self.place_enabled, 1, 0)
        advanced.addWidget(self.latitude, 1, 1)
        advanced.addWidget(self.longitude, 1, 2)
        advanced.addWidget(self.radius, 1, 3)
        self.b_area = button("Use visible map area", None, self.use_map_area)
        self.b_clear = button("Clear filters", None, self.clear_filters)
        advanced.addWidget(self.b_area, 2, 0, 1, 2)
        advanced.addWidget(self.b_clear, 2, 2, 1, 2)
        self.area = None
        self.advanced.hide()
        layout.addWidget(self.advanced)

    def _build_body(self, layout):
        self.body = QSplitter(Qt.Orientation.Horizontal)
        self.body.setChildrenCollapsible(False)
        self.list_panel = QWidget()
        left = QVBoxLayout(self.list_panel)
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(6)
        heading = QHBoxLayout()
        heading.addWidget(plain("LOCAL SIGNALS", "section"), 1)
        self.b_trail = button("Browse log trail", None, self._toggle_trail, checkable=True)
        self.b_trail.setEnabled(False)
        self.b_trail.setToolTip("Choose one indexed log above to explore its recorded locations and times.")
        heading.addWidget(self.b_trail)
        left.addLayout(heading)
        self._build_trail(left)
        self.scope_note = plain("Search results span all indexed logs. Select a signal for its complete history.", size=8.5)
        scope_row = self.scope_row = QHBoxLayout()
        scope_row.addWidget(self.scope_note, 1)
        scope_row.addWidget(self.b_clear_scope)
        left.addLayout(scope_row)
        self.device_model = HistoryRows(DEVICE_COLUMNS, self)
        self.device_model.marks = getattr(self.ctl, "marks", None)
        self.devices = table(self.device_model)
        self.devices.setWordWrap(False)
        self.devices.verticalHeader().setDefaultSectionSize(48)
        self.devices.viewport().installEventFilter(self)
        self.devices.selectionModel().currentRowChanged.connect(self._device_picked)
        self.devices.clicked.connect(self._reopen_device)
        self.devices.activated.connect(self._reopen_device)
        left.addWidget(self.devices, 1)
        self.device_empty = plain("Choose Update index to include your local wardrive logs.", size=10)
        left.addWidget(self.device_empty)
        self.device_paging = QWidget()
        row = QHBoxLayout(self.device_paging)
        row.setContentsMargins(0, 0, 0, 0)
        self.b_previous = button("Previous", None, lambda: self._page_devices(-1))
        self.b_next = button("Next", None, lambda: self._page_devices(1))
        self.device_count = plain(size=8.5)
        row.addWidget(self.b_previous)
        row.addWidget(self.device_count, 1)
        row.addWidget(self.b_next)
        left.addWidget(self.device_paging)
        self.body.addWidget(self.list_panel)

        self.detail_panel = QWidget()
        detail = QVBoxLayout(self.detail_panel)
        detail.setContentsMargins(4, 0, 0, 0)
        detail.setSpacing(6)
        head = QHBoxLayout()
        self.b_back = button("‹ Devices", None, self.back_to_devices)
        self.b_back.hide()
        head.addWidget(self.b_back)
        self.device_title = plain("Select a signal", role=None, size=12, bold=True)
        head.addWidget(self.device_title, 1)
        self.b_copy = button("Copy address", None, self.copy_address)
        self.b_copy.setEnabled(False)
        self.b_detail_map = button("Map", None, self._layout_detail, checkable=True)
        self.b_detail_map.setToolTip("On a short screen, switch between the map preview and the complete paged encounter list.")
        self.b_mark = button("☆ Bookmark", None, self.toggle_mark)
        self.b_mark.setEnabled(False)
        head.addWidget(self.b_detail_map)
        head.addWidget(self.b_mark)
        head.addWidget(self.b_copy)
        detail.addLayout(head)
        self.summary = plain("Its previous encounters will appear here, across every indexed log.")
        detail.addWidget(self.summary)
        self.type_detail = plain(size=8.5)
        self.type_detail.hide()
        detail.addWidget(self.type_detail)
        self.earlier_note = plain(size=8.5)
        self.earlier_note.hide()
        detail.addWidget(self.earlier_note)
        self.b_earlier = button("Previous drive", None, self._show_earlier)
        self.b_earlier.setToolTip("Jump to the latest earlier record from another log. Copies of this log do not count as a separate drive.")
        self.b_earlier.hide()
        detail.addWidget(self.b_earlier)
        self.identity = plain(IDENTITY_NOTE, "help", 8.5)
        detail.addWidget(self.identity)
        self.map = HistoryMap()
        self.map.picked.connect(self._map_record)
        self.timeline = EncounterTimeline()
        self.timeline.picked.connect(self._visit_picked)
        self.views = QSplitter(Qt.Orientation.Vertical)
        self.views.setChildrenCollapsible(False)
        map_panel = self.map_panel = QWidget()
        map_layout = QVBoxLayout(map_panel)
        map_layout.setContentsMargins(0, 0, 0, 0)
        map_layout.setSpacing(2)
        map_layout.addWidget(self.map, 1)
        map_layout.addWidget(self.timeline)
        self.map_note = plain(MAP_NOTE, size=8)
        map_layout.addWidget(self.map_note)
        self.views.addWidget(map_panel)
        records_panel = self.records_panel = QWidget()
        records = QVBoxLayout(records_panel)
        records.setContentsMargins(0, 0, 0, 0)
        records.setSpacing(5)
        self.encounter = plain("Select an encounter to see its recorded time, receiver location and source.", size=8.5)
        self.encounter.setAccessibleName("Selected encounter")
        # The same history, twice: the separate occasions first, which is what someone looks for, and every record.
        choice = QHBoxLayout()
        choice.setSpacing(6)
        self.b_visits = button("Visits", "filter", lambda: self.show_visits(True), checkable=True)
        self.b_visits.setToolTip("Each separate occasion this signal was heard: the day, the time, how long and where. "
                                 "Records at most 10 minutes apart are one visit.")
        self.b_records = button("Every record", "filter", lambda: self.show_visits(False), checkable=True)
        self.b_records.setToolTip("Every single observation and summary in your logs, in pages")
        choice.addWidget(self.b_visits)
        choice.addWidget(self.b_records)
        choice.addWidget(self.encounter, 1)
        records.addLayout(choice)
        self.visit_model = VisitRows(self)
        self.visits = visit_table(self.visit_model)
        self.visits.selectionModel().currentRowChanged.connect(self._visit_chosen)
        self.visits.doubleClicked.connect(self._visit_opened)
        records.addWidget(self.visits, 1)
        self._by_visit = None           # None: visits where there are any; else what the user chose
        self.record_model = HistoryRows(RECORD_COLUMNS, self)
        self.records = table(self.record_model)
        self.records.setColumnWidth(0, 160)
        self.records.setColumnWidth(1, 100)
        self.records.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.records.selectionModel().currentRowChanged.connect(self._record_picked)
        self.records.doubleClicked.connect(lambda _: self.open_source())
        records.addWidget(self.records, 1)
        footer = QHBoxLayout()
        self.b_record_previous = button("‹", None, lambda: self._page_records(-1))
        self.b_record_next = button("›", None, lambda: self._page_records(1))
        self.record_count = plain(size=8.5)
        self.record_count.setToolTip("Every indexed observation, summary and summary sample is accessible through these pages. Map locations and timeline visits are bounded previews.")
        self.b_record_first = button("«", None, lambda: self._go_record_page(1))
        self.b_record_last = button("»", None, lambda: self._go_record_page(self.record_page.maximum()))
        self.record_page = QSpinBox()
        self.record_page.setRange(1, 1)
        self.record_page.setPrefix("Page ")
        self.record_page.setKeyboardTracking(False)
        self.record_page.setAccessibleName("Encounter page")
        self.record_page.setToolTip("Enter a page number to reach any encounter in this signal’s complete archive history.")
        self.record_page.setMinimumWidth(80)
        self.record_page.setMaximumWidth(155)
        self.record_page.valueChanged.connect(self._go_record_page)
        for control, name in ((self.b_record_first, "First encounter page"), (self.b_record_previous, "Previous encounter page"),
                              (self.b_record_next, "Next encounter page"), (self.b_record_last, "Last encounter page")):
            control.setAccessibleName(name)
            control.setToolTip(name)
            control.setFixedWidth(28)
            control.setStyleSheet("padding-left: 3px; padding-right: 3px;")
        self.b_source = button("Open source log", None, self.open_source)
        self.b_source.setAccessibleName("Open source log")
        self.b_source.setEnabled(False)
        self.b_details = button("Details", None, self.show_record_details)
        self.b_details.setEnabled(False)
        self.record_navigation = QHBoxLayout()
        self.record_navigation.setSpacing(3)
        for control in (self.b_record_first, self.b_record_previous, self.record_page, self.b_record_next, self.b_record_last):
            self.record_navigation.addWidget(control)
        footer.addLayout(self.record_navigation)
        footer.addStretch(1)
        self.b_others = button("Who else was here?", None, self._others_here)
        self.b_others.setToolTip("Every device your logs recorded within 5 minutes of this, at this place")
        self.b_others.setEnabled(False)
        footer.addWidget(self.b_others)
        footer.addWidget(self.b_details)
        footer.addWidget(self.b_source)
        records.addLayout(footer)
        self.record_footer, self.count_line = footer, QHBoxLayout()
        self.count_line.addWidget(self.record_count, 1)
        records.addLayout(self.count_line)
        self.show_visits(None)
        self.views.addWidget(records_panel)
        self.views.setStretchFactor(0, 3)
        self.views.setStretchFactor(1, 2)
        detail.addWidget(self.views, 1)
        self.body.addWidget(self.detail_panel)
        self.body.setStretchFactor(0, 2)
        self.body.setStretchFactor(1, 3)
        layout.addWidget(self.body, 1)

    def _build_trail(self, layout):
        self.trail_panel = QFrame()
        self.trail_panel.setObjectName("card")
        panel = QVBoxLayout(self.trail_panel)
        panel.setContentsMargins(8, 8, 8, 8)
        panel.setSpacing(5)
        self.trail_note = plain("Choose a log above, then a recorded point on its trail.", size=8.5)
        panel.addWidget(self.trail_note)
        self.trail_map = HistoryMap()
        self.trail_map.setMinimumHeight(120)
        self.trail_map.setMaximumHeight(190)
        self.trail_map.picked.connect(self._trail_picked)
        panel.addWidget(self.trail_map)
        self.trail_point = QComboBox()
        self.trail_point.setMinimumWidth(80)
        self.trail_point.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.trail_point.addItem("Choose a recorded point…", None)
        self.trail_point.setToolTip("Recorded local times and receiver coordinates. Use this list when multiple times share a map location.")
        self.trail_point.currentIndexChanged.connect(self._trail_point_changed)
        panel.addWidget(self.trail_point)
        controls = QGridLayout()
        self.trail_radius, self.trail_window = QDoubleSpinBox(), QDoubleSpinBox()
        self.trail_radius.setRange(10, 10000)
        self.trail_radius.setDecimals(0)
        self.trail_radius.setValue(100)
        self.trail_radius.setSuffix(" m")
        self.trail_window.setRange(1, 3600)
        self.trail_window.setDecimals(0)
        self.trail_window.setValue(30)
        self.trail_window.setPrefix("± ")
        self.trail_window.setSuffix(" sec")
        controls.addWidget(plain("Radius", size=8.5), 0, 0)
        controls.addWidget(self.trail_radius, 0, 1)
        controls.addWidget(plain("Time window", size=8.5), 1, 0)
        controls.addWidget(self.trail_window, 1, 1)
        self.b_clear_scope = button("Clear point scope", None, self.clear_point_scope)
        self.b_clear_scope.setEnabled(False)
        self.b_clear_scope.hide()
        panel.addLayout(controls)
        self.trail_panel.hide()
        layout.addWidget(self.trail_panel)

    # Time and place
    def show_moment_tab(self, on):
        """The other question: who was around at a time and place."""
        if on and self.moment is None:
            from .momentpane import MomentPane
            self.moment = MomentPane(self.ctl, self.store, self)
            self.moment.full_history.connect(self._moment_history)
            self.moment.open_record.connect(self._moment_source)
            self.moment.message.connect(self._moment_message)
            self.layout().addWidget(self.moment, 1)
        self.b_find.setChecked(not on)
        self.b_moment.setChecked(on)
        self.find_panel.setVisible(not on)
        if self.moment is not None:
            self.moment.setVisible(on)
        self._layout_detail()
        if on:
            self._fit_moment()
            if self._started and not self._syncing:
                self.moment.begin()

    def show_moment(self, when=None, lat=None, lon=None):
        """Who else was around at this time and place."""
        self.show_moment_tab(True)
        self.moment.show_moment(when, lat, lon)

    def _fit_moment(self):
        if self.moment is not None:
            self.moment.arrange(self.shape, self.width() - 32, self.height() - self.tab_row.sizeHint().height() - 24)

    def _moment_history(self, kind, address):
        self.show_moment_tab(False)
        self.open_context((), kind, address)

    def _moment_source(self, row):
        if hasattr(self.window(), "open_history_source"):
            self.window().open_history_source(row)

    def _moment_message(self, text):
        if hasattr(self.window(), "toast"):
            self.window().toast(text, theme.AMBER, 6)

    def _others_here(self):
        row = self._record
        if row and (row.get("epoch") is not None or row.get("lat") is not None):
            self.show_moment(row.get("epoch"), row.get("lat"), row.get("lon"))

    def actions(self):
        return [self.b_index, self.b_cancel]

    def focus_search(self):
        if self.moment is not None and self.moment.isVisible():
            self.moment.search.setFocus(Qt.FocusReason.ShortcutFocusReason)
            self.moment.search.selectAll()
            return
        self._reveal_results()
        self.search.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self.search.selectAll()

    def _search_edited(self, *_):
        # Invalidate immediately, not only after the debounce: an older
        # worker must never label results fresh under newly typed text.
        self._invalidate("devices")
        self.device_model.replace([])
        self._device_total = self._device_offset = 0
        self._set_paging()
        self.device_empty.setText("Search changed · updating local results…")
        self.device_empty.show()
        self._reveal_results()
        self._search_timer.start()

    def search_now(self):
        self._search_timer.stop()
        self._reveal_results()
        if not self._started:
            self.update_index(verify=False)
        else:
            self._filters_changed()

    def _reveal_results(self):
        # Keep active filters, but reveal their results instead of leaving
        # the short screen occupied by the trail/filter editor.
        self.b_filters.setChecked(False)
        self.advanced.hide()
        self.b_trail.setChecked(False)
        self.trail_panel.hide()
        self._showing_devices = True
        self._fit_height()

    def all_logs(self):
        self._context_source = None
        for field in (self.source, self.time_enabled, self.place_enabled):
            field.blockSignals(True)
        self.source.setCurrentIndex(0)
        self.time_enabled.setChecked(False)
        self.place_enabled.setChecked(False)
        for field in (self.source, self.time_enabled, self.place_enabled):
            field.blockSignals(False)
        self.area = None
        self.b_area.setText("Use visible map area")
        self._source_changed()
        self.back_to_devices()

    def eventFilter(self, watched, event):
        if watched is self.devices.viewport() and event.type() == QEvent.Type.Resize:
            self._fit_device_columns()
        return super().eventFilter(watched, event)

    def _fit_device_columns(self):
        compact = self.devices.viewport().width() < 640
        context = self.device_model.columns == CONTEXT_COLUMNS
        # Name and protocol/address remain together; counts stay visible
        # without horizontal scrolling on compact screens.
        widths = (240, 85, 85, 155) if context else (240, 50, 95, 155, 160)
        for column, width in enumerate(widths):
            self.devices.setColumnHidden(column, compact and column >= 3)
            self.devices.horizontalHeader().setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch
                if compact and column == 0 else QHeaderView.ResizeMode.Interactive)
            if not compact or column:
                heading = self.device_model.columns[column][0]
                width = max(width, self.devices.horizontalHeader().fontMetrics().horizontalAdvance(heading) + 20)
                self.devices.setColumnWidth(column, width)

    def _toggle_filters(self):
        self.advanced.setVisible(self.b_filters.isChecked())
        self._fit_height()

    def _invalidate(self, name):
        self._sequence[name] += 1
        self._cancel[name].set()
        self._pending[name] = None

    def _toggle_trail(self):
        self.trail_panel.setVisible(self.b_trail.isChecked())
        if self.b_trail.isChecked() and self.source.currentData() != self._trail_source:
            self._query_trail()
        self._fit_height()

    def _restore_source_label(self):
        # Typed text searches the popup, never creates an unindexed source or
        # disguises the source whose signals are currently displayed.
        self.source.setEditText(self.source.itemText(self.source.currentIndex()))

    def _source_changed(self, *_):
        self.clear_point_scope(query=False)
        # Choosing another log is a new discovery context, just like opening
        # Device History from Logs. Do not leave the previous identity's
        # complete-history detail beside the newly selected log label.
        self._context_source = self._pending_identity = None
        self._selected = None
        self._showing_devices = True
        self._reset_detail()
        self._invalidate("trail")
        self._trail_source = None
        self.trail_map.show_records([])
        self.trail_map.overlays = []
        self.trail_point.blockSignals(True)
        self.trail_point.clear()
        self.trail_point.addItem("Choose a recorded point…", None)
        self.trail_point.blockSignals(False)
        enabled = bool(self.source.currentData())
        self.b_trail.setEnabled(enabled)
        self.b_trail.setChecked(enabled)
        self.trail_panel.setVisible(enabled)
        if enabled:
            self._query_trail()
        self._filters_changed()
        self._fit_height()

    def _query_trail(self):
        source = self.source.currentData()
        if not self._started or not source:
            return
        self.trail_note.setText("Loading recorded trail…")
        self._queue("trail", self.store.trail, (source,), {"limit": TRAIL_LIMIT})

    def _trail_ready(self, result):
        source = result.get("source")
        if source != self.source.currentData():
            return
        self._trail_source = source
        points = result.get("points", [])[:TRAIL_LIMIT]
        self.trail_map.show_records(points)
        self.trail_map.overlays = [([(p["lat"], p["lon"]) for p in points], theme.GOLD, True)] if points else []
        self.trail_map.update()
        self.trail_point.blockSignals(True)
        self.trail_point.clear()
        self.trail_point.addItem("Choose a recorded point…", None)
        selected = 0
        for point in points:
            self.trail_point.addItem("%s · %.5f, %.5f" % (when(point.get("epoch")), point["lat"], point["lon"]), dict(point))
            if self._anchor and point.get("id") == self._anchor.get("id") and point.get("source_sha") == self._anchor.get("source_sha"):
                selected = self.trail_point.count() - 1
        self.trail_point.setCurrentIndex(selected)
        self.trail_point.blockSignals(False)
        total = result.get("total", len(points))
        if result.get("error"):
            self.trail_note.setText("Trail unavailable: " + result["error"])
        elif not points:
            self.trail_note.setText("This log has no points with both recorded GPS and time. Its signals remain searchable below.")
        else:
            self.trail_note.setText("%s of %s recorded fixes%s. Pick a point or time below. Dashed lines connect recorded samples; missing travel is not inferred." % (
                format(len(points), ","), format(total, ","), " (sampled)" if result.get("sampled") else ""))
        if self._anchor:
            self.trail_map.select(self._anchor, center=False)

    def _trail_picked(self, row):
        for index in range(1, self.trail_point.count()):
            point = self.trail_point.itemData(index)
            if point.get("id") == row.get("id") and point.get("source_sha") == row.get("source_sha"):
                if self.trail_point.currentIndex() == index:
                    self._trail_point_changed(index)
                else:
                    self.trail_point.setCurrentIndex(index)
                return

    def _trail_point_changed(self, index):
        point = self.trail_point.itemData(index)
        if not point:
            self.clear_point_scope()
            return
        if point.get("source") != self.source.currentData():
            return
        self._anchor = dict(point)
        for field in (self.time_enabled, self.place_enabled):
            field.blockSignals(True)
            field.setChecked(False)
            field.blockSignals(False)
        self.area = None
        self.b_area.setText("Use visible map area")
        self.trail_map.select(point, center=False)
        self.b_clear_scope.setEnabled(True)
        self.b_clear_scope.show()
        self._filters_changed()
        if self.height() < 610:
            self.b_trail.setChecked(False)
            self.trail_panel.hide()
            self._fit_height()

    def _trail_scope_changed(self, *_):
        if self._anchor:
            self._search_timer.start()

    def clear_point_scope(self, *_args, query=True):
        self._anchor = self._selected_context = None
        self.trail_point.blockSignals(True)
        self.trail_point.setCurrentIndex(0)
        self.trail_point.blockSignals(False)
        self.trail_map.select(None)
        self.trail_map.circle = None
        self.b_clear_scope.setEnabled(False)
        self.b_clear_scope.hide()
        self.earlier_note.hide()
        self.b_earlier.hide()
        if query:
            self._filters_changed()

    def _set_context_note(self):
        anchor, row = self._anchor, self._selected_context
        self.earlier_note.setVisible(bool(anchor and row))
        self.b_earlier.setVisible(bool(anchor and row and row.get("earlier_other_record_id") is not None))
        if anchor and row:
            prior = ("Latest earlier evidence in another log: " + when(row.get("earlier_other_last")) + ". "
                     if row.get("earlier_other_record_id") is not None else "No earlier evidence in another log. ")
            self.earlier_note.setText("Earlier in other logs: {:,} records · {:,} other logs. {}\nRecords at this point: {:,}. Earlier including this log: {:,} records. Complete history remains below.".format(
                row.get("earlier_other_records", 0), row.get("earlier_other_sources", 0), prior,
                row.get("context_records", 0), row.get("earlier_records", 0)))
            self.earlier_note.setToolTip("Here: {:,} observations and {:,} summary samples. Earlier in other logs: {:,} observations, {:,} summaries and {:,} summary samples. Records also present in this log are excluded from other-log evidence, so duplicate copies cannot invent a previous drive. Unknown times are not classified as earlier.".format(
                row.get("context_observations", 0), row.get("context_summary_samples", 0),
                row.get("earlier_other_observations", 0), row.get("earlier_other_summaries", 0), row.get("earlier_other_summary_samples", 0)))

    def _show_earlier(self):
        row = self._selected_context
        if self._selected and self._anchor and row and row.get("earlier_other_record_id") is not None:
            self._queue("record", self.store.record, self._selected,
                        {"record_id": row["earlier_other_record_id"], "limit": PAGE_SIZE})

    def filters(self):
        result = {"text": self.search.text().strip(), "device_type": self.device_type.currentData() or "all"}
        if self.source.currentData():
            result["source"] = self.source.currentData()
        if self.protocol.currentData():
            result["kind"] = self.protocol.currentData()
        if self.time_enabled.isChecked():
            result.update(start=self.since.dateTime().toSecsSinceEpoch(), end=self.until.dateTime().toSecsSinceEpoch())
            if result["start"] > result["end"]:
                raise ValueError("The start time must be before the end time.")
        if self.place_enabled.isChecked():
            result["center"] = (self.latitude.value(), self.longitude.value(), self.radius.value() * 1000)
        elif self.area is not None:
            result["bounds"] = self.area
        return result

    def use_map_area(self):
        self.place_enabled.blockSignals(True)
        self.place_enabled.setChecked(False)
        self.place_enabled.blockSignals(False)
        self.area = self.map.geo_bounds()
        self.b_area.setText("Map area selected")
        self._filters_changed()

    def clear_filters(self):
        fields = self.search, self.source, self.protocol, self.device_type, self.time_enabled, self.place_enabled
        for field in fields:
            field.blockSignals(True)
        self.search.clear()
        self.source.setCurrentIndex(0)
        self.protocol.setCurrentIndex(0)
        self.device_type.setCurrentIndex(0)
        self.time_enabled.setChecked(False)
        self.place_enabled.setChecked(False)
        self.area = None
        self.b_area.setText("Use visible map area")
        for field in fields:
            field.blockSignals(False)
        self._update_type_filter()
        self.clear_point_scope(query=False)
        self._invalidate("trail")
        self._trail_source = None
        self.b_trail.setChecked(False)
        self.b_trail.setEnabled(False)
        self.trail_panel.hide()
        self._filters_changed()

    def _update_type_filter(self):
        wifi = self.protocol.currentData() == "WIFI"
        if wifi:
            self.device_type.blockSignals(True)
            self.device_type.setCurrentIndex(0)
            self.device_type.blockSignals(False)
        self.device_type.setEnabled(not wifi)
        help_text = WIFI_TYPE_HELP if wifi else TYPE_HELP
        self.device_type.setToolTip(help_text)
        self.device_type.setAccessibleDescription(help_text)
        self.type_label.setToolTip(help_text)
        self.type_note.setText("Wi-Fi types not inferred." if wifi else "Bluetooth name estimates · not verified hardware")
        self.type_note.setToolTip(help_text)
        self.type_note.setVisible(getattr(self, "_filter_layout", "") != "compact" and
                                  (wifi or (self.height() >= 610 and not self.narrow)))

    def _protocol_changed(self, *_):
        self._update_type_filter()
        self._filters_changed()

    def _filters_changed(self, *_):
        self._search_timer.stop()
        if self._anchor and (self.time_enabled.isChecked() or self.place_enabled.isChecked() or self.area is not None):
            self.clear_point_scope(query=False)
        self._device_offset = 0
        self._query_devices()

    def _queue(self, name, method, args=(), kwargs=None):
        if self._closed:
            return
        self._sequence[name] += 1
        self._cancel[name].set()
        self._pending[name] = (self._sequence[name], method, args, kwargs or {})
        self._dispatch(name)

    def _dispatch(self, name):
        if self._closed or self._busy[name] or self._pending[name] is None:
            return
        generation, method, args, kwargs = self._pending[name]
        self._pending[name] = None
        self._busy[name] = True
        cancel = self._cancel[name] = threading.Event()
        send = self._inbox.begin()

        def read():
            try:
                result, error = method(*args, **kwargs, cancel=cancel), None
            except Exception as exc:
                result, error = None, str(exc) or exc.__class__.__name__
            send(name, generation, result, error)

        try:
            QThreadPool.globalInstance().start(read)
        except RuntimeError as exc:
            send(name, generation, None, str(exc))

    def _received(self, name, generation, result, error):
        if self._closed:
            return
        if name == "sync":
            self._syncing = False
            if not error and result.get("status") == "complete" and self._sync_paths is None:
                self._import_revision = self._sync_import_revision
                if self._native_revision == self._sync_native_revision:
                    self._native_dirty = False
            self._progress_timer.stop()
            self.progress.hide()
            self.b_index.setEnabled(True)
            self.b_cancel.setEnabled(False)
            if self._released:
                return
            if error:
                self.status.setText("Index update failed: " + error)
            else:
                state = "Indexing canceled; committed files remain searchable." if result.get("status") == "canceled" else \
                    "Index ready · {:,} observations · {:,} identifiers".format(
                        result.get("observations", 0), result.get("devices", 0))
                if result.get("errors"):
                    state += " · %d source(s) need attention" % len(result["errors"])
                    self.status.setToolTip("\n".join("%s: %s" % (r.get("path"), r.get("error"))
                                                  for r in result["errors"][:20]))
                self.status.setText(state)
            if self._resync:
                self._resync = False
                self._pending_context_paths.clear()
                self.update_index(verify=False)
                return
            if self.moment is not None:
                if self.moment.isHidden():
                    self.moment.updated()
                else:
                    self.moment.begin()
                    self.moment.updated()
            self._queue("sources", self.store.sources)
            self._query_devices()
            if self.b_trail.isChecked():
                self._query_trail()
            if self._selected:
                self._query_history()
            if self._pending_context_paths:
                paths = tuple(self._pending_context_paths)
                self._pending_context_paths.clear()
                self.update_index(verify=False, paths=paths)
            return
        self._busy[name] = False
        if generation == self._sequence[name]:
            if error:
                self.status.setText("Could not read history: " + error)
                if name == "devices":
                    self.device_count.setText("Search unavailable")
                    self.device_empty.setText("Could not search local signals: " + error)
                    self.device_empty.show()
                elif name == "history":
                    self.record_count.setText("Encounter page unavailable · try again or update the index")
            elif name == "sources":
                self._sources_ready(result)
            elif name == "devices":
                self._devices_ready(result)
            elif name == "trail":
                self._trail_ready(result)
            elif name == "history":
                self._history_ready(result)
            elif name == "record":
                if result.get("row"):
                    self._wanted_record_id = result["row"]["id"]
                    self._record_offset = result["offset"]
                    self._set_record(result["row"])
                    self._query_history()
            elif name == "visit":
                if result.get("row"):
                    self._set_record(result["row"])
            elif name == "verify":
                row, self._verify_target = self._verify_target, None
                if result.get("ready") and row and hasattr(self.window(), "open_history_source"):
                    if "source_text" in result:
                        row["source_text"] = result["source_text"]
                    self.window().open_history_source(row)
                    self.status.setText("Original source verified against the indexed snapshot.")
                    self.b_source.setEnabled(True)
                else:
                    self.status.setText("Source cannot be opened as the indexed record: " + result.get("error", "unavailable"))
                    self.b_source.setEnabled(False)
        self._dispatch(name)

    def _query_devices(self):
        self._selected_context = None
        self._set_context_note()
        anchor = self._anchor
        if anchor:
            self.scope_note.setText("Selected log · %s m · ± %s seconds\n%s\nPrior-drive counts exclude this log and copied records." % (
                format(self.trail_radius.value(), "g"), format(self.trail_window.value(), "g"), when(anchor["epoch"])))
            self.trail_map.circle = (anchor["lat"], anchor["lon"], self.trail_radius.value())
            self.trail_map.update()
        else:
            source = self.source.currentData()
            self.scope_note.setText("Selected log: " + self.source.currentText() if source else
                                    "All indexed logs · select a signal for its complete history.")
        source = self.source.currentData()
        self.scope_note.setToolTip((str(source) + "\n" if source else "") + SEARCH_SCOPE_HELP)
        limits = []
        if self.time_enabled.isChecked():
            limits.append("time limit")
        if self.place_enabled.isChecked() or self.area is not None:
            limits.append("place limit")
        if limits:
            self.scope_note.setText(self.scope_note.text() + " · " + " and ".join(limits) + " active")
        self.b_all_logs.setEnabled(bool(self.source.currentData() or self._anchor or limits))
        if self.device_type.currentData() != "all":
            self.scope_note.setText(self.scope_note.text() + "\nLikely device: " + self.device_type.currentText() + " · selected history remains complete.")
        if not self._started:
            return
        # Old rows must not sit below a new source/protocol/point label while
        # its worker is pending. Full selected-identifier history is separate.
        columns = CONTEXT_COLUMNS if anchor else DEVICE_COLUMNS
        if self.device_model.columns != columns:
            self.device_model.columns = columns
        self.device_model.replace([])
        self._fit_device_columns()
        self._device_total = 0
        self._types_pending = False
        self._set_paging()
        self.device_empty.setText("Finding signals at this recorded point…" if anchor else "Searching local signals…")
        self.device_empty.show()
        self.device_count.setText("Searching…")
        if anchor:
            self._queue("devices", self.store.near_event, (anchor["source"], anchor["id"]), {
                "source_sha": anchor.get("source_sha"), "radius_m": self.trail_radius.value(),
                "window_seconds": self.trail_window.value(), "kind": self.protocol.currentData() or "all",
                "device_type": self.device_type.currentData() or "all",
                "text": self.search.text().strip(), "limit": PAGE_SIZE, "offset": self._device_offset})
            return
        try:
            filters = self.filters()
        except ValueError as exc:
            self._invalidate("devices")
            self.status.setText(str(exc))
            self.device_empty.setText(str(exc))
            return
        self._queue("devices", self.store.devices, (filters,), {"limit": PAGE_SIZE, "offset": self._device_offset})

    def _query_history(self):
        if self._selected:
            self.record_model.replace([])
            self._clear_encounter()
            self.record_count.setText("Loading encounter page {:,} · complete archive…".format(self._record_offset // PAGE_SIZE + 1))
            self._queue("history", self.store.history, self._selected,
                        {"limit": PAGE_SIZE, "offset": self._record_offset})

    def _clear_encounter(self):
        self._invalidate("verify")
        self._verify_target = self._record = None
        self.b_source.setEnabled(False)
        self.b_source.setToolTip("")
        self.b_details.setEnabled(False)
        self.b_others.setEnabled(False)
        self.b_details.setToolTip("")
        self.encounter.setText("Select an encounter for its recorded time, receiver location and source.")
        self.encounter.setToolTip("")
        self.map.select(None)

    def _reset_detail(self, *, loading=False):
        for lane in ("history", "record", "verify", "visit"):
            self._invalidate(lane)
        self._wanted_record_id = self._selected_context = None
        self._record_offset = self._record_total = 0
        self.record_model.replace([])
        self.visit_model.replace([])
        self._clear_encounter()
        self.map.show_records([])
        self.timeline.set_visits([])
        self.map_note.setText(MAP_NOTE)
        self.map_note.setToolTip("")
        self.identity.setText(IDENTITY_NOTE)
        self.identity.setToolTip("")
        self.summary.setToolTip("")
        self.device_title.setToolTip("")
        self.device_title.setText(self._selected[1] if loading and self._selected else "Select a signal")
        self.summary.setText("Loading this identifier’s history across all indexed logs…" if loading else
                             "Its previous encounters will appear here, across every indexed log.")
        self._set_type_detail(None)
        self.earlier_note.clear()
        self.earlier_note.setToolTip("")
        self._set_context_note()
        self.b_copy.setEnabled(bool(self._selected))
        self.marks_changed()
        self._set_paging()

    def _sources_ready(self, sources):
        self._known_sources = {str(row["path"]) for row in sources}
        chosen = self._context_source or self.source.currentData()
        self.source.blockSignals(True)
        self.source.clear()
        self.source.addItem("All indexed logs", "")
        names = {}
        for row in sources:
            name = row.get("name") or Path(str(row["path"])).name
            names[name] = names.get(name, 0) + 1
        for row in sources:
            path = str(row["path"])
            name = row.get("name") or Path(path).name
            if names[name] > 1:
                name += " · " + str(Path(path).parent)
            self.source.addItem(name + (" · missing" if not row.get("present", True) else ""), path)
            self.source.setItemData(self.source.count() - 1, path + ("\n" + row["error"] if row.get("error") else ""),
                                    Qt.ItemDataRole.ToolTipRole)
        index = self.source.findData(chosen)
        self.source.setCurrentIndex(max(0, index))
        self.source.blockSignals(False)
        self._context_source = None
        if chosen and index < 0:
            self._source_changed()
            self.status.setText("The selected log is no longer in the index. Showing all indexed logs; choose another log to browse its trail.")
            return
        self.b_trail.setEnabled(bool(self.source.currentData()))
        if self._anchor and self._anchor.get("source") != self.source.currentData():
            self.clear_point_scope(query=False)
        if self.source.currentData() and self.b_trail.isChecked() and self._trail_source != self.source.currentData():
            self._query_trail()
        self._query_devices()

    def _devices_ready(self, result):
        self._types_pending = result.get("classification_status") == "pending" and self.device_type.currentData() != "all"
        if result.get("error"):
            self.status.setText(result["error"] if self._types_pending else "Could not search local signals: " + result["error"])
        self._device_total = result.get("total", 0)
        last_page = max(0, (self._device_total - 1) // PAGE_SIZE * PAGE_SIZE)
        if self._device_offset > last_page:
            self._device_offset = last_page
            self._query_devices()
            return
        self.device_model.columns = CONTEXT_COLUMNS if self._anchor else DEVICE_COLUMNS
        self.device_model.replace(result.get("rows", []))
        self._fit_device_columns()
        self.device_empty.setVisible(not self.device_model.rows)
        self.device_empty.setText(result.get("error") or ("Preparing device-type estimates from recorded Bluetooth names. Update the index to finish preparation." if self._types_pending else
                                  "No signals match this point and filters. Widen the radius or time window, change likely device, or clear point scope." if self._anchor else
                                  "No signals match. Try All types or another protocol, clear filters, or update the index to include new logs."))
        if self._pending_identity:
            identity, self._pending_identity = self._pending_identity, None
            self.select_device(*identity)
        if self._selected:
            for index, row in enumerate(self.device_model.rows):
                if (row["kind"], row["address"]) == self._selected:
                    self._selected_context = dict(row) if self._anchor else None
                    self._set_context_note()
                    self.devices.selectionModel().blockSignals(True)
                    self.devices.setCurrentIndex(self.device_model.index(index, 0))
                    self.devices.selectionModel().blockSignals(False)
                    break
        self._set_paging()
        if not result.get("error") and not self._types_pending:
            self.device_count.setText(self.device_count.text() + " · results ready")

    def _history_ready(self, result):
        device = result.get("device") or {}
        self._record_total = result.get("total", 0)
        last_page = max(0, (self._record_total - 1) // PAGE_SIZE * PAGE_SIZE)
        if self._record_offset > last_page:
            self._record_offset = last_page
            self._query_history()
            return
        self.record_model.replace(result.get("rows", []))
        self._clear_encounter()
        name = device.get("name") or (self._selected[1] if self._selected else "No indexed records")
        self._recorded_name = device.get("name") or ""
        self.device_title.setText(name)
        address = device.get("address") or (self._selected[1] if self._selected else "")
        self.summary.setText("%s · %s\nComplete archive: %s observations · %s summaries · %s logs · %s visits\n%s → %s" % (
            KINDS.get(device.get("kind"), device.get("kind", "")), address,
            format(device.get("observations", 0), ","), format(device.get("summaries", 0), ","),
            format(device.get("sources", 0), ","), format(result.get("visits_total", device.get("visits", 0)), ","),
            when(device.get("first")), when(device.get("last"))))
        names = device.get("names") or []
        self.summary.setToolTip("Recorded names: " + ", ".join(str(n) for n in names[:30]))
        self._set_type_detail(device)
        identity = device.get("identity_note") or "Matching recorded addresses do not prove one physical device or its owner."
        self.identity.setToolTip(identity)
        self.identity.setText(identity if self.height() >= 610 else
                              "An address match does not prove one physical device or its owner.")
        self.map.show_records(result.get("points", []), fit=self._record_offset == 0 and self._wanted_record_id is None)
        self.timeline.set_visits(result.get("visits", []))
        self._fill_visits(result)
        points = len(self.map.records)
        total_points = result.get("points_total", points)
        self.map_note.setText("Map preview: %s of %s reception locations · %s of %s visits on timeline. All encounters are available in the pages below; receiver positions, not transmitter locations." % (
            format(points, ","), format(total_points, ","), len(self.timeline.visits), result.get("visits_total", len(self.timeline.visits))))
        self.map_note.setToolTip(self.map_note.text())
        if self.height() < 610 or self.narrow:
            self.map_note.setText("Receiver positions · complete archive")
        if self.record_model.rows:
            picked = next((i for i, row in enumerate(self.record_model.rows) if row.get("id") == self._wanted_record_id), 0)
            self._auto_record = self._wanted_record_id is None
            self.records.setCurrentIndex(self.record_model.index(picked, 0))
            self._auto_record = False
        self._wanted_record_id = None
        self._set_paging()

    def _device_picked(self, current, previous):
        if current.isValid() and current.row() < len(self.device_model.rows):
            row = self.device_model.rows[current.row()]
            self.select_device(row["kind"], row["address"])
            self._set_type_detail(row)
            self._selected_context = dict(row) if self._anchor else None
            self._set_context_note()

    def _reopen_device(self, index):
        if not index.isValid() or index.row() >= len(self.device_model.rows):
            return
        row = self.device_model.rows[index.row()]
        if self._selected == (row["kind"], row["address"]):
            # A same-row click or Enter emits no currentRowChanged. Reopen
            # the existing detail without duplicating a new-row worker query.
            self._showing_devices = False
            self._layout_detail()

    def select_device(self, kind, address):
        selected = str(kind).upper(), str(address).upper()
        changed = selected != self._selected
        self._selected = selected
        self._showing_devices = False
        self.b_copy.setEnabled(True)
        self.marks_changed()
        if changed:
            self._reset_detail(loading=True)
        self._query_history()
        self._layout_detail()

    def _set_type_detail(self, row):
        self._type_detail = row
        self.type_detail.setVisible(bool(row))
        if not row:
            self.type_detail.clear()
            self.type_detail.setToolTip("")
            return
        evidence = type_evidence(row)
        full = type_label(row) + " · " + evidence
        limit = 100 if self.height() < 610 or self.narrow else 180
        concise = evidence if len(evidence) <= limit else evidence[:limit].rsplit(" ", 1)[0] + "…"
        self.type_detail.setText(type_label(row) + " · " + concise)
        self.type_detail.setToolTip(full)
        self.type_detail.setAccessibleDescription(full)

    def _record_picked(self, current, previous):
        if current.isValid() and current.row() < len(self.record_model.rows):
            # A fresh click supersedes an in-flight map/timeline lookup.
            self._sequence["record"] += 1
            self._cancel["record"].set()
            self._pending["record"] = None
            self._set_record(self.record_model.rows[current.row()], center=not self._auto_record)

    def _set_record(self, row, center=True):
        if not self._record or row.get("id") != self._record.get("id"):
            self._sequence["verify"] += 1
            self._cancel["verify"].set()
            self._pending["verify"] = self._verify_target = None
        self._record = row
        self.b_details.setEnabled(bool(row))
        self.b_others.setEnabled(bool(row) and (row.get("epoch") is not None or row.get("lat") is not None))
        self.b_source.setEnabled(bool(row.get("source")) and row.get("source_present") is not False
                                 and row.get("source_status") != "error")
        self.b_source.setToolTip("%s · record %s" % (row.get("source", ""), row.get("line", "?")))
        self.map.select(row, center=center)
        self._show_encounter()

    def _show_encounter(self):
        row = self._record
        if not row:
            return
        location = ("%.5f, %.5f" % (row["lat"], row["lon"]) if row.get("lat") is not None and row.get("lon") is not None
                    else "GPS not recorded")
        path = str(row.get("source") or "Source not recorded")
        source = Path(path).name + (" · missing" if row.get("source_present") is False else "")
        text = "%s · %s\n%s · record %s" % (record_time(row), location, source, row.get("line", "?"))
        self.encounter.setToolTip("%s\nReceiver location: %s\n%s\nSource record %s" %
                                 (record_time(row), location, path, row.get("line", "?")))
        width = max(120, self.encounter.width())
        self.encounter.setText("\n".join(self.encounter.fontMetrics().elidedText(line, Qt.TextElideMode.ElideMiddle, width)
                                         for line in text.splitlines()))

    def _map_record(self, row):
        moment = row.get("last") if row.get("last") is not None else row.get("epoch")
        self._select_visit(self.visit_model.at(moment, moment))
        for index, current in enumerate(self.record_model.rows):
            if current.get("id") == row.get("id"):
                self._set_record(current)
                self.records.setCurrentIndex(self.record_model.index(index, 0))
                self.records.scrollTo(self.record_model.index(index, 0))
                return
        self._set_record(row)
        if self._selected and row.get("id") is not None:
            self._queue("record", self.store.record, self._selected, {"record_id": row["id"], "limit": PAGE_SIZE})

    def _visit_picked(self, visit):
        if self._visits_shown and self._by_visit is not False:
            row = self.visit_model.at(visit.get("first"), visit.get("last"))
            if row >= 0:
                self._select_visit(row)
                self._visit_chosen(self.visit_model.index(row, 0))
                return
        if visit.get("lat") is not None and visit.get("lon") is not None:
            self.map.center = visit["lat"], visit["lon"]
            self.map.zoom = max(15, self.map.zoom)
            self.map.update()
        first, last = visit.get("first"), visit.get("last") or visit.get("first")
        for row in self.record_model.rows:
            if row.get("epoch") is not None and first <= row["epoch"] <= last:
                self._map_record(row)
                return
        if self._selected:
            self._queue("record", self.store.record, self._selected, {"start": first, "end": last, "limit": PAGE_SIZE})

    # Visits: the occasions a signal was heard
    def show_visits(self, on):
        """True for the visits, False for every record, None for visits as long as there are any."""
        self._by_visit = on
        visits = bool(self.visit_model.rows) if on is None else on
        self._visits_shown = visits
        self.b_visits.setChecked(visits)
        self.b_records.setChecked(not visits)
        self.visits.setVisible(visits)
        for widget in (self.records, self.record_count, self.b_record_first, self.b_record_previous, self.record_page,
                       self.b_record_next, self.b_record_last):
            widget.setVisible(not visits)

    def _fill_visits(self, result):
        kept = self.visits.currentIndex()
        kept = self.visit_model.rows[kept.row()]["first"] if kept.isValid() else None
        self.visit_model.replace(visit_rows(result))
        total = result.get("visits_total", 0)
        self.b_visits.setText("Visits (%s)" % format(total, ",") if total else "Visits")
        if kept is not None:
            self._select_visit(self.visit_model.at(kept, None))
        self.show_visits(self._by_visit)

    def _select_visit(self, row):
        self.visits.selectionModel().blockSignals(True)
        self.visits.setCurrentIndex(self.visit_model.index(row, 0))
        self.visits.selectionModel().blockSignals(False)
        self.visits.viewport().update()
        if row >= 0:
            self.visits.scrollTo(self.visit_model.index(row, 0))

    def _visit_chosen(self, current, previous=None):
        """Its place on the map and its latest record, without leaving the list of visits."""
        if not current.isValid() or current.row() >= len(self.visit_model.rows):
            return
        visit = self.visit_model.rows[current.row()]
        if visit.get("lat") is not None:
            self.map.center = visit["lat"], visit["lon"]
            self.map.zoom = max(15, self.map.zoom)
            self.map.update()
        if self._selected:
            last = visit["last"] if visit.get("last") is not None else visit["first"]
            self._queue("visit", self.store.record, self._selected, {"start": visit["first"], "end": last, "limit": PAGE_SIZE})

    def _visit_opened(self, index):
        """Double-click: the records of that visit."""
        if index.isValid() and index.row() < len(self.visit_model.rows):
            self.show_visits(False)
            self._visit_picked(self.visit_model.rows[index.row()])

    # Bookmarks
    def toggle_mark(self):
        window = self.window()
        if self._selected and hasattr(window, "toggle_mark"):
            window.toggle_mark(*self._selected, getattr(self, "_recorded_name", ""), quiet=True)

    def marks_changed(self):
        kept = bool(self._selected) and self._selected in (getattr(self.ctl, "marks", None) or ())
        star = "★" if kept else "☆"
        self.b_mark.setText(star if self.narrow else star + (" Bookmarked" if kept else " Bookmark"))
        self.b_mark.setAccessibleName("Remove the bookmark" if kept else "Bookmark this signal")
        self.b_mark.setToolTip("Remove it from Bookmarks" if kept else
                               "Keep this signal in Bookmarks, to look it up again and to be told when it is heard")
        self.b_mark.setEnabled(bool(self._selected) and hasattr(self.ctl, "marks"))
        self.devices.viewport().update()

    def copy_address(self):
        if self._selected:
            QApplication.clipboard().setText(self._selected[1])

    def import_logs(self):
        window = self.window()
        if hasattr(window, "open_page"):
            window.open_page("Logs")
            window.pages["Logs"].import_files()

    def open_source(self):
        row = self._record
        if row and row.get("source") and row.get("source_present") is not False and row.get("source_status") != "error" \
                and hasattr(self.window(), "open_history_source"):
            self._verify_target = dict(row)
            self.b_source.setEnabled(False)
            self.status.setText("Verifying the original source still matches the indexed record…")
            self._queue("verify", verified_source, (self.store, dict(row)))

    def show_record_details(self, row=None):
        row = row if isinstance(row, dict) else self._record
        if not row:
            return
        dialog = QDialog(self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setWindowTitle("Recorded signal details")
        dialog.resize(min(760, max(320, self.window().width() - 40)), 520)
        layout = QVBoxLayout(dialog)
        layout.addWidget(plain("Original source record" if "source_text" in row else "Indexed record details",
                               role=None, size=12, bold=True))
        layout.addWidget(plain("%s · record %s\n%s · %s" % (row.get("source", ""), row.get("line", "?"),
                                                        KINDS.get(row.get("kind"), row.get("kind", "")),
                                                        row.get("address", ""))))
        view = QPlainTextEdit()
        view.setReadOnly(True)
        view.setPlainText(row.get("source_text") or record_details(row))
        layout.addWidget(view, 1)
        layout.addWidget(plain("Times are recorded timestamps. Coordinates are receiver positions. Missing fields were not inferred."))
        layout.addWidget(button("Close", None, dialog.close))
        dialog.open()

    def _page_devices(self, direction):
        self._device_offset = max(0, self._device_offset + direction * PAGE_SIZE)
        self._query_devices()

    def _page_records(self, direction):
        self._go_record_page(self._record_offset // PAGE_SIZE + 1 + direction)

    def _go_record_page(self, number):
        last = max(1, (self._record_total + PAGE_SIZE - 1) // PAGE_SIZE)
        offset = (max(1, min(int(number), last)) - 1) * PAGE_SIZE
        if not self._selected or offset == self._record_offset:
            return
        self._invalidate("record")
        self._wanted_record_id = None
        self._record_offset = offset
        self._query_history()

    def _set_paging(self):
        for offset, total, rows, before, after, count in (
                (self._device_offset, self._device_total, self.device_model.rows, self.b_previous, self.b_next, self.device_count),
                (self._record_offset, self._record_total, self.record_model.rows, self.b_record_previous, self.b_record_next,
                 self.record_count)):
            before.setEnabled(offset > 0)
            after.setEnabled(offset + len(rows) < total)
            count.setText("{:,}–{:,} of {:,}".format(offset + 1 if rows else 0, offset + len(rows), total))
        if self._types_pending:
            self.device_count.setText("Type estimates pending")
            self.b_previous.setEnabled(False)
            self.b_next.setEnabled(False)
        pages = max(1, (self._record_total + PAGE_SIZE - 1) // PAGE_SIZE)
        current = self._record_offset // PAGE_SIZE + 1
        self.record_page.blockSignals(True)
        self.record_page.setRange(1, pages)
        self.record_page.setValue(current)
        self.record_page.blockSignals(False)
        self.record_page.setEnabled(self._record_total > 0)
        self.b_record_first.setEnabled(self._record_offset > 0)
        self.b_record_last.setEnabled(self._record_offset + PAGE_SIZE < self._record_total)
        self.record_count.setText("All encounters: " + self.record_count.text() + " · page {:,}/{:,}".format(current, pages))

    def update_index(self, *, verify=True, paths=None):
        if self._syncing or self._closed:
            return
        self._sync_import_revision = getattr(self.ctl, "import_revision", 0)
        self._sync_native_revision = self._native_revision
        self._sync_paths = tuple(paths) if paths is not None else None
        self._started = self._syncing = True
        self.b_index.setEnabled(False)
        self.b_cancel.setEnabled(True)
        self.progress.setRange(0, 0)
        self.progress.show()
        self.status.setText("Indexing local logs… Canceling leaves recordings unchanged.")
        self._progress_timer.start()
        progress = self._sync_progress = {}
        cancel = self._cancel["sync"] = threading.Event()
        send, store = self._inbox.begin(), self.store
        paths = tuple(paths) if paths is not None else None
        extra = tuple(self._extra_paths) if paths is None else ()

        def work():
            try:
                result, error = store.sync(paths=paths, cancel=cancel, progress=lambda value: progress.update(latest=value),
                                           extra_paths=extra, verify=verify), None
            except Exception as exc:
                result, error = None, str(exc) or exc.__class__.__name__
            send("sync", 0, result, error)

        try:
            QThreadPool.globalInstance().start(work)
        except RuntimeError as exc:
            send("sync", 0, None, str(exc))

    def _show_progress(self):
        value = self._sync_progress.get("latest")
        if value:
            if value.get("phase") in ("summarizing", "classifying", "preparing_search"):
                self.progress.setRange(0, 0)
                self.status.setText("Preparing local name search…" if value["phase"] == "preparing_search" else
                                    "Preparing local device-type hints…" if value["phase"] == "classifying" else
                                    "Building signal and visit summaries…")
                return
            done, total = value.get("done", 0), value.get("total", 0)
            self.progress.setRange(0, max(1, total))
            self.progress.setValue(done)
            self.status.setText("Indexing %s of %s · %s" % (done, total, Path(value.get("path") or "").name))

    def cancel_index(self):
        if self._syncing:
            self._cancel["sync"].set()
            self.status.setText("Canceling at a safe boundary; committed files remain available…")
            self.b_cancel.setEnabled(False)

    def open_context(self, paths=(), kind=None, address=None):
        self._observe_drive()
        paths = [os.path.normcase(str(Path(p).absolute())) for p in paths]
        self.show_moment_tab(False)
        self.clear_filters()
        self._invalidate("devices")
        self._search_timer.stop()
        added = set(paths) - self._known_sources
        self._extra_paths.update(paths)
        self._context_source = paths[0] if paths else None
        self._pending_identity = None
        self._selected = None
        self._reset_detail()
        if kind:
            requested = str(kind).upper()
            index = self.protocol.findData("bluetooth" if requested == "BLUETOOTH" else requested)
            self.protocol.blockSignals(True)
            self.protocol.setCurrentIndex(max(0, index))
            self.protocol.blockSignals(False)
        self._update_type_filter()
        if kind and address:
            self._pending_identity = (kind, address)
            if not self._started:
                # The first visit brings the index up to date, which takes a while on a big library. What was indexed
                # before is shown meanwhile.
                self.select_device(kind, address)
        if paths:
            self.source.blockSignals(True)
            index = self.source.findData(paths[0])
            if index < 0:
                self.source.addItem(Path(paths[0]).name, paths[0])
                index = self.source.count() - 1
            self.source.setCurrentIndex(index)
            self.source.blockSignals(False)
            self.b_trail.setEnabled(True)
            self.b_trail.setChecked(not bool(kind and address))
            self.trail_panel.setVisible(self.b_trail.isChecked())
        if self._started:
            changed = getattr(self.ctl, "import_revision", 0) != self._import_revision or self._native_dirty
            if self._syncing and (added or changed):
                self._resync = True
                self.cancel_index()
            elif added or changed:
                self.update_index(verify=False)
            else:
                self._query_devices()
                if self.b_trail.isChecked():
                    self._query_trail()
                if paths:
                    if self._syncing:
                        self._pending_context_paths.update(paths)
                    else:
                        self.update_index(verify=False, paths=paths)
        self._layout_detail()

    def shown(self):
        self._idle.stop()
        self._released = False
        self._observe_drive()
        if not self._started:
            self.update_index(verify=False)
        elif self._check_import_revision():
            return
        elif self._native_dirty:
            if self._syncing:
                if self._sync_paths is not None or self._sync_native_revision != self._native_revision:
                    self._resync = True
            else:
                self.update_index(verify=False)
        else:
            self._queue("sources", self.store.sources)
            self._query_devices()
            if self._selected:
                self._query_history()

    def _check_import_revision(self):
        revision = getattr(self.ctl, "import_revision", 0)
        if revision == self._import_revision or self._closed:
            return False
        if self._syncing and self._sync_paths is None and revision == self._sync_import_revision:
            return False
        if self._syncing:
            self._resync = True
            self.cancel_index()
        else:
            self.update_index(verify=False)
        return True

    def refresh(self):
        self._observe_drive()
        if self._started and self.isVisible() and self._check_import_revision():
            return
        if self._started and self.isVisible() and self._native_dirty:
            if self._syncing:
                if self._sync_paths is not None or self._sync_native_revision != self._native_revision:
                    self._resync = True
            else:
                self.update_index(verify=False)

    def _observe_drive(self):
        revision = getattr(self.ctl, "recording_revision", 0)
        completed = revision != self._recording_revision
        if completed:
            self._recording_revision = revision
            self._native_dirty = True
            self._native_revision += 1
        state = getattr(getattr(self.ctl, "drive", None), "state", None)
        if state != self._drive_state:
            if not completed and (state == "stopped" or self._drive_state == "running" and state != "running"):
                self._native_dirty = True
                self._native_revision += 1
            self._drive_state = state

    def hideEvent(self, event):
        self._idle.start()
        super().hideEvent(event)

    def _release_hidden(self):
        if self.isVisible():
            return
        self._released = True
        self.cancel_index()
        for name in self._sequence:
            self._sequence[name] += 1
            self._cancel[name].set()
            self._pending[name] = None
        if self.moment is not None:
            self.moment.release()
        self.device_model.replace([])
        offset = self._record_offset
        self._reset_detail(loading=bool(self._selected))
        self._record_offset = offset
        self.map._release_hidden()
        self.trail_map.show_records([])
        self.trail_map.overlays = []
        self.trail_map._release_hidden()
        self.trail_point.blockSignals(True)
        self.trail_point.clear()
        self.trail_point.addItem("Choose a recorded point…", None)
        self.trail_point.blockSignals(False)
        self._trail_source = None

    def shutdown(self):
        self._closed = True
        self._search_timer.stop()
        self._progress_timer.stop()
        self._idle.stop()
        for event in self._cancel.values():
            event.set()
        self._inbox.close()
        if self.moment is not None:
            self.moment.close_lanes()

    def back_to_devices(self):
        self._showing_devices = True
        self._layout_detail()

    def _layout_detail(self):
        compact = self.height() < 610
        single = self.narrow or compact
        detail_only = single and bool(self._selected) and not self._showing_devices and not self.b_trail.isChecked()
        for widget in (self.source_box, self.protocol, self.b_filters, self.type_filters):
            widget.setVisible(not detail_only)
        self.index_status.setVisible(not detail_only or self._syncing)
        # The lowest windows need the height for the signal. Its way back to the list is there.
        self.tab_row.setVisible(not (detail_only and self.height() < 450 and not self.b_moment.isChecked()))
        self.b_detail_map.setVisible(compact and bool(self._selected))
        self.b_detail_map.setText("Encounters" if self.b_detail_map.isChecked() else "Map")
        self.map_panel.setVisible(not compact or self.b_detail_map.isChecked())
        self.records_panel.setVisible(not compact or not self.b_detail_map.isChecked())
        if self.height() < 610 and self.b_trail.isChecked():
            self.b_back.hide()
            self.list_panel.show()
            self.detail_panel.hide()
            return
        self.b_back.setVisible(single)
        self.list_panel.setVisible(not single or self._showing_devices or not self._selected)
        self.detail_panel.setVisible(bool(self._selected) and not self._showing_devices)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.size().height() < 610 and self._anchor:
            self.b_trail.setChecked(False)
            self.trail_panel.hide()
        self._fit_height()
        self._fit_moment()

    def _fit_rows(self):
        """A low window has the index line beside the tabs. A narrow one has no room for a third button in the footer."""
        beside = self.height() < 450 and self.width() >= 600
        if (self.tabs_line.indexOf(self.index_status) >= 0) != beside:
            if beside:
                self.find_lines.removeWidget(self.index_status)
                self.tabs_line.addWidget(self.index_status, 3)
            else:
                self.tabs_line.removeWidget(self.index_status)
                self.find_lines.insertWidget(self.find_lines.indexOf(self.progress), self.index_status)
        under = self.narrow
        if (self.count_line.indexOf(self.b_others) >= 0) != under:
            old, new = (self.record_footer, self.count_line) if under else (self.count_line, self.record_footer)
            old.removeWidget(self.b_others)
            new.insertWidget(1 if under else new.indexOf(self.b_details), self.b_others)

    def _fit_height(self):
        compact = self.height() < 610
        self._fit_rows()
        self._arrange_filters()
        self.intro.setVisible(self.height() >= 780 and not self.narrow)
        self.type_note.setVisible(self._filter_layout != "compact" and
                                  ((not compact and not self.narrow) or self.protocol.currentData() == "WIFI"))
        self._set_type_detail(self._type_detail)
        self.map.setMinimumHeight(80 if compact else 140)
        self.records.setMinimumHeight(80 if compact else 100)
        self.trail_map.setMinimumHeight(90 if compact else 120)
        self.trail_map.setMaximumHeight(120 if compact else 190)
        self.scope_row.setDirection(QBoxLayout.Direction.TopToBottom if compact else QBoxLayout.Direction.LeftToRight)
        browsing = compact and self.b_trail.isChecked()
        self.devices.setVisible(not browsing)
        self.device_empty.setVisible(not browsing and not self.device_model.rows)
        self.device_paging.setVisible(not browsing)
        self.b_source.setText("Source" if self.narrow else "Open source log")
        self.b_others.setText("Who else?" if not self.narrow and self.width() < 900 else "Who else was here?")
        if self.identity.toolTip():
            self.identity.setText("An address match does not prove one physical device or its owner." if compact else self.identity.toolTip())
        self.timeline.setVisible(not compact and not self.narrow)
        if self.map_note.toolTip():
            self.map_note.setText("Receiver positions · complete archive" if compact or self.narrow else self.map_note.toolTip())
        self._layout_detail()
        self._show_encounter()
        filters_only = self.b_filters.isChecked() and self.height() < 760
        self.body.setVisible(not filters_only)
        self.b_filters.setText("Show results" if filters_only else "More filters")

    def _arrange_filters(self):
        mode = "narrow" if self.narrow else "compact" if self.width() < 780 else "wide"
        if getattr(self, "_filter_layout", None) == mode:
            return
        self._filter_layout = mode
        for field in (self.search_box, self.source_box, self.protocol, self.b_filters):
            self.filter_grid.removeWidget(field)
        for field in (self.protocol, self.b_filters):
            self.type_row.removeWidget(field)
        for column in range(4):
            self.filter_grid.setColumnStretch(column, 0)
        if mode == "narrow":
            self.filter_grid.addWidget(self.search_box, 0, 0, 1, 2)
            self.filter_grid.addWidget(self.source_box, 1, 0, 1, 2)
            self.filter_grid.addWidget(self.protocol, 2, 0)
            self.filter_grid.addWidget(self.b_filters, 2, 1)
            self.filter_grid.setColumnStretch(0, 1)
            self.filter_grid.setColumnStretch(1, 1)
        elif mode == "compact":
            # The short-window navigation rail can leave only 668px for this
            # page. Reuse the type row instead of adding vertical controls.
            self.filter_grid.addWidget(self.search_box, 0, 0)
            self.filter_grid.addWidget(self.source_box, 0, 1)
            self.type_row.addWidget(self.protocol)
            self.type_row.addWidget(self.b_filters)
            self.filter_grid.setColumnStretch(0, 3)
            self.filter_grid.setColumnStretch(1, 2)
        else:
            for index, field in enumerate((self.search_box, self.source_box, self.protocol, self.b_filters)):
                self.filter_grid.addWidget(field, 0, index)
            self.filter_grid.setColumnStretch(0, 3)
            self.filter_grid.setColumnStretch(1, 2)

    def set_shape(self, shape):
        super().set_shape(shape)
        self._arrange_filters()
        self.marks_changed()
        self.b_cancel.setText("Cancel" if self.narrow else "Cancel indexing")
        grid = self.advanced_grid
        while grid.count():
            grid.takeAt(0)
        self.radius_label.setVisible(self.narrow)
        if self.narrow:
            positions = ((self.time_enabled, 0, 0), (self.since, 0, 1), (self.to_label, 1, 0),
                         (self.until, 1, 1), (self.place_enabled, 2, 0), (self.latitude, 3, 0),
                         (self.longitude, 3, 1), (self.radius_label, 4, 0), (self.radius, 4, 1),
                         (self.b_area, 5, 0), (self.b_clear, 5, 1))
        else:
            positions = ((self.time_enabled, 0, 0), (self.since, 0, 1), (self.to_label, 0, 2),
                         (self.until, 0, 3), (self.place_enabled, 1, 0), (self.latitude, 1, 1),
                         (self.longitude, 1, 2), (self.radius, 1, 3), (self.b_area, 2, 0), (self.b_clear, 2, 2))
        for field, row, col in positions:
            grid.addWidget(field, row, col)
        self._layout_detail()
        self._fit_height()
        self._fit_moment()
