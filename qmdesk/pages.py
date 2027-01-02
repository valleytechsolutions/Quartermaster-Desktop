"""Logs, the API keys card of Settings, and About. Shared table helpers."""

from functools import partial
import threading
import time
from pathlib import Path

from PySide6.QtCore import (QAbstractTableModel, QEvent, QItemSelection, QItemSelectionModel, QModelIndex, QObject,
                            Qt, QTimer, QUrl)
from PySide6.QtGui import QColor, QDesktopServices, QFont, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QComboBox, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QMenu, QMessageBox, QProgressBar, QStackedWidget, QTableView, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from quartermaster import accounts

from . import __version__, importlogs, logbook, sendlogs, sightings, theme, tilecache
from .logview import LogAnalyzer
from . import widgets
from .widgets import BackgroundRead, Chip, ElideLabel, EmptyHint, FitLabel, Page, TabButton, button, card, fmt_size, label


# Also used by the pages that still have small item-based tables.
filling = widgets.filling


def table(columns, stretch=0):
    t = QTableWidget(0, len(columns))
    t.setHorizontalHeaderLabels(columns)
    return _style_table(t, stretch)


def _style_table(t, stretch=0):
    t.verticalHeader().hide()
    t.verticalHeader().setDefaultSectionSize(28)
    t.setShowGrid(False)
    t.setAlternatingRowColors(True)
    t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    t.horizontalHeader().setSectionResizeMode(stretch, QHeaderView.ResizeMode.Stretch)
    return t


class ColumnFitter(QObject):
    """Keeps a table from scrolling sideways: when its columns do not fit, the least useful ones step aside, and
    come back when there is room. `order` lists the columns from most to least useful; columns not in it stay."""

    def __init__(self, table, order, widths=None):
        super().__init__(table)
        self.table, self.order, self.widths = table, list(order), dict(widths or {})
        self.user_hidden = set()
        self.heads = {}         # each header's width, from when it was shown: Qt gives 0 for a hidden one
        # The fitter belongs to the table, so destroying the table also cancels a pending fit.
        self._fit_timer = QTimer(self)
        self._fit_timer.setSingleShot(True)
        self._fit_timer.setInterval(0)
        self._fit_timer.timeout.connect(self.fit)
        table.viewport().installEventFilter(self)
        model = table.model()
        for signal in (model.rowsInserted, model.modelReset, model.layoutChanged):
            signal.connect(self._fit_timer.start)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Resize:
            self._fit_timer.start()
        return False

    def after_fill(self):
        # A refill can finish before the deferred resize event. Complete the
        # pending fit once at the end of the batch, never once per cell.
        if self.table.isVisible() and self._fit_timer.isActive():
            self._fit_timer.stop()
            self.fit()

    def fit(self):
        t = self.table
        room = t.viewport().width()
        if room <= 0:
            return
        header = t.horizontalHeader()
        need = {}
        for c in range(header.count()):
            if not t.isColumnHidden(c):
                self.heads[c] = header.sectionSizeHint(c)
            need[c] = self.widths.get(c) or max(t.sizeHintForColumn(c), self.heads.get(c, 0))
        count = header.count()
        keep = [c for c in range(count) if c not in self.order]
        used = sum(need[c] for c in keep)
        shown = set(keep)
        for c in self.order:
            if c in self.user_hidden:
                continue
            if used + need[c] <= room or c == self.order[0]:
                shown.add(c)
                used += need[c]
        for c in range(count):
            hide = c not in shown
            if t.isColumnHidden(c) != hide:
                t.setColumnHidden(c, hide)
        # The header fits now, but Qt can retain the previous scroll range
        # for one more event loop turn, leaving the first frame offset.
        if t.horizontalScrollBar().maximum():
            t.updateGeometries()


def fit_columns(table, order, widths=None):
    """See ColumnFitter."""
    table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    table._fitter = ColumnFitter(table, order, widths)
    return table._fitter


def cell(text, color=None, mono=False):
    item = QTableWidgetItem(str(text))
    if color:
        item.setForeground(QColor(color))
    if mono:
        item.setFont(theme.mono_font(9.5))
    return item


def page_layout(page):
    lay = QVBoxLayout(page)
    lay.setContentsMargins(16, 14, 16, 14)
    lay.setSpacing(12)
    return lay


KIND_COLORS = {"Wi-Fi + BT": theme.WIFI_COLOR, "Aircraft": theme.CYAN, "Mesh": theme.GREEN, "LoRa packets": theme.GREEN}
SITE_COLUMNS = ((4, "wigle"), (5, "wdgwars"), (6, "wardrift"))
# The Logs page's tabs: (key, name, the kinds of file in it, where the analyzer opens, how the tab introduces itself).
LOG_TABS = (
    ("all", "All logs", None, None, ""),
    ("drives", "Wardrives", ("Wi-Fi + BT", "Local Wi-Fi + BT"), None,
     "The Wi-Fi and Bluetooth log of every wardrive, and the logs you imported. Open one to see everything in it."),
    ("aircraft", "Aircraft", ("Aircraft",), "aircraft",
     "Every log of aircraft. Listening on the RTL-SDR tab saves one when you stop and every hour; a wardrive saves its "
     "own. They upload to WDGWars and Wardrift."),
    ("lora", "LoRa", ("Mesh", "LoRa packets"), "lora",
     "Every log of LoRa nodes. Listening saves one every hour, when it ends and with Save now on the LoRa page; a "
     "wardrive saves its own. The nodes upload to WDGWars, which needs their own position, and to Wardrift. Packets "
     "stay on this computer."))
TAB_EMPTY = {"drives": "No wardrive logs yet. Start one on the Wardrive page.",
             "aircraft": "No aircraft logs yet. Listen on the RTL-SDR tab and the aircraft heard are saved here.",
             "lora": "No LoRa logs yet. Plug in a LoRa radio and the nodes it hears are saved here."}
# A site's cell on the Logs page: (what it says, its colour).
CELL_LOOK = {sendlogs.SENT: ("✓ sent", "GREEN"), sendlogs.REFUSED: ("refused", "RED"),
             sendlogs.WAITING: ("waiting", "MUTED"), sendlogs.NO_KEY: ("no key", "FAINT"),
             sendlogs.SENDING: ("sending…", "GOLD"), sendlogs.QUEUED: ("queued", "GOLD"), sendlogs.NOT_FOR: ("—", "FAINT")}


class UploadBar(QFrame):
    """Above the logs: how the uploads stand in one line, and Upload all (or Add keys, when there are none)."""

    def __init__(self, page):
        super().__init__()
        self.page = page
        self.setObjectName("card")
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 8, 8, 8)
        row.setSpacing(10)
        self.dot = QLabel("●")
        self.dot.setFont(theme.ui_font(11))
        row.addWidget(self.dot)
        words = QVBoxLayout()
        words.setSpacing(0)
        self.head = ElideLabel("")
        self.head.setFont(theme.ui_font(10, QFont.Weight.DemiBold))
        self.sub = ElideLabel("")
        self.sub.setObjectName("muted")
        self.sub.setFont(theme.ui_font(8.5))
        words.addWidget(self.head)
        words.addWidget(self.sub)
        row.addLayout(words, 1)
        self.b_keys = button("Add keys", None, self.page.add_keys)
        self.b_keys.setToolTip("Settings › API Keys: paste a WiGLE, WDGWars or Wardrift key")
        self.b_all = button("Upload all", "primary")
        self.b_all.setToolTip("Choose all eligible destinations or one site for every finished log")
        all_menu = QMenu(self.b_all)
        all_menu.aboutToShow.connect(lambda: self.page._fill_upload_menu(all_menu))
        self.b_all.setMenu(all_menu)
        row.addWidget(self.b_keys)
        row.addWidget(self.b_all)
        self._look = None

    def show_state(self, head, sub, color, keys, pending, busy):
        look = (head, sub, color, keys, pending, busy)
        if look == self._look:
            return
        self._look = look
        self.head.setText(head)
        self.sub.setText(sub)
        self.sub.setVisible(bool(sub))
        self.dot.setStyleSheet("color: %s;" % color)
        self.b_keys.setVisible(not keys)
        self.b_all.setVisible(bool(keys))
        self.b_all.setEnabled(bool(pending) and not busy)


class ImportBar(QFrame):
    """Over the logs while an import runs: what it is reading, how far it is, and Stop."""

    def __init__(self, page):
        super().__init__()
        self.page = page
        self.setObjectName("card")
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 8, 8, 8)
        row.setSpacing(10)
        words = QVBoxLayout()
        words.setSpacing(4)
        self.head = ElideLabel("Importing…")
        self.head.setFont(theme.ui_font(10, QFont.Weight.DemiBold))
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(6)
        words.addWidget(self.head)
        words.addWidget(self.bar)
        row.addLayout(words, 1)
        self.b_stop = button("Stop", None, page.stop_import)
        self.b_stop.setToolTip("Stop importing. Logs already finished stay; the one being read is left out.")
        row.addWidget(self.b_stop)
        self.hide()

    def show_progress(self, text, fraction):
        self.head.setText(text)
        if fraction is None:
            self.bar.setRange(0, 0)         # busy: unpacking a big archive
        else:
            self.bar.setRange(0, 1000)
            self.bar.setValue(int(max(0.0, min(1.0, fraction)) * 1000))


