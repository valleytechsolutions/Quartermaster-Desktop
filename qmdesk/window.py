"""The main window: the side bar, the page header with its status chips, the pages, toasts and the boot animation."""

from collections import deque
from collections.abc import ItemsView, ValuesView
import time

import html

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QThreadPool, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QFontMetrics, QGuiApplication, QIcon, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (QButtonGroup, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLayout,
                               QMainWindow, QStyle, QStyleOptionButton, QStylePainter,
                               QGraphicsOpacityEffect, QMessageBox, QPushButton, QScrollArea, QSizePolicy, QSpacerItem, QStackedWidget,
                               QVBoxLayout, QWidget)

from quartermaster import drive_watch, recon

from . import WINDOWS, __version__, edition, memory, qtgc, theme, tilecache
from .boot import ASSETS, BootScreen
from .hwpages import HardwarePage, NodesPage
from .pages import AboutPage, LogsPage
from .sdrpage import ALIASES as SDR_ALIASES, NAME as SDR, SdrPage, tab_name
from .lorapage import LoraPage
from .analyzepage import AnalyzePage
from .foxhunt import FoxhuntPage
from .plans import PlanPage
from .reconpage import ReconPage
from .settingspage import SettingsPage
from .sightingspage import SightingsPage
from .bookmarkspage import BookmarksPage
from .devicehistorypage import DeviceHistoryPage
from .historyindex import HistoryIndex
from .signalmarks import Watch
from .statspage import StatsPage
from .wardrive import WardrivePage
from .widgets import (BackgroundRead, Banner, BatteryChip, Chip, ElideLabel, WorkerInbox, fmt_time, is_square,
                      label, shape_of)

NAV = (("Wardrive", "◉", WardrivePage), ("Recon", "◎", ReconPage), ("Foxhunt", "✛", FoxhuntPage),
       (SDR, "≋", SdrPage), ("LoRa", "⌇", LoraPage), ("Plan", "⤳", PlanPage),
       ("Analyze", "▦", AnalyzePage), ("Sightings", "⌖", SightingsPage),
       ("Device History", "↶", DeviceHistoryPage), ("Logs", "≡", LogsPage),
       ("Bookmarks", "★", BookmarksPage),
       ("Stats", "▲", StatsPage),
       ("Hardware", "⌁", HardwarePage), ("Nodes", "⋯", NodesPage), ("Settings", "⚙", SettingsPage),
       ("About", "ℹ", AboutPage))
SIDE_WIDE = 212
# Folded, the side bar still names every page: under 1100 px a slimmer bar of small icons with their names beside
# them ("row"), and on a portrait screen a narrow one with each name under a bigger icon ("stack"). Both widths are
# worked out from the names in the font in use (window.side_width), so no name is ever cut; these are the bounds.
# Where a font is so big that the names do not fit even a size or two smaller, the bar shows icons only, as before.
SIDE_ROW = (104, 140)
SIDE_STACK = (76, 96)
SIDE_STACK_SLIM = 84        # what the names of the narrow one are first made to fit
SIDE_ICONS = 58             # icons only, when chosen (drag the side bar's edge in, or Settings > Side bar)
TOAST_ICONS = {"GREEN": "✓", "AMBER": "!", "RED": "✕", "GOLD": "●"}   # looked up in the theme in use
SIDE_MARGINS = {"wide": (12, 16, 12, 12), "row": (5, 10, 5, 8), "stack": (3, 10, 3, 8), "icons": (6, 10, 6, 8)}
SIDE_AUTO = 1100            # narrower windows start with the side bar folded to icons
KEYS = (("Anywhere", (("F5", "Start or stop the wardrive"), ("Alt+1 … Alt+0", "Go to a page"),
                      ("Alt+N  /  Alt+P", "The next or the last page"),
                      ("Ctrl+B", "Narrow or wide side bar"), ("F11", "Full screen or window"),
                      ("Ctrl+Shift+R", "Turn the screen a quarter, clockwise"),
                      ("F1", "These shortcuts"), ("Ctrl+Q", "Quit"))),
        ("Wardrive page", (("M", "Full-screen map with the counters on top, and back"), ("F", "Follow your position"),
                           ("P", "Pin where you are"), ("+  /  −", "Zoom the map"), ("Ctrl+F", "Filter the live list"),
                           ("Esc", "Leave the full-screen map, or clear the filter"),
                           ("Click", "A row: when it was heard before, and Bookmark"),
                           ("Right-click", "A row: bookmark, history, foxhunt, copy. The header: choose columns"))))


class Pages(dict):
    """Keep sidebar order and legacy tab names. Only looking up a page builds its widgets."""

    def __init__(self, make):
        self._make = make
        self._types = {name: cls for name, _, cls in NAV}
        super().__init__(dict.fromkeys(self._types))

    def loaded(self, name):
        """Look without waking a page, e.g. during a resize or a notification."""
        return dict.get(self, name)

    def __getitem__(self, name):
        if name in SDR_ALIASES:
            name = SDR
        if name not in self._types and tab_name(name):
            return self[SDR].page_named(name)
        page = super().__getitem__(name)
        if page is None:
            self[name] = page = self._make(name, self._types[name])
        return page

    def __contains__(self, name):
        return name in self._types or name in SDR_ALIASES or tab_name(name) is not None

    def get(self, name, default=None):
        return self[name] if name in self else default

    def items(self):
        return ItemsView(self)

    def values(self):
        return ValuesView(self)


class _IndicatorRead:
    """One background read. No Qt objects or references to the window on the worker."""

    def __init__(self, read):
        self.result = None
        self.discard = False

        def work():
            try:
                self.result = read()
            except Exception:
                self.result = {}

        QThreadPool.globalInstance().start(work)


