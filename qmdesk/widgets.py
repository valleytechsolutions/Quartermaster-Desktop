"""Small building blocks shared by the pages."""

import contextlib
from queue import Empty, SimpleQueue

from PySide6.QtCore import QEvent, QObject, QPointF, QSize, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QFrame, QHBoxLayout, QHeaderView, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget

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


class ConfirmButton(QPushButton):
    """A button that asks once, on itself: the first press shows what will happen, the second does it. It goes back
    by itself after a few seconds."""

    def __init__(self, text, confirm_text, on_confirm, name=None, parent=None):
        super().__init__(text, parent)
        self._text, self._confirm, self._run, self._name = text, confirm_text, on_confirm, name or ""
        self.setObjectName(self._name)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.armed = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.disarm)
        self.clicked.connect(self._pressed)

    def set_confirm_text(self, text):
        self._confirm = text
        if self.armed:
            self.setText(text)

    def _restyle(self, name):
        self.setObjectName(name)
        self.style().unpolish(self)
        self.style().polish(self)

    def _pressed(self):
        if self.armed:
            self.disarm()
            self._run()
            return
        self.armed = True
        self.setText(self._confirm)
        self._restyle("danger")
        self._timer.start(6000)

    def disarm(self):
        self._timer.stop()
        if self.armed:
            self.armed = False
            self.setText(self._text)
            self._restyle(self._name)


