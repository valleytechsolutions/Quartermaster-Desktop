"""The boot animation: a radar sweep that locks on to the three marks one by one, then the name.

Made for the desktop app only. The CardputerZero and the Pi keep their sailing ship."""

import math
from pathlib import Path

from PySide6.QtCore import QElapsedTimer, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QConicalGradient, QFont, QPainter, QPen, QPixmap, QRadialGradient
from PySide6.QtWidgets import QWidget

from . import __version__, theme

ASSETS = Path(__file__).resolve().parent / "assets"
SECONDS = 3.6
# When the sweep reaches each mark, as a share of the animation, and where it sits on the scope (degrees).
MARKS = (("bwm-logo.png", 0.18, 215), ("icon.png", 0.34, 0), ("vts-logo.png", 0.50, 145))


def ease_out(t):
    t = max(0.0, min(1.0, t))
    return 1 - (1 - t) ** 3


class BootScreen(QWidget):
    """Covers its parent window, plays once and emits finished. A click or a key skips it."""

    finished = Signal()

    def __init__(self, parent=None, seconds=SECONDS):
        super().__init__(parent)
        self.seconds = seconds
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.marks = []
        for name, at, angle in MARKS:
            pix = QPixmap(str(ASSETS / name))
            self.marks.append((pix, at, angle))
        self.clock = QElapsedTimer()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._step)
        self.done = False

    def start(self):
        if self.parentWidget() is not None:
            self.setGeometry(self.parentWidget().rect())
        self.raise_()
        self.show()
        self.setFocus()
        self.clock.start()
        self.timer.start(16)

    def progress(self):
        return min(1.0, self.clock.elapsed() / 1000.0 / self.seconds) if self.clock.isValid() else 0.0

    def _step(self):
        if self.progress() >= 1.0:
            self.skip()
        self.update()

    def skip(self):
        if self.done:
            return
        self.done = True
        self.timer.stop()
        self.hide()
        self.finished.emit()
        self.deleteLater()

    def mousePressEvent(self, event):
        self.skip()

    def keyPressEvent(self, event):
        self.skip()

    def resizeEvent(self, event):
        super().resizeEvent(event)

    def paintEvent(self, event):
        self.render_frame(QPainter(self), self.progress())

    def render_frame(self, p, t):
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), QColor(theme.BG))
        center = QPointF(w / 2, h * 0.43)
        radius = min(w, h) * 0.30
        fade_out = 1.0 - ease_out((t - 0.9) / 0.1) if t > 0.9 else 1.0
        p.setOpacity(fade_out)

        # The scope: rings and cross hairs grow in.
        grow = ease_out(t / 0.15)
        p.setPen(QPen(theme.qcolor(theme.GOLD, 40), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        for k in (0.33, 0.66, 1.0):
            p.drawEllipse(center, radius * k * grow, radius * k * grow)
        p.drawLine(QPointF(center.x() - radius * grow, center.y()), QPointF(center.x() + radius * grow, center.y()))
        p.drawLine(QPointF(center.x(), center.y() - radius * grow), QPointF(center.x(), center.y() + radius * grow))

        # The sweep: a gold beam with a fading tail, turning clockwise.
        sweep = (t * 540.0 - 90.0) % 360.0
        if t < 0.72:
            cone = QConicalGradient(center, -sweep)
            cone.setColorAt(0.0, theme.qcolor(theme.GOLD, 150))
            cone.setColorAt(0.12, theme.qcolor(theme.GOLD, 0))
            cone.setColorAt(1.0, theme.qcolor(theme.GOLD, 0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(cone)
            p.drawEllipse(center, radius * grow, radius * grow)

        # The marks, each locked on when the sweep gets to it, then gathered into a row.
        size = radius * 0.46
        gather = ease_out((t - 0.62) / 0.18)
        row_y = center.y()
        for i, (pix, at, angle) in enumerate(self.marks):
            if t < at or pix.isNull():
                continue
            lock = ease_out((t - at) / 0.12)
            a = math.radians(angle - 90)
            on_scope = QPointF(center.x() + math.cos(a) * radius * 0.62, center.y() + math.sin(a) * radius * 0.62)
            in_row = QPointF(center.x() + (i - 1) * size * 1.35, row_y)
            pos = on_scope + (in_row - on_scope) * gather
            ping = 1.0 - lock
            if ping > 0:
                p.setPen(QPen(theme.qcolor(theme.GOLD, int(200 * ping)), 2))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(pos, size * (0.6 + lock * 0.6), size * (0.6 + lock * 0.6))
            glow = QRadialGradient(pos, size * 0.8)
            glow.setColorAt(0, theme.qcolor(theme.GOLD, int(40 * lock)))
            glow.setColorAt(1, theme.qcolor(theme.GOLD, 0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(glow)
            p.drawEllipse(pos, size * 0.8, size * 0.8)
            scaled = pix.scaled(int(size * (0.7 + 0.3 * lock)), int(size * (0.7 + 0.3 * lock)),
                                Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            p.setOpacity(fade_out * lock)
            p.drawPixmap(QPointF(pos.x() - scaled.width() / 2, pos.y() - scaled.height() / 2), scaled)
            p.setOpacity(fade_out)

        # The name types itself out under the scope.
        if t > 0.55:
            title = "QUARTERMASTER"
            shown = title[:max(0, min(len(title), int((t - 0.55) / 0.2 * len(title))))]
            font = theme.ui_font(max(18, int(radius * 0.16)), QFont.Weight.Bold)
            font.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 135)
            p.setFont(font)
            p.setPen(QColor(theme.TEXT))
            box = QRectF(0, center.y() + radius + 18, w, radius * 0.3)
            p.drawText(box, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, shown)
            sub = ease_out((t - 0.72) / 0.15)
            if sub > 0:
                p.setOpacity(fade_out * sub)
                font = theme.ui_font(max(10, int(radius * 0.06)), QFont.Weight.DemiBold)
                font.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 160)
                p.setFont(font)
                p.setPen(QColor(theme.GOLD))
                box = QRectF(0, center.y() + radius + 26 + radius * 0.24, w, radius * 0.2)
                p.drawText(box, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                           "DESKTOP  ·  WARDRIVE  ·  RECON  ·  SKY")
                p.setFont(theme.ui_font(9))
                p.setPen(QColor(theme.FAINT))
                p.drawText(QRectF(0, h - 40, w, 24), Qt.AlignmentFlag.AlignHCenter,
                           "v%s  ·  Valleytech Solutions" % __version__)
        p.end()