def imported_tip(f):
    """What an imported log is: where it came from and what it holds."""
    m = f.get("imported") or {}
    lines = ["Imported %s" % (m.get("format") or "log")]
    if m.get("drive"):
        lines.append("Drive: %s" % m["drive"])
    if m.get("device"):
        lines.append("Device: %s" % m["device"])
    if m.get("from"):
        lines.append("From: %s" % m["from"])
    if m.get("rows"):
        lines.append("{:,} sightings: {:,} Wi-Fi, {:,} Bluetooth{}".format(
            m.get("rows", 0), m.get("wifi", 0), m.get("bluetooth", 0),
            ", {:,} cell towers".format(m["cells"]) if m.get("cells") else ""))
    if m.get("start"):
        lines.append("Started %s" % time.strftime("%Y-%m-%d %H:%M", time.localtime(m["start"])))
    return "\n".join(lines)


def matches_log_search(file, query):
    """Search directory metadata only; never open recordings while typing."""
    words = str(query).casefold().split()
    if not words:
        return True
    meta = file.get("imported") or {}
    fields = [file.get("name", ""), file.get("kind", ""),
              *(str(meta.get(key) or "") for key in ("drive", "device", "format", "from"))]
    for stamp in (file.get("mtime"), meta.get("start")):
        try:
            if stamp is not None:
                fields.append(time.strftime("%Y-%m-%d %H:%M", time.localtime(float(stamp))))
        except (ValueError, TypeError, OverflowError, OSError):
            pass
    text = " ".join(fields).casefold()
    compact = text.replace("-", "").replace("/", "")
    return all(word in text or (normalized and normalized in compact)
               for word in words for normalized in (word.replace("-", "").replace("/", ""),))


class LogRows(QAbstractTableModel):
    """Hold the directory snapshot once. Format only the cells Qt requests."""

    columns = ("Log", "Kind", "Size", "Saved", "WiGLE", "WDGWars", "Wardrift")
    listen_columns = ("Started", "Heard", "Size", "From", "WiGLE", "WDGWars", "Wardrift")

    def __init__(self, parent):
        super().__init__(parent)
        self.listens = False        # the Aircraft and LoRa tabs say what was heard, and when
        self._held = {}
        self.files, self.cells, self.sendable = [], {}, set()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.files)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.columns)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return (self.listen_columns if self.listens else self.columns)[section]

    def _heard(self, f):
        """(what was heard, where from) for an aircraft or LoRa log. Its table is read once, when its row shows."""
        found = self._held.get(f["name"])
        if found is None or found[0] != f["stamp"]:
            if len(self._held) >= sendlogs.DISPLAY_LIMIT:
                self._held.clear()
            found = self._held[f["name"]] = f["stamp"], logbook.held(f["path"])
        held = found[1]
        source = "Wardrive" if f.get("drive") else "Listening"
        if f["kind"] == "LoRa packets":
            return "packets only", source
        if held is None:
            return f["kind"], source
        what = "aircraft" if f["kind"] == "Aircraft" else "node" if held["count"] == 1 else "nodes"
        words = "{:,} {}".format(held["count"], what)
        if held["placed"]:
            words += " · {:,} mapped".format(held["placed"])
        minutes = round(held["seconds"] / 60)
        if minutes:
            source += " · " + ("%d min" % minutes if minutes < 60 else "%d h %02d min" % divmod(minutes, 60))
        return words, source

    def _listen_tip(self, f):
        lines = [f["name"]] + [other["name"] for other in f.get("with", ())]
        held = self._held.get(f["name"], (None, None))[1]
        if held and held["placed"]:
            lines.append("%d of them gave their position" % held["placed"] if f["kind"] == "Mesh" else
                         "%d of them have a position" % held["placed"])
        if held and held["packets"]:
            lines.append("{:,} packets from these nodes".format(held["packets"]))
        return "\n".join(lines)

    def replace(self, files, cells, sendable, changed=None):
        if changed is None:
            self.beginResetModel()
        self.files, self.cells, self.sendable = files, cells, sendable
        if changed is None:
            self.endResetModel()
        elif changed:
            self.dataChanged.emit(self.index(changed[0], 0), self.index(changed[-1], len(self.columns) - 1))

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        col = index.column()
        f = self.files[index.row()]
        imported = f.get("imported") is not None
        if role == Qt.ItemDataRole.FontRole and col == 0 and not self.listens:
            return theme.mono_font(9.5)
        if role not in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ForegroundRole, Qt.ItemDataRole.ToolTipRole):
            return None
        if col >= 4:
            service = SITE_COLUMNS[col - 4][1]
            text, color, tip = self._site_cell(f, service, self.cells[f["name"]].get(service))
            if role == Qt.ItemDataRole.ToolTipRole:
                return tip
            return text if role == Qt.ItemDataRole.DisplayRole else QColor(color)
        if self.listens:
            if role == Qt.ItemDataRole.ToolTipRole:
                return self._listen_tip(f)
            if role == Qt.ItemDataRole.ForegroundRole:
                return QColor(theme.GOLD if col == 0 and f["active"] else KIND_COLORS[f["kind"]]) if col < 2 and (
                    col or f["active"]) else None
            if col == 0:
                begun = logbook.started(f["name"]) or f["mtime"]
                return time.strftime("%a %Y-%m-%d %H:%M", time.localtime(begun)) + (
                    "  (recording)" if f["active"] else "")
            return fmt_size(f["size"]) if col == 2 else self._heard(f)[0 if col == 1 else 1]
        if role == Qt.ItemDataRole.ToolTipRole:
            return imported_tip(f) if imported and col < 2 else None
        if role == Qt.ItemDataRole.ForegroundRole:
            if col == 0 and f["active"]:
                return QColor(theme.GOLD)
            if col == 1:
                return QColor(theme.VIOLET if imported else KIND_COLORS[f["kind"]])
            return None
        if col == 0:
            return f["name"] + ("  (recording)" if f["active"] else "")
        if col == 1:
            return "Imported" if imported else f["kind"]
        if col == 2:
            return fmt_size(f["size"])
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(f["mtime"]))

    def _site_cell(self, f, service, state):
        if f.get("imported") is not None:
            return "—", theme.FAINT, ("Imported from another device: it feeds Analyze, the Alerts map and Sightings "
                                      "here, but it is never uploaded. The device that made it most likely uploaded "
                                      "it already.")
        word, detail = state
        site = accounts.SERVICE_NAMES[service]
        if f["kind"] == "LoRa packets" or (word == sendlogs.NOT_FOR and not detail):
            return "—", theme.FAINT, None
        if f["active"]:
            return "recording", theme.FAINT, "Uploads once the drive is over"
        text, color = CELL_LOOK[word]
        if word == sendlogs.SENDING and detail == "Checking queued job":
            text = "checking…"
        if word in (sendlogs.WAITING, sendlogs.REFUSED) and f["name"] not in self.sendable:
            text, color = "empty", "FAINT"
            detail = "Nothing in this log to send"
        tips = {sendlogs.WAITING: "Not on %s yet. Tap to upload it now." % site,
                sendlogs.REFUSED: "%s refused it. Tap to try again." % site,
                sendlogs.NO_KEY: "No %s key yet. Tap to add one in Settings › API Keys." % site,
                sendlogs.SENT: "On %s." % site, sendlogs.SENDING: "Sending to %s…" % site,
                sendlogs.QUEUED: "Goes to %s next." % site}
        tip = tips.get(word, "")
        if word == sendlogs.SENDING and detail == "Checking queued job":
            tip = "Checking the job already accepted by %s." % site
        if detail and detail not in tip:
            tip = "%s\n%s" % (tip, detail) if tip else detail
        return text, getattr(theme, color), tip