class MainWindow(QMainWindow):
    calls_waiting = Signal()

    def __init__(self, ctl, splash=True):
        qtgc.install()   # also covers embedded windows and the test harness
        super().__init__()
        self.ctl = ctl
        # Settings is lazy-loaded. Apply persisted map policy before creating
        # the first map or renderer, including an offline-only restart.
        from . import tilemap
        tilemap.set_source(ctl.prefs.get("map_source") or "auto")
        self.setWindowTitle("Quartermaster Desktop %s%s" % (
            __version__, " · Local preview" if ".dev" in __version__ else ""))
        self.setWindowIcon(QIcon(str(ASSETS / "icon.png")))
        # Small enough for a 480 x 800 touch screen either way up; every page fits itself to the shape (Page.set_shape).
        self.setMinimumSize(480, 480)
        self.shape = None
        self._closed = False
        self._calls = deque()
        self._upload_read = None
        self._next_indicator = 0.0
        self._next_memory = 0.0
        self._memory = BackgroundRead(self)
        self._memory.ready.connect(self._memory_sample)
        self._last_indicator = {}
        self._map_full = False      # the Wardrive map over the whole screen
        self._map_was = Qt.WindowState.WindowNoState

        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        outer = QHBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Side bar
        side = QWidget()
        side.setObjectName("sidebar")
        side.setFixedWidth(SIDE_WIDE)
        self.side = side
        self._side_labels = {}
        self._rail = False           # folded: "row" or "stack" (see SIDE_ROW, names still shown), or "icons"
        self._side_mode = "wide"
        sl = QVBoxLayout(side)
        sl.setContentsMargins(12, 16, 12, 12)
        sl.setSpacing(4)
        self.side_layout = sl
        brand = QHBoxLayout()
        brand.setSpacing(8)
        # The logo switches the side bar between wide and compact (Ctrl+B); on a small screen it starts compact.
        self.logo = QPushButton()
        self.logo.setObjectName("logo")
        self.logo.setIcon(QIcon(QPixmap(str(ASSETS / "icon.png"))))
        self.logo.setIconSize(QSize(34, 34))
        self.logo.setFixedSize(40, 40)
        self.logo.setCursor(Qt.CursorShape.PointingHandCursor)
        self.logo.setToolTip("Narrow or wide side bar (Ctrl+B)")
        self.logo.clicked.connect(self.toggle_sidebar)
        brand.addWidget(self.logo)
        self.brand_names = QWidget()
        names = QVBoxLayout(self.brand_names)
        names.setContentsMargins(0, 0, 0, 0)
        names.setSpacing(0)
        names.addWidget(label("QUARTERMASTER", "brand", 9.5, QFont.Weight.Bold))
        names.addWidget(label("DESKTOP", "brandSub", 8))
        brand.addWidget(self.brand_names)
        brand.addStretch(1)
        sl.addLayout(brand)
        self.brand_gap = QSpacerItem(0, 14, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        sl.addItem(self.brand_gap)

        # The page buttons scroll when the screen is too short for all of them; Window, Update and Quit stay below.
        nav = QWidget()
        self.nav_list = nav
        nav.setObjectName("navList")
        nl = QVBoxLayout(nav)
        nl.setContentsMargins(0, 0, 0, 0)
        nl.setSpacing(3)
        self.nav_area = QScrollArea()
        self.nav_area.setObjectName("navArea")
        self.nav_area.setFrameShape(QFrame.Shape.NoFrame)
        self.nav_area.setWidgetResizable(True)
        self.nav_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.nav_area.setWidget(nav)
        self.stack = QStackedWidget()
        self.pages, self.navs = Pages(self._make_page), {}
        group = QButtonGroup(self)
        group.setExclusive(True)
        for i, (name, glyph, _) in enumerate(NAV):
            b = QWidgetButton("%s   %s" % (glyph, name))
            self._side_labels[b] = (glyph, name)
            b.clicked.connect(lambda _=False, n=name: self.open_page(n))
            group.addButton(b)
            self.navs[name] = b
            nl.addWidget(b)
            if i < 10:
                QShortcut(QKeySequence("Alt+%d" % ((i + 1) % 10)), self, activated=lambda n=name: self.open_page(n))
        nl.addStretch(1)
        sl.addWidget(self.nav_area, 1)
        self.rec = label("", None, 9, QFont.Weight.Bold)
        sl.addWidget(self.rec)
        sl.addSpacing(6)
        # Leaving: full screen has no title bar, so both ways out are always on screen.
        self.b_window = QWidgetButton("⤢   Window")
        self._side_labels[self.b_window] = ("⤢", "Full screen")
        self.b_window.setCheckable(False)
        self.b_window.setToolTip("Switch between full screen and a window (F11)")
        self.b_window.clicked.connect(self.toggle_full_screen)
        sl.addWidget(self.b_window)
        # Update: gold once GitHub has a newer release; pressing it installs that release and reopens the app.
        self.b_update = QWidgetButton("↻   Update")
        self._side_labels[self.b_update] = ("↻", "Update")
        self.b_update.setCheckable(False)
        self.b_update.setObjectName("update")
        self.b_update.setToolTip("Check for a new version of Quartermaster Desktop and install it")
        self.b_update.clicked.connect(self.update_app)
        sl.addWidget(self.b_update)
        from .updater import Checker
        from .winupdate import Installer
        self.installer = Installer()        # Windows: the app installs the new version itself
        self.updates = Checker(on_found=lambda version: self.later(lambda: self._update_found(version)))
        if not getattr(ctl, "demo", False):
            self.updates.start()
        self._closing_for_update = False
        self.reopen_args = None       # set when the app closes to open again, in a new theme or a new version
        self.reopen_exe = None        # the new version's program, after an update on Windows
        self.b_quit = QWidgetButton("✕   Quit")
        self._side_labels[self.b_quit] = ("✕", "Quit")
        self.b_quit.setCheckable(False)
        self.b_quit.setObjectName("quit")
        self.b_quit.setToolTip("Close Quartermaster Desktop (Ctrl+Q). A running scan saves its log first.")
        self.b_quit.clicked.connect(self.close)
        sl.addWidget(self.b_quit)
        outer.addWidget(side)
        # Its right edge drags: in for icons only, out for the names (Kal, 0.2.56).
        self.side_grip = SideGrip(self)

        # Header and pages
        main = QVBoxLayout()
        main.setContentsMargins(0, 0, 0, 0)
        main.setSpacing(0)
        # The header: the page title, the status chips and the page's own buttons in one row on a laptop. On a
        # narrow screen the chips get a row of their own under the title, and the ones that matter least step
        # aside when even that is too tight.
        top = QWidget()
        top.setObjectName("topbar")
        top.setFixedHeight(58)
        self.topbar = top
        top_rows = QVBoxLayout(top)
        top_rows.setContentsMargins(18, 0, 16, 0)
        top_rows.setSpacing(0)
        self.top = QHBoxLayout()
        self.top.setSpacing(10)
        top_rows.addLayout(self.top, 1)
        self.chip_row = QHBoxLayout()
        self.chip_row.setContentsMargins(0, 0, 0, 10)
        top_rows.addLayout(self.chip_row)
        self.chips = QWidget()
        chips = QHBoxLayout(self.chips)
        chips.setContentsMargins(0, 0, 0, 0)
        chips.setSpacing(10)
        self.title = ElideLabel("")
        self.title.setObjectName("pageTitle")
        self.title.setFont(theme.ui_font(15, QFont.Weight.Bold))
        self.top.addWidget(self.title, 1)
        self.chip_gps = Chip("GPS")
        self.chip_scan = Chip("Idle")
        self.chip_up = Chip("Uploads")
        self.chip_up.setCursor(Qt.CursorShape.PointingHandCursor)
        self.chip_up.setToolTip("Your WiGLE, WDGWars and Wardrift keys: Settings > API Keys")
        self.chip_up.mousePressEvent = lambda _e: self.open_api_keys()
        self.chip_clock = Chip("")
        # The battery: hidden on a cyberdeck or a Pi with none, read every few seconds on a laptop.
        self.chip_battery = BatteryChip()
        self.chip_battery.hide()
        self._battery_read = 0.0
        from . import hackberry
        screen = QGuiApplication.primaryScreen()
        size = screen.size() if screen is not None else None
        self.hackberry = (not getattr(ctl, "demo", False) and
                          hackberry.detect((size.width(), size.height()) if size is not None else None))
        self._battery_percent = None
        self._battery_shown = False
        from .battery import STOP_AT
        self._battery_stop_at = STOP_AT    # the charge a running wardrive is saved and stopped at
        for chip in (self.chip_gps, self.chip_scan, self.chip_up, self.chip_battery, self.chip_clock):
            chips.addWidget(chip, 0, Qt.AlignmentFlag.AlignVCenter)
        self.top.addWidget(self.chips, 0, Qt.AlignmentFlag.AlignVCenter)
        self.action_box = QHBoxLayout()
        self.action_box.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        self.action_box.setSpacing(8)
        self.top.addSpacing(8)
        self.top.addLayout(self.action_box)
        main.addWidget(top)
        # Wardrive and Recon alerts show over every page, with the same tones as Quartermaster.
        self.alert = Banner()
        self.alert.hidden_by_user.connect(self._hide_alert)
        self.alert.quiet.connect(self._quiet_alerts)
        alert_box = QHBoxLayout()
        alert_box.setContentsMargins(16, 10, 16, 0)
        self.alert_box = alert_box
        alert_box.addWidget(self.alert)
        main.addLayout(alert_box)
        main.addWidget(self.stack, 1)
        self.stack.installEventFilter(self)
        self._recon_hidden = None
        holder = QWidget()
        holder.setLayout(main)
        outer.addWidget(holder, 1)

        self.toasts = []            # [(label, hide at)], newest last; up to three on screen
        self.toast_label = QLabel(root)     # the newest toast
        self.toast_label.hide()

        self._actions = {}
        QShortcut(QKeySequence("F11"), self, activated=self.toggle_full_screen)
        QShortcut(QKeySequence("Ctrl+Q"), self, activated=self.close)
        QShortcut(QKeySequence("Ctrl+B"), self, activated=self.toggle_sidebar)
        QShortcut(QKeySequence("F5"), self, activated=self.pages["Wardrive"].toggle)
        QShortcut(QKeySequence("F1"), self, activated=self.show_keys)
        # The next and the last page, for keyboards with no number row (the HackberryPi's BlackBerry keyboard).
        QShortcut(QKeySequence("Alt+N"), self, activated=lambda: self.step_page(1))
        QShortcut(QKeySequence("Alt+P"), self, activated=lambda: self.step_page(-1))
        # Turning the screen: Settings > Display, Ctrl+Shift+R, or Automatic with the device's own sensor.
        from .rotation import Rotation
        self.rotation = Rotation(self, ctl.prefs)
        QShortcut(QKeySequence("Ctrl+Shift+R"), self, activated=lambda: self.rotation.step(90))
        if not getattr(ctl, "demo", False):
            QTimer.singleShot(300, self.rotation.start)
        self._was_wardriving = False
        self.summary = None
        self.history_index = HistoryIndex(ctl, self)
        self.history_index.updated.connect(self._history_updated)
        self._marks_watch = Watch()

        self.timer = QTimer(self)
        self.timer.timeout.connect(lambda: self.refresh(periodic=True))
        self.timer.start(1000)
        self.fast = QTimer(self)
        self.fast.timeout.connect(self._run_calls)
        self.fast.setInterval(100)
        self.calls_waiting.connect(self._wake_calls, Qt.ConnectionType.QueuedConnection)
        self.open_page("Wardrive")
        # Finger scrolling on every list, table and page, as on a tablet (touch.py).
        from .touch import Touch
        self.touch = Touch(ctl.prefs, self)
        self.touch.start()
        from .awake import KeepAwake
        self.awake = KeepAwake()
        QTimer.singleShot(800, self.keep_awake)
        from . import popups
        popups.keep_composited(self)     # before it is on screen, so the compositor knows from the start
        self.boot = None
        if splash and ctl.cfg.get("splash", True):
            self.boot = BootScreen(root)
            self.boot.finished.connect(self._booted)
            # The once-a-second refresh of every chip and page waits under the boot screen (nothing it draws can be
            # seen yet), so the animation has the screen to itself. Scanning itself is not held up.
            self.timer.stop()
            self._held_for_boot = True
            QTimer.singleShot(0, self.boot.start)
        else:
            QTimer.singleShot(0, self._booted)

    def _make_page(self, name, cls):
        page = cls(self.ctl)
        self.stack.addWidget(page)
        if name == "Recon":
            page.radar.picked.connect(self._hunt_from_radar)
        self._actions[page] = page.actions()
        for widget in self._actions[page]:
            widget.hide()
            self.action_box.addWidget(widget)
        if self.shape is not None:
            self._shape_page(page, self.shape)
        if hasattr(self, "touch"):
            from .touch import sweep
            sweep([page], self.touch.mouse)
        return page

    def _hide_alert(self):
        watch = self.ctl.drive.watch if self.ctl.wardriving else None
        if watch is not None:
            watch.hide()
        alerts = self.ctl.recon.alerts
        self._recon_hidden = alerts[0] if alerts else None

    def _quiet_alerts(self):
        watch = self.ctl.drive.watch if self.ctl.wardriving else None
        if watch is not None:
            on = watch.quiet()
            self.toast("Alerts quiet for 10 minutes" if on else "Alerts back on")
        self.alert.hide()

    def show_alerts(self):
        """The newest alert worth showing: a fresh Recon alert first, then the wardrive's banner."""
        ctl = self.ctl
        r = ctl.recon
        if ctl.recon_running and r.alerts and r.clock() - r.alerts[0]["time"] <= 10 and \
                r.alerts[0] is not self._recon_hidden:
            a = r.alerts[0]
            strong = a["confidence"] >= recon.STRONG or a.get("follow")
            self.alert.show_alert(("FOLLOWING?  " if a.get("follow") else "") + a["label"],
                                  "%s  ·  %s" % (a.get("name") or a["address"], recon.CONFIDENCE_NAMES[a["confidence"]]),
                                  a.get("rssi"), strong)
            return
        view = ctl.drive_banner()
        if view is None:
            self.alert.hide()
            return
        shown, fold = view["alert"], view.get("fold", 1)
        if view.get("summary"):
            title = "%d new alerts" % fold
            detail = ", ".join(drive_watch.NAMES.get(kind, kind) for kind in view["kinds"])
        elif shown.get("flood"):
            title, detail = shown["name"], shown["evidence"]
        else:
            title = shown["label"] + ("  ×%d" % fold if fold > 1 else "")
            detail = "%s  ·  %s" % (shown.get("name") or shown.get("address") or "—",
                                    recon.CONFIDENCE_NAMES.get(shown.get("confidence"), ""))
            if shown.get("owner"):
                detail += "  ·  " + shown["owner"]
        self.alert.show_alert(title, detail, view.get("rssi"), view["category"] in ("flock", "axon", "alpr", "mine"))

    def _hunt_from_radar(self, item):
        self.pages["Foxhunt"].hunt(item["key"], item["device"].get("name") or item["label"])
        self.open_page("Foxhunt")

    def _booted(self):
        self.boot = None
        if getattr(self, "_held_for_boot", False):
            self._held_for_boot = False
            if self.isVisible():        # not when the app was closed while the boot screen played
                self.refresh()
                self.timer.start(1000)
        if self.pages["Wardrive"].resume_guidance():
            self.toast("Directions picked up where you left the plan")
        if self.ctl.cfg.get("auto_start") and not self.ctl.wardriving:
            self.pages["Wardrive"].toggle()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_sidebar()
        self._fit_header()
        if self.toasts:
            self._place_toasts()
        if self.boot is not None:
            self.boot.setGeometry(self.centralWidget().rect())

    def keep_awake(self, on=None):
        """Screen on and no sleep while the app is open, unless turned off in Settings."""
        if on is None:
            on = self.ctl.prefs.get("keep_awake", True)
        if on:
            return self.awake.start(int(self.winId()))
        self.awake.stop(int(self.winId()))
        return 0

    def _badges(self, up=None):
        """A small dot on a page's button while something runs there, so it shows from any page. up: the upload
        status when the caller has just read it, so the logs folder is listed once a second and not twice."""
        ctl = self.ctl
        if up is None:
            try:
                up = ctl.upload_indicator()
            except Exception:
                up = {}
        marks = {"Wardrive": theme.RED if ctl.wardriving else None,
                 "Recon": theme.AMBER if ctl.recon_running else None,
                 "Settings": theme.GOLD if up.get("uploading") or (up.get("keys") and up.get("waiting")) else None,
                 SDR: theme.GREEN if SdrPage.is_running(ctl) else None}
        for name, b in self.navs.items():
            b.set_badge(marks.get(name))

    # The shape of the window
    def eventFilter(self, watched, event):
        if watched is self.stack and event.type() == event.Type.Resize:
            self.fit_pages()
        return super().eventFilter(watched, event)

    def fit_pages(self, force=False):
        """Tell every page the shape it has to fill: wide, narrow (portrait) or short."""
        shape = shape_of(self.stack.width(), self.stack.height())
        if shape == self.shape and not force:
            # A wide window that grew or shrank is still wide, but the RTL-SDR page's tabs sit under a row of
            # their own and turn short sooner than a page does: they follow the height by themselves.
            hub = self.pages.loaded(SDR)
            if hub is not None and hub.shape_inside(shape) != hub.inner_shape:
                self._shape_page(hub, shape)
            return shape
        self.shape = shape
        for page in self._actions:
            self._shape_page(page, shape)
        self._fit_header()
        return shape

    @staticmethod
    def _shape_page(page, shape):
        page.set_shape(shape)
        # A hidden tab keeps the sizes of its old shape until it is next shown, and its stale minimum would
        # hold the whole page wider than the screen: forget them all.
        for layout in page.findChildren(QLayout):
            layout.invalidate()
        for widget in page.findChildren(QWidget):
            widget.updateGeometry()
        page.updateGeometry()

    @property
    def portrait(self):
        return self.height() > self.width()

    def _fit_header(self):
        if not hasattr(self, "chips") or not hasattr(self, "_actions"):
            return
        # Two rows only when one is too tight and the screen is tall enough to spare the height.
        actions = sum(w.sizeHint().width() + 10 for w in self._current_actions() if not w.isHidden())
        chips = sum(c.sizeHint().width() + 10 for c in (self.chip_gps, self.chip_scan, self.chip_up,
                                                        self.chip_battery, self.chip_clock)
                    if c is not self.chip_battery or self._battery_shown)
        title = self.title.fontMetrics().horizontalAdvance(self.title.text()) + 24
        now_two = self.chip_row.indexOf(self.chips) >= 0
        slack = 40 if now_two else 0        # so a chip changing its words does not flip the header every second
        # A small square screen keeps to one row and lets the least needed chips step aside: its height is worth more.
        two = (title + chips + actions > self.topbar.width() - 34 - slack and self.height() >= 640
               and not is_square(self.width(), self.height()))
        if two != now_two:
            if two:
                self.top.removeWidget(self.chips)
                self.chip_row.addWidget(self.chips, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
                self.chip_row.addStretch(1)
            else:
                while self.chip_row.count():
                    self.chip_row.takeAt(0)
                self.top.insertWidget(1, self.chips, 0, Qt.AlignmentFlag.AlignVCenter)
            self.topbar.setFixedHeight(92 if two else 58)
        # The chips that matter least step aside when there is still not room: the clock, then uploads.
        room = self.topbar.width() - 34
        if not two:
            room -= min(title, 150) + actions
        used = 0
        for chip in (self.chip_scan, self.chip_gps, self.chip_battery, self.chip_up, self.chip_clock):
            if chip is self.chip_battery and not self._battery_shown:
                chip.hide()
                continue
            used += chip.sizeHint().width() + 10
            chip.setVisible(used <= room or chip is self.chip_scan)

    def _current_actions(self):
        return self._actions.get(self.stack.currentWidget(), [])

    # Side bar
    def _fit_sidebar(self):
        choice = self.ctl.prefs.get("sidebar", "auto")
        if choice == "icons":
            mode = "icons"
        else:
            folded = choice == "narrow" or (choice == "auto" and (self.width() < SIDE_AUTO or self.portrait))
            mode = ("stack" if self.portrait else "row") if folded else "wide"
            if mode == "wide" and self.side_width(mode) is None:
                mode = "stack" if self.portrait else "row"
            if mode != "wide" and self.side_width(mode) is None:
                mode = "icons"          # names too big for any side bar here: icons, each named in its tool tip
        if mode != self._side_mode:
            self.set_side(mode)

    def toggle_sidebar(self):
        self.choose_sidebar("wide" if self._rail else "narrow")

    def choose_sidebar(self, choice):
        """Keep a side bar choice ("auto", "wide", "narrow" for compact names, or "icons") and show it."""
        self.ctl.prefs.set("sidebar", choice)
        self._fit_sidebar()
        box = getattr(self.pages.loaded("Settings"), "side_box", None)
        if box is not None:
            box.blockSignals(True)
            box.setCurrentIndex(max(0, box.findData(self.ctl.prefs.get("sidebar"))))
            box.blockSignals(False)

    def set_rail(self, rail):
        """Folded (compact, names kept) or wide."""
        self.set_side(("stack" if self.portrait else "row") if rail else "wide")

    def side_width(self, mode):
        """The side bar's width in a mode: room for the longest name in the font in use, within its bounds. The
        names are made a little smaller where they need it (by NavButton.SHRINK points at most); None when even
        that is too wide, as with a big font on a high-DPI screen: then the bar shows icons only."""
        if mode == "icons":
            return SIDE_ICONS
        names = [name for _glyph, name in self._side_labels.values()] + list(NavButton.SPARE_NAMES)
        low, high = {"wide": (SIDE_WIDE, SIDE_WIDE), "row": SIDE_ROW, "stack": SIDE_STACK}[mode]
        margins = 2 * SIDE_MARGINS[mode][0]
        most = NavButton.FONTS[mode][1]
        least = max(8.0, most - NavButton.SHRINK)
        # Beside the names there is room for the list's scroll bar, which a low screen needs. A portrait screen has no
        # width to spare for the page, so there the names give way first and the bar grows only after that.
        bar = 2 if mode == "stack" else 8         # there it is 4 px wide, and takes half from the names' spare room
        for limit in (min(SIDE_STACK_SLIM, high), high) if mode == "stack" else (high,):
            size = most
            while size >= least:
                NavButton.NAME_SIZE[mode] = size
                need = max((NavButton.room_for(mode, name) for name in names), default=0) + margins + bar
                if need <= limit:
                    return int(max(low, need))
                size -= 0.5
        NavButton.NAME_SIZE[mode] = NavButton.FONTS[mode][1]
        return None

    def set_side(self, mode):
        """The side bar wide (big names), in a row (small names beside small icons), or stacked (names under icons).
        A page's name is always on its button: the tool tip only repeats it."""
        width = self.side_width(mode)
        if width is None:
            mode, width = "icons", SIDE_ICONS
        self._side_mode = mode
        self._rail = mode != "wide"
        self.side.setFixedWidth(width)
        self.side_layout.setContentsMargins(*SIDE_MARGINS[mode])
        self.side_layout.setSpacing({"wide": 4, "row": 2, "stack": 2, "icons": 2}[mode])
        self.nav_list.layout().setSpacing({"wide": 2, "row": 1, "stack": 2, "icons": 1}[mode])
        self.nav_area.verticalScrollBar().setStyleSheet(
            "QScrollBar:vertical { width: 4px; margin: 0; } QScrollBar::handle:vertical { border-radius: 2px; }"
            if mode == "stack" else "")
        self.brand_gap.changeSize(0, 14 if mode == "wide" else 6)
        self.side_grip.place()
        self.brand_names.setVisible(mode == "wide")
        self.side_layout.invalidate()
        for b in self._side_labels:
            b.setProperty("rail", self._rail)
            b.set_mode(mode)
            self._side_text(b)
            b.style().unpolish(b)
            b.style().polish(b)
        self._rec_text()

    def _side_text(self, b, glyph=None, name=None):
        old = self._side_labels.get(b, ("", ""))
        glyph, name = glyph or old[0], name or old[1]
        self._side_labels[b] = (glyph, name)
        b.set_label(glyph, name)
        if b in self.navs.values():
            b.setToolTip(name)

    def _rec_text(self, text=None, color=None):
        if text is not None:
            self._rec = (text, color)
        text, color = getattr(self, "_rec", ("", None))
        # An empty recording label still reserves a font-height row in Qt. Reclaim
        # that space while idle so the expanded page list fits compact windows.
        self.rec.setVisible(bool(text))
        if self._side_mode == "icons" and text:
            self.rec.setText(text.split()[0])
            self.rec.setToolTip(text)
            self.rec.setAlignment(Qt.AlignmentFlag.AlignCenter)
        elif self._side_mode == "stack" and text:
            self.rec.setText(" ".join(text.split()[:2]))     # "● REC", "◎ RECON"
            self.rec.setToolTip(text)
            self.rec.setAlignment(Qt.AlignmentFlag.AlignCenter)
        else:
            self.rec.setText(text)
            self.rec.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        if color and self.rec.styleSheet() != "color: %s;" % color:
            self.rec.setStyleSheet("color: %s;" % color)     # a style sheet pass only when the colour changes

    def step_page(self, step):
        names = [name for name in self.navs if not self.navs[name].isHidden()] or list(self.navs)
        current = next((n for n in names if self.navs[n].isChecked()), names[0])
        self.open_page(names[(names.index(current) + step) % len(names)])

    def normal_size(self):
        """The size of the window when it leaves full screen: 1280 x 800, or the whole screen when it is smaller
        (the HackberryPi's is 720 x 720)."""
        screen = self.screen()
        room = screen.availableGeometry() if screen is not None else None
        if room is None or room.width() <= 0:
            return 1280, 800
        return min(1280, room.width()), min(800, room.height())

    def show_keys(self):
        """Every keyboard shortcut on one card (F1)."""
        if getattr(self, "_keys", None) is None:
            self._keys = KeysCard(self)
        from . import popups
        popups.show(self._keys)

    def show_drive_summary(self, st, metres, peak):
        from .drivesummary import DriveSummary
        from . import popups
        if self.summary is not None:
            try:
                self.summary.close()
            except RuntimeError:
                pass
        self.summary = DriveSummary(self, st, metres, peak)
        self.summary.finished.connect(self._summary_closed)
        popups.show(self.summary)

    def _summary_closed(self):
        summary = self.sender()
        if summary is self.summary:
            self.summary = None
        summary.deleteLater()

    def map_full_screen(self, on):
        """For the Wardrive page's full-screen map: the side bar and the header step aside and the window fills
        the screen. Leaving puts the window back as it was: a window, maximised, or already full screen."""
        if on == self._map_full:
            return
        self._map_full = on
        self.side.setVisible(not on)
        self.topbar.setVisible(not on)
        self.alert_box.setContentsMargins(*((0, 0, 0, 0) if on else (16, 10, 16, 0)))
        if on:
            self._map_was = self.windowState()
            if not self.isFullScreen():
                self.showFullScreen()
        elif self.isFullScreen() and not self._map_was & Qt.WindowState.WindowFullScreen:
            self.setWindowState(self._map_was)
            if not self._map_was & Qt.WindowState.WindowMaximized and self.width() < 400:
                self.resize(*self.normal_size())

    def toggle_full_screen(self):
        if self._map_full:
            self.pages["Wardrive"].full_screen(False)
            return
        if self.isFullScreen():
            self.showNormal()
            if self.width() < 400:
                self.resize(*self.normal_size())
        else:
            self.showFullScreen()

    def changeEvent(self, event):
        super().changeEvent(event)
        if (getattr(self, "_map_full", False) and event.type() == event.Type.WindowStateChange and
                event.oldState() & Qt.WindowState.WindowFullScreen and not self.isFullScreen()):
            self.pages["Wardrive"].full_screen(False)   # the desktop took full screen away: so is the map
        if hasattr(self, "b_window"):
            self._side_text(self.b_window, name="Window" if self.isFullScreen() else "Full screen")

    def open_page(self, name):
        if name in SDR_ALIASES:
            name = SDR
        if name not in self.navs and name in self.pages:
            # A tab of the RTL-SDR page, asked for by its own name: that page, on that tab. The tab is set first, so
            # only it wakes up when the page comes on screen.
            self.pages[SDR].open_tab(name)
            name = SDR
        page = self.pages[name]
        self.stack.setCurrentWidget(page)
        self.navs[name].setChecked(True)
        self.nav_area.ensureWidgetVisible(self.navs[name], 0, 4)
        self.title.setText(page.title)
        for owner, widgets in self._actions.items():
            for w in widgets:
                w.setVisible(owner is page)
        page.shown()
        self._fit_header()

    def open_api_keys(self):
        """Settings, scrolled to API Keys (where the Uploads page used to be)."""
        self.open_page("Settings")
        self.pages["Settings"].show_keys()

    def analyze(self, paths):
        """Open the first drive and list any others separately on the Analyze page."""
        self.pages["Analyze"].open_paths(paths)
        self.open_page("Analyze")

    def device_history(self, paths=(), kind=None, address=None):
        """One local log or identifier, with its history spanning the indexed library."""
        page = self.pages["Device History"]
        page.open_context(paths, kind, address)
        self.open_page("Device History")

    # Bookmarked signals
    def toggle_mark(self, kind, address, name="", *, rssi=None, here=False, quiet=False):
        """Bookmark a signal, or take its bookmark away. `here`: it is being heard where the GPS says we are.
        `quiet`: the button pressed shows the change itself."""
        from . import popups, signalmarks
        marks = self.ctl.marks
        kept = marks.get(kind, address)
        try:
            if kept is not None:
                if (kept["label"] or kept["note"]) and popups.ask(
                        self, "Remove the bookmark?", "“%s” has a name or a note of yours. Removing the bookmark "
                        "deletes them. Its history in your logs stays." % signalmarks.title(kept)) \
                        != QMessageBox.StandardButton.Yes:
                    return False
                marks.remove(kind, address)
                words, color = "Bookmark removed: %s", theme.MUTED
            else:
                fix = self.ctl.gps_fix() if here else {}
                place = {"lat": fix["latitude"], "lon": fix["longitude"]} if fix.get("valid") else {}
                kept = marks.add(kind, address, name, rssi=rssi, **place)
                words, color = "Bookmarked: %s", theme.GOLD
        except (OSError, ValueError) as exc:
            self.toast("The bookmark could not be saved: %s" % exc, theme.RED, 6)
            return False
        if not quiet:
            self.toast(words % signalmarks.title(kept), color, 3)
        self.marks_changed()
        return True

    def mark_action(self, menu, kind, address, name="", *, rssi=None, here=False):
        """The bookmark line of a signal's right-click menu, on any page."""
        from .signalmarks import key_of
        if key_of(kind, address) is None:
            return None
        return menu.addAction("Remove its bookmark" if self.ctl.marks.get(kind, address) else "Bookmark this signal",
                              lambda: self.toggle_mark(kind, address, name, rssi=rssi, here=here))

    def marks_changed(self):
        for name in ("Wardrive", "Device History", "Bookmarks"):
            page = self.pages.loaded(name)
            if page is not None:
                page.marks_changed()

    def _history_updated(self):
        self.pages["Wardrive"].strip.ask()
        page = self.pages.loaded("Bookmarks")
        if page is not None:
            page.history_updated()

    def _tell_marks(self):
        """A bookmarked signal is heard again: said once per drive, whatever page is on screen."""
        from .signalmarks import title
        fresh = self._marks_watch.fresh(self.ctl.listening_session(), self.ctl.marks, self.ctl.heard_marks())
        if fresh:
            mark, seen = fresh[0]
            signal = "" if seen["rssi"] is None else "  ·  %d dBm" % seen["rssi"]
            more = "  (and %d more)" % (len(fresh) - 1) if len(fresh) > 1 else ""
            self.toast("★ Heard again: %s%s%s" % (title(mark), signal, more), theme.GOLD, 7)

    def open_history_source(self, row):
        """Open the original source and select the matching identifier in its analyzer."""
        from pathlib import Path
        path = Path(row["source"])
        if "source_text" in row:
            self.pages["Device History"].show_record_details(row)
            return
        if not path.is_file():
            self.toast("The source file is unavailable. Its retained history remains visible.", theme.AMBER, 7)
            return
        self.pages["Logs"].open_paths([path], identity=(row["kind"], row["address"]))
        self.open_page("Logs")

    def later(self, function):
        """Run on the window's thread. Safe from any thread."""
        if self._closed:
            return
        self._calls.append(function)
        if len(self._calls) == 1:
            self.calls_waiting.emit()

    def _wake_calls(self):
        if (self._calls or self.toasts) and not self.fast.isActive():
            self.fast.start()

    def _run_calls(self):
        # A producer can queue more work from a callback. Give input and paints a turn too.
        deadline = time.monotonic() + 0.008
        for _ in range(min(len(self._calls), 32)):
            if not self._calls:
                break
            self._calls.popleft()()
            if time.monotonic() >= deadline:
                break
        if self.toasts:
            now = time.monotonic()
            keep = []
            for lab, until in self.toasts:
                left = until - now
                if left <= 0:
                    lab.hide()
                    lab.deleteLater()
                    continue
                if left < 0.4:      # fade out
                    effect = lab.graphicsEffect()
                    if effect is not None:
                        effect.setOpacity(max(0.0, left / 0.4))
                keep.append((lab, until))
            if len(keep) != len(self.toasts):
                self.toasts = keep
                self._place_toasts()
        if not self._calls and not self.toasts:
            self.fast.stop()

    def toast(self, text, color=None, seconds=3.5):
        """A note at the bottom of the page. Up to three stack, newest at the bottom; the same text is not
        repeated, it just stays longer."""
        until = time.monotonic() + seconds
        for i, (lab, _u) in enumerate(self.toasts):
            if lab.property("plain") == text:
                self.toasts[i] = (lab, until)
                return
        color = color or theme.GOLD
        icon = next((i for k, i in TOAST_ICONS.items() if getattr(theme, k) == color), "●")
        lab = QLabel(self.centralWidget())
        lab.setProperty("plain", text)
        lab.setTextFormat(Qt.TextFormat.RichText)
        lab.setText("<span style='color:%s'>%s</span>&nbsp;&nbsp;<span style='color:%s'>%s</span>"
                    % (color, icon, theme.TEXT, html.escape(text)))
        lab.setStyleSheet("background: rgba(%s,240); border: 1px solid %s; border-left: 4px solid %s; "
                          "border-radius: 10px; padding: 8px 14px; font-weight: 600;" % (theme.RAISED_RGB, theme.LINE, color))
        lab.setGraphicsEffect(QGraphicsOpacityEffect(lab))
        lab.adjustSize()
        widest = max(260, self.width() - self.side.width() - 80)
        if lab.width() > widest:        # long notes wrap, short ones stay on one line
            lab.setWordWrap(True)
            lab.setFixedWidth(widest)
            lab.adjustSize()
        self.toasts.append((lab, until))
        self._wake_calls()
        while len(self.toasts) > 3:
            old, _u = self.toasts.pop(0)
            old.hide()
            old.deleteLater()
        self.toast_label = lab
        self._place_toasts()
        lab.show()

    def _place_toasts(self):
        r = self.centralWidget().rect()
        side = self.side.width()
        y = r.height() - 22
        for lab, _u in reversed(self.toasts):
            lab.adjustSize()
            y -= lab.height()
            lab.move(side + (r.width() - side - lab.width()) // 2, y)
            lab.raise_()
            y -= 8

    def _reading_lora(self):
        page = self.pages.loaded("LoRa")
        return page is not None and page.isVisible() and getattr(page, "reading_messages", lambda: False)()

    def _header_uploads(self, periodic=False):
        # On slow storage a directory read can take many frames. Allow one outstanding read,
        # and keep the last counts until the next tick. Logs and Settings share their own reads.
        page = self.stack.currentWidget()
        listing = isinstance(page, LogsPage) and page.stack.currentIndex() == 0
        source = page if listing else page.keys if isinstance(page, SettingsPage) else None
        if source is not None or (not periodic and not edition.tuned()):
            self._next_indicator = 0.0
            if self._upload_read is not None:
                self._upload_read.discard = True
            self._last_indicator = source.indicator if source is not None else self.ctl.upload_indicator()
        else:
            if self._upload_read is not None and self._upload_read.result is not None:
                if not self._upload_read.discard:
                    self._last_indicator = self._upload_read.result
                self._upload_read = None
            busy = self.ctl.wardriving or self.ctl.uploader.current is not None or self._last_indicator.get("uploading")
            now = time.monotonic()
            if self._upload_read is None and (not periodic or busy or now >= self._next_indicator):
                self._upload_read = _IndicatorRead(self.ctl.upload_indicator)
                self._next_indicator = now + 5
        return self._last_indicator

    def _memory_sample(self, sample):
        budget = tilecache.SHARED
        low = memory.low(sample, budget.pressure)
        if low == budget.pressure:
            return
        budget.set_pressure(low)
        if not low:
            return
        from .tilemap import TileMap
        for view in self.findChildren(TileMap):
            if not view.isVisible():
                view._release_hidden()
        logs = self.pages.loaded("Logs")
        if logs is not None:
            logs._release_hidden()
        history = self.pages.loaded("Device History")
        if history is not None:
            history._release_hidden()

    def refresh(self, periodic=False):
        ctl = self.ctl
        if periodic and time.monotonic() >= self._next_memory:
            self._next_memory = time.monotonic() + 10
            self._memory.start(memory.sample)
        from . import tilemap, units
        tilemap.MILES = units.imperial(ctl.cfg, ctl.prefs)      # every map's scale bar, in the units of the road
        for words in ctl.take_stick_notes():
            self.toast(words, theme.AMBER, 6)       # an RTL-SDR stick changed hands: what stopped, and for what
        stopped = ctl.node_modes.news()
        if stopped:
            self.toast(stopped, theme.RED, 8)
        changes = ctl.hw.take_changes()
        added = [name for kind, name in changes if kind == "added"]
        gone = [name for kind, name in changes if kind == "removed"]
        sticks = [name for kind, name in changes if kind == "stick"]
        messages = [name for kind, name in changes if kind == "message"]
        forged = [name for kind, name in changes if kind == "forged"]
        if forged:
            # Someone sends adverts in another node's name: Kismet's MESHCOREBADSIG alert.
            self.toast("LoRa · %s" % forged[-1], theme.RED, 8)
        elif added:
            self.toast("Found %s. It is used automatically." % ", ".join(added), theme.GREEN, 5)
        elif gone:
            self.toast("Unplugged: %s" % ", ".join(gone), theme.AMBER, 4)
        elif sticks:
            self.toast("Found the %s. LoRa › Radio sets it up if meshtasticd is not running yet." % sticks[-1],
                       theme.GREEN, 7)
        elif messages and not self._reading_lora():
            more = "  (+%d more)" % (len(messages) - 1) if len(messages) > 1 else ""
            self.toast("LoRa message · %s%s" % (messages[-1], more), theme.GOLD, 6)
        fix = ctl.gps_fix()
        if fix.get("valid"):
            self.chip_gps.set("GPS  %s sats" % fix.get("satellites", "?") if fix.get("satellites") else "GPS fix",
                              "ok")
        else:
            self.chip_gps.set("No GPS fix", "warn" if ctl.wardriving else "")
        if ctl.wardriving:
            st = ctl.status()
            self.chip_scan.set("● REC  %s  ·  %s Wi-Fi" % (fmt_time(st.get("elapsed", 0)),
                                                          "{:,}".format(st.get("wifi", 0))), "bad")
            self.chip_scan.setToolTip("Wardriving: {:,} Wi-Fi, {:,} Bluetooth, {:,} rows logged. F5 stops it."
                                      .format(st.get("wifi", 0), st.get("ble", 0), st.get("rows", 0)))
            self._rec_text("● REC  %s" % ("waiting for GPS" if ctl.drive.waiting else "logging"), theme.RED)
        elif ctl.recon_running:
            self.chip_scan.set("◎ Recon", "warn")
            self.chip_scan.setToolTip("Recon is watching for devices that follow you")
            self._rec_text("◎ RECON ON", theme.AMBER)
        else:
            self.chip_scan.set("Idle")
            self.chip_scan.setToolTip("Nothing is scanning. F5 starts a wardrive.")
            self._rec_text("")
        page = self.stack.currentWidget()
        if isinstance(page, (LogsPage, SettingsPage)):
            page.refresh(periodic=periodic)
        try:
            up = self._header_uploads(periodic)
            # Set once: a chip set to one text and then another is laid out and painted again every second.
            if not up:
                self.chip_up.set("Uploads")
            elif not up["keys"]:
                self.chip_up.set("No upload keys")
            elif up["uploading"]:
                self.chip_up.set("Uploading", "warn")
            else:
                self.chip_up.set("%d to send" % up["waiting"] if up["waiting"] else "Uploads done",
                                 "" if up["waiting"] else "ok")
        except Exception:
            up = {}
            self.chip_up.set("Uploads")
        self.chip_clock.set(time.strftime("%H:%M"))
        self._badges(up)
        self.refresh_battery()
        self._fit_header()
        if isinstance(page, (AnalyzePage, PlanPage)):
            page.refresh(periodic=periodic)
        elif not isinstance(page, (LogsPage, SettingsPage)):
            page.refresh()
        self.show_alerts()
        if periodic:
            self.history_index.tick()
            self._tell_marks()
        drive = self.pages["Wardrive"]
        if page is not drive:
            # Whatever page is on screen: the engine's calls run, and Recon keeps placing what it hears (the Foxhunt
            # and Recon pages did this only while they were shown). Twice in a second does nothing more.
            ctl.tick()
            drive.sample()
        if self._was_wardriving and not ctl.wardriving:
            if ctl.prefs.get("drive_summary", True) and ctl.last_summary:
                self.show_drive_summary(ctl.last_summary, drive.distance(), drive.rate.peak)
        self._was_wardriving = ctl.wardriving

    # Battery
    battery_root = None      # tests point this at a pretend power supply folder

    def refresh_battery(self, force=False):
        now = time.monotonic()
        if not force and now - self._battery_read < 5:
            return
        self._battery_read = now
        from . import battery
        state = battery.read(self.battery_root or battery.ROOT)
        if state is None and self.hackberry and self.battery_root is None:
            from . import hackberry
            state = hackberry.read_gauge()       # its fuel gauge, read straight from the I2C bus
        if state is None:
            self.chip_battery.hide()
            self._battery_shown = False
            self._battery_percent = None
            return
        text, color, tip = battery.describe(state)
        self.chip_battery.show_battery(state["percent"], text, color, tip)
        self.chip_battery.show()
        if not self._battery_shown:
            self._battery_shown = True
            self._fit_header()
        if self._battery_low_stop(state):
            warn = None                 # the stop's own message says it all
        else:
            warn = battery.warning(self._battery_percent, state)
        if warn:
            self.toast(warn, theme.RED if state["percent"] <= 10 else theme.AMBER, 8)
        self._battery_percent = state["percent"]

    def _battery_low_stop(self, state):
        """At 10% or less on battery, save the running wardrive and stop it, so the battery dying loses nothing.
        True when it stopped one."""
        from . import battery
        self._battery_stop_at, due = battery.stop_level(state, self._battery_stop_at)
        # With nothing running (or the stop turned off in Settings) the level is used up all the same, so a drive
        # started on a low battery is stopped at the last level, not the moment it starts.
        if not due or not self.ctl.prefs.get("low_battery_stop", True) or not self.ctl.wardriving:
            return False
        try:
            self.ctl.stop_wardrive()            # saved, as when you press Stop: its log, summary and uploads
        except Exception as exc:
            self.toast("Battery at %d%%. Could not stop the wardrive: %s" % (state["percent"], exc), theme.RED, 12)
            return False
        if self._battery_stop_at is not None:
            after = " If you start it again, it is saved and stopped once more at %d%%." % self._battery_stop_at
        else:
            after = ""
        self.toast("Battery at %d%%: the wardrive was saved and stopped before the battery runs out. Plug in the "
                   "charger to drive on.%s" % (state["percent"], after), theme.RED, 15)
        self.pages["Wardrive"].refresh()
        return True

    # Updates
    def _update_found(self, version):
        if self.installer.running or self.reopen_exe is not None:
            return                      # the button is showing how far the update is
        self._side_text(self.b_update, name="Update to %s" % version)
        self.b_update.setProperty("available", True)
        self.b_update.style().unpolish(self.b_update)
        self.b_update.style().polish(self.b_update)
        self.b_update.setToolTip("Quartermaster Desktop %s is out. Press to install it; the app reopens by itself."
                                 % version)
        self.toast("Quartermaster Desktop %s is out. Press Update at the bottom left to install it." % version,
                   seconds=6)

    def update_app(self):
        from . import updater
        if self.installer.running or self.reopen_exe is not None:
            self.toast("The update is on its way. The app closes and opens again by itself when it is ready.")
            return
        if self.updates.state == updater.AVAILABLE:
            self._offer_update(self.updates.version)
            return
        if self.updates.checking:
            return
        self._side_text(self.b_update, name="Checking…")
        self.updates.check_now(lambda state, version: self.later(lambda: self._checked(state, version)))

    def _checked(self, state, version):
        from . import __version__, updater
        if state == updater.AVAILABLE:
            self._update_found(version)
            self._offer_update(version)
            return
        self._side_text(self.b_update, name="Update")
        if state == updater.UP_TO_DATE:
            self.toast("You have the latest version (%s)." % __version__, theme.GREEN)
        elif state == updater.OFFLINE:
            self.toast("Could not reach GitHub to check for updates. Is the internet connected?", theme.AMBER)
        else:
            self.toast("Could not check for updates just now. Try again in a minute.", theme.AMBER)

    def _offer_update(self, version):
        from . import __version__, updater, winupdate
        if WINDOWS and not winupdate.supported():
            # Run from its source: there is no package to replace.
            QDesktopServices.openUrl(QUrl(updater.RELEASES))
            return
        scanning = self.ctl.wardriving or self.ctl.recon_running
        text = ("Quartermaster Desktop %s is out (you have %s).\n\n"
                "%s" % (version, __version__,
                        "It downloads while you keep using the app. When it is ready, the app closes and opens again "
                        "by itself. A scan running then stops, and its log is saved first." if WINDOWS else
                        "The app closes, a terminal window installs the update (it may ask for your password), "
                        "and the app opens again by itself."))
        if scanning and not WINDOWS:
            text += "\n\nThe running scan stops and its log is saved first."
        box = QMessageBox(QMessageBox.Icon.Question, "Update Quartermaster Desktop?", text,
                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel, self)
        box.button(QMessageBox.StandardButton.Yes).setText("Update now")
        from . import popups
        if popups.answer(box) != QMessageBox.StandardButton.Yes:
            return
        if WINDOWS:
            self._install_here(version)
            return
        if not updater.start_update(version):
            from PySide6.QtWidgets import QApplication
            QApplication.clipboard().setText(updater.command_line())
            popups.tell(self, "Update Quartermaster Desktop",
                                    "No terminal window was found, so the update command is copied. Open a "
                                    "terminal, paste it (Ctrl+Shift+V), press Enter, then open the app again:"
                                    "\n\n" + updater.command_line())
            return
        self._closing_for_update = True
        self.close()

    def _install_here(self, version):
        """Windows: download and install the new version while the app runs, then reopen in it."""
        shown = [None]

        def progress(step, part):           # from the installer's thread, many times a second
            words = {"download": "Getting %d%%" % (part * 100), "install": "Installing…"}.get(step, "Checking…")
            if words != shown[0]:
                shown[0] = words
                self.later(lambda: self._side_text(self.b_update, name=words))

        def done(exe, moved, error):
            self.later(lambda: self._installed(version, exe, moved, error))

        if self.installer.start(version, progress, done):
            self.toast("Downloading Quartermaster Desktop %s. You can keep using the app." % version, seconds=6)

    def _installed(self, version, exe, moved, error):
        from . import popups
        if error:
            self._side_text(self.b_update, name="Update to %s" % version)
            popups.tell(self, "The update did not finish", error + "\n\nNothing has changed: this version keeps "
                        "working.")
            return
        self.reopen_exe = exe
        self._side_text(self.b_update, name="Reopening…")
        if not moved:
            popups.tell(self, "Quartermaster Desktop %s is installed" % version,
                        "A shortcut could not be changed and still opens the old version. The new one is here:"
                        "\n\n%s" % exe)
        self._reopen_updated()

    def _reopen_updated(self):
        """Reopen in the new version, once no card is waiting for an answer."""
        from . import popups
        if self._closed:
            return
        if popups._modal:
            QTimer.singleShot(1000, self, self._reopen_updated)
            return
        self.reopen()

    def reopen(self):
        """Close properly (a running scan stops and saves its log) and open again on this page at this size: how a
        new theme comes on, since every page is built in the theme's colours."""
        name = next((n for n, button in self.navs.items() if button.isChecked()), "Settings")
        args = ["--no-splash", "--page", name]
        if not self.isFullScreen():
            g = self.geometry()
            args += ["--windowed", "--geometry", "%d,%d,%d,%d" % (g.x(), g.y(), g.width(), g.height())]
        self.reopen_args = args
        self._closing_for_update = True
        if not self.close():
            self.reopen_args = None
            self._closing_for_update = False

    def closeEvent(self, event):
        node = self.ctl.node_modes.running
        if (self.ctl.wardriving or self.ctl.recon_running or node) and not self._closing_for_update:
            from . import popups
            answer = popups.ask(self, "Quit Quartermaster Desktop?",
                                          "The 6 GHz node stops." if node else "The scan stops and its log is saved.",
                                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        self._closed = True
        self.timer.stop()
        self.fast.stop()
        self._calls.clear()
        self.history_index.close()
        history = self.pages.loaded("Device History")
        if history is not None:
            history.shutdown()
        radio = self.pages.loaded(SDR)
        if radio is not None:
            radio.tabs["Recordings"].stop()
        for inbox in self.findChildren(WorkerInbox):
            inbox.close()
        plan = self.pages.loaded("Plan")
        if plan is not None:
            plan.workspace.edits.flush()
        self.rotation.stop()
        self.touch.stop()
        self.updates.stop()
        self.installer.stop()
        self.awake.stop(int(self.winId()))
        self.ctl.close()
        event.accept()


class NavButton(QPushButton):
    """A side bar button: its icon and its page's name, in every mode of the side bar (wide, row or stack), with
    a gold edge when its page is open and a dot while something runs there.

    The button draws its own words so the icon can be bigger than the name. text() is always "icon   name", so
    the name is there for screen readers and tests even where it is drawn under the icon."""

    # (icon size, name size) in points, for each mode of the side bar
    FONTS = {"wide": (14.0, 10.5), "row": (13.0, 9.5), "stack": (17.0, 8.5), "icons": (15.0, 9.5)}
    HEIGHT = {"wide": 34, "row": 26, "stack": 48, "icons": 26}
    NAME_SIZE = {}              # the name's size in each mode where it had to be made smaller to fit (side_width)
    SHRINK = 1.5
    PAD = {"wide": 12, "row": 6, "stack": 2, "icons": 2}      # left and right, inside the button
    ICON_W = {"wide": 26, "row": 20}            # the icon's column, beside the name
    GAP = {"wide": 10, "row": 6}
    # Names the bottom buttons take on later: the side bar is made wide enough for them from the start.
    SPARE_NAMES = ("Full screen", "Window", "Update", "Quit")

    def __init__(self, text):
        super().__init__(text)
        self.setObjectName("nav")
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFont(theme.ui_font(10.5, QFont.Weight.DemiBold))
        self.badge = None
        self.mode = "wide"
        glyph, _, name = text.partition("   ")
        self.glyph, self.name = glyph, name

    @staticmethod
    def fonts(mode):
        icon, name = NavButton.FONTS[mode]
        symbol = QFont()
        symbol.setFamilies(["Segoe UI Symbol", "Noto Sans Symbols 2", "Noto Sans Symbols", "DejaVu Sans",
                            "Apple Symbols", "Symbola", "Sans Serif"])
        symbol.setPointSizeF(icon)
        return symbol, theme.ui_font(NavButton.NAME_SIZE.get(mode, name), QFont.Weight.DemiBold)

    @staticmethod
    def short(name):
        """The words a folded side bar shows: an update's version number goes to the tool tip, and a check for one
        says how it went in a message of its own."""
        if name == "Device History":
            return "History"
        if name.startswith("Getting "):
            return name.split()[1]              # how much of the update has arrived, as "43%"
        return "Update" if name.startswith("Update to ") or name in (
            "Checking…", "Installing…", "Reopening…") else name

    @staticmethod
    def room_for(mode, name):
        """The width a button needs to show `name` whole in `mode`, the dot's room included."""
        _icon_font, name_font = NavButton.fonts(mode)
        # A few pixels spare: eliding measures the words a little differently from horizontalAdvance.
        if mode == "icons":
            return SIDE_ICONS - 2 * SIDE_MARGINS["icons"][0]
        words = QFontMetrics(name_font).horizontalAdvance(NavButton.short(name)) + 4
        if mode == "stack":
            return words + 2 * NavButton.PAD[mode]
        # Wide, the running dot sits after the name; in a row it sits on the icon's corner.
        dot = 12 if mode == "wide" else 0
        return NavButton.PAD[mode] * 2 + NavButton.ICON_W[mode] + NavButton.GAP[mode] + words + dot

    def set_mode(self, mode):
        self.mode = mode
        self.setMinimumHeight(self.HEIGHT[mode])
        self.updateGeometry()
        self.update()

    def set_label(self, glyph, name):
        self.glyph, self.name = glyph, name
        self.setText("%s   %s" % (glyph, name))
        self.update()

    def shown_name(self):
        """The name drawn on the button: none with icons only (it is in the tool tip)."""
        if self.mode == "icons":
            return ""
        return self.name if self.mode == "wide" else self.short(self.name)

    def sizeHint(self):
        width = self.room_for(self.mode, self.shown_name())
        return QSize(width, self.HEIGHT[self.mode])

    def minimumSizeHint(self):
        return QSize(0, self.HEIGHT[self.mode])

    def ink(self):
        """The colour of the icon and the name, as the side bar's style gives the button's words."""
        if self.objectName() == "update" and self.property("available"):
            return QColor(theme.ON_ACCENT)
        if self.objectName() == "quit":
            return QColor(theme.RED)
        if not self.isEnabled():
            return QColor(theme.FAINT)
        if self.isChecked():
            return QColor(theme.GOLD)
        if self.underMouse() or self.isDown():
            return QColor(theme.TEXT)
        return QColor(theme.MUTED)

    def name_rect(self):
        """Where the name is drawn, in the button."""
        r = QRectF(self.rect())
        pad = self.PAD[self.mode]
        if self.mode == "icons":
            return QRectF()
        if self.mode == "stack":
            line = QFontMetrics(self.fonts(self.mode)[1]).height()
            return QRectF(pad, r.height() - line - 5, r.width() - 2 * pad, line)
        left = pad + self.ICON_W[self.mode] + self.GAP[self.mode]
        right = pad + (12 if self.badge and self.mode == "wide" else 0)
        return QRectF(left, 0, r.width() - left - right, r.height())

    def paintEvent(self, event):
        # The button's face from the style (hover, open page, update), then the icon and the name over it.
        opt = QStyleOptionButton()
        self.initStyleOption(opt)
        opt.text = ""
        sp = QStylePainter(self)
        sp.drawControl(QStyle.ControlElement.CE_PushButton, opt)
        sp.end()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        icon_font, name_font = self.fonts(self.mode)
        ink = self.ink()
        p.setPen(ink)
        r = QRectF(self.rect())
        words = self.name_rect()
        name = QFontMetrics(name_font).elidedText(self.shown_name(), Qt.TextElideMode.ElideRight,
                                                  int(words.width()))
        if self.mode == "icons":
            p.setFont(icon_font)
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, self.glyph)
        elif self.mode == "stack":
            p.setFont(icon_font)
            p.drawText(QRectF(0, 3, r.width(), words.top() - 3), Qt.AlignmentFlag.AlignCenter, self.glyph)
            p.setFont(name_font)
            p.drawText(words, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter, name)
        else:
            pad = self.PAD[self.mode]
            p.setFont(icon_font)
            p.drawText(QRectF(pad, 0, self.ICON_W[self.mode], r.height()), Qt.AlignmentFlag.AlignCenter, self.glyph)
            p.setFont(name_font)
            p.drawText(words, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, name)
        p.setPen(Qt.PenStyle.NoPen)
        if self.isChecked():
            p.setBrush(QColor(theme.GOLD))
            p.drawRoundedRect(QRectF(0, 7, 3, self.height() - 14), 1.5, 1.5)
        if self.badge:
            rad = 4.0
            if self.mode == "wide":
                x, y = self.width() - 10, self.height() / 2
            elif self.mode == "row":
                x, y = self.PAD["row"] + self.ICON_W["row"] - 1, 7      # on the icon's top right corner
            else:
                x, y = self.width() - 8, 8      # stacked, and icons only: the top right corner
            p.setBrush(QColor(theme.PANEL))
            p.drawEllipse(QPointF(x, y), rad + 1.5, rad + 1.5)
            p.setBrush(QColor(self.badge))
            p.drawEllipse(QPointF(x, y), rad, rad)
        p.end()

    def set_badge(self, color):
        if color != self.badge:
            self.badge = color
            self.update()

    def enterEvent(self, event):
        super().enterEvent(event)
        self.update()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.update()


class SideGrip(QWidget):
    """The side bar's right edge, to drag with a finger or the mouse: in for icons only, out for compact names, further
    for the wide bar with big names. It snaps to whichever of the three is nearest as it goes, so a name is never
    left cut half way, and the choice is kept (Settings > Side bar shows it)."""

    WIDTH = 8

    def __init__(self, window):
        super().__init__(window.side)
        self.win = window
        self.setCursor(Qt.CursorShape.SizeHorCursor)
        self.setToolTip("Drag to show the page names or icons only")
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self._drag = None
        self._hover = False
        window.side.installEventFilter(self)
        self.place()

    def place(self):
        side = self.parentWidget()
        self.setGeometry(side.width() - self.WIDTH, 0, self.WIDTH, side.height())
        self.raise_()

    def eventFilter(self, watched, event):
        if event.type() == event.Type.Resize:
            self.place()
        return False

    def widths(self):
        """The width of the side bar for each choice, in this window."""
        w = self.win
        compact = "stack" if w.portrait else "row"
        widths = {"icons": SIDE_ICONS, "narrow": w.side_width(compact), "wide": w.side_width("wide")}
        return {k: v for k, v in widths.items() if v is not None}     # names too big to fit: icons only

    def choice_at(self, width):
        widths = self.widths()
        return min(widths, key=lambda k: abs(widths[k] - width))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag = (event.globalPosition().x(), self.win.side.width())
            self.update()
        event.accept()

    def mouseMoveEvent(self, event):
        if self._drag is None:
            return
        start, width = self._drag
        choice = self.choice_at(width + event.globalPosition().x() - start)
        if choice != self._current():
            self.win.choose_sidebar(choice)
        event.accept()

    def mouseReleaseEvent(self, event):
        self._drag = None
        self.update()
        event.accept()

    def mouseDoubleClickEvent(self, event):
        # A double tap: names when there are none, icons only when there are.
        self.win.choose_sidebar("narrow" if self.win._side_mode == "icons" else "icons")
        event.accept()

    def _current(self):
        mode = self.win._side_mode
        return "icons" if mode == "icons" else ("wide" if mode == "wide" else "narrow")

    def enterEvent(self, event):
        self._hover = True
        self.update()

    def leaveEvent(self, event):
        self._hover = False
        self.update()

    def paintEvent(self, event):
        if not (self._hover or self._drag):
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(theme.GOLD))
        p.drawRoundedRect(QRectF(self.width() - 3, 0, 3, self.height()), 1.5, 1.5)
        # A little handle in the middle, as on the Wardrive map's grip
        p.drawRoundedRect(QRectF(self.width() - 6, self.height() / 2 - 18, 6, 36), 3, 3)
        p.end()


def QWidgetButton(text):
    return NavButton(text)


class KeysCard(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Keyboard shortcuts")
        self.setObjectName("keys")
        self.setStyleSheet("#keys { background: %s; }" % theme.BG)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(10)
        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(5)
        grid.setColumnStretch(1, 1)
        line = 0
        for section, keys in KEYS:
            if line:
                grid.setRowMinimumHeight(line, 8)
                line += 1
            grid.addWidget(label(section.upper(), "section", 9), line, 0, 1, 2)
            line += 1
            for key, what in keys:
                grid.addWidget(label(key, "keyCap", 9, QFont.Weight.Bold), line, 0, Qt.AlignmentFlag.AlignLeft)
                grid.addWidget(label(what, None, 9.5), line, 1)
                line += 1
        lay.addLayout(grid)
        from .widgets import button
        close = button("Close", None, self.close)
        close.setDefault(True)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(close)
        lay.addLayout(row)

