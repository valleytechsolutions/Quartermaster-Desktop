"""RTL-SDR: everything an RTL-SDR stick does, in one page: Aircraft (ADS-B), Waterfall, Radio, Recordings, Spectrum,
Sensors and the Stick itself, each a tab. The side bar item was called ADS-B until 0.2.41, and that name still opens it. A
line under the tabs says what the stick, or each of the sticks, is doing right now, since one stick does one thing at a time
(sdrtools.py has the rules). Receive only, all of it.

The tabs are the pages that used to be side bar items of their own (AircraftPage, ListenPage, SensorsPage) and two
new ones; each keeps its own buttons in the header, shown only while its tab is open.
"""

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import QButtonGroup, QFrame, QGridLayout, QHBoxLayout, QPushButton, QSizePolicy, QStackedWidget, QVBoxLayout

from . import sdrtools, theme
from .listenpage import ListenPage
from .receiverpage import ReceiverPage
from .recordingspage import RecordingsPage
from .sensorspage import SensorsPage
from .skypage import AircraftPage
from .spectrumpage import SpectrumPage
from .stickpage import StickPage
from .widgets import SHORT, ElideLabel, Page

NAME = "RTL-SDR"            # the side bar item
ALIASES = ("ADS-B",)        # what the side bar item was called before: --page and old code still find it
TABS = (("Aircraft", AircraftPage), ("Waterfall", ReceiverPage), ("Radio", ListenPage),
        ("Recordings", RecordingsPage), ("Spectrum", SpectrumPage), ("Sensors", SensorsPage), ("Stick", StickPage))
BEFORE = {"Listen": "Radio"}    # what a tab was called as a page of its own


def tab_name(name):
    """The tab a name means, or None: "Listen" is Radio."""
    name = BEFORE.get(name, name)
    return name if any(name == tab for tab, _cls in TABS) else None


class TabButton(QPushButton):
    """A tab: as wide as its share of the row, so a finger finds it, with a green dot while its tool runs."""

    def __init__(self, text):
        super().__init__(text)
        self.setObjectName("tab")
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFont(theme.ui_font(10, QFont.Weight.DemiBold))
        self.setMinimumHeight(38)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.running = False

    def set_running(self, on):
        if on != self.running:
            self.running = on
            self.setToolTip("Running now" if on else "")
            self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.running:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(theme.GREEN))
        text = self.fontMetrics().horizontalAdvance(self.text())
        x = min(self.width() - 5.0, (self.width() + text) / 2.0 + 7.0)
        p.drawEllipse(QPointF(x, self.height() / 2.0 - 7.0), 3.0, 3.0)
        p.end()


