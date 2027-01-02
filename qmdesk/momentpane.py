"""Device History > Time and place: pick when, where or both, and see every device recorded then and there."""
import time

from PySide6.QtCore import QDateTime, QEvent, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPen
from PySide6.QtWidgets import (QBoxLayout, QComboBox, QDateTimeEdit, QGridLayout, QHBoxLayout, QHeaderView, QLineEdit,
                               QVBoxLayout, QWidget)

from . import moments, theme, units
from .devicehistorypage import (PAGE_SIZE, SEARCH_SCOPE_HELP, HistoryRows, day, hours, plain, signal_label, table,
                                type_evidence, type_label)
from .historyindex import Lane
from .tilemap import TileMap
from .widgets import EmptyHint, button

ANY, DAY, VISIT = None, "day", "visit"       # VISIT is offered only after a visit longer than the windows was picked
WINDOWS = (("Any time", ANY), ("± 2 minutes", 120), ("± 5 minutes", 300), ("± 15 minutes", 900), ("± 30 minutes", 1800),
           ("± 1 hour", 3600), ("± 3 hours", 10800), ("That whole day", DAY))
RADII = ((50, "150 ft"), (100, "300 ft"), (250, "800 ft"), (500, "0.3 mi"), (1000, "0.6 mi"), (2000, "1.2 mi"),
         (5000, "3 mi"))
ROUTES_SHOWN = 600
HINT = ("Pick a date and time, tap a place on the map, or do both.\n\n"
        "Every Bluetooth and Wi-Fi device your logs recorded then and there is listed here, with the log it came from.")


def heard(row):
    """'Tue 08 Dec 2026' over '09:01 – 09:09' for one day, or the two days it spans."""
    first, last = row.get("here_first"), row.get("here_last")
    if first is None:
        return "Time not\nrecorded"
    if day(first) == day(last):
        return day(first) + "\n" + hours({"first": first, "last": last})
    return "%s\nto %s" % (day(first), day(last))


def logs_label(row):
    logs = row.get("here_logs") or ()
    if not logs:
        return "—"
    name = logs[0]["name"] + ("" if logs[0]["present"] else " (missing)")
    more = row.get("here_logs_total", len(logs)) - 1
    return name + ("\nand %d more" % more if more > 0 else "")


COLUMNS = (("Device", signal_label),
           ("Heard here", heard),
           ("Best", lambda r: "%d dBm" % r["here_rssi"] if r.get("here_rssi") is not None else "—"),
           ("Seen in", lambda r: "1 log" if r.get("sources") == 1 else "%s logs" % format(r.get("sources") or 0, ",")),
           ("From log", logs_label))


def occasion_label(row):
    return "%s · %s · %s device%s" % (day(row["first"]), hours(row), format(row["devices"], ","),
                                      "" if row["devices"] == 1 else "s")


OCCASIONS = (("Occasion", occasion_label),
             ("Day", lambda r: day(r["first"])),
             ("Time (local)", hours),
             ("Devices", lambda r: format(r["devices"], ",")),
             ("Log", lambda r: moments.log_name(r["log"]) or "—"))


class MomentRows(HistoryRows):
    """The devices found, or the times you were at a place."""

    def replace(self, rows):
        self.beginResetModel()
        self.rows = list(rows)
        self.endResetModel()

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.ToolTipRole and index.isValid() and index.row() < len(self.rows):
            row, name = self.rows[index.row()], self.columns[index.column()][0]
            if name == "From log" and row.get("here_logs"):
                return "\n".join(log["path"] for log in row["here_logs"])
            if name == "Log":
                return row["log"]
            if name == "Seen in":
                return "How many of your logs hold this device. Full history shows each time and place."
            if name == "Device":
                return signal_label(row) + "\n" + type_label(row) + " · " + type_evidence(row)
        return super().data(index, role)


