"""The main window: the side bar, the page header with its status chips, the pages, toasts and the boot animation."""

from collections import deque
import time

import html

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QFont, QGuiApplication, QIcon, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (QButtonGroup, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLayout,
                               QMainWindow,
                               QGraphicsOpacityEffect, QMessageBox, QPushButton, QScrollArea, QSizePolicy, QSpacerItem, QStackedWidget,
                               QVBoxLayout, QWidget)

from quartermaster import drive_watch, recon

from . import WINDOWS, theme
from .boot import ASSETS, BootScreen
from .hwpages import HardwarePage, NodesPage
from .pages import AboutPage, LogsPage
from .sdrpage import ALIASES as SDR_ALIASES, NAME as SDR, SdrPage
from .lorapage import LoraPage
from .analyzepage import AnalyzePage
from .foxhunt import FoxhuntPage
from .plans import PlanPage
from .reconpage import ReconPage
from .settingspage import SettingsPage
from .sightingspage import SightingsPage
from .statspage import StatsPage
from .wardrive import WardrivePage
from .widgets import Banner, BatteryChip, Chip, ElideLabel, fmt_time, is_square, label, shape_of

NAV = (("Wardrive", "◉", WardrivePage), ("Recon", "◎", ReconPage), ("Foxhunt", "✛", FoxhuntPage),
       (SDR, "≋", SdrPage), ("LoRa", "⌇", LoraPage), ("Plan", "⤳", PlanPage),
       ("Analyze", "▦", AnalyzePage), ("Sightings", "⌖", SightingsPage), ("Logs", "≡", LogsPage),
       ("Stats", "▲", StatsPage),
       ("Hardware", "⌁", HardwarePage), ("Nodes", "⋯", NodesPage), ("Settings", "⚙", SettingsPage),
       ("About", "ℹ", AboutPage))
SIDE_WIDE, SIDE_RAIL = 212, 62
TOAST_ICONS = {"GREEN": "✓", "AMBER": "!", "RED": "✕", "GOLD": "●"}   # looked up in the theme in use
SIDE_AUTO = 1100            # narrower windows start with the side bar folded to icons
KEYS = (("Anywhere", (("F5", "Start or stop the wardrive"), ("Alt+1 … Alt+0", "Go to a page"),
                      ("Alt+N  /  Alt+P", "The next or the last page"),
                      ("Ctrl+B", "Narrow or wide side bar"), ("F11", "Full screen or window"),
                      ("Ctrl+Shift+R", "Turn the screen a quarter, clockwise"),
                      ("F1", "These shortcuts"), ("Ctrl+Q", "Quit"))),
        ("Wardrive page", (("M", "Full-screen map with the counters on top, and back"), ("F", "Follow your position"),
                           ("P", "Pin where you are"), ("+  /  −", "Zoom the map"), ("Ctrl+F", "Filter the live list"),
                           ("Esc", "Leave the full-screen map, or clear the filter"),
                           ("Right-click", "A row: show on map, foxhunt, copy. The header: choose columns"))))


class Pages(dict):
    """The pages of the side bar, by name. A tab of the RTL-SDR page is found under its own name too (Aircraft,
    Radio, Spectrum, Sensors, Stick, and Listen as Radio was called), so that what asked for one of them when each
    was a page of its own still gets it. Going through the pages gives the side bar's only."""

    def tab(self, name):
        hub = dict.get(self, SDR)
        if hub is not None and name in SDR_ALIASES:
            return hub          # the side bar item under the name it had before
        return hub.page_named(name) if hub is not None and isinstance(name, str) else None

    def __missing__(self, name):
        page = self.tab(name)
        if page is None:
            raise KeyError(name)
        return page

    def __contains__(self, name):
        return dict.__contains__(self, name) or self.tab(name) is not None

    def get(self, name, default=None):
        try:
            return self[name]
        except KeyError:
            return default