class SdrPage(Page):
    title = "RTL-SDR"

    def __init__(self, ctl, parent=None):
        super().__init__(ctl, parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        row_frame = QFrame()
        row_frame.setObjectName("tabRow")
        self.tab_row = QGridLayout(row_frame)
        self.tab_row.setContentsMargins(12, 4, 12, 0)
        self.tab_row.setSpacing(4)
        self._across = 0
        lay.addWidget(row_frame)
        # What the stick is doing: one line, cut short with … on a narrow screen and whole in its tool tip.
        self.line = ElideLabel("")
        self.line.setObjectName("muted")
        self.line.setFont(theme.ui_font(9))
        line_row = QHBoxLayout()
        line_row.setContentsMargins(16, 5, 16, 0)
        line_row.addWidget(self.line, 1)
        lay.addLayout(line_row)
        self.inner = QStackedWidget()
        lay.addWidget(self.inner, 1)
        self.tabs, self.buttons = {}, {}
        group = QButtonGroup(self)
        group.setExclusive(True)
        for name, cls in TABS:
            page = cls(ctl)
            self.tabs[name] = page
            self.inner.addWidget(page)
            b = TabButton(name)
            b.clicked.connect(lambda _=False, n=name: self.open_tab(n))
            group.addButton(b)
            self.buttons[name] = b
        self._place_tabs(len(TABS))
        self._actions = None
        self.inner_shape = "wide"
        last = tab_name(ctl.prefs.get("sdr_tab", "Aircraft")) or "Aircraft"
        self.current = last
        self.inner.setCurrentWidget(self.tabs[last])
        self.buttons[last].setChecked(True)

    def _place_tabs(self, across):
        """The tabs side by side, or in two rows where their names do not fit in one."""
        if across == self._across:
            return
        self._across = across
        for column in range(len(TABS)):
            self.tab_row.setColumnStretch(column, 1 if column < across else 0)
        for i, b in enumerate(self.buttons.values()):
            self.tab_row.addWidget(b, i // across, i % across)

    def _fit_tabs(self):
        # One row has to be asked for as if it were narrow: what it needs decides, not what it has now.
        need = sum(b.minimumSizeHint().width() for b in self.buttons.values()) + 4 * (len(TABS) - 1) + 24
        self._place_tabs(len(TABS) if self.shape != "narrow" or need <= self.width() else (len(TABS) + 1) // 2)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_tabs()

    # The tabs
    def page_named(self, name):
        """The tab's page for its name, old or new, or None."""
        return self.tabs.get(tab_name(name))

    def open_tab(self, name, remember=True):
        name = tab_name(name)
        if name is None:
            return
        self.current = name
        self.buttons[name].setChecked(True)
        page = self.tabs[name]
        self.inner.setCurrentWidget(page)
        if remember and self.ctl.prefs.get("sdr_tab") != name:
            self.ctl.prefs.set("sdr_tab", name)
        if self.isVisible():
            self._show_actions()
            page.shown()
            self._marks()
            fit = getattr(self.window(), "_fit_header", None)
            if fit is not None:
                fit()               # the header has other buttons now

    def actions(self):
        """Every tab's header buttons; only the open tab's are shown."""
        if self._actions is None:
            self._actions = {name: list(page.actions()) for name, page in self.tabs.items()}
        return [w for widgets in self._actions.values() for w in widgets]

    def _show_actions(self):
        for name, widgets in (self._actions or {}).items():
            for w in widgets:
                w.setVisible(name == self.current)

    # What the window asks of a page
    def shown(self):
        self._show_actions()
        self.tabs[self.current].shown()
        self._marks()

    def refresh(self):
        self.tabs[self.current].refresh()
        self._marks()

    def _marks(self):
        ctl = self.ctl
        job = ctl.stick_job
        running = {"Aircraft": ctl.sky is not None, "Waterfall": ctl.receiving(), "Radio": ctl.listening(),
                   "Recordings": self.tabs["Recordings"].playing(), "Spectrum": ctl.scanning_spectrum(),
                   "Sensors": ctl.sensors_running(), "Stick": job is not None and job.state == "running"}
        for name, b in self.buttons.items():
            b.set_running(bool(running.get(name)))
        words = sdrtools.summary(ctl)
        if words != self.line.text():
            self.line.setText(words)

    def running(self):
        return self.is_running(self.ctl)

    @staticmethod
    def is_running(ctl):
        """Whether any tool of the page has a stick, for the dot on the side bar."""
        job = ctl.stick_job
        return ctl.sky is not None or ctl.receiving() or ctl.listening() or ctl.scanning_spectrum() or \
            ctl.sensors_running() or \
            job is not None and job.state == "running"

    def shape_inside(self, shape):
        """The shape a tab has to fill: the page's own, less the tabs and the line above it. A window just tall
        enough for a page is still short for a tab."""
        if shape != "wide":
            return shape
        holder = self.parentWidget()
        height = holder.height() if holder is not None else self.height()
        above = self.buttons[self.current].sizeHint().height() + self.line.sizeHint().height() + 4
        return "short" if 0 < height - above < SHORT else "wide"

    def set_shape(self, shape):
        super().set_shape(shape)
        self.inner_shape = self.shape_inside(shape)
        self._fit_tabs()
        for page in self.tabs.values():
            page.set_shape(self.inner_shape)