class LogsPage(Page):
    """Every log on this computer. Open one (or pick several to merge them) to analyze everything in it, one kind of
    radio at a time; delete the ones you no longer want."""

    title = "Logs"

    def __init__(self, ctl, parent=None):
        super().__init__(ctl, parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.stack = QStackedWidget()
        outer.addWidget(self.stack)

        lst = QWidget()
        lay = page_layout(lst)
        self.tab = "all"
        self.tab_buttons = {}
        tab_row = QFrame()
        tab_row.setObjectName("tabRow")
        tab_lay = QHBoxLayout(tab_row)
        tab_lay.setContentsMargins(0, 0, 0, 0)
        tab_lay.setSpacing(4)
        group = QButtonGroup(self)
        group.setExclusive(True)
        for key, name, _kinds, _section, _words in LOG_TABS:
            b = TabButton(name)
            b.clicked.connect(lambda _=False, key=key: self.open_tab(key))
            group.addButton(b)
            tab_lay.addWidget(b)
            self.tab_buttons[key] = b
        self.tab_buttons["all"].setChecked(True)
        lay.addWidget(tab_row)
        self.intro = label("Open a log to see everything in it: Wi-Fi, Bluetooth, cell towers, LoRa, aircraft and "
                            "every alert, each with its own list, filters and map. Pick several to merge them. "
                            "WiGLE logs upload to WiGLE, WDGWars and Wardrift; aircraft and mesh logs to WDGWars "
                            "and Wardrift. Import brings in logs from your other devices and other wardrivers.",
                            "help", 9.5, wrap=True)
        self.intro_all = self.intro.text()
        lay.addWidget(self.intro)
        self.bar = UploadBar(self)
        lay.addWidget(self.bar)
        self.import_bar = ImportBar(self)
        lay.addWidget(self.import_bar)
        self.recovery_notice = label("Interrupted recording files were preserved for review. They are not upload candidates.",
                                     "help", 9, wrap=True)
        self.recovery_notice.hide()
        lay.addWidget(self.recovery_notice)
        self.b_recovery = button("Open recovery files", None, self.open_recovery)
        self.b_recovery.hide()
        lay.addWidget(self.b_recovery, 0, Qt.AlignmentFlag.AlignLeft)
        self.table = QTableView()
        self.rows = LogRows(self.table)
        self.table.setModel(self.rows)
        _style_table(self.table)
        self.table.horizontalHeader().setResizeContentsPrecision(32)
        # The name ends in … (middle) before a site's column steps aside: what is uploaded matters more.
        fit_columns(self.table, (0, 4, 5, 6, 3, 1, 2), widths={0: 230})
        self.table_hint = EmptyHint(self.table, "No logs yet. Every wardrive writes one here, and so do Aircraft and "
                                                "LoRa while they listen.")
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setTextElideMode(Qt.TextElideMode.ElideMiddle)     # keep .wigle / .aircraft / .mesh in view
        self.table.doubleClicked.connect(lambda i: self._double_clicked(i.row(), i.column()))
        self.table.clicked.connect(lambda i: self._clicked(i.row(), i.column()))
        self.table.selectionModel().selectionChanged.connect(self._selection_changed)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._menu)
        tools = self.tools = QHBoxLayout()
        tools.setSpacing(8)
        self.b_open = button("Open", "primary", lambda: self.open_logs())
        self.b_upload = button("Upload")
        self.b_upload.setToolTip("Choose all eligible destinations or one site for the selected logs")
        selected_menu = QMenu(self.b_upload)
        selected_menu.aboutToShow.connect(lambda: self._fill_upload_menu(selected_menu, self._selected()))
        self.b_upload.setMenu(selected_menu)
        self.b_report = button("Drive report", None, self.analyze)
        self.b_report.setToolTip("Select one Wi-Fi log for a drive report")
        self.b_history = button("Device history", None, self.device_history)
        self.b_history.setToolTip("Browse every Wi-Fi/Bluetooth identifier in this log and its other local encounters")
        self.b_delete = button("Delete…", "danger", lambda: self.delete())
        self.b_export = button("Export", None, self.export)
        self.b_export.setToolTip("Save the picked Wi-Fi logs for Google Earth (KML), GPS tools (GPX) or web maps "
                                 "(GeoJSON)")
        self.b_folder = button("Open folder", None, self.open_folder)
        self.b_import = button("Import…", None, self._import_menu)
        self.b_import.setToolTip("Bring in wardrive logs from your other devices or other wardrivers: WiGLE CSV, "
                                 "Kismet, NetStumbler, GPX, KML, Biscuit backups and more, zipped or not")
        self.show_pick = QComboBox()
        for text, data in (("All logs", "all"), ("This computer", "own"), ("Imported", "imported")):
            self.show_pick.addItem(text, data)
        self.show_pick.setToolTip("Which logs to list: all of them, the ones this computer made, or imported ones")
        self.show_pick.currentIndexChanged.connect(self._show_changed)
        for b in (self.b_open, self.b_upload, self.b_report, self.b_export, self.b_delete):
            tools.addWidget(b)
        tools.addStretch(1)
        tools.addWidget(self.show_pick)
        tools.addWidget(self.b_import)
        tools.addWidget(self.b_folder)
        # A portrait screen: Drive report, Export and Open folder go under More, so the tools keep to one line.
        self.b_more = button("More", None, self._more)
        self.b_more.setToolTip("Drive report, Export, Import, which logs to show, and the logs folder")
        self.b_more.hide()
        tools.addWidget(self.b_more)
        lay.addLayout(tools)
        search_row = QHBoxLayout()
        self.log_search = QLineEdit()
        self.log_search.setPlaceholderText("Find a log by date, filename or recorder…")
        self.log_search.setAccessibleName("Search saved logs")
        self.log_search.setToolTip("Search filenames, saved dates, radio kind and imported drive/device details. "
                                  "For example: 2026-10-08 biscuit. All words must match. This does not upload logs.")
        self.log_search.setClearButtonEnabled(True)
        self.log_search.setMaxLength(256)
        self.log_search.setMinimumWidth(80)
        self.log_count = label("", "muted", 8.5)
        search_row.addWidget(self.log_search, 1)
        search_row.addWidget(self.log_count)
        search_row.addWidget(self.b_history)
        lay.addLayout(search_row)
        self.drop_hint = label("", size=9, wrap=True)
        self.drop_hint.setAccessibleName("Import local wardrive logs by dragging and dropping files or folders")
        self.drop_hint.setToolTip("Drop local log files, Biscuit Manager backups, ZIP or other supported archives, "
                                 "or a whole folder. Files are copied into your local library; originals stay in place. "
                                 "Website links are not imported. For large collections, drop the folder.")
        self._drop_state = None
        lay.addWidget(self.drop_hint)
        lay.addWidget(self.table, 1)
        self.hint = label("Double-click a log to open it. Tap a log's WiGLE, WDGWars or Wardrift cell, or pick logs "
                          "and press Upload, to send them now. Ctrl or Shift + click picks several. Export saves "
                          "Wi-Fi logs for Google Earth (KML), GPS tools (GPX) or web maps (GeoJSON).", "muted", 8.5,
                          wrap=True)
        self.hint_all = self.hint.text()
        lay.addWidget(self.hint)
        self.stack.addWidget(lst)

        self.analyzer = LogAnalyzer(root=ctl.root, toast=lambda *a, **k: self.window().toast(*a, **k))
        self.analyzer.back.connect(self.show_list)
        self.analyzer.report.connect(self._drive_report)
        self.analyzer.history.connect(lambda paths, kind, address: self.window().device_history(paths, kind, address))
        self.analyzer.upload.connect(lambda paths: self.upload(names=[Path(p).name for p in paths]))
        holder = QWidget()
        hl = QVBoxLayout(holder)
        hl.setContentsMargins(16, 12, 16, 12)
        hl.addWidget(self.analyzer)
        self.stack.addWidget(holder)

        QShortcut(QKeySequence(QKeySequence.StandardKey.Delete), self.table, activated=self.delete,
                  context=Qt.ShortcutContext.WidgetShortcut)
        QShortcut(QKeySequence(Qt.Key.Key_Return), self.table, activated=self.open_logs,
                  context=Qt.ShortcutContext.WidgetShortcut)
        QShortcut(QKeySequence(Qt.Key.Key_Escape), self, activated=self.show_list)
        QShortcut(QKeySequence(QKeySequence.StandardKey.Find), lst, activated=self._focus_log_search,
                  context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(180)
        self._search_timer.timeout.connect(self._filter_logs)
        self.log_search.textChanged.connect(lambda _: self._search_timer.start())
        self.log_search.returnPressed.connect(self._select_search_result)
        self._catalog_result = None
        self._tab_names = set()
        self._tab_section = None    # the analyzer section a tab asked for last
        self._sig = None
        self._paths = []
        self._sendable = set()
        self.indicator = {}
        self._file_cache = {}
        self._large_library = False
        self._listing = BackgroundRead(self)
        self._next_check = 0.0
        self._listing.ready.connect(self._display)
        self._restore = None
        self._idle = QTimer(self)
        self._idle.setSingleShot(True)
        self._idle.timeout.connect(self._release_hidden)
        self._asks = []             # (ticket, names, what was said) of uploads asked for here and not yet over
        self._importing = None      # {"progress": (text, fraction), "result", "error", "cancel"} while one runs
        self._selection_changed()
        # QAbstractItemView otherwise consumes drops over its viewport. Route
        # every list drop through the same importer, without changing selection.
        for target in (self, lst, self.table.viewport(), self.drop_hint, self.b_import):
            target.setAcceptDrops(True)
            target.installEventFilter(self)
        self._drop_look()

    # The tabs: every log, the wardrives, and what was heard of aircraft and of LoRa
    def open_tab(self, key):
        if key == self.tab or key not in self.tab_buttons:
            return
        self.tab = key
        self.tab_buttons[key].setChecked(True)
        self.intro.setText(next(tab[4] for tab in LOG_TABS if tab[0] == key) or self.intro_all)
        self.hint.setText("Double-click a log to open it. Tap its WDGWars or Wardrift cell, or pick logs and press "
                          "Upload, to send them now." if key in ("aircraft", "lora") else self.hint_all)
        self.table.clearSelection()
        self.rows.replace([], {}, set())
        self._paths, self._sig = [], None
        self.rows.listens = listens = key in ("aircraft", "lora")
        fitter = self.table._fitter
        # WiGLE takes neither kind. There, what was heard matters more than where it has gone.
        fitter.order = [0, 1, 5, 6, 3, 2, 4] if listens else [0, 4, 5, 6, 3, 1, 2]
        fitter.widths = {0: 170} if listens else {0: 230}
        fitter.user_hidden = {4} if listens else set()
        fitter.heads.clear()
        self._fit_tools()
        if self._catalog_result is not None:
            self._display(self._catalog_result)
        else:
            self.refresh()
        fitter.fit()
        self.table.scrollToTop()

    @staticmethod
    def _in_tab(files, key):
        """The files of one tab. LoRa nodes and the packets of the same listen are one row there."""
        kinds = next(tab[2] for tab in LOG_TABS if tab[0] == key)
        if kinds is None:
            return files
        drives = {logbook.drive_of(f["name"]) for f in files if f["kind"] == "Wi-Fi + BT"}
        found = [f for f in files if f["kind"] in kinds]
        if key == "drives":
            return found
        found = [dict(f, drive=logbook.drive_of(f["name"]).split("-part")[0] in drives) for f in found]
        if key == "lora":
            nodes = {logbook.drive_of(f["name"]): f for f in found if f["kind"] == "Mesh"}
            alone = []
            for f in found:
                main = nodes.get(logbook.drive_of(f["name"]))
                if main is None or main is f:
                    alone.append(f)
                else:
                    main["with"] = [f]
                    main["active"] = main["active"] or f["active"]
            found = alone
        return sorted(found, key=lambda f: (f["active"], f["name"]), reverse=True)

    def _selected(self):
        rows = sorted({i.row() for i in self.table.selectionModel().selectedRows()})
        return [self._paths[r] for r in rows if r < len(self._paths)]

    def _selection_changed(self):
        picked = self._selected()
        self.b_open.setEnabled(bool(picked) or bool(self._paths))
        self.b_open.setText("Open %d merged" % len(picked) if len(picked) > 1 else "Open")
        self.b_delete.setEnabled(bool(picked) and not all(f["active"] for f in picked))
        self.b_upload.setEnabled(any(f["name"] in self._sendable for f in picked))
        n = sum(1 for f in picked if f["name"] in self._sendable)
        self.b_upload.setText("Upload %d" % n if n > 1 and self.shape != "narrow" else "Upload")
        self.b_report.setEnabled(len(picked) <= 1 and any(f["kind"] == "Wi-Fi + BT"
                                                          for f in (picked or self._paths)))
        self.b_export.setEnabled(any(f["kind"] == "Wi-Fi + BT" for f in (picked or self._paths)))
        self.b_history.setEnabled(len(picked) <= 1 and bool(picked or self._paths) and not self.rows.listens)

    # Opening
    def open_logs(self, files=None):
        files = files or self._selected() or self._paths[:1]
        if not files:
            return
        section = next(tab[3] for tab in LOG_TABS if tab[0] == self.tab)
        if section or self._tab_section:
            self.analyzer.current = section or "overview"
        self._tab_section = section
        self.open_paths([f["path"] for f in files])

    def open_paths(self, paths, identity=None):
        self._listing.discard = True
        if identity is None:
            self.analyzer.open(paths)
        else:
            self.analyzer.open(paths, identity=identity)
        self.stack.setCurrentIndex(1)

    def device_history(self):
        picked = self._selected() or self._paths[:1]
        if picked and hasattr(self.window(), "device_history"):
            self.window().device_history([picked[0]["path"]])

    def _double_clicked(self, row, col):
        if not self._site_at(row, col):
            self.open_logs()

    def _clicked(self, row, col):
        """A tap on a log's WiGLE, WDGWars or Wardrift cell sends that log now, unless that site already has it."""
        service = self._site_at(row, col)
        if not service or row >= len(self._paths):
            return
        f = self._paths[row]
        word = self.ctl.uploader.cells(f["name"]).get(service, ("", ""))[0]
        if word in (sendlogs.WAITING, sendlogs.REFUSED):
            self.upload([f], service=service)
        elif word == sendlogs.NO_KEY:
            self.window().toast("Add your %s key, then tap the log again" % accounts.SERVICE_NAMES[service],
                                theme.AMBER, 5)
            self.add_keys()

    def _site_at(self, row, col):
        """The site whose cell this is, when it is one a tap can send."""
        service = dict(SITE_COLUMNS).get(col)
        if service is None or row < 0 or row >= len(self._paths) or self._paths[row]["name"] not in self._sendable:
            return None
        return service

    # Uploading
    def _fill_upload_menu(self, menu, files=None):
        """Capture this selection; destination choices never change Auto or earlier queued work."""
        menu.clear()
        selected = None if files is None else list(files)
        ready = set(accounts.ready(self.ctl.accounts()))
        eligible = set(sendlogs.uploads.SERVICES) if selected is None else {
            site for f in selected if f["name"] in self._sendable for site in sendlogs.uploads.sites(f["name"])}

        def choose(site):
            if selected is None:
                return self.upload_all(service=site)
            return self.upload(selected, service=site)

        action = menu.addAction("All eligible destinations", lambda: choose(None))
        action.setData(None)
        action.setEnabled(bool(eligible & ready))
        menu.addSeparator()
        for service in sendlogs.uploads.SERVICES:
            if service not in eligible:
                continue
            text = accounts.SERVICE_NAMES[service] + (" — no key saved" if service not in ready else "")
            action = menu.addAction(text, lambda _checked=False, site=service: choose(site))
            action.setData(service)
            action.setEnabled(service in ready)
        menu.addSeparator()
        menu.addAction("Automatic uploads and earlier queued work continue unchanged").setEnabled(False)

    def upload(self, files=None, names=None, *, service=None):
        """Send the picked logs (or these) now to every site with a key that lacks them."""
        if names is None:
            names = [f["name"] for f in (files or self._selected())]
        if self.stack.currentIndex() != 0:
            # The table stays asleep while a log is open. Check the list on demand.
            self._sendable = self.ctl.uploader.sendable()
        names = [n for n in names if n in self._sendable]
        window = self.window()
        if not names:
            window.toast("Nothing to upload: a log goes once it is finished and holds something", theme.AMBER, 5)
            return None
        ready = accounts.ready(self.ctl.accounts())
        if service is not None and service not in ready:
            window.toast("Add your %s key first" % accounts.SERVICE_NAMES[service], theme.AMBER, 5)
            return None
        if not ready:
            self.add_keys(ask=True)
            return None
        pending = set(self.ctl.uploader.pending(service=service))
        if not any(n in pending for n in names):
            window.toast("No pending upload for this destination" if service is not None else
                         "Already on every site with a key", theme.GREEN)
            return None
        names = [n for n in names if n in pending]
        ticket = self.ctl.upload_now(names, service=service)
        what = names[0] if len(names) == 1 else "%d logs" % len(names)
        self._asks.append((ticket, names, what, service))
        window.toast("Uploading %s%s…" % (what, " to " + accounts.SERVICE_NAMES[service] if service else ""))
        self._sig = None
        self.refresh()
        return ticket

    def upload_all(self, *, service=None):
        """Every log of this tab that a site with a key still lacks, refused ones given another try."""
        pending = self.ctl.uploader.pending(service=service)
        if self.tab != "all":
            pending = [name for name in pending if name in self._tab_names]
        if not pending:
            self.window().toast("No pending uploads for this destination" if service else
                                "Every log is already uploaded", theme.GREEN)
            return None
        ticket = self.ctl.upload_now(pending if self.tab != "all" else None, service=service)
        what = "%d log%s" % (len(pending), "" if len(pending) == 1 else "s")
        self._asks.append((ticket, pending, what, service))
        self.window().toast("Uploading %s%s…" % (what, " to " + accounts.SERVICE_NAMES[service] if service else ""))
        self._sig = None
        self.refresh()
        return ticket

    def add_keys(self, ask=False):
        window = self.window()
        if ask:
            window.toast("Add a WiGLE, WDGWars or Wardrift key first, then upload", theme.AMBER, 5)
        if hasattr(window, "open_api_keys"):
            window.open_api_keys()

    def _report_uploads(self):
        """Says how each upload asked for here went, once the pass that took it is over."""
        up = self.ctl.uploader
        left = []
        for ticket, names, what, service in self._asks:
            if not up.served(ticket):
                left.append((ticket, names, what, service))
                continue
            words, look = sendlogs.outcome_words(up, names, service=service)
            if len(names) > 1:
                words = "Upload of %s: %s" % (what, words)
            elif look == "ok":
                words = "%s · %s" % (words, what)
            else:
                words = "%s not uploaded: %s" % (what, words)
            color = {"ok": theme.GREEN, "warn": theme.AMBER, "bad": theme.RED}[look]
            self.window().toast(words, color, 6)
        self._asks = left

    def _bar_state(self, st, pending):
        up = self.ctl.uploader
        keys = st["keys"]
        busy = st["uploading"] or bool(up.asked())
        if not keys:
            return ("No upload keys yet", "Add a WiGLE, WDGWars or Wardrift key to send your logs.", theme.FAINT,
                    keys, [], busy)
        sites = [s["name"] for s in st["services"].values() if s["configured"]]
        to = "To " + ", ".join(sites)
        if st.get("queue_error"):
            return ("Uploads paused", st["queue_error"], theme.AMBER, keys, pending, busy)
        if st["uploading"] and st["current"]:
            name, service = st["current"]
            action = "Checking queued job on" if st.get("current_action") == "poll" else "Uploading to"
            return ("%s %s…" % (action, accounts.SERVICE_NAMES[service]), name, theme.GOLD, keys, pending, True)
        if busy:
            return ("Getting ready to upload…", to, theme.GOLD, keys, pending, True)
        refused = sum(s["refused"] for s in st["services"].values())
        if pending:
            head = "%d log%s not uploaded everywhere yet" % (len(pending), "" if len(pending) == 1 else "s")
            notes = [s["last"] for s in st["services"].values()
                     if s["configured"] and s["last_state"] in ("retry", "auth") and s["last"]]
            if notes:
                sub = notes[0]
                if st["next_try"]:
                    wait = max(0, int(st["next_try"] - time.time()))
                    sub += " · next try in %s" % ("%d min" % -(-wait // 60) if wait >= 60 else "%d s" % wait)
            elif not st["auto"]:
                sub = "Automatic upload is off: tap Upload all, or a log's site to send it."
            else:
                sub = to + (" · %d refused before" % refused if refused else "")
            return head, sub, theme.AMBER, keys, pending, False
        return ("Every log is uploaded", to, theme.GREEN, keys, pending, False)

    def set_shape(self, shape):
        """A narrow screen gets short button names, so the tools stay on one line."""
        super().set_shape(shape)
        narrow = shape == "narrow"
        for b in (self.b_report, self.b_export, self.b_folder):
            b.setVisible(not narrow)
        self.b_history.setText("History" if narrow else "Device history")
        self.b_more.setVisible(narrow)
        self.tools.setSpacing(6 if narrow else 8)
        self.b_delete.setText("Delete" if narrow else "Delete…")
        self.b_import.setVisible(not narrow)         # under More on a portrait screen
        self._fit_tools()
        self._selection_changed()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_tools()

    def _fit_tools(self):
        """On a landscape screen too small for every tool (800 x 480), which logs to show and the logs folder go
        under More."""
        narrow = self.shape == "narrow"
        analyzer_width = max(0, self.width() - 32)
        if narrow:
            # A hidden portrait page can still have its old landscape geometry.
            # Release its header minimum for the supported 480px layout first.
            analyzer_width = min(analyzer_width, 480 - 32)
        self.analyzer.set_narrow(self.shape in ("narrow", "short"), width=analyzer_width)
        full = [self.b_open, self.b_upload, self.b_report, self.b_export, self.b_delete, self.show_pick,
                self.b_import, self.b_folder]
        need = sum(w.sizeHint().width() for w in full) + 8 * (len(full) - 1) + 32 + 24
        # A short page must release the full row's minimum before a resize.
        # Otherwise Qt clamps the requested width before resizeEvent can hide it.
        roomy = self.shape not in ("narrow", "short") and need <= self.width()
        reduced = [self.b_open, self.b_upload, self.b_report, self.b_export, self.b_delete,
                   self.b_import, self.b_more]
        reduced_need = sum(w.sizeHint().width() for w in reduced) + 8 * (len(reduced) - 1) + 56
        compact = self.shape in ("narrow", "short") or reduced_need > self.width()
        # Aircraft and LoRa logs have no drive report, map export or device history, and none are imported.
        listens = self.rows.listens
        self.show_pick.setVisible(roomy and not listens)
        self.b_history.setVisible(not listens)
        self.drop_hint.setVisible(not listens)
        self.b_import.setVisible(not narrow and not listens)
        self.b_folder.setVisible(roomy)
        self.b_report.setVisible(not compact and not listens)
        self.b_export.setVisible(not compact and not listens)
        self.b_more.setVisible(not roomy)
        self.intro.setVisible(not narrow and self.height() >= 560)
        self.hint.setVisible(not narrow and self.height() >= 460)
        hidden = []
        if compact:
            hidden.extend(("Drive report", "Export"))
        if narrow:
            hidden.append("Import")
        self.b_more.setToolTip(", ".join(hidden + ["which logs to show", "and the logs folder"]))
        # The list is hidden while a log is open: its layout would keep the width of the tools as they were, and that
        # stale width held the whole page wider than a 960 x 600 screen leaves it beside the side bar.
        self.tools.invalidate()
        holder = self.tools.parentWidget()
        if holder is not None and holder.layout() is not None:
            holder.layout().invalidate()
            holder.updateGeometry()

    def _more(self):
        m = QMenu(self)
        if self.rows.listens:
            m.addAction("Open the logs folder", self.open_folder)
            m.exec(self.b_more.mapToGlobal(self.b_more.rect().bottomLeft()))
            return
        m.addAction("Device history", self.device_history).setEnabled(self.b_history.isEnabled())
        if self.b_report.isHidden():
            m.addAction("Drive report", self.analyze).setEnabled(self.b_report.isEnabled())
        if self.b_export.isHidden():
            m.addAction("Export…", self.export).setEnabled(self.b_export.isEnabled())
        if self.b_import.isHidden():
            m.addSeparator()
            busy = self._importing is not None
            m.addAction("Import log files or archives…", self.import_files).setEnabled(not busy)
            m.addAction("Import a whole folder…", self.import_folder).setEnabled(not busy)
            m.addSeparator()
        for i in range(self.show_pick.count()):
            a = m.addAction("Show: %s" % self.show_pick.itemText(i),
                            lambda i=i: self.show_pick.setCurrentIndex(i))
            a.setCheckable(True)
            a.setChecked(i == self.show_pick.currentIndex())
        m.addSeparator()
        m.addAction("Open the logs folder", self.open_folder)
        m.exec(self.b_more.mapToGlobal(self.b_more.rect().bottomLeft()))

    def show_list(self):
        if self.stack.currentIndex() != 0:
            self.stack.setCurrentIndex(0)
            self.analyzer.release_book()
            self.refresh()
            self.table.setFocus()

    def export(self):
        """The selected Wi-Fi logs, as one drive, to KML, GPX or GeoJSON for other mapping tools."""
        from . import exports
        picked = [f for f in self._selected() if f["kind"] == "Wi-Fi + BT"]
        paths = [f["path"] for f in picked] or [f["path"] for f in self._paths if f["kind"] == "Wi-Fi + BT"][:1]
        if not paths:
            self.window().toast("There is no Wi-Fi log to export yet", theme.AMBER)
            return
        filters = {"KML for Google Earth (*.kml)": "kml", "GPX track (*.gpx)": "gpx",
                   "GeoJSON for web maps and QGIS (*.geojson)": "geojson"}
        start = str(self.ctl.root / "exports" / exports.default_name(paths, "kml"))
        from . import popups
        target, chosen = popups.save_file(self, "Export the drive", start, ";;".join(filters))
        if not target:
            return
        fmt = filters.get(chosen, "kml")
        target = exports.with_suffix(target, fmt)
        window = self.window()
        window.toast("Exporting %d log%s..." % (len(paths), "" if len(paths) == 1 else "s"))

        def work():
            try:
                done = self.ctl.export(paths, fmt, target)
                words = "Saved %s: %d networks, %d Bluetooth, %d alerts" % (done["path"].name, done["wifi"],
                                                                            done["bluetooth"], done["alerts"])
                window.later(lambda: window.toast(words, theme.GREEN, 5))
            except Exception as exc:
                failed = "Export failed: %s" % exc
                window.later(lambda: window.toast(failed, theme.RED, 6))
        threading.Thread(target=work, daemon=True, name="export").start()

    def analyze(self):
        picked = self._selected()
        if len(picked) > 1:
            return
        for f in picked or self._paths:
            if f["kind"] == "Wi-Fi + BT":
                self._drive_report([f["path"]])
                return

    def _drive_report(self, paths):
        if len(paths) == 1 and hasattr(self.window(), "analyze"):
            self.window().analyze(paths)

    # Deleting
    def delete(self, files=None, confirm=True):
        files = [f for f in (files or self._selected()) if not f["active"]]
        if not files:
            return []
        packets = [other for f in files for other in f.get("with", ())]
        if confirm:
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle("Delete logs")
            names = [f["name"] for f in files]
            box.setText("Delete %s?" % (names[0] if len(names) == 1 else "%d logs" % len(names)))
            pending = [f["name"] for f in files if f["kind"] not in ("LoRa packets", "Local Wi-Fi + BT") and
                       any(self.ctl.uploader.ledger.state(f["name"], s) not in ("done", "duplicate")
                           for s in ("wigle", "wdgwars", "wardrift"))]
            more = "This can't be undone. Alerts found in them stay on the Sightings map."
            if pending:
                more = ("%d of them %s not uploaded everywhere yet. " % (len(pending), "is" if len(pending) == 1
                                                                          else "are")) + more
            if packets:
                more = "The packets heard with %s go too. " % ("it" if len(files) == 1 else "them") + more
            box.setInformativeText(more)
            if len(names) > 1:
                box.setDetailedText("\n".join(names))
            yes = box.addButton("Delete", QMessageBox.ButtonRole.DestructiveRole)
            box.addButton(QMessageBox.StandardButton.Cancel)
            box.setDefaultButton(QMessageBox.StandardButton.Cancel)
            from . import popups
            popups.run(box)
            if box.clickedButton() is not yes:
                return []
        picked, files = len(files), files + packets
        try:
            # Their alerts stay on the Sightings map: what each log gave goes into the history first.
            active = self.ctl.active_log()
            sightings.keep(self.ctl.root, [f["path"] for f in files if not active or str(f["path"]) != str(active)])
        except Exception:
            pass
        deleted, failed = logbook.delete_logs([f["path"] for f in files], active=self.ctl.active_log())
        gone = [f["name"] for f in files if f.get("imported") is not None]
        if gone:
            try:
                importlogs.forget(self.ctl.root, gone)    # so the same file can be imported again
            except OSError:
                pass
        self._sig = None
        self.refresh()
        if failed:
            self.window().toast("Could not delete %s: %s" % (failed[0][0].name, failed[0][1]), theme.RED, 6)
        else:
            n = picked
            self.window().toast("Deleted %d log%s" % (n, "" if n == 1 else "s"), theme.GREEN)
        return deleted

    def _menu(self, pos):
        row = self.table.rowAt(pos.y())
        if row < 0:
            return
        if row not in {i.row() for i in self.table.selectionModel().selectedRows()}:
            self.table.selectRow(row)
        picked = self._selected()
        m = QMenu(self)
        m.addAction("Open merged" if len(picked) > 1 else "Open", self.open_logs)
        if not self.rows.listens:
            m.addAction("Device history", self.device_history).setEnabled(len(picked) == 1)
        up = m.addMenu("Upload %d logs to" % len(picked) if len(picked) > 1 else "Upload to")
        self._fill_upload_menu(up, picked)
        up.setEnabled(any(f["name"] in self._sendable for f in picked))
        if any(f["kind"] == "Wi-Fi + BT" for f in picked):
            m.addAction("Drive report", self.analyze).setEnabled(len(picked) == 1)
            m.addAction("Export…", self.export)
        m.addAction("Copy file path", lambda: QGuiApplication.clipboard().setText(
            "\n".join(str(f["path"]) for f in picked)))
        m.addSeparator()
        d = m.addAction("Delete…", self.delete)
        d.setEnabled(not all(f["active"] for f in picked))
        m.exec(self.table.viewport().mapToGlobal(pos))

    # Importing
    @staticmethod
    def _drop_paths(mime):
        """Decode local file URLs only. All file I/O stays in the import worker."""
        if not mime.hasUrls():
            return []
        urls = mime.urls()
        if not urls or len(urls) > 2048:
            return []
        paths, seen = [], set()
        for url in urls:
            if not url.isLocalFile() or url.host():
                return []           # never fetch web links or remote file shares
            path = url.toLocalFile()
            if not path or "\x00" in path or not Path(path).is_absolute():
                return []
            if path not in seen:
                seen.add(path)
                paths.append(path)
        return paths

    def _drop_look(self, active=False):
        busy = self._importing is not None
        state = (bool(active and not busy), busy)
        if self._drop_state == state:
            return
        self._drop_state = state
        if busy:
            text = "Import in progress. Wait or press Stop before dropping more logs."
        elif active:
            text = "Drop to import into your local log library"
        else:
            text = "Drop log files, Biscuit backups, ZIP archives or folders here"
        color = theme.GOLD if state[0] else theme.MUTED
        self.drop_hint.setText(text)
        self.drop_hint.setStyleSheet("border: 1px dashed %s; border-radius: 6px; padding: 6px 8px; color: %s;" %
                                    (theme.GOLD if state[0] else theme.LINE, color))

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind == QEvent.Type.DragLeave:
            self._drop_look()
            event.accept()
            return True
        if kind in (QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop):
            paths = self._drop_paths(event.mimeData())
            allowed = (paths and self._importing is None and self.stack.currentIndex() == 0 and
                       event.possibleActions() & Qt.DropAction.CopyAction)
            if not allowed:
                self._drop_look()
                event.ignore()
                return True
            # Explorer must keep the original files even when Shift requested a
            # move: this operation imports a copy, never relocates recordings.
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
            self._drop_look(kind != QEvent.Type.Drop)
            if kind == QEvent.Type.Drop:
                self.import_paths(paths)
            return True
        return super().eventFilter(watched, event)

    def _listed(self, files):
        """What the search and Show leave of a tab's files."""
        query = self.log_search.text().strip()
        if query:
            files = [f for f in files if matches_log_search(f, query)]
        show = "all" if self.rows.listens else self.show_pick.currentData()
        if show == "own":
            return [f for f in files if f.get("imported") is None]
        if show == "imported":
            return [f for f in files if f.get("imported") is not None]
        # Everything, newest drive first: imported drives take their place among this computer's own.
        own = [f for f in files if f.get("imported") is None]
        imported = [f for f in files if f.get("imported") is not None]
        if not imported or self.rows.listens:
            return files
        return sorted(own + imported, key=lambda f: (f["active"], f["mtime"]), reverse=True)

    def _show_changed(self, _index=None):
        self._sig = None
        self.refresh()

    def _focus_log_search(self):
        self.log_search.setFocus()
        self.log_search.selectAll()

    def _filter_logs(self):
        self._search_timer.stop()
        if self._catalog_result is not None and self.stack.currentIndex() == 0:
            self._display(self._catalog_result)

    def _select_search_result(self):
        self._filter_logs()
        if self._paths:
            self.table.clearSelection()
            self.table.setCurrentIndex(self.rows.index(0, 0))
            self.table.selectRow(0)
            self.table.setFocus()

    def _import_menu(self):
        if self._importing is not None:
            self.window().toast("An import is already running", theme.AMBER)
            return
        m = QMenu(self)
        m.addAction("Log files or archives…", self.import_files)
        m.addAction("A whole folder (an SD card, a backup)…", self.import_folder)
        m.exec(self.b_import.mapToGlobal(self.b_import.rect().bottomLeft()))

    def import_files(self):
        from . import popups
        paths, _ = popups.open_files(self, "Import wardrive logs", str(Path.home()), importlogs.FILE_FILTER)
        if paths:
            self.import_paths(paths)

    def import_folder(self):
        from . import popups
        target = popups.open_folder(self, "Import every log in a folder", str(Path.home()))
        if target:
            self.import_paths([target])

    def import_paths(self, paths, wait=False):
        """Import these files, folders or archives in a worker (or here, with wait, for tests and scripts)."""
        if self._importing is not None:
            return None
        state = self._importing = {"progress": ("Getting ready to import…", 0.0), "result": None, "error": None,
                                   "cancel": threading.Event()}
        self.import_bar.show_progress(*state["progress"])
        self.import_bar.show()
        self.b_import.setEnabled(False)
        self._drop_look()

        def progress(text, fraction):
            state["progress"] = (text, fraction)

        def work():
            try:
                state["result"] = self.ctl.import_logs(paths, progress=progress, cancel=state["cancel"])
            except importlogs.Cancelled:
                state["error"] = "stopped"
            except Exception as exc:        # a strange file must never take the window down
                state["error"] = str(exc) or exc.__class__.__name__
            state["done"] = True

        if wait:
            work()
            self._import_tick()
            return state
        try:
            threading.Thread(target=work, daemon=True, name="import").start()
        except (RuntimeError, OSError) as exc:
            state["error"] = "Could not start import worker: %s" % (str(exc) or exc.__class__.__name__)
            state["done"] = True
            self._import_tick()
        return state

    def stop_import(self):
        if self._importing is not None:
            self._importing["cancel"].set()
            self.import_bar.show_progress("Stopping…", None)

    def _import_tick(self):
        state = self._importing
        if state is None:
            return
        if not state.get("done"):
            if not state["cancel"].is_set():
                self.import_bar.show_progress(*state["progress"])
            return
        self._importing = None
        self.import_bar.hide()
        self.b_import.setEnabled(True)
        self._drop_look()
        self._sig = None
        window = self.window()
        toast = getattr(window, "toast", None)
        if state["error"] == "stopped":
            words, color = "Import stopped", theme.AMBER
        elif state["error"]:
            words, color = "Import failed: %s" % state["error"], theme.RED
        else:
            r = state["result"]
            words = r.words()
            color = theme.GREEN if r.logs else theme.AMBER
            if r.logs and self.show_pick.currentData() == "own":
                self.show_pick.setCurrentIndex(self.show_pick.findData("all"))
        self.last_import = state
        if toast is not None:
            toast(words, color, 8)

    def open_folder(self):
        self.ctl.logs_dir.mkdir(parents=True, exist_ok=True)
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.ctl.logs_dir.resolve()))):
            self.window().toast(str(self.ctl.logs_dir))

    def open_recovery(self):
        folder = self.ctl.logs_dir / ".recovery"
        if folder.is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder.resolve())))

    def hideEvent(self, event):
        super().hideEvent(event)
        self._search_timer.stop()
        self._drop_look()
        self._listing.discard = True
        self._idle.start(0 if tilecache.SHARED.pressure else tilecache.IDLE_MS)

    def showEvent(self, event):
        self._idle.stop()
        super().showEvent(event)

    def _release_hidden(self):
        if self.isVisible() or self._restore is not None:
            return
        self._idle.stop()
        self._listing.discard = True
        self._restore = ({f["path"] for f in self._selected()}, self.table.verticalScrollBar().value())
        self.rows.replace([], {}, set())
        self._paths = []
        self._sig = None
        self._file_cache = {}
        self._sendable.clear()
        self._catalog_result = None
        self.bar._look = None
        self._selection_changed()

    def shown(self):
        # A cold rebuild may have to inspect thousands of file headers. Let the first frame paint.
        if self.stack.currentIndex() != 0 or self._asks or self._importing is not None:
            self.refresh()
            return
        if self._large_library:
            if self._sig is None:
                self.table_hint.setText("Reading logs…")
            self.refresh(periodic=True)
            return
        files = self.ctl.log_files()
        if len(files) >= 256:
            self._large_library = True
            if not self._paths:
                self.table_hint.setText("Reading logs…")
            self._listing.start(partial(self.ctl.log_display, self._file_cache, files))
        else:
            self._listing.discard = True
            self._display(self.ctl.log_display(self._file_cache, files))

    def refresh(self, periodic=False):
        if self._asks:
            self._report_uploads()
        if self._importing is not None:
            self._import_tick()
        if self.stack.currentIndex() != 0:
            return
        if periodic:
            busy = (self._asks or self._importing or self._sig is None or self.ctl.wardriving or
                    self.indicator.get("uploading") or self.ctl.uploader.current or self.ctl.uploader.asked())
            if not self._listing.busy and (busy or time.monotonic() >= self._next_check):
                self._listing.start(partial(self.ctl.log_display, self._file_cache))
                self._next_check = time.monotonic() + (1 if busy else 5)
        else:
            self._next_check = 0.0
            self._listing.discard = True
            self._display(self.ctl.log_display(self._file_cache))

    def _display(self, result):
        if self.stack.currentIndex() != 0:
            return
        files, self._file_cache, cells, self._sendable, self.indicator, pending = result
        self._catalog_result = result
        recovery_files = bool(self.indicator.get("recovery_files"))
        self.recovery_notice.setVisible(recovery_files)
        self.b_recovery.setVisible(recovery_files)
        self._large_library = len(files) >= 256
        for key, name, kinds, _section, _words in LOG_TABS:
            n = len(self._in_tab(files, key)) if kinds else len(files)
            self.tab_buttons[key].setText("%s  %s" % (name, format(n, ",")) if n else name)
        files = self._in_tab(files, self.tab)
        self._tab_names = {f["name"] for f in files}
        if self.tab != "all":
            pending = [name for name in pending if name in self._tab_names]
        self.bar.show_state(*self._bar_state(self.indicator, pending))
        total = len(files)
        files = self._listed(files)
        filtered = bool(self.log_search.text().strip()) or (
            self.show_pick.currentData() != "all" and not self.rows.listens)
        self.log_count.setText("{:,} / {:,}".format(len(files), total) if filtered else "{:,} logs".format(total))
        self.log_count.setToolTip("{:,} matching logs of {:,} saved logs".format(len(files), total))
        self.table_hint.source = ("No logs match. Clear the search or choose All logs." if filtered else
                                  TAB_EMPTY.get(self.tab) or
                                  "No logs yet. Import a backup or finish a recording to add it to this library.")
        sig = [(f["path"], f["size"], f["mtime"], f["active"], f.get("imported"),
                f["name"] in self._sendable, cells[f["name"]]) for f in files]
        if sig == self._sig:
            if not files:
                self.table_hint.check()
            return
        old = self._sig or []
        picked = self._restore[0] if self._restore else {f["path"] for f in self._selected()}
        same = len(old) == len(sig) and all(a[0] == b[0] for a, b in zip(old, sig))
        changed = [i for i, (a, b) in enumerate(zip(old, sig)) if a != b] if same else None
        self._sig = sig
        self._paths = files
        self.rows.replace(files, cells, self._sendable, changed)
        if not files and same:
            self.table_hint.check()
        if picked and not same:
            selection = QItemSelection()
            for i, f in enumerate(files):
                if f["path"] in picked:
                    selection.select(self.rows.index(i, 0), self.rows.index(i, self.rows.columnCount() - 1))
            self.table.selectionModel().select(selection, QItemSelectionModel.SelectionFlag.ClearAndSelect)
        if self._restore:
            # After repopulating, the scroll range is still zero until Qt lays out the rows.
            self.table.doItemsLayout()
            self.table.verticalScrollBar().setValue(self._restore[1])
            self._restore = None
        self._selection_changed()