class MainWindow(QMainWindow):
    def __init__(self, ctl, splash=True):
        super().__init__()
        self.ctl = ctl
        self.setWindowTitle("Quartermaster Desktop")
        self.setWindowIcon(QIcon(str(ASSETS / "icon.png")))
        # Small enough for a 480 x 800 touch screen either way up; every page fits itself to the shape (Page.set_shape).
        self.setMinimumSize(480, 480)
        self.shape = None
        self._calls = deque()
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
        self._rail = False
        sl = QVBoxLayout(side)
        sl.setContentsMargins(12, 16, 12, 12)
        sl.setSpacing(4)
        self.side_layout = sl
        brand = QHBoxLayout()
        brand.setSpacing(8)
        # The logo folds the side bar to icons and back (Ctrl+B); on a small screen it starts folded.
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
        self.pages, self.navs = Pages(), {}
        group = QButtonGroup(self)
        group.setExclusive(True)
        for i, (name, glyph, cls) in enumerate(NAV):
            page = cls(ctl)
            self.pages[name] = page
            self.stack.addWidget(page)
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
        update_label = "Releases" if WINDOWS else "Update"
        self.b_update = QWidgetButton("↻   " + update_label)
        self._side_labels[self.b_update] = ("↻", update_label)
        self.b_update.setCheckable(False)
        self.b_update.setObjectName("update")
        self.b_update.setToolTip("Open Quartermaster Desktop releases" if WINDOWS else
                                 "Check for a new version of Quartermaster Desktop and install it")
        self.b_update.clicked.connect(self.update_app)
        sl.addWidget(self.b_update)
        from .updater import Checker
        self.updates = Checker(on_found=lambda version: self.later(lambda: self._update_found(version)))
        if not WINDOWS and not getattr(ctl, "demo", False):
            self.updates.start()
        self._closing_for_update = False
        self.reopen_args = None       # set when the app closes to open again, in a new theme
        self.b_quit = QWidgetButton("✕   Quit")
        self._side_labels[self.b_quit] = ("✕", "Quit")
        self.b_quit.setCheckable(False)
        self.b_quit.setObjectName("quit")
        self.b_quit.setToolTip("Close Quartermaster Desktop (Ctrl+Q). A running scan saves its log first.")
        self.b_quit.clicked.connect(self.close)
        sl.addWidget(self.b_quit)
        outer.addWidget(side)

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

        self.pages["Recon"].radar.picked.connect(self._hunt_from_radar)
        self._actions = {name: (page.actions() if hasattr(page, "actions") else []) for name, page in self.pages.items()}
        for widgets in self._actions.values():
            for w in widgets:
                w.hide()
                self.action_box.addWidget(w)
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

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(1000)
        self.fast = QTimer(self)
        self.fast.timeout.connect(self._run_calls)
        self.fast.start(100)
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
                up = ctl.upload_status()
            except Exception:
                up = {}
        alerts = 0
        if ctl.wardriving:
            alerts = ((ctl.status().get("watch") or {}).get("alerts", 0))
        marks = {"Wardrive": theme.RED if ctl.wardriving else None,
                 "Recon": theme.AMBER if ctl.recon_running else None,
                 "Settings": theme.GOLD if up.get("uploading") or (up.get("keys") and up.get("waiting")) else None,
                 SDR: theme.GREEN if dict.get(self.pages, SDR).running() else None}
        if alerts:
            marks["Wardrive"] = theme.RED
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
            hub = dict.get(self.pages, SDR)
            if hub is not None and hub.shape_inside(shape) != hub.inner_shape:
                self._shape_page(hub, shape)
            return shape
        self.shape = shape
        for page in self.pages.values():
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
        page = self.stack.currentWidget()
        for name, p in self.pages.items():
            if p is page:
                return self._actions.get(name, [])
        return []

    # Side bar
    def _fit_sidebar(self):
        choice = self.ctl.prefs.get("sidebar", "auto")
        rail = choice == "narrow" or (choice == "auto" and (self.width() < SIDE_AUTO or self.portrait))
        if rail != self._rail:
            self.set_rail(rail)

    def toggle_sidebar(self):
        self.ctl.prefs.set("sidebar", "wide" if self._rail else "narrow")
        self._fit_sidebar()
        box = getattr(self.pages.get("Settings"), "side_box", None)
        if box is not None:
            box.blockSignals(True)
            box.setCurrentIndex(max(0, box.findData(self.ctl.prefs.get("sidebar"))))
            box.blockSignals(False)

    def set_rail(self, rail):
        """Icons only (rail) or icons with names. The names stay in each button's tool tip."""
        self._rail = rail
        self.side.setFixedWidth(SIDE_RAIL if rail else SIDE_WIDE)
        self.side_layout.setContentsMargins(*((8, 10, 8, 8) if rail else (12, 16, 12, 12)))
        self.side_layout.setSpacing(2 if rail else 4)
        self.nav_list.layout().setSpacing(2 if rail else 3)
        self.brand_gap.changeSize(0, 6 if rail else 14)
        self.brand_names.setVisible(not rail)
        for b in self._side_labels:
            self._side_text(b)
            b.setProperty("rail", rail)
            b.style().unpolish(b)
            b.style().polish(b)
        self._rec_text()

    def _side_text(self, b, glyph=None, name=None):
        old = self._side_labels.get(b, ("", ""))
        glyph, name = glyph or old[0], name or old[1]
        self._side_labels[b] = (glyph, name)
        b.setText(glyph if self._rail else "%s   %s" % (glyph, name))
        if b in self.navs.values():
            b.setToolTip(name if self._rail else "")

    def _rec_text(self, text=None, color=None):
        if text is not None:
            self._rec = (text, color)
        text, color = getattr(self, "_rec", ("", None))
        if self._rail and text:
            self.rec.setText(text.split()[0])
            self.rec.setToolTip(text)
            self.rec.setAlignment(Qt.AlignmentFlag.AlignCenter)
        else:
            self.rec.setText(text)
            self.rec.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        if color and self.rec.styleSheet() != "color: %s;" % color:
            self.rec.setStyleSheet("color: %s;" % color)     # a style sheet pass only when the colour changes

    def step_page(self, step):
        names = [name for name in self.navs if not self.navs[name].isHidden()] or list(self.navs)
        current = next((n for n in names if self.pages.get(n) is self.stack.currentWidget()), None)
        if current is None:
            # A tab of the RTL-SDR page: step from the page it belongs to.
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
        popups.show(self.summary)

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
            dict.get(self.pages, SDR).open_tab(name)
            name = SDR
        page = self.pages[name]
        self.stack.setCurrentWidget(page)
        self.navs[name].setChecked(True)
        self.nav_area.ensureWidgetVisible(self.navs[name], 0, 4)
        self.title.setText(page.title)
        for n, widgets in self._actions.items():
            for w in widgets:
                w.setVisible(n == name)
        page.shown()
        self._fit_header()

    def open_api_keys(self):
        """Settings, scrolled to API Keys (where the Uploads page used to be)."""
        self.open_page("Settings")
        self.pages["Settings"].show_keys()

    def analyze(self, paths):
        """Open these logs on the Analyze page."""
        self.pages["Analyze"].open_paths(paths)
        self.open_page("Analyze")

    def later(self, function):
        """Run on the window's thread. Safe from any thread."""
        self._calls.append(function)

    def _run_calls(self):
        while self._calls:
            self._calls.popleft()()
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
        page = self.pages.get("LoRa")
        return page is not None and page.isVisible() and getattr(page, "reading_messages", lambda: False)()

    def refresh(self):
        ctl = self.ctl
        from . import tilemap, units
        tilemap.MILES = units.imperial(ctl.cfg, ctl.prefs)      # every map's scale bar, in the units of the road
        for words in ctl.take_stick_notes():
            self.toast(words, theme.AMBER, 6)       # an RTL-SDR stick changed hands: what stopped, and for what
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
        try:
            up = ctl.upload_status()
            # Set once: a chip set to one text and then another is laid out and painted again every second.
            if not up["keys"]:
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
        page = self.stack.currentWidget()
        page.refresh()
        self.show_alerts()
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
        warn = battery.warning(self._battery_percent, state)
        if warn:
            self.toast(warn, theme.RED if state["percent"] <= 10 else theme.AMBER, 8)
        self._battery_percent = state["percent"]

    # Updates
    def _update_found(self, version):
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
        if WINDOWS:
            QDesktopServices.openUrl(QUrl(updater.RELEASES))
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
        from . import __version__, updater
        scanning = self.ctl.wardriving or self.ctl.recon_running
        text = ("Quartermaster Desktop %s is out (you have %s).\n\n"
                "The app closes, a terminal window installs the update (it may ask for your password), "
                "and the app opens again by itself." % (version, __version__))
        if scanning:
            text += "\n\nThe running scan stops and its log is saved first."
        box = QMessageBox(QMessageBox.Icon.Question, "Update Quartermaster Desktop?", text,
                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel, self)
        box.button(QMessageBox.StandardButton.Yes).setText("Update now")
        from . import popups
        if popups.answer(box) != QMessageBox.StandardButton.Yes:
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

    def reopen(self):
        """Close properly (a running scan stops and saves its log) and open again on this page at this size: how a
        new theme comes on, since every page is built in the theme's colours."""
        name = next((n for n, page in self.pages.items() if page is self.stack.currentWidget()), "Settings")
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
        if (self.ctl.wardriving or self.ctl.recon_running) and not self._closing_for_update:
            from . import popups
            answer = popups.ask(self, "Quit Quartermaster Desktop?",
                                          "The scan stops and its log is saved.",
                                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        self.timer.stop()
        self.rotation.stop()
        self.touch.stop()
        self.updates.stop()
        self.awake.stop(int(self.winId()))
        self.ctl.close()
        event.accept()


class NavButton(QPushButton):
    """A side bar button with a gold edge when its page is open and a dot while something runs there."""

    def __init__(self, text):
        super().__init__(text)
        self.setObjectName("nav")
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFont(theme.ui_font(10.5, QFont.Weight.DemiBold))
        self.badge = None

    def set_badge(self, color):
        if color != self.badge:
            self.badge = color
            self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.isChecked() and not self.badge:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        if self.isChecked():
            p.setBrush(QColor(theme.GOLD))
            p.drawRoundedRect(QRectF(0, 7, 3, self.height() - 14), 1.5, 1.5)
        if self.badge:
            r = 4.0
            x = self.width() - 10 if self.property("rail") is not True else self.width() - 9
            y = self.height() / 2 if self.property("rail") is not True else 8
            p.setBrush(QColor(theme.PANEL))
            p.drawEllipse(QPointF(x, y), r + 1.5, r + 1.5)
            p.setBrush(QColor(self.badge))
            p.drawEllipse(QPointF(x, y), r, r)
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