class ElideLabel(QLabel):
    """A one-line label that ends in … when it is too narrow, with the whole text in its tool tip. Never clipped
    mid-letter on a small screen. With shrink, it first tightens its letters and gives up to that many points of
    its size before it cuts anything off, so a short title stays whole."""

    def __init__(self, text="", parent=None, shrink=0.0):
        super().__init__(parent)
        self._full = ""
        self._shrink = shrink
        self._base = None           # the font the label was given; the shrunk one is never remembered as it
        self._own = False
        self._shrunk = False
        self.setMinimumWidth(10)
        self.setText(text)

    def setText(self, text):
        self._full = text or ""
        self._elide()

    def text(self):
        return self._full

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.FontChange and not self._own:
            font = QFont(self.font())
            if self._base is not None and self._shrunk and font.pointSizeF() == self.font().pointSizeF() \
                    and font.pointSizeF() < self._base.pointSizeF():
                font.setPointSizeF(self._base.pointSizeF())     # a restyle of the shrunk font: keep the real size
            self._base = font
            self._elide()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._elide()

    def minimumSizeHint(self):
        hint = super().minimumSizeHint()
        hint.setWidth(10)
        return hint

    def sizeHint(self):
        hint = super().sizeHint()
        hint.setWidth(QFontMetrics(self._base or self.font()).horizontalAdvance(self._full) + 4)
        return hint

    def join(self, group):
        """Labels in one group (the card names of one row) shrink together, so they keep one size."""
        group.append(self)
        self._group = group
        self._elide()

    def _need(self, width):
        """The point size and letter spacing this label needs to show its whole text, within its shrink."""
        base = self._base or self.font()
        size = base.pointSizeF()
        if not self._shrink or QFontMetrics(base).horizontalAdvance(self._full) <= width:
            return size, False
        font = QFont(base)
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 0)
        floor = size - self._shrink
        while QFontMetrics(font).horizontalAdvance(self._full) > width and size - 0.5 >= floor and size > 1:
            size -= 0.5
            font.setPointSizeF(size)
        return size, True

    def _elide(self):
        width = max(10, self.width())
        if self._shrink:
            self._needs = self._need(width)
            group = [g for g in getattr(self, "_group", [self]) if g.isVisible() or g is self]
            size = min(g._needs[0] for g in group if hasattr(g, "_needs"))
            tight = any(g._needs[1] for g in group if hasattr(g, "_needs"))
            for g in group:
                g._apply(size, tight)
        self._cut()

    def _apply(self, size, tight):
        base = self._base or self.font()
        font = QFont(base)
        font.setPointSizeF(min(size, base.pointSizeF()))
        if tight:
            font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 0)
        if font != self.font():
            self._own = True
            self.setFont(font)
            self._own = False
            self._cut()
        self._shrunk = font.pointSizeF() < base.pointSizeF()

    def _cut(self):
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
        self.title = ElideLabel(title.upper(), shrink=1.5)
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

    _color = None

    def set_color(self, color):
        if color != self._color:        # a style sheet pass only when the colour changes, not every second
            self._color = color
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

    PAD = 22            # the padding and border of the chip styles in theme.py

    def __init__(self, text="", state=""):
        super().__init__(text)
        self._full = ""
        self._tip = None
        self.set(text, state)

    def set(self, text, state=""):
        """A long text ends in … when the chip is squeezed, with the whole of it in the tool tip."""
        if text != self._full:
            self._full = text or ""
            self.updateGeometry()
            self._elide()
        name = self.STATES.get(state, "chip")
        if self.objectName() != name:
            self.setObjectName(name)
            self.style().unpolish(self)
            self.style().polish(self)


    def text(self):
        return self._full

    def _room(self):
        m = self.contentsMargins()
        return self.width() - self.PAD - m.left() - m.right()

    def _elide(self):
        full = self._full
        if self.fontMetrics().horizontalAdvance(full) > self._room() and self.width() > 1:
            shown = self.fontMetrics().elidedText(full, Qt.TextElideMode.ElideRight, max(0, self._room()))
        else:
            shown = full
        QLabel.setText(self, shown)
        if shown != full:
            if self._tip is None:
                self._tip = self.toolTip()
            QLabel.setToolTip(self, full)
        elif self._tip is not None:
            QLabel.setToolTip(self, self._tip)
            self._tip = None

    def setToolTip(self, tip):
        self._tip = None
        QLabel.setToolTip(self, tip)

    def sizeHint(self):
        from PySide6.QtCore import QSize
        m = self.contentsMargins()
        return QSize(self.fontMetrics().horizontalAdvance(self._full) + self.PAD + m.left() + m.right() + 2,
                     super().sizeHint().height())

    def minimumSizeHint(self):
        from PySide6.QtCore import QSize
        return QSize(min(self.sizeHint().width(), 56), super().minimumSizeHint().height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._elide()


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


class WorkerInbox(QObject):
    """Only the UI thread touches Qt. A worker gets a plain Python queue writer.

    One begin() per job, with exactly one final message. The view owns the timer,
    so a result arriving after destruction can never call into a deleted QObject.
    """

    def __init__(self, parent, receive):
        super().__init__(parent)
        self._receive = receive
        self._messages = SimpleQueue()
        self._pending = 0
        self._closed = False
        self._timer = QTimer(self)
        self._timer.setInterval(24)
        self._timer.timeout.connect(self._drain)

    def close(self):
        self._closed = True
        self._timer.stop()
        self._receive = None
        self._messages = SimpleQueue()   # late sends only retain the detached queue

    def begin(self):
        if self._closed:
            return lambda *args, **kwargs: None
        self._pending += 1
        if not self._timer.isActive():
            self._timer.start()
        messages = self._messages

        def send(*args, final=True):
            messages.put((final, args))

        return send

    def _drain(self):
        for _ in range(32):
            if self._closed:
                break
            try:
                final, args = self._messages.get_nowait()
            except Empty:
                break
            if final:
                self._pending -= 1
                if not self._pending:
                    self._timer.stop()
            if args:
                self._receive(*args)


class BackgroundRead(QObject):
    """One read at a time. Navigation or a manual refresh invalidates an older result."""

    ready = Signal(object)

    def __init__(self, parent):
        super().__init__(parent)
        self.busy = self.discard = False
        self._inbox = WorkerInbox(self, self._done)

    def start(self, read):
        if self.busy:
            return
        self.busy, self.discard = True, False
        send = self._inbox.begin()

        def work():
            try:
                result = read()
            except Exception:
                result = None       # retain the current display and retry on the next tick
            send(result)

        QThreadPool.globalInstance().start(work)

    def _done(self, result):
        self.busy = False
        if not self.discard and result is not None:
            self.ready.emit(result)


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


class TabRow(QFrame):
    """A row of TabButtons that becomes two columns where their names don't fit side by side."""

    GAP = 4

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("tabRow")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.buttons = []

    def add(self, tab):
        tab.setParent(self)
        self.buttons.append(tab)
        self._place()

    def minimumSizeHint(self):
        widest = max((b.sizeHint().width() for b in self.buttons), default=0)
        return QSize(2 * widest + self.GAP, self.height())

    def sizeHint(self):
        return QSize(sum(b.sizeHint().width() + self.GAP for b in self.buttons), self.height())

    def _place(self):
        if not self.buttons:
            return
        wants = [b.sizeHint().width() for b in self.buttons]
        n = len(wants)
        spare = self.width() - sum(wants) - self.GAP * (n - 1)
        high = max(b.minimumHeight() for b in self.buttons)
        if spare >= 0:
            rows, x = 1, 0
            for i, (b, want) in enumerate(zip(self.buttons, wants)):
                wide = want + spare * (i + 1) // n - spare * i // n
                b.setGeometry(x, 0, wide, high)
                x += wide + self.GAP
        else:
            rows, wide = (n + 1) // 2, (self.width() - self.GAP) // 2
            for i, b in enumerate(self.buttons):
                b.setGeometry((i % 2) * (wide + self.GAP), (i // 2) * (high + self.GAP), wide, high)
        # One more pixel for the line under the tabs.
        self.setFixedHeight(rows * high + (rows - 1) * self.GAP + 1)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place()

    def event(self, event):
        # A tab's count changed, or the look did, so the names may need more or less room.
        if event.type() == QEvent.Type.LayoutRequest:
            self._place()
            self.updateGeometry()
        return super().event(event)


class Page(QWidget):
    """A page of the main window. refresh() runs once a second while the page is in view.

    set_shape(shape) is called whenever the window changes shape: "wide" (a landscape laptop), "narrow" (a portrait
    screen, or a window under NARROW pixels across) or "short" (landscape, but under SHORT pixels high). A page
    turns its side-by-side parts into a column there instead of squeezing them."""

    title = ""
    subtitle = ""
    shape = "wide"
    counters = None         # a Reflow of StatCards, made smaller on a short screen

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.counters is not None:
            # A short screen (800 x 480) keeps the counters to one row so what is under them has room.
            # So does a small square one (the HackberryPi's 720 x 720), where the rows of cards would leave the
            # map or radar under them a strip.
            square = is_square(event.size().width(), event.size().height())
            tight = event.size().height() < 520 or square
            # (0.2.56: a little less than before, since the folded side bar names its pages and takes 50-60 px
            # more: the counters still make one row on the 8" laptop's 960 x 600, the 800 x 480 and 720 x 720.)
            self.counters.set_min_width(72 if square else 84 if tight else 106)
            self.counters.set_compact(tight)

    def __init__(self, ctl, parent=None):
        super().__init__(parent)
        self.ctl = ctl

    def set_shape(self, shape):
        self.shape = shape

    @property
    def narrow(self):
        return self.shape == "narrow"

    def refresh(self):
        pass

    def shown(self):
        self.refresh()


NARROW = 640        # page width under which side-by-side parts always stack
SQUARE = 800        # page width under which a near-square page is laid out as portrait
SHORT = 500         # page height under which a landscape page keeps to the essentials


def is_square(width, height):
    """A small, near-square screen, such as the HackberryPi CM5's 720 x 720: too small to put things side by side,
    and too short to stack as much as a portrait screen does."""
    return width < SQUARE and height < SQUARE and height >= width * 0.85 and width >= height * 0.85


def shape_of(width, height):
    """The shape a page has to fill. A portrait screen is narrow: its side-by-side parts go under each other.
    A short landscape one (800 x 480) keeps them side by side, since stacking would leave each a sliver. A small
    square one (the HackberryPi's 720 x 720) is laid out as portrait: side by side, a map beside a panel would be
    too thin to read."""
    if width < NARROW or (height > width and width < 1000) or (width < SQUARE and height >= width * 0.85):
        return "narrow"
    if height < SHORT:
        return "short"
    return "wide"


def stack(layout, vertical):
    """Turn a QBoxLayout between a row and a column."""
    from PySide6.QtWidgets import QBoxLayout
    layout.setDirection(QBoxLayout.Direction.TopToBottom if vertical else QBoxLayout.Direction.LeftToRight)


def side_by_side(layout, panel, shape, width, height):
    """A page of a fixed-width panel beside a map: on a narrow screen the map goes on top and the panel under it,
    as wide as the page and at most `height` high."""
    from PySide6.QtWidgets import QBoxLayout
    narrow = shape == "narrow"
    layout.setDirection(QBoxLayout.Direction.BottomToTop if narrow else QBoxLayout.Direction.LeftToRight)
    if narrow:
        panel.setMinimumWidth(0)
        panel.setMaximumWidth(16777215)
        panel.setMaximumHeight(height)
    else:
        panel.setFixedWidth(width)
        panel.setMaximumHeight(16777215)


def ease(root, narrow, cap=150):
    """Lets drop-down lists and text boxes under `root` shrink to `cap` pixels on a narrow screen, and gives them
    their own minimum width back on a wide one."""
    from PySide6.QtWidgets import QComboBox, QLineEdit
    for w in root.findChildren(QComboBox) + root.findChildren(QLineEdit):
        wide = w.property("wideMin")
        if wide is None:
            wide = w.minimumWidth()
            w.setProperty("wideMin", wide)
        w.setMinimumWidth(min(wide, cap) if narrow else wide)


class Regrid:
    """A settings grid laid out as name | help | control on a laptop, and as name and control on one line with
    the help under them, across the whole card, on a narrow screen. Lines that span the grid stay whole."""

    def __init__(self, grid):
        self.grid = grid
        self.narrow = False
        self.places = []
        for i in range(grid.count()):
            row, col, rows, cols = grid.getItemPosition(i)
            self.places.append((grid.itemAt(i), row, col, rows, cols))
        self.stretch = [grid.columnStretch(c) for c in range(grid.columnCount())]

    def set_narrow(self, narrow):
        if narrow == self.narrow:
            return
        self.narrow = narrow
        g = self.grid
        while g.count():
            g.takeAt(0)
        named = {row for _item, row, col, _rows, _cols in self.places if col == 0 and _cols < 3}
        for item, row, col, rows, cols in self.places:
            if not narrow:
                g.addItem(item, row, col, rows, cols)
                if col == 0 and cols < 3 and isinstance(item.widget(), QLabel):
                    item.widget().setWordWrap(False)
            elif col == 0 and cols >= 3:
                g.addItem(item, row * 2, 0, rows, 2)
            elif col == 0:
                g.addItem(item, row * 2, 0, rows, 1)
                if isinstance(item.widget(), QLabel):
                    item.widget().setWordWrap(True)     # a long name takes two lines rather than room
            elif col == 1 and cols == 1:
                g.addItem(item, row * 2 + 1, 0, rows, 2)
            elif col == 1:      # a control as wide as help and control: under its name, or alone on its line
                g.addItem(item, row * 2 + (1 if row in named else 0), 0, rows, 2)
            else:
                g.addItem(item, row * 2, 1, rows, 1)
        for c in range(max(3, len(self.stretch))):
            g.setColumnStretch(c, (1 if c == 0 else 0) if narrow else (self.stretch[c] if c < len(self.stretch)
                                                                         else 0))
        g.invalidate()


class Reflow(QWidget):
    """Cards in as many columns as fit, in even rows that always fill the width: six counters sit in one row on
    a laptop and in two rows of three on a portrait screen. An item can count as wider (span) than the rest.
    Never scrolls sideways."""

    def __init__(self, min_width=118, spacing=8, max_columns=None, parent=None):
        super().__init__(parent)
        from PySide6.QtWidgets import QSizePolicy
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(0, 0, 0, 0)
        self.box.setSpacing(spacing)
        self.spacing = spacing
        self.min_width, self.max_columns = min_width, max_columns
        self.items = []         # (widget, span)
        self.titles = []        # the card names, which shrink together
        self.rows = []
        self.columns = 0
        self.setMinimumWidth(min_width)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)

    def add(self, widget, span=1):
        self.items.append((widget, span))
        self.columns = 0
        title = getattr(widget, "title", None)
        if isinstance(title, ElideLabel) and title._shrink:
            title.join(self.titles)
        self._place(self.width() if self.width() > 100 else 4000)

    def widgets(self):
        return [w for w, _ in self.items]

    def set_compact(self, on):
        """Short screens: the cards keep their names and numbers and drop the small print under them."""
        for card in self.widgets():
            for part in ("sub", "spark"):
                w = getattr(card, part, None)
                if w is not None:
                    w.setVisible(not on)

    def set_min_width(self, width):
        if width != self.min_width:
            self.min_width = width
            self.setMinimumWidth(width)
            self.columns = 0
            self._place(self.width())

    def fits(self, width):
        """How many columns fit in this width, evened out so the last row is not left with one card."""
        units = sum(span for _, span in self.items) or 1
        cols = max(1, (width + self.spacing) // (self.min_width + self.spacing))
        if self.max_columns:
            cols = min(cols, self.max_columns)
        cols = min(cols, units)
        rows = -(-units // cols)
        return max(1, -(-units // rows))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place(event.size().width())

    def _place(self, width):
        cols = self.fits(width)
        if cols == self.columns:
            return
        self.columns = cols
        for row in self.rows:
            while row.count():
                row.takeAt(0)
            self.box.removeItem(row)
            row.deleteLater()
        self.rows = []
        row, used = None, cols
        for w, span in self.items:
            span = min(span, cols)
            if used + span > cols:
                row, used = QHBoxLayout(), 0
                row.setSpacing(self.spacing)
                self.box.addLayout(row)
                self.rows.append(row)
            row.addWidget(w, span)
            used += span
        self.box.invalidate()
        self.updateGeometry()


@contextlib.contextmanager
def filling(table):
    """Hold a table's columns still while it is refilled cell by cell.

    Every column sizes itself to what is in it. On a table that is on screen, each cell put in made the header
    measure every row of every such column again, so a refill cost rows x rows: 80 aircraft took a second, a hundred
    sensors three. Held, the columns are measured once, when the fill is over: the same widths, the same columns."""
    header = table.horizontalHeader()
    modes = [header.sectionResizeMode(c) for c in range(header.count())]
    for c in range(len(modes)):
        header.setSectionResizeMode(c, QHeaderView.ResizeMode.Fixed)
    try:
        yield table
    finally:
        for c, mode in enumerate(modes):
            header.setSectionResizeMode(c, mode)
        fitter = getattr(table, "_fitter", None)
        if fitter is not None:
            fitter.after_fill()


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


class EmptyHint(QLabel):
    """Says in the middle of an empty list or table what goes there and how to fill it, and steps aside as soon as
    the first row arrives. `text` is a string, or a function that returns one (asked each time the list empties)."""

    def __init__(self, view, text):
        super().__init__(view.viewport())
        self.view, self.source = view, text
        self.setObjectName("muted")
        self.setWordWrap(True)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setFont(theme.ui_font(9.5))
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        model = view.model()
        for signal in (model.rowsInserted, model.rowsRemoved, model.modelReset, model.layoutChanged):
            signal.connect(self.check)
        view.viewport().installEventFilter(self)
        self.check()

    def eventFilter(self, watched, event):
        if event.type() == event.Type.Resize:
            self._place()
        return False

    def _place(self):
        vp = self.view.viewport()
        self.setGeometry(16, 8, max(40, vp.width() - 32), max(24, vp.height() - 16))

    def check(self, *_args):
        empty = self.view.model().rowCount() == 0
        if empty:
            text = self.source() if callable(self.source) else self.source
            if text != self.text():
                self.setText(text)
            self._place()
        self.setVisible(empty and bool(self.text()))