# Each site's keys: (site, [(field, what it is, where to find it)]), from the engine's list.
SITE_FIELDS = [(service, [f for f in accounts.FIELDS if f[0] in accounts.SERVICES[service]])
               for service in accounts.SERVICE_NAMES]
CONFIRM_SECONDS = 4


class SiteKeys(QFrame):
    """One site on the API Keys card. With no key it shows boxes to paste one into. Once a key is saved the boxes
    go away: the key shows only as its last four characters beside Test, and it can be replaced only with Change
    or taken off with Remove (pressed twice), so it is never typed over by accident."""

    def __init__(self, card, service, fields, parent=None):
        super().__init__(parent)
        self.card, self.ctl, self.service, self.field_list = card, card.ctl, service, fields
        self.name = accounts.SERVICE_NAMES[service]
        self.setObjectName("siteKeys")
        self.saved = False
        self.changing = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        # The saved key: name, last four, test result; then what was sent, and Test, Change, Remove.
        self.locked = QWidget()
        ll = QVBoxLayout(self.locked)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(6)
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(label(self.name, None, 10.5, QFont.Weight.DemiBold))
        self.mask = Chip("", "ok")
        top.addWidget(self.mask)
        top.addStretch(1)
        self.result = Chip("")
        self.result.hide()
        top.addWidget(self.result)
        ll.addLayout(top)
        low = QHBoxLayout()
        low.setSpacing(8)
        self.sent = ElideLabel("")
        self.sent.setObjectName("muted")
        self.sent.setFont(theme.ui_font(9))
        low.addWidget(self.sent, 1)
        self.b_test = button("Test key", "primary", self.test)
        self.b_test.setToolTip("Ask %s whether this key works. Nothing is uploaded." % self.name)
        low.addWidget(self.b_test)
        self.b_change = button("Change", None, self.change)
        self.b_change.setToolTip("Paste a new %s key in place of this one" % self.name)
        low.addWidget(self.b_change)
        self.b_remove = button("Remove", None, self.remove)
        self.b_remove.setToolTip("Take the %s key off this computer" % self.name)
        low.addWidget(self.b_remove)
        ll.addLayout(low)
        lay.addWidget(self.locked)
        self._confirm = QTimer(self)
        self._confirm.setSingleShot(True)
        self._confirm.timeout.connect(self._unarm)

        # No key yet, or Change pressed: a box for each part of the key, then Save (and Cancel when changing).
        self.editor = QWidget()
        el = QGridLayout(self.editor)
        el.setContentsMargins(0, 0, 0, 0)
        el.setHorizontalSpacing(8)
        el.setVerticalSpacing(6)
        el.setColumnStretch(0, 1)
        self.title = label(self.name, None, 10.5, QFont.Weight.DemiBold)
        el.addWidget(self.title, 0, 0, 1, 3)
        self.edits = {}
        row = 1
        for field, what, where in fields:
            edit = QLineEdit()
            edit.setEchoMode(QLineEdit.EchoMode.Password)
            edit.setPlaceholderText("%s, from %s" % (what, where))
            if field == "wigle_name":
                edit.setToolTip("Or paste WiGLE's \"Encoded for use\" text here: it fills in both")
            edit.setClearButtonEnabled(True)
            edit.returnPressed.connect(self.save)
            edit.textChanged.connect(self._typed)
            self.edits[field] = edit
            el.addWidget(edit, row, 0)
            row += 1
        self.b_save = button("Save", "primary", self.save)
        self.b_save.setEnabled(False)
        self.b_cancel = button("Cancel", None, self.cancel)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addWidget(self.b_save)
        buttons.addWidget(self.b_cancel)
        el.addLayout(buttons, row - 1, 1, 1, 2, Qt.AlignmentFlag.AlignBottom)
        lay.addWidget(self.editor)
        self.show_state(card.saved)

    # What shows

    def show_state(self, saved_keys):
        self.saved = accounts.configured(saved_keys, self.service)
        if self.saved:
            last = saved_keys[self.field_list[-1][0]]
            self.mask.set("Key saved  %s" % accounts.masked(last), "ok")
            self.mask.setToolTip("Only the last four characters are shown")
        editing = self.changing or not self.saved
        self.locked.setVisible(not editing)
        self.editor.setVisible(editing)
        self.b_cancel.setVisible(self.changing and self.saved)
        self.title.setText(("New %s key" if self.changing and self.saved else "%s") % self.name)
        if not editing:
            for edit in self.edits.values():
                edit.clear()

    def _typed(self, _text=""):
        # Save lights up once every part is filled in. WiGLE's "Encoded for use" text in the first box is enough.
        texts = [e.text().strip() for e in self.edits.values()]
        whole = all(texts) or (self.service == "wigle" and texts and accounts.split_encoded(texts[0]) is not None)
        self.b_save.setEnabled(bool(whole))

    def first_edit(self):
        return next(iter(self.edits.values())) if self.editor.isVisible() else None

    # What the buttons do

    def save(self):
        if not self.b_save.isEnabled():
            return
        changes = {f: e.text().strip() for f, e in self.edits.items() if e.text().strip()}
        if self.service == "wigle" and "wigle_token" not in changes:
            pair = accounts.split_encoded(changes.pop("wigle_name", ""))
            if not pair:
                return
            changes = {"wigle_name": pair[0], "wigle_token": pair[1]}
        self.ctl.save_keys(changes)
        self.changing = False
        self.card.reload()
        win = self.window()
        if self.saved:
            if hasattr(win, "toast"):
                win.toast("%s key saved. Testing it now." % self.name, theme.GREEN)
            self.test()
        elif hasattr(win, "toast"):
            win.toast("That did not look like a %s key" % self.name, theme.AMBER)

    def change(self):
        self._unarm()
        self.changing = True
        self.result.hide()
        self.show_state(self.card.saved)
        edit = self.first_edit()
        if edit is not None:
            edit.setFocus()

    def cancel(self):
        self.changing = False
        self.show_state(self.card.saved)

    def remove(self):
        if not self._confirm.isActive():
            # Pressed once: ask again on the button itself, which needs no pop-up and works with a finger.
            self.b_remove.setText("Press again to remove")
            self.b_remove.setObjectName("danger")
            self.b_remove.style().unpolish(self.b_remove)
            self.b_remove.style().polish(self.b_remove)
            self._confirm.start(CONFIRM_SECONDS * 1000)
            return
        self._unarm()
        self.ctl.save_keys({field: "" for field, _w, _h in self.field_list})
        self.result.hide()
        self.card.reload()
        win = self.window()
        if hasattr(win, "toast"):
            win.toast("%s key removed from this computer" % self.name)

    def _unarm(self):
        self._confirm.stop()
        if self.b_remove.objectName() == "danger":
            self.b_remove.setText("Remove")
            self.b_remove.setObjectName("")
            self.b_remove.style().unpolish(self.b_remove)
            self.b_remove.style().polish(self.b_remove)

    def test(self):
        self.result.set("Testing…")
        self.result.show()
        self.b_test.setEnabled(False)
        self.ctl.test_key(self.service, self._tested)

    def _tested(self, service, outcome):
        good = getattr(outcome, "state", "") == "done"
        text = "Works" if good else (getattr(outcome, "detail", "") or "Failed")

        def show():
            self.result.set(text, "ok" if good else "bad")
            self.result.show()
            self.b_test.setEnabled(True)
        win = self.window()
        if hasattr(win, "later"):
            win.later(show)
        else:
            QTimer.singleShot(0, self, show)

    def set_sent(self, text):
        self.sent.setText(text)