class MomentMap(TileMap):
    """Tap to choose a place. The dots are where you were when the devices listed were heard."""

    def keep_in_view(self):
        """The chosen place stays on a map that became smaller, and comes back to one that was moved away from it."""
        if self.circle:
            at = self.to_screen(*self.circle[:2])
            x, y = self.width() * .15, self.height() * .2
            if not (x <= at.x() <= self.width() - x and y <= at.y() <= self.height() - y):
                self.center = self.circle[:2]
                self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.keep_in_view()

    def _draw_circle(self, p):
        if not self.circle:
            return
        lat, lon, metres = self.circle
        at, r = self.to_screen(lat, lon), metres / self.metres_per_px(lat)
        p.setPen(QPen(theme.qcolor(theme.GOLD, 230), 2))
        p.setBrush(theme.qcolor(theme.GOLD, 30))
        p.drawEllipse(at, r, r)
        p.setPen(QPen(QColor(0, 0, 0, 200), 2))
        p.setBrush(QColor(theme.GOLD))
        p.drawEllipse(at, 6, 6)


class MomentPane(QWidget):
    full_history = Signal(str, str)         # a device's complete history, on the other tab
    open_record = Signal(object)            # a verified log line, for the window to open
    message = Signal(str)

    def __init__(self, ctl, store, parent=None):
        super().__init__(parent)
        self.ctl, self.store = ctl, store
        self.place = None                   # (lat, lon)
        self._offset, self._rows_total = 0, 0
        self._answer = None
        self._fit_next = self._began = False
        self._layout_mode = None
        self._newest = None
        self._visit = None              # (first, last) of a picked visit that is longer than the windows
        self.found, self.stays, self.last, self.paths, self.source = (Lane(self) for _ in range(5))
        self.found.ready.connect(self._found)
        self.stays.ready.connect(self._stayed)
        self.last.ready.connect(self._latest)
        self.paths.ready.connect(self._routes)
        self.source.ready.connect(self._sourced)
        self._build()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self.ask)
        self._wire()

    # Building
    def _build(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.controls = QGridLayout()
        self.controls.setSpacing(8)
        self.when_label = plain("When", role=None)
        self.at = QDateTimeEdit(QDateTime.currentDateTime())
        self.at.setCalendarPopup(True)
        self.at.setDisplayFormat("ddd d MMM yyyy  HH:mm")
        self.at.setMinimumWidth(120)
        self.at.setAccessibleName("Date and time")
        self.at.setToolTip("The date and local time to look up")
        self.window_box = QComboBox()
        for text, value in WINDOWS:
            self.window_box.addItem(text, value)
        self.window_box.setAccessibleName("How close to that time")
        self.window_box.setToolTip("How long before and after that time to look. Any time lists everything ever heard at the place.")
        self.window_box.setMinimumWidth(80)
        self.where_label = plain("Where", role=None)
        self.where = QLineEdit()
        self.where.setPlaceholderText("Anywhere. Tap the map, or type 40.0102, -83.0058")
        self.where.setAccessibleName("Place, as latitude and longitude")
        self.where.setClearButtonEnabled(True)
        self.where.setMinimumWidth(80)
        self.radius = QComboBox()
        miles = units.imperial(getattr(self.ctl, "cfg", None), getattr(self.ctl, "prefs", None))
        for metres, feet in RADII:
            self.radius.addItem("Within " + (feet if miles else "%d m" % metres if metres < 1000 else "%d km" % (metres // 1000)), metres)
        self.radius.setCurrentIndex(1)
        self.radius.setMinimumWidth(80)
        self.radius.setAccessibleName("How close to that place")
        self.b_here = button("Here", None, self.use_here)
        self.b_here.setToolTip("Use where the GPS says you are now")
        self.b_last = button("Last drive", None, self.use_last)
        self.b_last.setToolTip("Show the end of your newest log")
        self.b_reset = button("Clear", None, self.clear)
        self.b_reset.setToolTip("Forget the time, the place and the filters")
        layout.addLayout(self.controls)

        self.body = QHBoxLayout()
        self.body.setSpacing(12)
        self.left = QWidget()
        left = QVBoxLayout(self.left)
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(6)
        self.map = MomentMap()
        self.map.following = False
        self.map.setMinimumHeight(120)
        self.map.clicked.connect(self.choose_place)
        left.addWidget(self.map, 3)
        self.stay_title = plain("TIMES YOU WERE HERE", "section")
        left.addWidget(self.stay_title)
        self.stay_model = MomentRows(OCCASIONS, self)
        self.stay_table = table(self.stay_model)
        self.stay_table.setMinimumHeight(90)
        self.stay_table.setColumnHidden(0, True)
        for column, width in ((1, 128), (2, 110), (3, 72)):
            self.stay_table.setColumnWidth(column, width)
        self.stay_table.horizontalHeader().setStretchLastSection(True)
        self.stay_table.clicked.connect(lambda index: self.choose_occasion(index.row()))
        self.stay_table.activated.connect(lambda index: self.choose_occasion(index.row()))
        left.addWidget(self.stay_table, 2)
        # The same list as one line, for a screen with no room for the table.
        self.stay_box = QComboBox()
        self.stay_box.setModel(self.stay_model)
        self.stay_box.setMinimumWidth(80)
        self.stay_box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.stay_box.setPlaceholderText("Times you were here")
        self.stay_box.setAccessibleName("Times you were here")
        self.stay_box.activated.connect(self.choose_occasion)
        left.addWidget(self.stay_box)
        self.body.addWidget(self.left, 5)

        self.right = QWidget()
        right = QVBoxLayout(self.right)
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(6)
        self.title = plain("Who was here?", role=None, size=12, bold=True)
        right.addWidget(self.title)
        self.detail = plain(size=8.5)
        right.addWidget(self.detail)
        self.filter_row = QGridLayout()
        self.filter_row.setSpacing(6)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find a name or address in this list")
        self.search.setToolTip(SEARCH_SCOPE_HELP)
        self.search.setClearButtonEnabled(True)
        self.search.setMaxLength(256)
        self.search.setMinimumWidth(60)
        self.search.setAccessibleName("Find a name or address in this list")
        self.kind = QComboBox()
        self.kind.setMinimumWidth(60)
        self.kind.setAccessibleName("Kind of device")
        self._name_kinds(None)
        self.log = QComboBox()
        self.log.setAccessibleName("Only from this log")
        self.log.setMinimumWidth(60)
        self.log.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.log.addItem("All logs", None)
        right.addLayout(self.filter_row)
        self.model = MomentRows(COLUMNS, self)
        self.model.marks = getattr(self.ctl, "marks", None)
        self.devices = table(self.model)
        self.devices.setWordWrap(False)
        self.devices.verticalHeader().setDefaultSectionSize(46)
        self.devices.viewport().installEventFilter(self)
        self.devices.selectionModel().currentRowChanged.connect(self._picked)
        self.devices.activated.connect(lambda _: self._full())
        self._hint = HINT
        self.hint = EmptyHint(self.devices, lambda: self._hint)
        right.addWidget(self.devices, 1)
        foot, self.count_line = QHBoxLayout(), QHBoxLayout()
        self.foot = foot
        self.b_nearest = button("", "primary", self.use_nearest)
        self.b_nearest.hide()
        self.b_previous = button("Previous", None, lambda: self._turn(-1))
        self.b_next = button("Next", None, lambda: self._turn(1))
        self.count = plain(size=8.5)
        self.b_full = button("Full history", "primary", self._full)
        self.b_full.setToolTip("Every time and place this device was recorded, across all your logs")
        self.b_log = button("Open log", None, self._open_log)
        self.b_log.setToolTip("Open the log this record came from, with the device selected")
        for widget in (self.b_previous, self.b_next):
            foot.addWidget(widget)
        foot.addWidget(self.count, 1)
        foot.addWidget(self.b_nearest)
        foot.addWidget(self.b_log)
        foot.addWidget(self.b_full)
        right.addLayout(self.count_line)
        right.addLayout(foot)
        self.body.addWidget(self.right, 6)
        layout.addLayout(self.body, 1)
        self._show_stays([])
        self._set_buttons()
        self.arrange("wide", 1000, 700)

    def _wire(self):
        self.at.dateTimeChanged.connect(self._time_edited)
        self.window_box.currentIndexChanged.connect(lambda _: self._changed())
        self.radius.currentIndexChanged.connect(self._radius_changed)
        self.where.editingFinished.connect(self._place_typed)
        self.where.textChanged.connect(lambda text: None if text else self._place_typed())
        self.search.textChanged.connect(lambda _: self._changed(fit=False))
        self.kind.currentIndexChanged.connect(lambda _: self._changed(fit=False))
        self.log.currentIndexChanged.connect(lambda _: self._changed(fit=False))

    def arrange(self, shape, width, height):
        """Side by side with room to spare; the map over the list on a portrait or square screen."""
        narrow = shape == "narrow"
        tall = height >= 560 and not narrow
        rows = "one" if width >= 900 else "two" if width >= 560 else "three"
        # The filters need about 430 pixels to stand in one line; the list gets 6 parts of 11 beside the map.
        split = (width if narrow else width * 6 // 11) < 430
        mode = narrow, tall, rows, split, height < 430, width < 430
        if mode == self._layout_mode:
            return
        self._layout_mode = mode
        self.at.setDisplayFormat("d MMM yyyy  HH:mm" if width < 430 else "ddd d MMM yyyy  HH:mm")
        grid = self.controls
        while grid.count():
            grid.takeAt(0)
        for column in range(9):
            grid.setColumnStretch(column, 0)
        when = (self.when_label, self.at, self.window_box)
        where = (self.where_label, self.where, self.radius)
        buttons = (self.b_here, self.b_last, self.b_reset)
        if rows == "one":
            for column, widget in enumerate((*when, *where, *buttons)):
                grid.addWidget(widget, 0, column)
            grid.setColumnStretch(4, 1)
        elif rows == "two":
            for column, widget in enumerate((*when, self.b_last, self.b_reset)):
                grid.addWidget(widget, 0, column)
            for column, widget in enumerate((*where, self.b_here)):
                grid.addWidget(widget, 1, column)
            grid.setColumnStretch(1, 1)
        else:
            for line, group in enumerate((when, where)):
                for column, widget in enumerate(group):
                    grid.addWidget(widget, line, column)
            line = QHBoxLayout()
            for widget in buttons:
                line.addWidget(widget, 1)
            grid.addLayout(line, 2, 0, 1, 3)
            grid.setColumnStretch(1, 1)
        for widget, line, column, span in ((self.search, 0, 0, 2 if split else 1), (self.kind, int(split), 0 if split else 1, 1),
                                           (self.log, int(split), 1 if split else 2, 1)):
            self.filter_row.addWidget(widget, line, column, 1, span)
        for column, share in enumerate((1, 1, 0) if split else (3, 2, 2)):
            self.filter_row.setColumnStretch(column, share)
        self.detail.setVisible(height >= 430)       # the same words as the choices above it
        self.body.setDirection(QBoxLayout.Direction.TopToBottom if narrow else QBoxLayout.Direction.LeftToRight)
        self.body.setStretch(0, 4 if narrow else 5)
        self.body.setStretch(1, 6)
        # The count names a log here, which is one long word: a narrow list gives it a line of its own.
        above = width < 430
        if (self.count_line.indexOf(self.count) >= 0) != above:
            old, new = (self.foot, self.count_line) if above else (self.count_line, self.foot)
            old.removeWidget(self.count)
            new.insertWidget(0 if above else new.indexOf(self.b_nearest), self.count, 1)
            self.foot.setAlignment(Qt.AlignmentFlag.AlignRight if above else Qt.AlignmentFlag(0))
        self._tall = tall
        self._show_stays(self.stay_model.rows)
        self._fit_columns()

    def eventFilter(self, watched, event):
        if watched is self.devices.viewport() and event.type() == QEvent.Type.Resize:
            self._fit_columns()
        return super().eventFilter(watched, event)

    def _fit_columns(self):
        """The name takes what is left. A narrow list drops the signal, then the log's own column (still under Open log)."""
        width = self.devices.viewport().width()
        shown = {0: 0, 1: 132, 2: 76, 3: 76, 4: 190 if width >= 700 else 130}
        for column, least in ((2, 560), (3, 480), (4, 400)):
            self.devices.setColumnHidden(column, width < least)
        header = self.devices.horizontalHeader()
        for column, size in shown.items():
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch if column == 0 else QHeaderView.ResizeMode.Interactive)
            if column:
                self.devices.setColumnWidth(column, size)

    # Choosing when and where
    def begin(self):
        """The pane comes on screen."""
        if not self._began:
            self._began = True
            self.last.ask(moments.latest, self.store)
            self.paths.ask(moments.routes, self.store)

    def updated(self):
        """The index took in new logs."""
        if self._began:
            self.last.ask(moments.latest, self.store)
            self.paths.ask(moments.routes, self.store)
            self._ask_stays()
            self.ask(fit=False)

    def span(self):
        """(start, end) in epoch seconds, or (None, None) for any time."""
        window = self.window_box.currentData()
        if window is ANY:
            return None, None
        if window == VISIT:
            return self._visit
        at = self.at.dateTime()
        if window == DAY:
            first = QDateTime(at.date(), at.time())
            first.setTime(first.time().fromMSecsSinceStartOfDay(0))
            return first.toSecsSinceEpoch(), first.addDays(1).toSecsSinceEpoch() - 1
        # The minute shown, as a whole: 09:10 ± 2 minutes reaches from 09:08:00 to 09:12:59.
        moment = at.toSecsSinceEpoch() // 60 * 60
        return moment - window, moment + window + 59

    def _quiet(self, widget, method, *args):
        widget.blockSignals(True)
        getattr(widget, method)(*args)
        widget.blockSignals(False)

    def _set_time(self, when, window):
        self._quiet(self.at, "setDateTime", QDateTime.fromSecsSinceEpoch(int(when)))
        self._set_visit(None)
        self._quiet(self.window_box, "setCurrentIndex", max(0, self.window_box.findData(window)))

    def _set_visit(self, visit):
        """Offer "That whole visit" for (first, last), or take it away."""
        self._visit = visit
        at = self.window_box.findData(VISIT)
        if visit and at < 0:
            self._quiet(self.window_box, "addItem", "That whole visit", VISIT)
        elif not visit and at >= 0:
            self._quiet(self.window_box, "removeItem", at)

    def _set_place(self, place):
        self.place = place
        text = "%.5f, %.5f" % place if place else ""
        self._quiet(self.where, "setText", text)
        self.where.setProperty("bad", False)
        self._quiet(self.log, "setCurrentIndex", 0)
        self._ask_stays()

    def show_moment(self, when=None, lat=None, lon=None, window=300, metres=250):
        """Opened from elsewhere: a record of a device, a visit."""
        self.begin()
        self._clear_filters()
        if when is not None:
            self._set_time(when, window)
        else:
            self._set_visit(None)
            self._quiet(self.window_box, "setCurrentIndex", 0)
        self._quiet(self.radius, "setCurrentIndex", max(0, self.radius.findData(metres)))
        self._set_place((lat, lon) if lat is not None and lon is not None else None)
        self.ask()

    def choose_place(self, lat, lon):
        self._set_place((lat, lon))
        self.ask(fit=False)

    def choose_occasion(self, index):
        """One of the times you were at this place: the whole of it, whatever its length."""
        if not 0 <= index < len(self.stay_model.rows):
            return
        row = self.stay_model.rows[index]
        middle, half = (row["first"] + row["last"]) / 2, (row["last"] - row["first"]) / 2
        window = next((value for _text, value in WINDOWS if isinstance(value, int) and value >= half + 60), VISIT)
        self._set_time(middle, window)
        if window == VISIT:             # the day around its middle would leave out what is past midnight
            self._set_visit((row["first"], row["last"]))
            self._quiet(self.window_box, "setCurrentIndex", self.window_box.findData(VISIT))
        self._quiet(self.stay_box, "setCurrentIndex", index)
        self._quiet(self.log, "setCurrentIndex", 0)
        self.ask(fit=False)

    def use_here(self):
        fix = self.ctl.gps_fix() if hasattr(self.ctl, "gps_fix") else {}
        if fix.get("valid") and fix.get("latitude") is not None:
            self._set_place((fix["latitude"], fix["longitude"]))
            self.ask()
        else:
            self.message.emit("There is no GPS fix right now. Tap the place on the map instead.")

    def use_last(self):
        if self._newest:
            self._clear_filters()
            self._set_time(self._newest["last"], 900)
            self._set_place(None)
            self.ask()
        else:
            self.message.emit("No saved log with a recorded time yet.")

    def use_nearest(self):
        nearest = (self._answer or {}).get("nearest")
        if nearest is not None:
            window = self.window_box.currentData()
            self._set_time(nearest, window if window not in (ANY, VISIT) else 300)
            self.ask()

    def clear(self):
        self._clear_filters()
        self._set_visit(None)
        self._quiet(self.window_box, "setCurrentIndex", 0)
        self._set_place(None)
        self.ask()

    def _clear_filters(self):
        self._quiet(self.search, "clear")
        for box in (self.kind, self.log):
            self._quiet(box, "setCurrentIndex", 0)

    def _time_edited(self, *_):
        if self.window_box.currentData() in (ANY, VISIT):   # a time was chosen: it should count
            self._quiet(self.window_box, "setCurrentIndex", self.window_box.findData(900))
        self._set_visit(None)
        self._changed()

    def _place_typed(self):
        text = self.where.text().strip()
        place = moments.read_place(text) if text else None
        if text and place is None:
            self.message.emit("Type a place as latitude, longitude. For example 40.0102, -83.0058. Or tap it on the map.")
            return
        now = "%.5f, %.5f" % self.place if self.place else ""
        if text != now:
            self._set_place(place)
            self.ask()

    def _radius_changed(self, *_):
        self._ask_stays()
        self._changed()

    def _changed(self, fit=True):
        self._offset = 0
        if fit:                 # another time or distance: the log picked before may not be there at all
            self._quiet(self.log, "setCurrentIndex", 0)
        self._fit_next = self._fit_next or fit
        self._timer.start()

    # Asking and showing
    def ask(self, fit=True):
        self._timer.stop()
        fit, self._fit_next = fit or self._fit_next, False
        self._offset = 0
        self._query(fit)

    def _center(self):
        return (*self.place, self.radius.currentData()) if self.place else None

    def _query(self, fit=False):
        start, end = self.span()
        center = self._center()
        self.map.circle = center
        self.map.update()
        self._answer = None
        self.model.replace([])
        self.b_nearest.hide()
        self._set_buttons()
        if start is None and center is None:
            self.found.drop()
            self._hint = HINT
            self.hint.check()
            self.title.setText("Who was here?")
            self.detail.setText("")
            self.count.setText("")
            self._name_kinds(None)
            self._show_spots([])
            return
        self._fit_after = fit
        self._hint = "Looking through your logs…"
        self.hint.check()
        self.found.ask(moments.around, self.store, start, end, center, kind=self.kind.currentData() or "",
                       text=self.search.text().strip(), source_id=self.log.currentData(), limit=PAGE_SIZE,
                       offset=self._offset)

    def _ask_stays(self):
        self._show_stays([])
        if self.place:
            self.stays.ask(moments.occasions, self.store, self._center())
        else:
            self.stays.drop()

    def _asked(self):
        """The question in words: 'Tue 08 Dec 2026 · 09:05 – 09:15 · within 100 m of 40.01020, -83.00580'."""
        start, end = self.span()
        words = []
        if start is None:
            words.append("Any time")
        elif self.window_box.currentData() == DAY:
            words.append(day(start))
        elif day(start) != day(end):
            words.append(" to ".join("%s %s" % (day(when), time.strftime("%H:%M", time.localtime(when)))
                                     for when in (start, end)))
        else:
            words.extend((day(start), hours({"first": start, "last": end})))
        if self.place:
            words.append("%s of %.5f, %.5f" % (self.radius.currentText().lower(), *self.place))
        return " · ".join(words)

    def _found(self, answer, error):
        if error or answer is None:
            self._hint = "Could not read the history: " + (error or "no answer")
            self.title.setText("Who was here?")         # not the count of the question before
            self.detail.setText("")
            self.count.setText("")
            self.hint.check()
            return
        self._answer = answer
        self._rows_total = answer["total"]
        everything = answer["wifi"] + answer["bluetooth"]
        self.title.setText("%s device%s" % (format(everything, ","), "" if everything == 1 else "s"))
        self.detail.setText(self._asked())
        self._name_kinds(answer)
        self._name_logs(answer["logs"])
        nearest = answer["nearest"]
        if everything:
            self._hint = "Nothing here matches these filters."
        elif nearest is not None:
            self._hint = "Nothing was recorded %s. The closest record is from %s, %s." % (
                "here then" if self.place else "then", day(nearest), time.strftime("%H:%M", time.localtime(nearest)))
            self.b_nearest.setText("Go to " + time.strftime("%d %b, %H:%M", time.localtime(nearest)))
        else:
            self._hint = ("None of your logs has a record with a position here. Tap closer to one of your routes, or look "
                          "further around." if self.place else "None of your logs has a record with a time yet.")
        self.b_nearest.setVisible(not everything and nearest is not None)
        self.model.replace(answer["rows"])
        self.hint.check()
        self._count()
        self._show_spots(answer["spots"], self._fit_after)
        self.map.keep_in_view()
        self._set_buttons()

    def _count(self):
        """How far down the list this is; or the picked device's log, where its column did not fit."""
        row, answer = self._row(), self._answer
        if row and self.devices.isColumnHidden(4):
            self.count.setText("From " + logs_label(row).replace("\n", " "))
        elif answer and self._rows_total:
            last = answer["offset"] + len(answer["rows"])
            self.count.setText("%s–%s of %s" % tuple(format(n, ",") for n in (answer["offset"] + 1, last, self._rows_total)))
        else:
            self.count.setText("")

    def _show_spots(self, spots, fit=False):
        self.map.points = [(s["lat"], s["lon"], theme.BLE_COLOR, 4) for s in spots]
        self.map.markers = []
        if fit:
            ends = [(s["lat"], s["lon"]) for s in spots]
            if self.place:
                lat, lon, metres = self._center()
                ends += [(lat + metres / 111000, lon), (lat - metres / 111000, lon)]
            if ends:
                margin = max(12, min(40, min(self.map.width(), self.map.height()) // 6))
                self.map.fit(ends, margin=margin, max_zoom=17)
        self.map.update()

    def _name_kinds(self, answer):
        """The choices with how many of each there are."""
        kept = max(0, self.kind.currentIndex())
        counts = ("", "", "") if answer is None else tuple(
            " (%s)" % format(n, ",") for n in (answer["wifi"] + answer["bluetooth"], answer["bluetooth"], answer["wifi"]))
        self.kind.blockSignals(True)
        self.kind.clear()
        for (text, value), number in zip((("All", ""), ("Bluetooth", "bluetooth"), ("Wi-Fi", "WIFI")), counts):
            self.kind.addItem(text + number, value)
        self.kind.setCurrentIndex(kept)
        self.kind.blockSignals(False)

    def _name_logs(self, logs):
        kept = self.log.currentData()
        self.log.blockSignals(True)
        self.log.clear()
        self.log.addItem("All logs (%d)" % len(logs) if logs else "All logs", None)
        for log in logs:
            self.log.addItem("%s (%s)" % (log["name"], format(log["devices"], ",")), log["id"])
            self.log.setItemData(self.log.count() - 1, log["path"], Qt.ItemDataRole.ToolTipRole)
        self.log.setCurrentIndex(max(0, self.log.findData(kept)))
        self.log.blockSignals(False)

    def _show_stays(self, rows, total=None):
        self.stay_model.replace(rows)
        self._quiet(self.stay_box, "setCurrentIndex", -1)
        tall = getattr(self, "_tall", True)
        self.stay_title.setVisible(bool(rows) and tall)
        self.stay_table.setVisible(bool(rows) and tall)
        self.stay_box.setVisible(bool(rows) and not tall)
        if total is not None:
            self.stay_title.setText("TIMES YOU WERE HERE (%s)" % format(total, ","))
            self.stay_box.setPlaceholderText("Times you were here (%s)" % format(total, ","))

    def _stayed(self, answer, _error):
        if answer and self.place:
            self._show_stays(answer["rows"], answer["total"])

    def _latest(self, answer, _error):
        first = self._newest is None
        self._newest = answer
        self.b_last.setEnabled(bool(answer))
        if answer and first and self.window_box.currentData() is ANY and not self.place:
            self._quiet(self.at, "setDateTime", QDateTime.fromSecsSinceEpoch(int(answer["last"])))

    def _routes(self, pieces, _error):
        pieces = sorted(pieces or (), key=len, reverse=True)[:ROUTES_SHOWN]
        self.map.overlays = [(piece, theme.FAINT, False, ()) for piece in pieces]
        if pieces and not self.place and not self.map.points:
            self.map.fit([p for piece in pieces[:20] for p in piece[::max(1, len(piece) // 40)]], margin=24, max_zoom=16)
        self.map.update()

    def _turn(self, step):
        self._offset = max(0, self._offset + step * PAGE_SIZE)
        self._query()

    def _row(self):
        index = self.devices.currentIndex()
        return self.model.rows[index.row()] if index.isValid() and index.row() < len(self.model.rows) else None

    def _picked(self, *_):
        row = self._row()
        self.map.markers = []
        if row and row.get("here_lat") is not None:
            at = row["here_lat"], row["here_lon"]
            self.map.markers = [(*at, theme.GOLD, "")]
            spot = self.map.to_screen(*at)
            if not self.map.rect().contains(spot.toPoint()):
                self.map.center = at
        self.map.update()
        self._set_buttons()
        self._count()

    def _set_buttons(self):
        row = self._row()
        more = self._rows_total > PAGE_SIZE and bool(self.model.rows)
        self.b_previous.setVisible(more)
        self.b_next.setVisible(more)
        self.b_previous.setEnabled(self._offset > 0)
        self.b_next.setEnabled(self._offset + PAGE_SIZE < self._rows_total)
        empty = not self.b_nearest.isHidden()
        self.b_full.setVisible(not empty)
        self.b_log.setVisible(not empty)
        self.b_full.setEnabled(row is not None)
        self.b_log.setEnabled(bool(row) and any(log["present"] for log in row.get("here_logs", ())))

    def _full(self):
        row = self._row()
        if row:
            self.full_history.emit(row["kind"], row["address"])

    def _open_log(self):
        row = self._row()
        if row:
            self.b_log.setEnabled(False)
            self.source.ask(moments.source_record, self.store, dict(row))

    def _sourced(self, answer, error):
        self._set_buttons()
        record, checked = answer or (None, {"ready": False, "error": error})
        if checked.get("ready"):
            if "source_text" in checked:
                record["source_text"] = checked["source_text"]
            self.open_record.emit(record)
        else:
            self.message.emit("That log cannot be opened: " + checked.get("error", "unavailable"))

    def release(self):
        """The page has been away for a while: keep the question, not the answer."""
        self.found.drop()
        self.model.replace([])
        self._answer = None
        self.map._release_hidden()

    def close_lanes(self):
        self._timer.stop()
        for lane in (self.found, self.stays, self.last, self.paths, self.source):
            lane.close()
