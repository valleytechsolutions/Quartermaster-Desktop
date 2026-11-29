"""The Wardrive page: live counters on top, the map of where you have been with its heat in the middle, and what is
being found right now underneath."""

import time
from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QHeaderView, QLineEdit, QSplitter, QTableView,
                               QVBoxLayout, QWidget)

from quartermaster.tracker import BLE, BT, WIFI

from . import theme
from .core import distance_m
from .navview import NavBanner
from .tilemap import TileMap
from .widgets import BandCard, Chip, Page, StatCard, button, fmt_time, label

KINDS = {"Wi-Fi + BLE": None, "Wi-Fi": (WIFI,), "Bluetooth": (BLE, BT)}
SCREEN_KINDS = {"all": "Wi-Fi + BLE", "wifi": "Wi-Fi", "ble": "Bluetooth"}


class LiveModel(QAbstractTableModel):
    COLUMNS = ("Type", "Name", "Address", "Ch", "Band", "Security", "Signal", "Best", "Seen", "Last")

    def __init__(self):
        super().__init__()
        self.rows = []

    def set_rows(self, rows):
        self.beginResetModel()
        self.rows = rows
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
        row = self.rows[index.row()]
        col = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            return self._text(row, col)
        if role == Qt.ItemDataRole.UserRole:  # sorting
            return [row["type"], row["name"].lower(), row["mac"], row["channel"] or 0, row["band"], row["security"],
                    row["rssi"] if row["rssi"] is not None else -999,
                    row["best"] if row["best"] is not None else -999, row["sightings"], -row["age"]][col]
        if role == Qt.ItemDataRole.ForegroundRole:
            if col == 0:
                return QColor(theme.device_color(row["kind"], row["band"]))
            if col in (6, 7):
                return QColor(theme.rssi_color(row["rssi"] if col == 6 else row["best"]))
            if col == 4 and row["band"]:
                return QColor(theme.BAND_COLORS.get(row["band"], theme.TEXT))
            if col == 5 and row["security"] == "OPEN":
                return QColor(theme.AMBER)
            if row["ignored"] or row["age"] > 30:
                return QColor(theme.FAINT)
        if role == Qt.ItemDataRole.FontRole and col in (2, 6, 7):
            return theme.mono_font(9.5, col == 6)
        if role == Qt.ItemDataRole.FontRole and col == 4 and row["band"]:
            return theme.ui_font(10, QFont.Weight.Bold)
        if role == Qt.ItemDataRole.TextAlignmentRole and col in (3, 6, 7, 8, 9):
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None

    @staticmethod
    def _text(row, col):
        if col == 0:
            return row["type"]
        if col == 1:
            return row["name"] or ("(hidden)" if row["kind"] == WIFI else "—")
        if col == 2:
            return row["mac"]
        if col == 3:
            return str(row["channel"]) if row["channel"] else ""
        if col == 4:
            return ("%s GHz" % row["band"]) if row["band"] else ""
        if col == 5:
            return row["security"]
        if col == 6:
            return "%d dBm" % row["rssi"] if row["rssi"] is not None else ""
        if col == 7:
            return "%d" % row["best"] if row["best"] is not None else ""
        if col == 8:
            return "%d×" % row["sightings"]
        if col == 9:
            age = row["age"]
            return "now" if age < 3 else ("%ds" % age if age < 60 else "%dm" % (age // 60))
        return ""


class SortProxy(QSortFilterProxyModel):
    def lessThan(self, left, right):
        return (self.sourceModel().data(left, Qt.ItemDataRole.UserRole) <
                self.sourceModel().data(right, Qt.ItemDataRole.UserRole))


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
        return "busy, trying again"
    return error


class WardrivePage(Page):
    title = "Wardrive"

    def __init__(self, ctl, parent=None):
        super().__init__(ctl, parent)
        self._points_from = None
        self._covered_at, self._covered = 0.0, 0.0
        self.filter = SCREEN_KINDS.get(ctl.cfg.get("live_list", "all"), "Wi-Fi + BLE")
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        # Counters
        stats = QHBoxLayout()
        stats.setSpacing(10)
        self.s_wifi = BandCard()
        self.s_ble = StatCard("Bluetooth", theme.BLE_COLOR)
        self.s_total = StatCard("Unique devices", theme.TEXT)
        self.s_rows = StatCard("Rows logged", theme.GOLD)
        self.s_alerts = StatCard("Alerts", theme.AMBER)
        self.s_time = StatCard("Drive time", theme.TEXT)
        stats.addWidget(self.s_wifi, 2)
        for s in (self.s_ble, self.s_total, self.s_rows, self.s_alerts, self.s_time):
            stats.addWidget(s, 1)
        root.addLayout(stats)


        split = QSplitter(Qt.Orientation.Vertical)
        split.setChildrenCollapsible(False)
        root.addWidget(split, 1)

        # Map with its own controls on top
        map_box = QWidget()
        mlay = QVBoxLayout(map_box)
        mlay.setContentsMargins(0, 0, 0, 0)
        self.map = TileMap()
        mlay.addWidget(self.map)
        tools = QHBoxLayout(self.map)
        tools.setContentsMargins(10, 10, 10, 10)
        self.b_follow = button("Follow", "filter", lambda on: self.map.follow(on), checkable=True)
        self.b_follow.setChecked(True)
        self.map.followChanged.connect(self.b_follow.setChecked)
        self.b_heat = button("Heat map", "filter", self._layers, checkable=True)
        self.b_heat.setChecked(True)
        self.b_route = button("Heat line", "filter", self._layers, checkable=True)
        self.b_route.setChecked(True)
        self.b_points = button("Networks", "filter", self._layers, checkable=True)
        self.b_points.setChecked(True)
        self.b_plan = button("Plan", "filter", self._plan_toggle, checkable=True)
        self.b_plan.setChecked(bool(ctl.prefs.get("show_plan")))
        self.b_plan.setToolTip("Show the planned drive chosen on the Plan a drive page")
        self._plan = (None, [])
        self._big_before = False
        self.b_guide = button("▶  Guide me", "primary", self._guide)
        self.b_guide.setToolTip("Turn-by-turn directions along the plan")
        self.b_guide.hide()
        self.b_big = button("Big map", "filter", self._big_map, checkable=True)
        self.b_big.setToolTip("Hide the live list to give the map the whole page (F9)")
        col = QVBoxLayout()
        # Turn-by-turn, over the map while a plan is driven
        self.nav = NavBanner()
        self.nav.hide()
        self.nav.ended.connect(self._end_guidance)
        self.nav.voice_toggled.connect(lambda on: self.ctl.prefs.set("voice", bool(on)))
        col.addWidget(self.nav)
        row = QHBoxLayout()
        for b in (self.b_follow, self.b_heat, self.b_route, self.b_points, self.b_plan, self.b_guide, self.b_big):
            row.addWidget(b)
        row.addSpacing(10)
        for band in ("2.4", "5", "6"):
            key = label("●  %s GHz" % band, None, 9, QFont.Weight.Bold)
            key.setStyleSheet("color: %s; background: rgba(0,0,0,150); border-radius: 8px; padding: 3px 7px;"
                              % theme.BAND_COLORS[band])
            row.addWidget(key)
        ble_key = label("●  Bluetooth", None, 9, QFont.Weight.Bold)
        ble_key.setStyleSheet("color: %s; background: rgba(0,0,0,150); border-radius: 8px; padding: 3px 7px;"
                              % theme.BLE_COLOR)
        row.addWidget(ble_key)
        row.addStretch(1)
        self.gps_chip = Chip("GPS: searching", "warn")
        row.addWidget(self.gps_chip, 0, Qt.AlignmentFlag.AlignVCenter)
        col.addLayout(row)
        # What each radio is doing, and why one is not: shown on the map while a wardrive runs.
        self.radio_line = label("", None, 9, QFont.Weight.DemiBold, wrap=True)
        self.radio_line.setStyleSheet("background: rgba(0,0,0,170); border-radius: 8px; padding: 5px 9px;")
        self.radio_line.hide()
        col.addWidget(self.radio_line, 0, Qt.AlignmentFlag.AlignLeft)
        col.addStretch(1)
        zoom = QHBoxLayout()
        zoom.addStretch(1)
        zoom.addWidget(button("−", None, lambda: self.map.zoom_by(-1)))
        zoom.addWidget(button("+", None, lambda: self.map.zoom_by(1)))
        col.addLayout(zoom)
        col.addSpacing(16)
        tools.addLayout(col)
        split.addWidget(map_box)

        # Live list
        live = QWidget()
        llay = QVBoxLayout(live)
        llay.setContentsMargins(0, 8, 0, 0)
        llay.setSpacing(8)
        bar = QHBoxLayout()
        bar.addWidget(label("LIVE", "section", 9))
        self.filters = {}
        for name in KINDS:
            b = button(name, "filter", lambda _=False, n=name: self._set_filter(n), checkable=True)
            b.setChecked(name == self.filter)
            self.filters[name] = b
            bar.addWidget(b)
        bar.addStretch(1)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter by name or address")
        self.search.setClearButtonEnabled(True)
        self.search.setMaximumWidth(280)
        self.search.textChanged.connect(self._search)
        bar.addWidget(self.search)
        llay.addLayout(bar)
        self.model = LiveModel()
        self.proxy = SortProxy()
        self.proxy.setSourceModel(self.model)
        self.proxy.setFilterCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.proxy.setFilterKeyColumn(-1)
        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(26)
        self.table.setShowGrid(False)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(9, Qt.SortOrder.DescendingOrder)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(False)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for i, width in enumerate((80, 200, 150, 44, 74, 80, 82, 52, 60, 56)):
            if i != 1:
                header.resizeSection(i, width)
        self.table.clicked.connect(self._picked)
        llay.addWidget(self.table)
        split.addWidget(live)
        self.live_box = live
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)

    # Page header buttons, shown by the main window
    def actions(self):
        self.b_start = button("Start wardrive", "primary", self.toggle)
        return [self.b_start]

    def toggle(self):
        if self.ctl.wardriving:
            self.ctl.stop_wardrive()
        else:
            try:
                self.ctl.start_wardrive()
            except Exception as exc:
                self.window().toast(str(exc), theme.RED)
        self.refresh()

    def _layers(self):
        self.map.show_heat = self.b_heat.isChecked()
        self.map.show_route = self.b_route.isChecked()
        self.map.show_points = self.b_points.isChecked()
        self.map.update()

    def _plan_toggle(self, on):
        self.ctl.prefs.set("show_plan", bool(on))
        self.refresh()

    def _big_map(self, on):
        self.live_box.setVisible(not on)

    def _guide(self):
        """Directions along the plan shown on the map."""
        from .plans import load_plan_full, network
        path = self.ctl.prefs.get("plan")
        try:
            full = load_plan_full(path)
        except (OSError, ValueError, KeyError, TypeError):
            return self.window().toast("That plan could not be read", theme.RED)
        plan = full["plan"]
        if len(plan.points) < 2:
            return
        self.ctl.start_guidance(plan, network() if any(plan.names) else None, path)
        self.map.follow(True)
        self.refresh()

    def resume_guidance(self):
        """Picks up the directions of a drive the app was closed in the middle of."""
        path = self.ctl.prefs.get("guiding")
        if not path or self.ctl.nav is not None or not Path(path).is_file():
            return False
        self.ctl.prefs.set("plan", path)
        self.ctl.prefs.set("show_plan", True)
        self._guide()
        return self.ctl.nav is not None

    def _end_guidance(self):
        self.ctl.stop_guidance()
        self.refresh()

    def _nav_overlays(self, nav):
        """The driven part of the plan dimmed, what is ahead bright, and a ring on the next turn."""
        from .guidance import point_at
        plan = nav.plan
        cut = point_at(plan.points, plan.dist, nav.along)
        done = plan.points[:nav.seg + 1] + [cut]
        ahead = [cut] + plan.points[nav.seg + 1:]
        stops = [plan.points[i] for i in plan.stops]
        out = [(done, "#5b5470", False, []), (ahead, "#c38bff", False, stops)]
        m = nav.next_turn()
        self.map.set_markers([(m.lat, m.lon, theme.GOLD, m.instruction())] if m is not None else [])
        return out

    def _radio_line(self, st, running):
        """Each Wi-Fi adapter's state in a few words, with the fix when one cannot scan."""
        if not running:
            self.radio_line.hide()
            return
        parts, trouble = [], False
        for radio in st.get("adapters") or ():
            if "interface" not in radio or "sweeps" not in radio:
                continue
            bands = "/".join(radio.get("bands") or ()) or "?"
            if radio.get("error"):
                trouble = True
                parts.append("%s (%s GHz): %s" % (radio["interface"], bands, scan_fix(radio["error"])))
            else:
                parts.append("%s (%s GHz): %s" % (radio["interface"], bands, "scanning, sweep %d" % radio["sweeps"]
                                                  if radio["sweeps"] else "starting"))
        if not parts:
            parts.append("No Wi-Fi adapter is scanning. Check the Hardware page.")
            trouble = True
        if st.get("waiting_for_fix") and st.get("skipped_no_fix"):
            parts.append("{:,} sightings heard; counting starts at the GPS fix".format(st["skipped_no_fix"]))
        if self.ctl.nav is not None and not trouble:
            # While directions are on, the map needs the room: the line shows only when a radio needs a hand.
            self.radio_line.hide()
            return
        self.radio_line.setText("Wi-Fi  ·  " + "   ·   ".join(parts))
        self.radio_line.setStyleSheet("background: rgba(0,0,0,170); border-radius: 8px; padding: 5px 9px; color: %s;"
                                      % (theme.AMBER if trouble else theme.TEXT))
        self.radio_line.show()

    def _plan_points(self):
        from .plans import load_plan
        path = self.ctl.prefs.get("plan")
        if not path:
            return []
        try:
            stamp = (path, Path(path).stat().st_mtime)
        except OSError:
            return []
        if self._plan[0] != stamp:
            try:
                self._plan = (stamp, load_plan(path))
            except (OSError, ValueError, KeyError):
                self._plan = (stamp, [])
            self._covered_at = 0.0
        return self._plan[1]

    def _set_filter(self, name):
        self.filter = name
        for n, b in self.filters.items():
            b.setChecked(n == name)
        self.refresh()

    def _search(self, text):
        self.proxy.setFilterFixedString(text)

    def _picked(self, index):
        row = self.model.rows[self.proxy.mapToSource(index).row()]
        if row["lat"] is not None:
            self.map.follow(False)
            self.map.center = (row["lat"], row["lon"])
            self.map.set_markers([(row["lat"], row["lon"], theme.GOLD, row["name"])])

    def refresh(self):
        ctl = self.ctl
        ctl.tick()
        st = ctl.status()
        running = ctl.wardriving
        if hasattr(self, "b_start"):
            self.b_start.setText("Stop wardrive" if running else "Start wardrive")
            self.b_start.setObjectName("danger" if running else "primary")
            self.b_start.style().unpolish(self.b_start)
            self.b_start.style().polish(self.b_start)
        bands = st.get("bands") or {}
        self.s_wifi.set(st.get("wifi", 0), bands)
        self.s_ble.set(st.get("ble", 0), "LE and classic")
        self.s_total.set(st.get("total", 0), "{:,} sightings".format(st.get("sightings", 0)))
        self.s_rows.set(st.get("rows", 0), "%d file%s" % (st.get("files", 0), "" if st.get("files") == 1 else "s"))
        watch = st.get("watch") or {}
        self.s_alerts.set(watch.get("alerts", 0), "Drive Alerts on" if ctl.cfg.get("drive_alerts", True) else "Off")
        km = sum(distance_m(a[:2], b[:2]) for a, b in zip(ctl.route, ctl.route[1:])) / 1000.0
        self.s_time.set(fmt_time(st.get("elapsed", 0)), "%.1f km driven" % km)

        fix = st.get("gps") or {}
        if fix.get("valid"):
            sats = fix.get("satellites")
            self.gps_chip.set("GPS fix · %s sats" % sats if sats else "GPS fix", "ok")
            self.map.set_position(fix["latitude"], fix["longitude"], ctl.heading())
        elif running and st.get("waiting_for_fix"):
            self.gps_chip.set("Waiting for GPS fix: nothing is counted or logged yet", "warn")
        else:
            self.gps_chip.set("No GPS", "bad" if running else "")
        self._radio_line(st, running)
        self.map.set_route(ctl.route_heat())
        shown = bool(ctl.prefs.get("show_plan"))
        if self.b_plan.isChecked() != shown:
            self.b_plan.blockSignals(True)
            self.b_plan.setChecked(shown)
            self.b_plan.blockSignals(False)
        plan = self._plan_points() if shown else []
        nav = ctl.nav
        if nav is not None:
            if not self.nav.isVisible():
                # Like a phone: the map takes the page, and the car sits low with the road ahead in view.
                self.nav.show()
                self._big_before = self.b_big.isChecked()
                if not self._big_before:
                    self.b_big.click()
            self.map.lead_px = int(self.map.height() * 0.22)
            self.nav.set_voice(bool(ctl.prefs.get("voice")), ctl.voice is None or ctl.voice.available or ctl.demo)
            self.nav.show_state(nav.state(), ctl.heading())
            self.map.overlays = self._nav_overlays(nav)
        else:
            if self.nav.isVisible():
                self.nav.hide()
                self.map.set_markers([])
                self.map.lead_px = 0
                if self.b_big.isChecked() and not self._big_before:
                    self.b_big.click()
            self.map.overlays = [(plan, "#c38bff", True)] if plan else []
        self.b_guide.setVisible(bool(plan) and nav is None)
        if plan and running:
            from .plans import covered
            now = time.monotonic()
            if now - self._covered_at > 10:
                self._covered_at, self._covered = now, covered(plan, ctl.route)
            self.b_plan.setText("Plan %d%%" % round(self._covered * 100))
        else:
            self.b_plan.setText("Plan")
        self.map.set_heat(ctl.heat)
        if ctl.points is not self._points_from:
            self._points_from = ctl.points
            self.map.set_points([(lat, lon, QColor(theme.device_color(kind, band)), 6.0 if kind == WIFI else 3.5)
                                 for lat, lon, kind, band in sorted(ctl.points, key=lambda p: p[2] == WIFI)])

        self.model.set_rows(ctl.live(KINDS[self.filter]))