class ApiKeysCard(QFrame):
    """Settings > API Keys: the WiGLE, WDGWars and Wardrift keys that send logs and read your Stats, what each site
    has been sent, and Upload now. A saved key is locked behind Test, Change and Remove."""

    def __init__(self, ctl, parent=None):
        super().__init__(parent)
        self.ctl = ctl
        self.setObjectName("card")
        kl = QVBoxLayout(self)          # not a grid, so Settings' narrow-screen restacking leaves it be
        kl.setContentsMargins(14, 12, 14, 12)
        kl.setSpacing(10)
        head = QHBoxLayout()
        head.addWidget(label("API KEYS", "section", 9.5))
        self.state = label("", "muted", 9, wrap=True)      # wraps on a narrow screen rather than pushing it wide
        self.state.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        head.addWidget(self.state, 1)
        self.b_upload = button("Upload now", "primary", self.upload)
        self.b_upload.setToolTip("Send every finished log to the sites with a key")
        head.addWidget(self.b_upload)
        kl.addLayout(head)
        kl.addWidget(label("One key per site sends your finished logs there and reads your numbers on the Stats "
                           "page. Once saved, a key is locked: test it, or press Change to paste a new one.", "help",
                           9, wrap=True))
        self.saved = ctl.accounts()
        self.indicator = {}
        self._counts = BackgroundRead(self)
        self._counts.ready.connect(self._display_counts)
        self.sites = {}
        self.fields = {}            # every key box, by field
        for i, (service, fields) in enumerate(SITE_FIELDS):
            if i:
                rule = QFrame()
                rule.setObjectName("rule")
                rule.setFixedHeight(1)
                rule.setStyleSheet("background: %s;" % theme.LINE)
                kl.addWidget(rule)
            site = SiteKeys(self, service, fields)
            self.sites[service] = site
            self.fields.update(site.edits)
            kl.addWidget(site)
        kl.addWidget(label("Kept on this computer only, readable by your user alone.", "help", 9, wrap=True))

    @property
    def tests(self):
        return {service: site.result for service, site in self.sites.items()}

    def reload(self):
        """Read the saved keys again and show each site locked or open to match."""
        self.saved = self.ctl.accounts()
        for site in self.sites.values():
            site.show_state(self.saved)
        self.refresh()

    def first_focus(self):
        """Where the cursor goes when the card is opened: the first site still without a key, else Test."""
        for site in self.sites.values():
            edit = site.first_edit()
            if edit is not None:
                return edit
        return next(iter(self.sites.values())).b_test

    def upload(self):
        logs = self.window().pages.get("Logs") if hasattr(self.window(), "pages") else None
        if logs is not None:
            logs.upload_all()
        else:
            self.ctl.upload_now()
            self.window().toast("Uploading every finished log")

    def test(self, service):
        self.sites[service].test()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._counts.discard = True

    def refresh(self, periodic=False):
        if periodic:
            self._counts.start(self.ctl.upload_indicator)
        else:
            self._counts.discard = True
            self._display_counts(self.ctl.upload_indicator())

    def _display_counts(self, st):
        self.indicator = st
        for service, site in self.sites.items():
            s = st.get("services", {}).get(service)
            site.set_sent(("{:,} sent  ·  {:,} waiting  ·  {:,} refused".format(s["sent"], s["waiting"], s["refused"]))
                          if s and s["configured"] else "No key yet")
        if st.get("current"):
            text = "Uploading %s" % st["current"][0]
        elif st["waiting"]:
            text = "%d upload%s waiting%s" % (st["waiting"], "" if st["waiting"] == 1 else "s",
                                              "" if st["auto"] else " (Send logs: Only when asked)")
        else:
            text = "Everything is sent." if st["keys"] else "Add a key to start sending logs."
        self.state.setText(text)
        self.b_upload.setEnabled(bool(st["keys"]))


