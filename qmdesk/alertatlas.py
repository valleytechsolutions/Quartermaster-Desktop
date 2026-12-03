"""Analyze's Alerts tab: every alert on one map, over the way every past drive went.

Every drive you have logged is drawn on the map as the ground it covered, and every alert and detection from all of
them sits on top, where it was heard. Pick one and the drives it was heard on light up; each of those drives is listed
with when it was detected and how strongly, and a click on one shows the spot on that drive's route where you were at
that moment. So months later it is easy to go back and see where something was and when it was found.

Two scopes: This drive (the drive open in Analyze, the rest of your drives still drawn faintly under it for
context) and Every drive. The atlas itself is the same one the Sightings page uses (sightings.shared), so the two never
disagree and the logs are read once.
"""

import threading
import time

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QFont, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFrame, QGridLayout, QHBoxLayout, QListView, QScrollArea,
                               QSizePolicy, QSplitter, QStackedWidget, QVBoxLayout, QWidget)

from . import sightings, theme, tracks
from .charts import category_color
from .flow import FlowLayout
from .sightings import MOVING
from .sightingspage import (RESCAN_S, SORTS, SPOT_ROLE, TIMES, KindChip, PlaceRow, SightingsMap, SortProxy,
                            SpotDelegate, SpotModel, ago, metres, when)
from .widgets import ElideLabel, button, label

EVERY, DRIVE = "every", "drive"
SCOPE_PREF = "alerts_scope"


def _plural(n, word):
    return "{:,} {}{}".format(n, word, "" if n == 1 else "s")


class Figure(QFrame):
    """A number with its name, as on the Sightings page, but its number shrinks and then ends in … rather than
    pushing the panel wider on a small screen."""

    def __init__(self, title, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(60)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 6, 10, 6)
        lay.setSpacing(0)
        name = ElideLabel(title.upper())
        name.setObjectName("statLabel")
        name.setFont(theme.ui_font(7.5, QFont.Weight.DemiBold))
        lay.addWidget(name)
        self.value = ElideLabel("—", shrink=4)
        self.value.setObjectName("statValue")
        self.value.setFont(theme.ui_font(14, QFont.Weight.Bold))
        lay.addWidget(self.value)

    def set(self, text, color=None):
        self.value.setText(str(text))
        self.value.setStyleSheet("color: %s;" % (color or theme.TEXT))


class DetectionRow(QFrame):
    """One drive a device was heard on: when, how often, how strongly. A click shows where you were then; Analyze ›
    opens that whole drive."""

    def __init__(self, first, second, on_click, on_analyze=None, parent=None):
        super().__init__(parent)
        self.setObjectName("detRow")
        self.on_click = on_click
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Show where you were on this drive when it was heard")
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.set_picked(False)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 5, 6, 5)
        lay.setSpacing(6)
        words = QVBoxLayout()
        words.setSpacing(1)
        self.top = ElideLabel(first)
        self.top.setFont(theme.ui_font(9, QFont.Weight.DemiBold))
        self.bottom = ElideLabel(second)
        self.bottom.setFont(theme.ui_font(8.5))
        self.bottom.setStyleSheet("color: %s;" % theme.MUTED)
        for w in (self.top, self.bottom):
            w.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            words.addWidget(w)
        lay.addLayout(words, 1)
        if on_analyze is not None:
            go = button("Analyze ›", None, on_analyze)
            go.setToolTip("Open this whole drive in Analyze")
            go.setFont(theme.ui_font(8.5, QFont.Weight.DemiBold))
            go.setStyleSheet("QPushButton { padding: 3px 8px; }")
            lay.addWidget(go, 0, Qt.AlignmentFlag.AlignVCenter)

    def set_picked(self, on):
        edge = theme.CYAN if on else theme.LINE
        self.setStyleSheet("QFrame#detRow { background: %s; border: 1px solid %s; border-left: 3px solid %s; "
                           "border-radius: 8px; } QFrame#detRow:hover { border-color: %s; }" % (
                               theme.RAISED, edge, theme.CYAN if on else theme.FAINT, theme.CYAN))

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.on_click()
        super().mouseReleaseEvent(event)


