"""The History view of the Recon page: what every past Recon session and drive flagged, drawn from the logs.

At the top, the headline numbers. Under them, what kinds were found (a ring: click a kind to look at it alone), when in
the week they show up (an hour-by-day grid), how many new ones each stretch of time brought, the devices that keep
coming back, and how close they came. Pick a device to see its signal over every visit.

The logs are read in a worker thread (qmdesk.reconlog), so a big folder never holds the window up."""

import threading
import time

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (QBoxLayout, QComboBox, QFrame, QGridLayout, QHBoxLayout, QListWidget, QListWidgetItem,
                               QScrollArea, QStyle, QStyledItemDelegate, QVBoxLayout, QWidget)

from . import reconlog, theme
from .charts import Bars, Punchcard, Ring, SignalTrace, Timeline, category_color
from .widgets import EmptyHint, Reflow, StatCard, button, card, label

RESCAN_S = 20.0
SAVE_EVERY_S = 300.0        # the cache file is written at most this often while a log keeps growing
WORKER_LINES = 20000        # a choice of more log lines than this is worked out in a worker thread
ROW = Qt.ItemDataRole.UserRole + 1


def plural(category):
    try:
        from .sightings import plural_of
        return plural_of(category)
    except Exception:
        return reconlog.label_of(category) + "s"


class DeviceRow(QStyledItemDelegate):
    """A device in the list: its kind's colour, what it is and what it is called, how often it came back, and a
    small line of its signal with its best reading."""

    HEIGHT = 54

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        if index.data(ROW) is None:
            return size
        size.setWidth(self.parent().viewport().width())
        size.setHeight(self.HEIGHT)
        return size

    def paint(self, p, option, index):
        d = index.data(ROW)
        if d is None:
            return super().paint(p, option, index)
        r = option.rect.adjusted(6, 4, -8, -4)
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if option.state & QStyle.StateFlag.State_Selected:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.qcolor(theme.GOLD, 36))
            p.drawRoundedRect(QRectF(option.rect.adjusted(2, 1, -2, -1)), 6, 6)
        color = QColor(category_color(d.category))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawRoundedRect(QRectF(r.x(), r.y() + 3, 4, r.height() - 6), 2, 2)
        right = 92
        x = r.x() + 12
        text_w = max(40, r.width() - 12 - right - 8)
        # The first line: kind, and a tag when it followed you.
        p.setFont(theme.ui_font(9.5, QFont.Weight.DemiBold))
        fm = p.fontMetrics()
        tag = "FOLLOWED" if d.following else ""
        tag_w = 0
        if tag:
            p.setFont(theme.ui_font(7, QFont.Weight.Bold))
            tag_w = p.fontMetrics().horizontalAdvance(tag) + 12
            p.setFont(theme.ui_font(9.5, QFont.Weight.DemiBold))
        title = fm.elidedText("%s · %s" % (d.kind, d.title), Qt.TextElideMode.ElideRight, int(text_w - tag_w))
        p.setPen(color)
        p.drawText(QRectF(x, r.y(), text_w, 18), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                   title)
        if tag:
            tx = x + fm.horizontalAdvance(title) + 8
            box = QRectF(tx, r.y() + 2, tag_w - 4, 14)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.qcolor(theme.RED, 50))
            p.drawRoundedRect(box, 4, 4)
            p.setPen(QColor(theme.RED))
            p.setFont(theme.ui_font(7, QFont.Weight.Bold))
            p.drawText(box, int(Qt.AlignmentFlag.AlignCenter), tag)
        # The second line: how often and when.
        sessions = len(d.sessions)
        detail = "%d session%s · %d visit%s · %s" % (sessions, "" if sessions == 1 else "s", d.visits,
                                                     "" if d.visits == 1 else "s", reconlog.when_text(d.last))
        if d.alerts:
            detail += " · %d alert%s" % (d.alerts, "" if d.alerts == 1 else "s")
        p.setFont(theme.ui_font(8.5))
        p.setPen(QColor(theme.MUTED))
        p.drawText(QRectF(x, r.y() + 20, text_w, 16), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                   p.fontMetrics().elidedText(detail, Qt.TextElideMode.ElideRight, int(text_w)))
        # On the right: the best signal, and a small line of every reading.
        rx = r.right() - right
        p.setFont(theme.ui_font(9, QFont.Weight.DemiBold))
        p.setPen(QColor(theme.rssi_color(d.best)))
        p.drawText(QRectF(rx, r.y(), right, 18), int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                   "%d dBm" % d.best if d.best is not None else "—")
        trace = d.trace(40)
        if len(trace) >= 2:
            box = QRectF(rx + 8, r.y() + 22, right - 8, r.height() - 24)
            lo, hi = -100.0, -30.0
            step = box.width() / (len(trace) - 1)
            pts = [(box.left() + i * step,
                    box.bottom() - box.height() * (min(hi, max(lo, v)) - lo) / (hi - lo)) for i, (_t, v) in
                   enumerate(trace)]
            p.setPen(QPen(theme.qcolor(theme.rssi_color(d.best), 220), 1.4))
            for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
                p.drawLine(int(x0), int(y0), int(x1), int(y1))
        p.setPen(QPen(theme.qcolor(theme.LINE, 160), 1))
        p.drawLine(option.rect.left() + 8, option.rect.bottom(), option.rect.right() - 8, option.rect.bottom())
        p.restore()