REPO = "https://github.com/valleytechsolutions/Quartermaster-Desktop"
FEATURES = (
    ("Wardrive", "Every Wi-Fi network and Bluetooth device you pass, logged in WiGLE format on a live heat map."),
    ("Recon and Foxhunt", "Devices that follow you, cameras and trackers, and a meter to walk to any of them."),
    ("Aircraft, LoRa and Sensors", "Planes, Meshtastic and MeshCore nodes, tyre sensors and weather stations."),
    ("Analyze, Sightings and Logs", "Reports of a drive, every alert of every drive on one map, every log opened."),
    ("Stats and uploads", "Your WiGLE, WDGWars and Wardrift numbers, and your logs sent to them."),
    ("Offline maps and plans", "Maps that work with no signal, and drives planned along the streets."),
)


class AboutPage(Page):
    """Who made it, what it does, where to get help, and what it runs on."""

    title = "About"

    def __init__(self, ctl, parent=None):
        super().__init__(ctl, parent)
        from PySide6.QtCore import QSize
        from PySide6.QtGui import QPixmap
        from PySide6.QtWidgets import QScrollArea, QWidget
        from .boot import ASSETS
        from .widgets import Reflow
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(scroll)
        body = QWidget()
        scroll.setWidget(body)
        lay = page_layout(body)

        # Name, version and the one-line promise
        c, cl = card(QHBoxLayout, spacing=14)
        logo = QLabel()
        logo.setPixmap(QPixmap(str(ASSETS / "icon.png")).scaled(QSize(64, 64), Qt.AspectRatioMode.KeepAspectRatio,
                                                                  Qt.TransformationMode.SmoothTransformation))
        logo.setFixedSize(68, 68)
        cl.addWidget(logo, 0, Qt.AlignmentFlag.AlignTop)
        names = QVBoxLayout()
        names.setSpacing(2)
        names.addWidget(FitLabel("Quartermaster Desktop", 20))      # shrinks on a narrow screen rather than being cut
        names.addWidget(label("Version %s  ·  engine %s" % (__version__, engine_version()), "muted", 10, wrap=True))
        names.addWidget(label("Wardriving and counter-surveillance for Linux and Windows.", None, 10.5,
                              wrap=True))
        cl.addLayout(names, 1)
        lay.addWidget(c)

        # Help and updates
        actions = Reflow(min_width=170)
        for text, name, call in (("Check for updates", "primary", self._updates),
                                 ("Keyboard shortcuts (F1)", None, self._keys),
                                 ("Read the guide", None, lambda: self._open(REPO + "/tree/main/docs")),
                                 ("Report a problem", None, lambda: self._open(REPO + "/issues")),
                                 ("Release notes", None, lambda: self._open(REPO + "/releases"))):
            actions.add(button(text, name, call))
        # As wide as the longest button's words need, so a narrow screen puts them under each other, never cut.
        actions.set_min_width(max([170] + [b.sizeHint().width() for b in actions.widgets()]))
        lay.addWidget(actions)

        # What it does
        f, fl = card(spacing=6)
        fl.addWidget(label("WHAT IT DOES", "section", 9))
        for name, what in FEATURES:
            line = label("<b>%s</b>  <span style='color:%s'>%s</span>" % (name, theme.MUTED, what), None, 9.5,
                         wrap=True)
            line.setTextFormat(Qt.TextFormat.RichText)
            fl.addWidget(line)
        lay.addWidget(f)

        # What it runs on, for a bug report
        sysc, sl = card(spacing=6)
        sl.addWidget(label("THIS COMPUTER", "section", 9))
        self.system = label(system_text(ctl), None, 9.5, wrap=True)
        self.system.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        sl.addWidget(self.system)
        sl.addWidget(button("Copy for a bug report", None, self._copy))
        lay.addWidget(sysc)

        # Credits
        cr, crl = card(QHBoxLayout, spacing=14)
        for name in ("vts-logo.png", "bwm-logo.png"):
            pic = QLabel()
            pix = QPixmap(str(ASSETS / name))
            if not pix.isNull():
                pic.setPixmap(pix.scaledToHeight(40, Qt.TransformationMode.SmoothTransformation))
                crl.addWidget(pic, 0, Qt.AlignmentFlag.AlignVCenter)
        crl.addWidget(label("Made by Valleytech Solutions. GPL-3.0. Maps © OpenStreetMap contributors, offline maps "
                            "from Protomaps. Maker names from the IEEE registry.", "help", 9.5, wrap=True), 1)
        lay.addWidget(cr)
        lay.addStretch(1)

    def _updates(self):
        win = self.window()
        if hasattr(win, "update_app"):
            win.update_app()

    def _keys(self):
        win = self.window()
        if hasattr(win, "show_keys"):
            win.show_keys()

    def _open(self, url):
        if not QDesktopServices.openUrl(QUrl(url)):
            from PySide6.QtWidgets import QApplication
            QApplication.clipboard().setText(url)
            self.window().toast("Link copied: %s" % url)

    def _copy(self):
        from PySide6.QtWidgets import QApplication
        QApplication.clipboard().setText(system_text(self.ctl, plain=True))
        self.window().toast("Copied. Paste it into the problem report.", theme.GREEN)