class AlertAtlas(QWidget):
    built = Signal(object, object, object)      # atlas, error, what it was built for ("every" or a drive token)

    def __init__(self, ctl, parent=None):
        super().__init__(parent)
        self.ctl = ctl
        self.atlas = None                # every drive (sightings.shared)
        self.mini = None                 # a drive whose logs are not in the data folder: read on its own
        self.report = None               # the drive open in Analyze
        self.drive_sids = set()          # that drive's sessions in the atlas the scope uses
        self.scope = ctl.prefs.get(SCOPE_PREF, EVERY) if hasattr(ctl, "prefs") else EVERY
        if self.scope not in (EVERY, DRIVE):
            self.scope = EVERY
        self.only = None                 # set of categories, or None for every kind
        self.view = []
        self.picked_spot = None
        self.picked_drive = None
        self.chips = {}
        self.rows = []
        self._loading = False
        self._pending = False
        self._mini_for = None
        self._lengths = {}               # (id(atlas), session id): metres driven
        self._fit_next = True
        self._narrow = None
        self._tracks_of = None           # the atlas whose routes are on the map
        self._checked = 0.0              # when the logs were last looked at
        self.built.connect(self._built)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 10, 0, 0)
        root.setSpacing(8)

        tools = QWidget()
        tools.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self.tool_flow = FlowLayout(tools, 6, 6)
        self.b_drive = button("This drive", "filter", lambda: self.set_scope(DRIVE), checkable=True)
        self.b_drive.setToolTip("The alerts of the drive open in Analyze, with your other drives faint under it")
        self.b_every = button("Every drive", "filter", lambda: self.set_scope(EVERY), checkable=True)
        self.b_every.setToolTip("Every alert from every drive you have logged, over the ground they covered")
        for b in (self.b_drive, self.b_every):
            b.setFont(theme.ui_font(9, QFont.Weight.Bold))
            b.setStyleSheet("QPushButton#filter { padding: 4px 12px; }")
            self.tool_flow.addWidget(b)
        self.when = QComboBox()
        for text, days in TIMES:
            self.when.addItem(text, days)
        self.when.setToolTip("Only what was heard in this time")
        self.when.currentIndexChanged.connect(lambda _i: self.apply(fit=True))
        self.tool_flow.addWidget(self.when)
        self.b_alerts = button("Alerted only", "filter", lambda: self.apply(fit=True), checkable=True)
        self.b_alerts.setToolTip("Only what raised an alert while driving, not everything a signature matched")
        self.b_alerts.setFont(theme.ui_font(8.5, QFont.Weight.DemiBold))
        self.b_alerts.setStyleSheet("QPushButton#filter { padding: 3px 10px; border-radius: 12px; }")
        self.tool_flow.addWidget(self.b_alerts)
        rule = QFrame()
        rule.setFixedSize(1, 18)
        rule.setStyleSheet("background: %s;" % theme.LINE)
        self.tool_flow.addWidget(rule)
        self._fixed = self.tool_flow.count()
        root.addWidget(tools)
        self.tools = tools

        self.stack = QStackedWidget()
        root.addWidget(self.stack, 1)
        empty = QWidget()
        el = QVBoxLayout(empty)
        el.addStretch(1)
        self.empty_title = label("Reading your drives…", None, 14, QFont.Weight.Bold)
        self.empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        el.addWidget(self.empty_title)
        self.empty_text = label("", "help", 10, wrap=True)
        self.empty_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        el.addWidget(self.empty_text)
        el.addStretch(2)
        self.stack.addWidget(empty)

        self.split = QSplitter(Qt.Orientation.Horizontal)
        self.split.setChildrenCollapsible(False)
        self.split.setHandleWidth(6)
        self.map = SightingsMap()
        self.map.picked.connect(self._map_picked)
        self.map.b_fit.clicked.connect(self.fit)
        self.map.b_fit.setToolTip("Show it all")
        keys = QVBoxLayout(self.map)
        keys.setContentsMargins(10, 10, 54, 10)
        self.key = label("", None, 8.5)
        self.key.setTextFormat(Qt.TextFormat.RichText)
        self.key.setStyleSheet("background: rgba(%s,215); border-radius: 8px; padding: 4px 9px;" % theme.BG_RGB)
        self.key.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        row = QHBoxLayout()
        row.addWidget(self.key, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        row.addStretch(1)
        keys.addLayout(row)
        keys.addStretch(1)
        self.split.addWidget(self.map)
        self.side = QStackedWidget()
        self.side.setMinimumWidth(260)
        self.side.addWidget(self._list_panel())
        self.side.addWidget(self._detail_panel())
        self.split.addWidget(self.side)
        self.split.setStretchFactor(0, 3)
        self.split.setStretchFactor(1, 2)
        self.stack.addWidget(self.split)
        self._show_scope()
        esc = QShortcut(QKeySequence("Escape"), self, activated=self.back)
        esc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        fit = QShortcut(QKeySequence("F"), self, activated=self.fit)
        fit.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)

    # Panels
    def _list_panel(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        top = QHBoxLayout()
        top.setSpacing(6)
        self.count_label = ElideLabel("")
        self.count_label.setObjectName("section")
        self.count_label.setFont(theme.ui_font(8.5, QFont.Weight.Bold))
        self.count_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        top.addWidget(self.count_label, 1)
        self.sort = QComboBox()
        for text, key, _down in SORTS:
            self.sort.addItem(text, key)
        self.sort.setToolTip("Sort the list")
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
        t.clicked.connect(lambda index: self.open_spot(index.data(SPOT_ROLE), zoom=False))
        t.activated.connect(lambda index: self.open_spot(index.data(SPOT_ROLE), zoom=True))
        lay.addWidget(t, 1)
        self._resort()
        return w

    def _detail_panel(self):
        outer = QWidget()
        ol = QVBoxLayout(outer)
        ol.setContentsMargins(0, 0, 0, 0)
        ol.setSpacing(6)
        top = QHBoxLayout()
        b_back = button("‹ Back", None, self.back)
        b_back.setToolTip("Back to every alert (Esc)")
        top.addWidget(b_back)
        top.addStretch(1)
        self.b_copy = button("Copy", None, self._copy)
        self.b_copy.setToolTip("Copy its address and where it is")
        top.addWidget(self.b_copy)
        self.b_sight = button("Sightings ›", None, self._to_sightings)
        self.b_sight.setToolTip("Open it on the Sightings page, with every filter")
        top.addWidget(self.b_sight)
        ol.addLayout(top)
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(2, 2, 8, 2)
        lay.setSpacing(8)
        self.d_kind = ElideLabel("")
        self.d_kind.setFont(theme.ui_font(9, QFont.Weight.Bold))
        lay.addWidget(self.d_kind)
        self.d_title = label("", None, 14, QFont.Weight.Bold, wrap=True)
        self.d_title.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(self.d_title)
        self.d_sub = label("", "muted", 9, wrap=True)
        self.d_sub.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(self.d_sub)
        self.d_about = label("", "help", 9, wrap=True)
        self.d_about.setObjectName("about")
        self.d_about.setStyleSheet("QLabel#about { background: %s; border: 1px solid %s; border-radius: 8px;"
                                   " padding: 7px 9px; color: %s; }" % (theme.RAISED, theme.LINE, theme.TEXT))
        grid = QGridLayout()
        grid.setSpacing(6)
        self.f_drives, self.f_seen = Figure("Drives"), Figure("Times logged")
        self.f_first, self.f_best = Figure("First detected"), Figure("Best signal")
        for i, f in enumerate((self.f_drives, self.f_seen, self.f_first, self.f_best)):
            grid.addWidget(f, i // 2, i % 2)
        lay.addLayout(grid)
        self.d_when_title = label("WHEN AND WHERE IT WAS DETECTED", "section", 8.5, wrap=True)
        lay.addWidget(self.d_when_title)
        self.d_when_hint = label("Pick a drive to see where you were on it when this was heard.", "muted", 8.5,
                                 wrap=True)
        lay.addWidget(self.d_when_hint)
        self.d_drives = QVBoxLayout()
        self.d_drives.setSpacing(4)
        lay.addLayout(self.d_drives)
        lay.addWidget(self.d_about)
        self.d_facts = label("", None, 9, wrap=True)
        self.d_facts.setTextFormat(Qt.TextFormat.RichText)
        self.d_facts.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(self.d_facts)
        self.d_places_title = label("PLACES IT WAS HEARD", "section", 8.5)
        lay.addWidget(self.d_places_title)
        self.d_places = QVBoxLayout()
        self.d_places.setSpacing(4)
        lay.addLayout(self.d_places)
        lay.addStretch(1)
        scroll = self.detail_scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(inner)
        ol.addWidget(scroll, 1)
        return outer

    def _resort(self, _index=None):
        key = self.sort.currentData()
        down = next(d for _t, k, d in SORTS if k == key)
        self.model.sort_key = key
        self.proxy.invalidate()
        self.proxy.sort(0, Qt.SortOrder.DescendingOrder if down else Qt.SortOrder.AscendingOrder)

    # Scope
    def set_scope(self, scope):
        if scope == DRIVE and self.report is None:
            scope = EVERY
        changed = scope != self.scope
        self.scope = scope
        if hasattr(self.ctl, "prefs") and self.ctl.prefs.get(SCOPE_PREF) != scope:
            self.ctl.prefs.set(SCOPE_PREF, scope)
        self._show_scope()
        if changed:
            self.back()
            self.apply(fit=True)

    def _show_scope(self):
        self.b_drive.setChecked(self.scope == DRIVE)
        self.b_every.setChecked(self.scope == EVERY)
        self.b_drive.setEnabled(self.report is not None)
        self.when.setVisible(self.scope == EVERY)

    def set_report(self, report):
        """The drive open in Analyze."""
        self.report = report
        self.mini = None
        self._mini_for = None
        self._show_scope()
        self._match_drive()
        if self.scope == DRIVE:
            self._fit_next = True
        self.apply(fit=self._fit_next)

    def _report_files(self):
        r = self.report
        if r is None:
            return set(), set()
        files = list(getattr(r, "files", []) or []) + list(getattr(r, "alert_files", []) or [])
        return {str(f) for f in files}, {f.name for f in files}

    def _match_drive(self):
        """Which sessions of the atlas are the drive open in Analyze. A log from elsewhere (a friend's, a phone's) is
        in none: it is read on its own, in the background."""
        self.drive_sids = set()
        paths, names = self._report_files()
        if self.atlas is not None and paths:
            wigle = {n for n in names if ".csv" in n}
            for s in self.atlas.sessions:
                if any(str(f) in paths or f.name in wigle for f in s.files):
                    self.drive_sids.add(s.id)
        if self.drive_sids:
            self.mini = None
        if not self.drive_sids and self.report is not None and self.atlas is not None and \
                self._mini_for is not self.report:
            self._mini_for = self.report
            self._build_mini()

    def _build_mini(self):
        r = self.report
        files, alerts = list(r.files), list(getattr(r, "alert_files", []) or [])

        def work():
            try:
                atlas, error = sightings.build(None, live_paths=alerts, wigle_paths=files,
                                               cache=sightings.Cache(None)), None
            except Exception as exc:
                atlas, error = None, exc
            self.built.emit(atlas, error, r)

        threading.Thread(target=work, daemon=True, name="alert-atlas-drive").start()

    # Loading
    def load(self, force=False):
        if self._loading:
            self._pending = self._pending or force
            return
        self._loading = True
        self._checked = time.monotonic()
        root = self.ctl.root

        def work():
            try:
                atlas, error = sightings.shared(root, force=force), None
            except Exception as exc:     # a broken log must never take the window down
                atlas, error = None, exc
            self.built.emit(atlas, error, EVERY)

        threading.Thread(target=work, daemon=True, name="alert-atlas").start()

    def load_now(self):
        """The same as load(), on this thread: for tests and the screenshot script."""
        self._built(sightings.shared(self.ctl.root), None, EVERY)
        if self._mini_for is self.report and self.report is not None and self.mini is None and not self.drive_sids:
            r = self.report
            self._built(sightings.build(None, live_paths=list(getattr(r, "alert_files", []) or []),
                                        wigle_paths=list(r.files), cache=sightings.Cache(None)), None, r)

    def _built(self, atlas, error, token):
        if token is not EVERY:
            if token is self.report and atlas is not None:
                self.mini = atlas
                if self.scope == DRIVE:
                    self.apply(fit=True)
            return
        self._loading = False
        if error is not None:
            self.empty_title.setText("Could not read your drives")
            self.empty_text.setText(str(error))
            self.stack.setCurrentIndex(0)
        elif atlas is not self.atlas:
            first = self.atlas is None
            self.atlas = atlas
            self._lengths = {}
            self._match_drive()
            self.apply(fit=first or self._fit_next)
        if self._pending:
            force, self._pending = self._pending, False
            self.load(force=force is True)

    # Filtering
    def _source(self):
        """The atlas this scope reads, and the sessions it keeps (None: all)."""
        if self.scope == DRIVE and self.report is not None:
            if self.mini is not None:
                return self.mini, None
            return self.atlas, set(self.drive_sids)
        return self.atlas, None

    def _base(self):
        atlas, sids = self._source()
        if atlas is None:
            return None, []
        days = self.when.currentData() if self.scope == EVERY else None
        since = time.time() - days * 86400 if days else None
        spots = atlas.filter(alerts_only=self.b_alerts.isChecked(), since=since)
        if sids is not None:
            spots = [n for n in (s.narrowed(lambda x: x[4] in sids) for s in spots) if n is not None]
        return atlas, spots

    def _fill_kinds(self, counts, atlas):
        present = set(atlas.categories()) if atlas else set()
        order = sorted(present, key=lambda c: (-sightings.PRIORITY.get(c, 0), sightings.label_of(c)))
        if list(self.chips) != ["*"] + order:
            while self.tool_flow.count() > self._fixed:
                item = self.tool_flow.takeAt(self._fixed)
                if item.widget():
                    item.widget().hide()
                    item.widget().deleteLater()
            self.chips = {}
            everything = KindChip(None, "All")
            everything.clicked.connect(self._all_kinds)
            self.tool_flow.addWidget(everything)
            self.chips["*"] = everything
            for c in order:
                chip = KindChip(c, "")
                chip.clicked.connect(lambda _=False, c=c: self._kind_clicked(c))
                chip.setToolTip("Show %s. With every kind on, a click shows this kind alone." %
                                sightings.plural_of(c).lower())
                self.tool_flow.addWidget(chip)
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
        self.tools.updateGeometry()

    def focus(self, category=None, scope=DRIVE):
        """Show one kind (None: every kind) in this scope: what a click on the Overview asks for."""
        self.only = {category} if category else None
        if scope != self.scope:
            self.set_scope(scope)
        self.back()
        self.apply(fit=True)

    def _all_kinds(self):
        self.only = None
        self.apply(fit=True)

    def _kind_clicked(self, category):
        present = [c for c in self.chips if c != "*"]
        if self.only is None:
            self.only = {category}
        elif category in self.only:
            self.only.discard(category)
            if not self.only:
                self.only = None
        else:
            self.only.add(category)
            if set(present) <= self.only:
                self.only = None
        self.apply(fit=True)

    def apply(self, fit=False):
        if self.atlas is None:
            self.stack.setCurrentIndex(0)
            return
        self._fit_next = False
        atlas, base = self._base()
        self._fill_kinds(atlas.categories(base) if atlas else {}, atlas)
        self.view = [s for s in base if self.only is None or s.category in self.only]
        if not self.view and not base:
            self.stack.setCurrentIndex(0)
            if self.scope == DRIVE and self.mini is None and not self.drive_sids and self.report is not None:
                self.empty_title.setText("Reading this drive…")
                self.empty_text.setText("")
            elif self.scope == DRIVE:
                self.empty_title.setText("No alerts on this drive")
                self.empty_text.setText("Nothing a Recon signature knows was heard on it. Every drive shows what "
                                        "the others found.")
            elif not self.atlas.spots:
                self.empty_title.setText("No alerts on any drive yet")
                self.empty_text.setText("Drive with Wardrive on. Every alert and detection from every drive lands "
                                        "here, over the streets you drove, each where it was heard.")
            else:
                self.empty_title.setText("Nothing matches")
                self.empty_text.setText("Try All time, or turn Alerted only off.")
            self._summarise(atlas)
            return
        self.stack.setCurrentIndex(1)
        if self._tracks_of is not atlas:
            self.map.set_tracks(atlas.tracks)
            self._tracks_of = atlas
        self.model.set_rows(self.view)
        self.map.set_pins(atlas.pins(self.view))
        self._summarise(atlas)
        if self.picked_spot is not None:
            match = next((s for s in self.view if s.key == self.picked_spot.key), None)
            if match is None:
                self.back()
            else:
                self.open_spot(match, zoom=False)
        else:
            self._light_scope()
        if fit and self.picked_spot is None:
            self.fit()

    def _drive_lit(self):
        """The session ids of the drive open in Analyze, in the atlas on the map; empty in Every drive."""
        if self.scope != DRIVE or self.report is None:
            return set()
        atlas, sids = self._source()
        return {s.id for s in atlas.sessions} if sids is None and atlas is self.mini and atlas else set(sids or ())

    def _light_scope(self):
        self.map.moment = None
        self.map.set_lit(self._drive_lit())

    def _length(self, atlas, sid):
        key = (id(atlas), sid)
        got = self._lengths.get(key)
        if got is None:
            got = self._lengths[key] = tracks.length_m(atlas.tracks.get(sid, ()))
        return got

    def _summarise(self, atlas):
        v = self.view
        alerted = sum(s.alert for s in v)
        sids = {sid for s in v for sid in s.sessions}
        _a, scope_sids = self._source()
        drives = [s for s in (atlas.sessions if atlas else []) if s.kind == "drive" and
                  (scope_sids is None or s.id in scope_sids)]
        km = sum(self._length(atlas, s.id) for s in drives)
        firsts = [s.first for s in v if s.first]
        self.count_label.setText("%s · %s" % (_plural(len(v), "DEVICE").upper(), _plural(alerted, "ALERT").upper()))
        bits = ["%s from %s" % (_plural(len(v), "device"), _plural(len(sids), "drive"))]
        if km >= 100:
            bits.append("%s driven" % metres(km))
        if firsts:
            bits.append("since %s" % when(min(firsts), "%d %b %Y"))
        swatch = '<span style="color:%s">━━</span>' % theme.CYAN
        lit = '<span style="color:%s"><b>━━</b></span>' % theme.CYAN
        legend = "%s&nbsp;your drives" % swatch
        if self.scope == DRIVE:
            legend = "%s&nbsp;this drive &nbsp; %s&nbsp;other drives" % (lit, swatch)
        legend += ' &nbsp; <span style="color:%s">●</span>&nbsp;alerted &nbsp; <span style="color:%s">○</span>&nbsp;' \
                  'detected' % (theme.RED, theme.MUTED)
        self.key.setText("%s<br><span style='color:%s'>%s</span>" % (legend, theme.MUTED, " · ".join(bits)))
        self.key.setVisible(bool(v))

    def fit(self):
        if self.atlas is None:
            return
        pts = sightings.Atlas.bounds(self.view)
        if self.scope == DRIVE:
            pts = pts + self.map.track_bounds(self._drive_lit())
        if not pts:
            pts = self.map.track_bounds()
        if pts:
            self.map.fit(pts, margin=50, max_zoom=17)

    # Picking
    def _map_picked(self, spot):
        if spot is None:
            if self.picked_spot is not None:
                self.back()
            return
        self.open_spot(spot, zoom=False)

    def open_spot(self, spot, zoom=True):
        if spot is None:
            return
        self.picked_spot = spot
        self.picked_drive = None
        self.map.select(spot)
        self.map.moment = None
        self.map.set_lit(spot.sessions)
        atlas, _sids = self._source()
        color = category_color(spot.category)
        self.d_kind.setText(("ALERTED · " if spot.alert else "DETECTED · ") + spot.label.upper())
        self.d_kind.setStyleSheet("color: %s;" % color)
        self.d_title.setText(spot.name or spot.address or spot.label)
        bits = [b for b in (spot.address if spot.name else "", spot.vendor, spot.owner and "Owner %s" % spot.owner,
                            spot.remote_id and "Remote ID %s" % spot.remote_id) if b]
        self.d_sub.setText("  ·  ".join(bits))
        self.d_sub.setVisible(bool(bits))
        self.d_about.setText(spot.about)
        self.d_about.setVisible(bool(spot.about))
        self.f_drives.set(spot.drives, theme.GOLD if spot.drives > 1 else None)
        self.f_seen.set("{:,}".format(spot.heard))
        self.f_first.set(when(spot.first, "%d %b %Y"))
        self.f_best.set("%d dBm" % spot.best if spot.best is not None else "—",
                        theme.rssi_color(spot.best) if spot.best is not None else None)
        moving = spot.motion == MOVING
        rows = [("Moves" if moving else "Stays put",
                 ("heard %s apart" % metres(spot.spread)) if moving else
                 ("about here: %.5f, %.5f" % (spot.lat, spot.lon))),
                ("Confidence", sightings.CONFIDENCE_NAMES.get(spot.confidence, spot.confidence)),
                ("Why", spot.evidence or "—"),
                ("Last detected", "%s (%s)" % (when(spot.last), ago(spot.last))),
                ("Found by", ", ".join({"drive": "Drive Alerts", "recon": "Recon", "log": "the WiGLE log's signatures"}
                                       .get(x, x) for x in sorted(spot.sources)))]
        if spot.following:
            rows.insert(1, ("Travelled with you", "it was heard for a long way along your route"))
        self.d_facts.setText("<table cellspacing=0 cellpadding=2>%s</table>" % "".join(
            "<tr><td style='color:%s; padding-right:10px'>%s</td><td>%s</td></tr>" % (
                theme.MUTED, k, v.replace("&", "&amp;").replace("<", "&lt;")) for k, v in rows))
        self._fill_detections(spot, atlas)
        self._fill_places(spot)
        self.side.setCurrentIndex(1)
        self.detail_scroll.verticalScrollBar().setValue(0)
        if zoom:
            self.map.fit([(x[0], x[1]) for x in spot.sightings], margin=70, max_zoom=17)
        else:
            self._center_on([(x[0], x[1]) for x in spot.sightings])

    @staticmethod
    def _clear(layout):
        while layout.count():
            item = layout.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()

    def _fill_detections(self, spot, atlas):
        """One row per drive it was heard on, newest first: when it was first heard on that drive, how often and how
        strongly, and the time it was heard over."""
        self._clear(self.d_drives)
        self.rows = []
        per = {}
        for lat, lon, t, rssi, sid in spot.sightings:
            e = per.setdefault(sid, {"n": 0, "best": None, "first": t, "last": t, "pts": [], "at": (lat, lon, t)})
            e["n"] += 1
            if rssi is not None and (e["best"] is None or rssi > e["best"]):
                e["best"] = rssi
            if t < e["first"]:
                e["first"], e["at"] = t, (lat, lon, t)
            e["last"] = max(e["last"], t)
            e["pts"].append((lat, lon))
        for sid, e in sorted(per.items(), key=lambda kv: -kv[1]["first"]):
            session = atlas.session(sid) if atlas else None
            day = when(e["first"], "%a %d %b %Y")
            first = "%s · %s" % (day, when(e["first"], "%H:%M"))
            if session is not None and session.kind == "recon":
                first = "Recon · " + first
            span = when(e["first"], "%H:%M")
            if e["last"] - e["first"] >= 60:
                span += "–%s" % when(e["last"], "%H:%M")
            second = "Heard %s at %s%s" % ("once" if e["n"] == 1 else "%d times" % e["n"], span,
                                            " · best %d dBm" % e["best"] if e["best"] is not None else "")
            if session is not None and session.archived:
                second += " · log deleted, kept here"
            analyze = None
            if session is not None and session.wigle_files:
                analyze = (lambda _=False, s=session: self._analyze(s))
            row = DetectionRow(first, second, lambda sid=sid, e=e: self.show_detection(sid, e), analyze)
            row.sid = sid
            self.d_drives.addWidget(row)
            self.rows.append(row)
        self.d_when_hint.setVisible(len(per) > 0)

    def show_detection(self, sid, e=None):
        """Where you were on this drive when it was heard: that drive lit, a mark on it, and the map there."""
        spot = self.picked_spot
        if spot is None:
            return
        if e is None:
            pts = [x for x in spot.sightings if x[4] == sid]
            if not pts:
                return
            first = min(pts, key=lambda x: x[2])
            e = {"first": first[2], "at": first[:3], "pts": [(x[0], x[1]) for x in pts]}
        self.picked_drive = sid
        for row in self.rows:
            row.set_picked(row.sid == sid)
            if row.sid == sid:
                self.detail_scroll.ensureWidgetVisible(row, 0, 30)
        self.map.set_lit({sid})
        atlas, _sids = self._source()
        lat, lon, t = e["at"]
        route = atlas.tracks.get(sid) if atlas else None
        if route:
            # Your place on the route at that moment: the alert logs keep it, a WiGLE log keeps the device's.
            near = tracks.where_at(route, t)
            if near is not None and abs(near[2] - t) <= 120:
                lat, lon = near[0], near[1]
        self.map.moment = (lat, lon, "You were here · %s" % when(t, "%H:%M"))
        self.map.fit(e["pts"] + [(lat, lon), (spot.lat, spot.lon)], margin=80, max_zoom=17)
        self.map.update()

    def _fill_places(self, spot):
        self._clear(self.d_places)
        places = spot.places or []
        many = len(places) > 1 or spot.motion == MOVING
        self.d_places_title.setVisible(many)
        if not many:
            return
        for i, pl in enumerate(places[:6]):
            drives = len(pl["sessions"])
            first = "%s  ·  %.5f, %.5f" % ("Most heard" if i == 0 else "Place %d" % (i + 1), pl["lat"], pl["lon"])
            second = "%d time%s on %d drive%s · last %s" % (pl["count"], "" if pl["count"] == 1 else "s", drives,
                                                           "" if drives == 1 else "s", ago(pl["last"]))
            self.d_places.addWidget(PlaceRow(first, second, lambda pl=pl: self._show_place(pl)))

    def _show_place(self, pl):
        self.map.center = (pl["lat"], pl["lon"])
        self.map.set_zoom(max(17, round(self.map.zoom)))
        self.map.update()

    def _center_on(self, pts):
        if not pts:
            return
        w, h = self.map.width(), self.map.height()
        inside = all(0 <= p.x() <= w and 0 <= p.y() <= h for p in (self.map.to_screen(*pt) for pt in pts))
        if not inside:
            if len(pts) > 1:
                self.map.fit(pts, margin=70, max_zoom=max(16, self.map.zoom))
            else:
                self.map.center = pts[0]
                self.map.update()

    def back(self):
        self.picked_spot = None
        self.picked_drive = None
        self.map.select(None)
        self.side.setCurrentIndex(0)
        self.table.clearSelection()
        self._light_scope()

    def _analyze(self, session):
        w = self.window()
        if hasattr(w, "analyze") and session.wigle_files:
            w.analyze(session.wigle_files)

    def _to_sightings(self):
        w = self.window()
        spot = self.picked_spot
        if spot is None or not hasattr(w, "open_page") or "Sightings" not in getattr(w, "pages", {}):
            return
        page = w.pages["Sightings"]
        w.open_page("Sightings")
        if page.atlas is None:
            page.load_now()
        match = next((s for s in page.view if s.key == spot.key), None)
        if match is None and page.atlas is not None:
            page.set_kinds(None)
            match = next((s for s in page.view if s.key == spot.key), None)
        if match is not None:
            page.open_spot(match)

    def _copy(self):
        s = self.picked_spot
        if s is None:
            return
        text = " ".join(x for x in (s.address, "%.6f, %.6f" % (s.lat, s.lon) if s.lat is not None else "") if x)
        QGuiApplication.clipboard().setText(text)
        w = self.window()
        if hasattr(w, "toast"):
            w.toast("Copied %s" % text, theme.GREEN)

    # Shape
    def set_narrow(self, narrow):
        if narrow == self._narrow:
            return
        self._narrow = narrow
        if narrow:
            self.split.setOrientation(Qt.Orientation.Vertical)
            self.side.setMinimumWidth(0)
            self.side.setMinimumHeight(200)
            h = max(400, self.height())
            self.split.setSizes([int(h * 0.55), int(h * 0.45)])
        else:
            self.split.setOrientation(Qt.Orientation.Horizontal)
            self.side.setMinimumHeight(0)
            self.side.setMinimumWidth(260)
            w = max(600, self.width())
            self.split.setSizes([int(w * 0.62), int(w * 0.38)])

    def minimumSizeHint(self):
        return QSize(320, 300)

    def tick(self):
        """Once a second while on screen: a drive that just ended joins the map within RESCAN_S."""
        if self.isVisible() and time.monotonic() - self._checked >= RESCAN_S:
            self.load()

    def shown(self):
        if self.atlas is None or self._fit_next:
            QTimer.singleShot(0, lambda: self.fit() if self.atlas is not None else None)
        self.load()
