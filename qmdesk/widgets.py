"""Small building blocks shared by the pages."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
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


class ElideLabel(QLabel):
    """A one-line label that ends in … when it is too narrow, with the whole text in its tool tip. Never clipped
    mid-letter on a small screen."""

    def __init__(self, text="", parent=None):
        super().__init__(parent)
        self._full = ""
        self.setMinimumWidth(10)
        self.setText(text)

    def setText(self, text):
        self._full = text or ""
        self._elide()

    def text(self):
        return self._full

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._elide()

    def minimumSizeHint(self):
        hint = super().minimumSizeHint()
        hint.setWidth(10)
        return hint

    def sizeHint(self):
        hint = super().sizeHint()
        hint.setWidth(self.fontMetrics().horizontalAdvance(self._full) + 4)
        return hint

    def _elide(self):
        shown = self.fontMetrics().elidedText(self._full, Qt.TextElideMode.ElideRight, max(10, self.width()))
        QLabel.setText(self, shown)
        self.setToolTip(self._full if shown != self._full else "")


class FitLabel(QLabel):
    """A big number that shrinks its font to fit its box instead of being cut off."""

    def __init__(self, text="", size=22, parent=None):
        super().__init__(parent)
        self.size = size
        self.setFont(theme.ui_font(size, QFont.Weight.Bold))
        self.setMinimumWidth(10)
        self.setText(text)

    def minimumSizeHint(self):
        hint = super().minimumSizeHint()
        hint.setWidth(10)
        return hint

    def sizeHint(self):
        hint = super().sizeHint()
        font = theme.ui_font(self.size, QFont.Weight.Bold)
        metrics = QFontMetrics(font)
        hint.setWidth(metrics.horizontalAdvance(self.text()) + 4)
        hint.setHeight(metrics.height())
        return hint

    def setText(self, text):
        super().setText(text)
        self._fit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def _fit(self):
        size = self.size
        font = theme.ui_font(size, QFont.Weight.Bold)
        width = max(10, self.width() - 2)
        while size > 9 and QFontMetrics(font).horizontalAdvance(self.text()) > width:
            size -= 1
            font = theme.ui_font(size, QFont.Weight.Bold)
        if font.pointSizeF() != self.font().pointSizeF():
            self.setFont(font)


class Sparkline(QWidget):
    """A small filled line of the last few minutes, newest on the right. Values are counts, so it starts at 0."""

    def __init__(self, color=theme.GOLD, parent=None):
        super().__init__(parent)
        self.color = color
        self.values = []
        self.setMinimumHeight(18)
        self.setMaximumHeight(22)

    def set_values(self, values):
        values = list(values)
        if values != self.values:
            self.values = values
            self.update()

    def paintEvent(self, event):
        if len(self.values) < 2:
            return
        from PySide6.QtCore import QPointF
        from PySide6.QtGui import QLinearGradient, QPainterPath
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height() - 2
        top = max(self.values) or 1
        step = w / (len(self.values) - 1)
        pts = [QPointF(i * step, 1 + h - h * v / top) for i, v in enumerate(self.values)]
        line = QPainterPath(pts[0])
        for pt in pts[1:]:
            line.lineTo(pt)
        fill = QPainterPath(line)
        fill.lineTo(w, h + 1)
        fill.lineTo(0, h + 1)
        fill.closeSubpath()
        grad = QLinearGradient(0, 0, 0, h)
        grad.setColorAt(0, theme.qcolor(self.color, 90))
        grad.setColorAt(1, theme.qcolor(self.color, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(grad)
        p.drawPath(fill)
        p.setPen(QPen(QColor(self.color), 1.6))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(line)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(self.color))
        p.drawEllipse(pts[-1], 2.2, 2.2)
        p.end()


class StatCard(QFrame):
    """A big live number with its name above and a line of detail below. On a narrow screen the name ends in …
    and the number shrinks rather than being cut off. spark=True adds a small line of the last minutes."""

    def __init__(self, title, color=theme.TEXT, parent=None, spark=False):
        super().__init__(parent)
        self.setObjectName("card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 9, 12, 9)
        layout.setSpacing(1)
        self.title = ElideLabel(title.upper())
        self.title.setObjectName("statLabel")
        self.title.setFont(theme.ui_font(8, QFont.Weight.DemiBold))
        self.value = FitLabel("0", 21)
        self.value.setObjectName("statValue")
        self.value.setStyleSheet("color: %s;" % color)
        self.sub = ElideLabel("")
        self.sub.setObjectName("statSub")
        self.sub.setFont(theme.ui_font(8.5))
        layout.addWidget(self.title)
        layout.addWidget(self.value)
        self.spark = None
        if spark:
            self.spark = Sparkline(color)
            layout.addWidget(self.spark)
        layout.addWidget(self.sub)

    def set(self, value, sub=None):
        self.value.setText(value if isinstance(value, str) else "{:,}".format(value))
        if sub is not None:
            self.sub.setText(sub)

    def set_color(self, color):
        self.value.setStyleSheet("color: %s;" % color)


class BandBar(QWidget):
    """One thin bar split into the share of each Wi-Fi band, in the band colours."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.counts = {}
        self.setFixedHeight(6)

    def set_counts(self, counts):
        if counts != self.counts:
            self.counts = dict(counts)
            self.update()

    def paintEvent(self, event):
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QPainterPath
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(0, 0, w, h), h / 2, h / 2)
        p.setClipPath(clip)
        p.fillRect(self.rect(), QColor(theme.LINE))
        total = sum(self.counts.get(b, 0) for b in ("2.4", "5", "6"))
        x = 0.0
        if total:
            for band in ("2.4", "5", "6"):
                part = w * self.counts.get(band, 0) / total
                if part > 0:
                    p.fillRect(QRectF(x, 0, part, h), QColor(theme.BAND_COLORS[band]))
                    x += part
        p.end()


