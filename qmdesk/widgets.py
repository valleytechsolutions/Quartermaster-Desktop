"""Small building blocks shared by the pages."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from . import theme


def label(text="", name=None, size=None, weight=None, wrap=False):
    w = QLabel(text)
    if name:
        w.setObjectName(name)
    if size or weight:
        w.setFont(theme.ui_font(size or 10, weight or QFont.Weight.Normal))
    w.setWordWrap(wrap)
    return w


def card(layout_class=QVBoxLayout, margins=(14, 12, 14, 12), spacing=8):
    frame = QFrame()
    frame.setObjectName("card")
    layout = layout_class(frame)
    layout.setContentsMargins(*margins)
    layout.setSpacing(spacing)
    return frame, layout


def button(text, name=None, on_click=None, checkable=False):
    b = QPushButton(text)
    if name:
        b.setObjectName(name)
    b.setCheckable(checkable)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    if on_click is not None:
        b.clicked.connect(on_click)
    return b


class StatCard(QFrame):
    """A big live number with its name above and a line of detail below."""

    def __init__(self, title, color=theme.TEXT, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(2)
        self.title = label(title.upper(), "statLabel", 8, QFont.Weight.DemiBold)
        self.value = label("0", "statValue", 22, QFont.Weight.Bold)
        self.value.setStyleSheet("color: %s;" % color)
        self.sub = label("", "statSub", 8.5)
        layout.addWidget(self.title)
        layout.addWidget(self.value)
        layout.addWidget(self.sub)

    def set(self, value, sub=None):
        self.value.setText(value if isinstance(value, str) else "{:,}".format(value))
        if sub is not None:
            self.sub.setText(sub)


class BandCard(QFrame):
    """Wi-Fi networks: the total, biggest and in its own colour, then 2.4, 5 and 6 GHz, each in the band's colour."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(2)
        layout.addWidget(label("WI-FI NETWORKS", "statLabel", 8, QFont.Weight.DemiBold))
        row = QHBoxLayout()
        row.setSpacing(14)
        box = QVBoxLayout()
        box.setSpacing(0)
        self.total = label("0", "statValue", 24, QFont.Weight.Bold)
        self.total.setStyleSheet("color: %s;" % theme.TOTAL_COLOR)
        name = label("Total", None, 8.5, QFont.Weight.DemiBold)
        name.setStyleSheet("color: %s;" % theme.TOTAL_COLOR)
        box.addWidget(self.total)
        box.addWidget(name)
        row.addLayout(box)
        rule = QFrame()
        rule.setFixedWidth(1)
        rule.setStyleSheet("background: %s;" % theme.LINE)
        row.addWidget(rule)
        self.bands = {}
        for band in ("2.4", "5", "6"):
            box = QVBoxLayout()
            box.setSpacing(0)
            value = label("0", "statValue", 20, QFont.Weight.Bold)
            value.setStyleSheet("color: %s;" % theme.BAND_COLORS[band])
            name = label("%s GHz" % band, None, 8.5, QFont.Weight.DemiBold)
            name.setStyleSheet("color: %s;" % theme.BAND_COLORS[band])
            box.addWidget(value, 0, Qt.AlignmentFlag.AlignBottom)
            box.addWidget(name)
            row.addLayout(box)
            self.bands[band] = value
        row.addStretch(1)
        layout.addLayout(row)

    def set(self, total, bands):
        self.total.setText("{:,}".format(total))
        for band, value in self.bands.items():
            value.setText("{:,}".format(bands.get(band, 0)))


class Chip(QLabel):
    STATES = {"ok": "chipOk", "warn": "chipWarn", "bad": "chipBad", "": "chip"}

    def __init__(self, text="", state=""):
        super().__init__(text)
        self.set(text, state)

    def set(self, text, state=""):
        self.setText(text)
        name = self.STATES.get(state, "chip")
        if self.objectName() != name:
            self.setObjectName(name)
            self.style().unpolish(self)
            self.style().polish(self)


class BatteryChip(Chip):
    """A chip with a small battery drawn before the text, filled to the charge."""

    COLORS = {"ok": "GREEN", "warn": "AMBER", "bad": "RED", "": "MUTED"}

    def __init__(self):
        self.percent = 0
        self.state = ""
        super().__init__("")
        self.setContentsMargins(17, 0, 0, 0)

    def show_battery(self, percent, text, state, tip):
        self.percent = percent
        self.state = state
        self.set(text, state)
        self.setToolTip(tip)
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = QColor(getattr(theme, self.COLORS.get(self.state, "MUTED")))
        h = 9
        x, y = 11, (self.height() - h) / 2
        p.setPen(QPen(color, 1.2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(x, y, 15, h, 2, 2)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawRect(x + 15.5, y + 2.5, 1.8, h - 5)
        fill = 12 * max(0, min(100, self.percent)) / 100
        if fill > 0:
            p.drawRect(x + 1.6, y + 1.6, max(1.0, fill), h - 3.2)
        p.end()


class Banner(QFrame):
    """An alert banner: a coloured edge, a title, a line of detail, the signal and buttons."""

    hidden_by_user = Signal()
    quiet = Signal()

    def __init__(self, parent=None, quiet_button=True):
        super().__init__(parent)
        self.setObjectName("banner")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 8, 10, 8)
        layout.setSpacing(12)
        text = QVBoxLayout()
        text.setSpacing(0)
        self.title = label("", "bannerTitle", 11, QFont.Weight.Bold)
        self.detail = label("", None, 9)
        text.addWidget(self.title)
        text.addWidget(self.detail)
        layout.addLayout(text, 1)
        self.rssi = label("", None, 11, QFont.Weight.Bold)
        self.rssi.setFont(theme.mono_font(11, True))
        layout.addWidget(self.rssi)
        if quiet_button:
            layout.addWidget(button("Quiet 10 min", on_click=self.quiet.emit))
        layout.addWidget(button("Hide", on_click=self._hide))
        self.hide()

    def _hide(self):
        self.hide()
        self.hidden_by_user.emit()

    def show_alert(self, title, detail, rssi=None, strong=False):
        edge, fill = (theme.RED, "#2e0d12") if strong else (theme.AMBER, "#2e2208")
        self.setStyleSheet("#banner { background: %s; border: 1px solid %s; border-left: 5px solid %s; }"
                           "#bannerTitle { color: %s; }" % (fill, edge, edge, edge))
        self.title.setText(title)
        self.detail.setText(detail)
        self.rssi.setText("%s dBm" % rssi if rssi is not None else "")
        self.show()


class Page(QWidget):
    """A page of the main window. refresh() runs once a second while the page is in view."""

    title = ""
    subtitle = ""

    def __init__(self, ctl, parent=None):
        super().__init__(parent)
        self.ctl = ctl

    def refresh(self):
        pass

    def shown(self):
        self.refresh()


def fmt_time(seconds):
    seconds = int(seconds or 0)
    h, rest = divmod(seconds, 3600)
    m, s = divmod(rest, 60)
    return "%d:%02d:%02d" % (h, m, s) if h else "%d:%02d" % (m, s)


def fmt_size(size):
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return ("%d %s" if unit == "B" else "%.1f %s") % (size, unit)
        size /= 1024.0