class Fact(QFrame):
    """A small number with its name: one cell of a device's details."""

    def __init__(self, title, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 6, 10, 6)
        lay.setSpacing(0)
        lay.addWidget(label(title.upper(), "statLabel", 7.5, QFont.Weight.DemiBold))
        self.value = label("—", "statValue", 13, QFont.Weight.Bold)
        lay.addWidget(self.value)

    def set(self, text, color=None):
        self.value.setText(str(text))
        self.value.setStyleSheet("color: %s;" % (color or theme.TEXT))


def section(title):
    return label(title, "section", 9)


class HistoryView(QWidget):
    built = Signal(object, object)          # history, error
    prepared = Signal(object, object)       # reconlog.Prepared, its turn number

    def __init__(self, ctl, parent=None):
        super().__init__(parent)
        self.ctl = ctl
        self.history = None
        self.view = None
        self.category = None
        self.picked_key = None
        self._sig = None
        self._loading = False
        self._pending = False
        self._checked = 0.0
        self._narrow = None
        self.built.connect(self._built)
        self.prepared.connect(self._prepared)
        self._cache = None
        self._cache_lock = threading.Lock()
        self._saved_at = 0.0
        self._turn = 0

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 8, 0, 0)
        root.setSpacing(8)
        tools = QHBoxLayout()
        tools.setSpacing(8)
        self.scope = QComboBox()
        self.scope.setMinimumWidth(150)
        self.scope.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.scope.setMinimumContentsLength(14)
        self.scope.setToolTip("Every log, one kind of log, or one session alone")
        self.scope.currentIndexChanged.connect(lambda _i: self.apply())
        tools.addWidget(self.scope, 1)
        self.b_kind = button("", "filter", self._clear_kind)
        self.b_kind.setToolTip("Showing one kind only. Click to show every kind again.")
        self.b_kind.hide()
        tools.addWidget(self.b_kind)
        self.b_rescan = button("Rescan", None, lambda: self.load(force=True))
        self.b_rescan.setToolTip("Read the logs again")
        tools.addWidget(self.b_rescan)
        root.addLayout(tools)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        self.body = body
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 0, 4, 4)
        lay.setSpacing(10)

        self.summary = label("Reading the logs…", "muted", 9, wrap=True)
        lay.addWidget(self.summary)
        stats = Reflow(min_width=112)
        self.s_sessions = StatCard("Sessions", theme.TEXT)
        self.s_devices = StatCard("Flagged devices", theme.AMBER)
        self.s_alerts = StatCard("Alerts", theme.RED)
        self.s_repeat = StatCard("Back again", theme.VIOLET)
        self.s_close = StatCard("Came close", theme.GREEN)
        self.s_time = StatCard("Time logged", theme.WIFI_COLOR)
        for s in (self.s_sessions, self.s_devices, self.s_alerts, self.s_repeat, self.s_close, self.s_time):
            stats.add(s)
        self.stats = stats
        lay.addWidget(stats)

        # What and when, side by side on a laptop, one above the other when narrow.
        self.row1 = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.row1.setSpacing(10)
        what, wl = card()
        wl.addWidget(section("WHAT WAS FOUND"))
        self.ring = Ring()
        self.ring.setToolTip("Click a kind to look at it alone")
        self.ring.picked.connect(self._ring_picked)
        wl.addWidget(self.ring, 1)
        self.row1.addWidget(what, 1)
        when, nl = card()
        nl.addWidget(section("WHEN THEY SHOW UP"))
        self.punch = Punchcard()
        nl.addWidget(self.punch, 1)
        self.busiest = label("", "muted", 8.5, wrap=True)
        nl.addWidget(self.busiest)
        self.row1.addWidget(when, 1)
        lay.addLayout(self.row1)

        over, ol = card()
        ol.addWidget(section("NEW DEVICES OVER TIME"))
        self.timeline = Timeline()
        self.timeline.setMinimumHeight(140)
        ol.addWidget(self.timeline)
        key = label("", "muted", 8.5, wrap=True)
        key.setTextFormat(Qt.TextFormat.RichText)
        key.setText(" &nbsp;&nbsp; ".join(
            '<span style="white-space:nowrap"><span style="color:%s">■</span> %s</span>' % (c, t)
            for c, t in ((theme.WIFI_COLOR, "New Wi-Fi"), (theme.BLE_COLOR, "New Bluetooth"),
                         (theme.RED, "● Alerts in that stretch"))))
        ol.addWidget(key)
        lay.addWidget(over)

        # The devices and the one picked.
        self.row2 = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.row2.setSpacing(10)
        most, ml = card()
        ml.addWidget(section("DEVICES WORTH A LOOK"))
        self.devices = QListWidget()
        self.devices.setItemDelegate(DeviceRow(self.devices))
        self.devices.setUniformItemSizes(True)
        self.devices.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.devices.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.devices.setFixedHeight(DeviceRow.HEIGHT * 6 + 6)
        self.devices.currentItemChanged.connect(self._picked)
        EmptyHint(self.devices, "Flagged devices from your Recon sessions and drives show here.")
        ml.addWidget(self.devices)
        self.row2.addWidget(most, 1)
        detail, dl = card()
        self.detail = detail
        self.d_title = label("Pick a device", None, 12, QFont.Weight.Bold, wrap=True)
        dl.addWidget(self.d_title)
        self.d_sub = label("Its signal over every visit shows here.", "muted", 9, wrap=True)
        self.d_sub.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        dl.addWidget(self.d_sub)
        grid = QGridLayout()
        grid.setSpacing(6)
        self.f_sessions, self.f_visits = Fact("Sessions"), Fact("Visits")
        self.f_best, self.f_alerts = Fact("Best signal"), Fact("Alerts")
        for i, f in enumerate((self.f_sessions, self.f_visits, self.f_best, self.f_alerts)):
            grid.addWidget(f, i // 2, i % 2)
        dl.addLayout(grid)
        dl.addWidget(section("SIGNAL OVER TIME"))
        self.trace = SignalTrace()
        dl.addWidget(self.trace, 1)
        self.d_facts = label("", "muted", 8.5, wrap=True)
        self.d_facts.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        dl.addWidget(self.d_facts)
        self.row2.addWidget(detail, 1)
        lay.addLayout(self.row2)

        close, cl = card()
        cl.addWidget(section("HOW CLOSE THEY CAME"))
        self.close_bars = Bars(row_height=26, label_width=0.3, empty="No signal readings yet")
        cl.addWidget(self.close_bars)
        lay.addWidget(close)
        lay.addStretch(1)

        self.scroll.setWidget(body)
        root.addWidget(self.scroll, 1)
        self._fill_scope()

    # Shape
    def set_shape(self, shape):
        narrow = shape == "narrow"
        if narrow == self._narrow:
            return
        self._narrow = narrow
        for row in (self.row1, self.row2):
            row.setDirection(QBoxLayout.Direction.TopToBottom if narrow else QBoxLayout.Direction.LeftToRight)
        self.scope.setMinimumWidth(110 if narrow else 150)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        tight = event.size().height() < 460
        self.stats.set_min_width(88 if tight else 112)
        self.stats.set_compact(tight)

    # Loading
    def _signature(self):
        return [(str(p), reconlog.Cache.stamp(p)) for p in reconlog.logs(self.ctl.root)]

    def load(self, force=False):
        sig = self._signature()
        if not force and sig == self._sig and self.history is not None:
            return
        if self._loading:
            self._pending = True
            return
        self._loading = True
        self._sig = sig
        if self.history is None:
            self.summary.setText("Reading %d log%s…" % (len(sig), "" if len(sig) == 1 else "s"))
        root = self.ctl.root

        def work():
            try:
                history, error = self._build(root), None
            except Exception as exc:        # a broken log must never take the window down
                history, error = None, exc
            self.built.emit(history, error)

        threading.Thread(target=work, daemon=True, name="recon-history").start()

    def _build(self, root):
        """The logs read again, with what each one gave kept in memory between reads: only a grown or new log is
        read, and the cache file is written when a log was added or at most every few minutes."""
        with self._cache_lock:
            if self._cache is None or self._cache_root != str(root):
                self._cache = reconlog.Cache(reconlog.cache_path(root))
                self._cache_root = str(root)
            known = set(self._cache.files)
            history = reconlog.build(root, cache=self._cache, save=False)
            now = time.monotonic()
            if self._cache.dirty and (set(self._cache.files) != known or now - self._saved_at >= SAVE_EVERY_S):
                self._cache.save()
                self._saved_at = now
            return history

    _cache_root = None

    def load_now(self):
        """The same as load(), on this thread: for tests and the screenshot script."""
        self._sig = self._signature()
        self._built(self._build(self.ctl.root), None)

    def _built(self, history, error):
        self._loading = False
        if error is not None:
            self.summary.setText("Could not read the logs: %s" % error)
        else:
            self.history = history
            self._fill_scope()
            self.apply()
        if self._pending:
            self._pending = False
            self.load()

    def _fill_scope(self):
        keep = self.scope.currentData()
        self.scope.blockSignals(True)
        self.scope.clear()
        sessions = self.history.sessions if self.history else []
        recon_n = sum(1 for s in sessions if s.kind == "recon")
        drive_n = len(sessions) - recon_n
        self.scope.addItem("Every log (%d)" % len(sessions), ("all", None))
        if recon_n and drive_n:
            self.scope.addItem("Recon sessions (%d)" % recon_n, ("kind", "recon"))
            self.scope.addItem("Drive alerts (%d)" % drive_n, ("kind", "drive"))
        for s in sessions:
            n = len(s.devices())
            self.scope.addItem("%s · %d flagged" % (s.title, n), ("session", s.id))
        i = self.scope.findData(keep) if keep is not None else 0
        self.scope.setCurrentIndex(max(0, i))
        self.scope.blockSignals(False)

    # Filters
    def _ring_picked(self, text):
        for category, _n in (self.view.categories() if self.view else []):
            if plural(category) == text:
                self.category = None if self.category == category else category
                self.apply()
                return

    def _clear_kind(self):
        self.category = None
        self.apply()

    def apply(self):
        if self.history is None:
            return
        what, value = self.scope.currentData() or ("all", None)
        args = dict(session=value if what == "session" else None, kind=value if what == "kind" else None,
                    category=self.category)
        self._turn += 1
        turn, history = self._turn, self.history
        if reconlog.line_count(history, args["session"], args["kind"]) <= WORKER_LINES:
            self._prepared(reconlog.Prepared(history, **args), turn)
            return
        # Months of logs: worked out away from the window, which keeps what it shows until the new numbers come.
        if self._shown_args != (args["session"], args["kind"], args["category"]):
            # A new choice, not the same one with a few new lines: say the numbers are on their way.
            self.summary.setText("Working out %s…" % ("every log" if what == "all" else "this choice"))

        def work():
            try:
                ready = reconlog.Prepared(history, **args)
            except Exception:           # pragma: no cover - a broken log line must never take the window down
                ready = None
            self.prepared.emit(ready, turn)

        threading.Thread(target=work, daemon=True, name="recon-history-view").start()

    def _prepared(self, ready, turn):
        if ready is None or turn != self._turn:
            return                      # a newer choice is on its way
        self.view = ready.view
        self._shown_args = ready.args
        t = ready.totals
        if self.category:
            self.b_kind.setText("Only %s  ✕" % plural(self.category))
        self.b_kind.setVisible(bool(self.category))
        if not self.history.sessions:
            self.summary.setText("No Recon or Drive Alerts logs yet. Start Recon on the Live tab, or wardrive with "
                                 "alerts on, and what they flag is summed up here.")
        elif t["first"]:
            self.summary.setText("%d flagged device%s from %s to %s." % (
                t["devices"], "" if t["devices"] == 1 else "s", reconlog.when_text(t["first"]),
                reconlog.when_text(t["last"])))
        else:
            self.summary.setText("Nothing flagged in this choice.")
        self.s_sessions.set(t["sessions"], "%d with something flagged" % ready.flagged_sessions)
        self.s_devices.set(t["devices"], "%d Wi-Fi · %d Bluetooth" % (t["wifi"], t["ble"]))
        self.s_alerts.set(t["alerts"], "%d strong signature%s" % (t["strong"], "" if t["strong"] == 1 else "s"))
        self.s_repeat.set(t["repeat"], "On more than one session")
        self.s_close.set(t["close"], "Within a few metres")
        self.s_time.set(reconlog.span_text(t["watched"]), "%d following you" % t["following"])
        cats = ready.categories
        self.ring.set([(plural(c), n, category_color(c) if self.category in (None, c) else theme.LINE)
                       for c, n in cats[:9]] +
                      ([("Other kinds", sum(n for _c, n in cats[9:]), theme.MUTED)] if len(cats) > 9 else []),
                      "{:,}".format(sum(n for _c, n in cats)), "flagged")
        self.punch.set(ready.punchcard)
        busy = ready.busiest
        self.busiest.setText("Busiest hour: %s %02d:00, %d device%s heard." % (
            busy[0], busy[1], busy[2], "" if busy[2] == 1 else "s") if busy else "")
        bins, step = ready.timeline
        self.timeline.set(bins, step)
        self.close_bars.set([(name, n, color, "%s: best signal %s" % (
            name, "%d dBm or stronger" % floor if floor > -200 else "under -78 dBm"))
            for (name, n, floor), color in zip(ready.closeness, (theme.GREEN, theme.SIG_MID, theme.AMBER, theme.RED))])
        self._ranked = ready.ranked
        self._fill_devices()

    _ranked = ()
    _shown_args = None

    def _fill_devices(self):
        keep = self.picked_key
        self.devices.blockSignals(True)
        self.devices.clear()
        chosen = None
        for d in self._ranked:
            item = QListWidgetItem("%s %s" % (d.kind, d.title))
            item.setData(ROW, d)
            item.setToolTip("%s\n%s\n%s" % (d.kind, d.title, d.confidence))
            self.devices.addItem(item)
            if d.key == keep:
                chosen = item
        self.devices.blockSignals(False)
        if chosen is None and self.devices.count():
            chosen = self.devices.item(0)
        if chosen is not None:
            self.devices.setCurrentItem(chosen)
            self._show(chosen.data(ROW))
        else:
            self._show(None)

    def _picked(self, item, _old=None):
        d = item.data(ROW) if item is not None else None
        self.picked_key = d.key if d is not None else None
        self._show(d)

    def _show(self, d):
        if d is None:
            self.d_title.setText("Pick a device")
            self.d_title.setStyleSheet("")
            self.d_sub.setText("Its signal over every visit shows here.")
            for f in (self.f_sessions, self.f_visits, self.f_best, self.f_alerts):
                f.set("—")
            self.trace.set([])
            self.d_facts.setText("")
            return
        self.d_title.setText(d.kind)
        self.d_title.setStyleSheet("color: %s;" % category_color(d.category))
        bits = [d.title] + ([d.address] if d.name else []) + ([d.vendor] if d.vendor else [])
        bits.append({"wifi": "Wi-Fi", "ble": "Bluetooth"}.get(d.transport, d.transport or ""))
        self.d_sub.setText("  ·  ".join(b for b in bits if b))
        self.f_sessions.set(len(d.sessions))
        self.f_visits.set(d.visits)
        self.f_best.set("%d dBm" % d.best if d.best is not None else "—", theme.rssi_color(d.best))
        self.f_alerts.set(d.alerts, theme.RED if d.alerts else None)
        self.trace.set(d.trace())
        facts = ["%s%s" % (d.confidence, ": " + d.evidence if d.evidence else ""),
                 "First heard %s, last heard %s, %d log line%s." % (
                     reconlog.when_text(d.first), reconlog.when_text(d.last), d.heard, "" if d.heard == 1 else "s")]
        if d.following:
            facts.insert(0, "It was heard in several places far apart: it may have been following you.")
        self.d_facts.setText("\n".join(facts))

    # Life
    def shown(self):
        self._checked = time.monotonic()
        self.load()

    def refresh(self):
        if time.monotonic() - self._checked >= RESCAN_S:
            self._checked = time.monotonic()
            self.load()

    def minimumSizeHint(self):
        return QSize(300, 300)