class BandCard(QFrame):
    """Wi-Fi networks: the total, biggest and in its own colour, then 2.4, 5 and 6 GHz, each in the band's colour,
    with a bar of how they split."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 9, 12, 9)
        layout.setSpacing(2)
        head = QHBoxLayout()
        head.setSpacing(6)
        title = ElideLabel("WI-FI NETWORKS")
        title.setObjectName("statLabel")
        title.setFont(theme.ui_font(8, QFont.Weight.DemiBold))
        head.addWidget(title, 1)
        self.extra = ElideLabel("")
        self.extra.setObjectName("statSub")
        self.extra.setFont(theme.ui_font(8.5))
        self.extra.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        head.addWidget(self.extra)
        layout.addLayout(head)
        row = QHBoxLayout()
        row.setSpacing(10)
        self.total = FitLabel("0", 22)
        self.total.setObjectName("statValue")
        self.total.setStyleSheet("color: %s;" % theme.TOTAL_COLOR)
        row.addWidget(self.total, 3, Qt.AlignmentFlag.AlignBottom)
        self.bands = {}
        for band in ("2.4", "5", "6"):
            box = QVBoxLayout()
            box.setSpacing(0)
            value = FitLabel("0", 14)
            value.setObjectName("statValue")
            value.setStyleSheet("color: %s;" % theme.BAND_COLORS[band])
            name = label("%s GHz" % band, None, 7.5, QFont.Weight.DemiBold)
            name.setStyleSheet("color: %s;" % theme.BAND_COLORS[band])
            box.addStretch(1)
            box.addWidget(value)
            box.addWidget(name)
            row.addLayout(box, 2)
            self.bands[band] = value
        layout.addLayout(row)
        self.bar = BandBar()
        layout.addWidget(self.bar)

    def set(self, total, bands, extra=None):
        self.total.setText("{:,}".format(total))
        for band, value in self.bands.items():
            value.setText("{:,}".format(bands.get(band, 0)))
        self.bar.set_counts(bands)
        if extra is not None:
            self.extra.setText(extra)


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
        edge, fill = (theme.RED, theme.BAD_BG) if strong else (theme.AMBER, theme.WARN_BG)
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
