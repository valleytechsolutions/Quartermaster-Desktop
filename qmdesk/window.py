"""The main window: the side bar, the page header with its status chips, the pages, toasts and the boot animation."""

from collections import deque
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont, QIcon, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (QButtonGroup, QHBoxLayout, QLabel, QMainWindow, QMessageBox, QStackedWidget,
                               QVBoxLayout, QWidget)

from . import theme
from .boot import ASSETS, BootScreen
from .pages import AboutPage, AircraftPage, HardwarePage, LogsPage, NodesPage, UploadsPage
from .reconpage import ReconPage
from .settingspage import SettingsPage
from .wardrive import WardrivePage
from .widgets import Chip, label

NAV = (("Wardrive", "◉", WardrivePage), ("Recon", "◎", ReconPage), ("Aircraft", "✈", AircraftPage),
       ("Logs", "≡", LogsPage), ("Uploads", "⇪", UploadsPage), ("Hardware", "⌁", HardwarePage),
       ("Nodes", "⋯", NodesPage), ("Settings", "⚙", SettingsPage), ("About", "ⓘ", AboutPage))


class MainWindow(QMainWindow):
    def __init__(self, ctl, splash=True):
        super().__init__()
        self.ctl = ctl
        self.setWindowTitle("Quartermaster Desktop%s" % ("  ·  DEMO" if ctl.demo else ""))
        self.setWindowIcon(QIcon(str(ASSETS / "icon.png")))
        self.setMinimumSize(960, 600)
        self._calls = deque()

        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        outer = QHBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Side bar
        side = QWidget()
        side.setObjectName("sidebar")
        side.setFixedWidth(212)
        sl = QVBoxLayout(side)
        sl.setContentsMargins(12, 16, 12, 12)
        sl.setSpacing(4)
        brand = QHBoxLayout()
        logo = QLabel()
        logo.setPixmap(QPixmap(str(ASSETS / "icon.png")).scaled(34, 34, Qt.AspectRatioMode.KeepAspectRatio,
                                                                 Qt.TransformationMode.SmoothTransformation))
        brand.addWidget(logo)
        names = QVBoxLayout()
        names.setSpacing(0)
        names.addWidget(label("QUARTERMASTER", "brand", 9.5, QFont.Weight.Bold))
        names.addWidget(label("DESKTOP" + ("  ·  DEMO" if ctl.demo else ""), "brandSub", 8))
        brand.addLayout(names)
        brand.addStretch(1)
        sl.addLayout(brand)
        sl.addSpacing(18)

        self.stack = QStackedWidget()
        self.pages, self.navs = {}, {}
        group = QButtonGroup(self)
        group.setExclusive(True)
        for i, (name, glyph, cls) in enumerate(NAV):
            page = cls(ctl)
            self.pages[name] = page
            self.stack.addWidget(page)
            b = QWidgetButton("%s   %s" % (glyph, name))
            b.clicked.connect(lambda _=False, n=name: self.open_page(n))
            group.addButton(b)
            self.navs[name] = b
            sl.addWidget(b)
            QShortcut(QKeySequence("Alt+%d" % (i + 1)), self, activated=lambda n=name: self.open_page(n))
        sl.addStretch(1)
        self.rec = label("", None, 9, QFont.Weight.Bold)
        sl.addWidget(self.rec)
        outer.addWidget(side)

        # Header and pages
        main = QVBoxLayout()
        main.setContentsMargins(0, 0, 0, 0)
        main.setSpacing(0)
        top = QWidget()
        top.setObjectName("topbar")
        top.setFixedHeight(58)
        self.top = QHBoxLayout(top)
        self.top.setContentsMargins(18, 0, 16, 0)
        self.top.setSpacing(10)
        self.title = label("", "pageTitle", 15, QFont.Weight.Bold)
        self.top.addWidget(self.title)
        self.top.addStretch(1)
        self.chip_gps = Chip("GPS")
        self.chip_scan = Chip("Idle")
        self.chip_up = Chip("Uploads")
        self.chip_clock = Chip("")
        for chip in (self.chip_gps, self.chip_scan, self.chip_up, self.chip_clock):
            self.top.addWidget(chip, 0, Qt.AlignmentFlag.AlignVCenter)
        self.action_box = QHBoxLayout()
        self.action_box.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        self.action_box.setSpacing(8)
        self.top.addSpacing(8)
        self.top.addLayout(self.action_box)
        main.addWidget(top)
        main.addWidget(self.stack, 1)
        holder = QWidget()
        holder.setLayout(main)
        outer.addWidget(holder, 1)

        self.toast_label = QLabel(root)
        self.toast_label.setObjectName("chip")
        self.toast_label.hide()
        self._toast_until = 0.0

        self._actions = {name: (page.actions() if hasattr(page, "actions") else []) for name, page in self.pages.items()}
        for widgets in self._actions.values():
            for w in widgets:
                w.hide()
                self.action_box.addWidget(w)
        QShortcut(QKeySequence("F11"), self, activated=self.toggle_full_screen)
        QShortcut(QKeySequence("Ctrl+Q"), self, activated=self.close)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(1000)
        self.fast = QTimer(self)
        self.fast.timeout.connect(self._run_calls)
        self.fast.start(100)
        self.open_page("Wardrive")
        self.boot = None
        if splash and ctl.cfg.get("splash", True):
            self.boot = BootScreen(root)
            self.boot.finished.connect(self._booted)
            QTimer.singleShot(0, self.boot.start)
        else:
            QTimer.singleShot(0, self._booted)

    def _booted(self):
        self.boot = None
        if self.ctl.cfg.get("auto_start") and not self.ctl.wardriving:
            self.pages["Wardrive"].toggle()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.boot is not None:
            self.boot.setGeometry(self.centralWidget().rect())

    def toggle_full_screen(self):
        self.showNormal() if self.isFullScreen() else self.showFullScreen()

    def open_page(self, name):
        page = self.pages[name]
        self.stack.setCurrentWidget(page)
        self.navs[name].setChecked(True)
        self.title.setText(page.title)
        for n, widgets in self._actions.items():
            for w in widgets:
                w.setVisible(n == name)
        page.shown()

    def later(self, function):
        """Run on the window's thread. Safe from any thread."""
        self._calls.append(function)

    def _run_calls(self):
        while self._calls:
            self._calls.popleft()()
        if self.toast_label.isVisible() and time.monotonic() > self._toast_until:
            self.toast_label.hide()

    def toast(self, text, color=theme.GOLD, seconds=3.5):
        self.toast_label.setText(text)
        self.toast_label.setStyleSheet("background: %s; color: %s; border: 1px solid %s; border-radius: 10px; "
                                       "padding: 8px 14px; font-weight: 600;" % (theme.RAISED, color, color))
        self.toast_label.adjustSize()
        r = self.centralWidget().rect()
        self.toast_label.move((r.width() - self.toast_label.width()) // 2 + 106, r.height() - 64)
        self.toast_label.raise_()
        self.toast_label.show()
        self._toast_until = time.monotonic() + seconds

    def refresh(self):
        ctl = self.ctl
        fix = ctl.gps_fix()
        if fix.get("valid"):
            self.chip_gps.set("GPS  %s sats" % fix.get("satellites", "?") if fix.get("satellites") else "GPS fix",
                              "ok")
        else:
            self.chip_gps.set("No GPS fix", "warn" if ctl.wardriving else "")
        if ctl.wardriving:
            self.chip_scan.set("● Wardriving", "bad")
            self.rec.setText("● REC  %s" % ("waiting for GPS" if ctl.drive.waiting else "logging"))
            self.rec.setStyleSheet("color: %s;" % theme.RED)
        elif ctl.recon_running:
            self.chip_scan.set("◎ Recon", "warn")
            self.rec.setText("◎ RECON ON")
            self.rec.setStyleSheet("color: %s;" % theme.AMBER)
        else:
            self.chip_scan.set("Idle")
            self.rec.setText("")
        try:
            up = ctl.upload_status()
            self.chip_up.set("Uploading" if up["uploading"] else ("%d to send" % up["waiting"] if up["waiting"]
                                                                   else "Uploads done"),
                             "warn" if up["uploading"] else ("" if up["waiting"] else "ok") if up["keys"] else "")
            if not up["keys"]:
                self.chip_up.set("No upload keys")
        except Exception:
            self.chip_up.set("Uploads")
        self.chip_clock.set(time.strftime("%H:%M"))
        page = self.stack.currentWidget()
        page.refresh()
        if page is not self.pages["Wardrive"] and ctl.wardriving:
            self.pages["Wardrive"].ctl.tick()

    def closeEvent(self, event):
        if self.ctl.wardriving or self.ctl.recon_running:
            answer = QMessageBox.question(self, "Quit Quartermaster Desktop?",
                                          "The scan stops and its log is saved.",
                                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        self.timer.stop()
        self.ctl.close()
        event.accept()


def QWidgetButton(text):
    from .widgets import button
    b = button(text, "nav", checkable=True)
    b.setFont(theme.ui_font(10.5, QFont.Weight.DemiBold))
    return b