def system_text(ctl, plain=False):
    """Version, Linux, Python, Qt and theme in a few words."""
    import platform
    import PySide6
    from PySide6.QtCore import qVersion
    try:
        release = platform.freedesktop_os_release().get("PRETTY_NAME", "")
    except (OSError, AttributeError):
        release = ""
    parts = [("Quartermaster Desktop", __version__), ("Engine", engine_version()),
             ("System", release or platform.platform(terse=True)), ("Machine", platform.machine()),
             ("Python", platform.python_version()), ("Qt", "%s (PySide6 %s)" % (qVersion(), PySide6.__version__)),
             ("Theme", getattr(theme, "NAME", "default"))]
    from . import edition, hackberry
    if edition.name():
        parts.insert(3, ("Device", edition.name()))
    elif hackberry.detect() or hackberry.is_cm5():
        parts.insert(3, ("Device", hackberry.NAME if hackberry.detect() else "Raspberry Pi Compute Module 5"))
    if edition.name() or edition.tuned():
        parts.insert(4 if edition.name() else 3, ("Handheld mode", "on" if edition.tuned() else "off"))
    sep = "\n" if plain else "  ·  "
    return sep.join("%s %s" % (k, v) for k, v in parts if v)


def engine_version():
    from pathlib import Path
    path = Path(__file__).resolve().parent.parent / "engine" / "VERSION"
    try:
        return path.read_text().split()[0]
    except (OSError, IndexError):
        try:
            from quartermaster import __version__ as v
            return "v" + v
        except ImportError:
            return "unknown"


