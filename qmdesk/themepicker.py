"""Settings > Appearance: a card for each theme, each with a small picture of the app drawn in that theme's colours,
so a theme can be judged before it is put on. Choosing one keeps it in desktop.json and reopens the app in it."""

import os

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from . import theme
from .widgets import button, card, label

TILE_MIN = 160          # a theme card is never narrower than this; the grid holds as many per row as fit


class Preview(QWidget):
    """The app in miniature: side bar, top bar, counters, a map with a drive on it and a button, in one theme."""

    def __init__(self, key, parent=None):
        super().__init__(parent)
        self.t = theme.palette(key)
        self.setMinimumHeight(96)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(104)

    def paintEvent(self, event):
        t = self.t
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        frame = QRectF(0.5, 0.5, w - 1, h - 1)
        clip = QPainterPath()
        clip.addRoundedRect(frame, 8, 8)
        p.setClipPath(clip)
        p.fillRect(frame, QColor(t["BG"]))

        def box(rect, fill, line=None, radius=3):
            p.setPen(QPen(QColor(line), 1) if line else Qt.PenStyle.NoPen)
            p.setBrush(QColor(fill))
            p.drawRoundedRect(rect, radius, radius)

        # Side bar with the pages, one of them chosen.
        side = w * 0.2
        box(QRectF(0, 0, side, h), t["PANEL"], radius=0)
        p.setPen(QPen(QColor(t["LINE"]), 1))
        p.drawLine(QPointF(side, 0), QPointF(side, h))
        box(QRectF(6, 7, 9, 9), t["GOLD"], radius=4.5)
        for i in range(6):
            y = 24 + i * 12
            if i == 0:
                box(QRectF(4, y - 3, side - 8, 10), t["ACCENT_TINT"], radius=3)
            box(QRectF(8, y, (side - 18) * (0.9 if i % 2 else 0.65), 4), t["GOLD"] if i == 0 else t["MUTED"],
                radius=2)
        # Top bar: the page title and two status chips.
        top = 16
        box(QRectF(side, 0, w - side, top), t["PANEL"], radius=0)
        p.setPen(QPen(QColor(t["LINE"]), 1))
        p.drawLine(QPointF(side, top), QPointF(w, top))
        box(QRectF(side + 7, 6, 28, 4), t["TEXT"], radius=2)
        box(QRectF(w - 52, 4, 22, 8), t["OK_BG"], t["OK_LINE"], radius=4)
        box(QRectF(w - 27, 4, 20, 8), t["RAISED"], t["LINE"], radius=4)
        # Three counters: the Wi-Fi total and two bands.
        x0, gap = side + 7, 5
        cw = (w - x0 - 7 - 2 * gap) / 3
        for i, colour in enumerate((t["TOTAL"], t["BAND_24"], t["BAND_5"])):
            r = QRectF(x0 + i * (cw + gap), top + 6, cw, 22)
            box(r, t["PANEL"], t["LINE"], radius=4)
            box(QRectF(r.x() + 5, r.y() + 5, cw * 0.35, 3), t["MUTED"], radius=1.5)
            box(QRectF(r.x() + 5, r.y() + 11, cw * 0.55, 6), colour, radius=2)
        # A map with water, streets, a drive coloured by band and you on it.
        m = QRectF(x0, top + 34, w - x0 - 7, h - top - 41)
        box(m, t["MAP"]["land"], t["LINE"], radius=4)
        p.save()
        p.setClipRect(m.adjusted(1, 1, -1, -1))
        water = QPainterPath()
        water.addEllipse(QPointF(m.right() - 10, m.top() + 4), m.width() * 0.22, m.height() * 0.55)
        p.fillPath(water, QColor(t["MAP"]["water"]))
        p.fillRect(QRectF(m.left() + 8, m.top() + 6, 18, 10), QColor(t["MAP"]["green"]))
        for colour, width, pts in ((t["MAP"]["minor"], 1.2, ((0.0, 0.7), (1.0, 0.62))),
                                   (t["MAP"]["minor"], 1.2, ((0.42, 0.0), (0.46, 1.0))),
                                   (t["MAP"]["major"], 2.0, ((0.0, 0.3), (0.62, 0.42), (1.0, 0.95)))):
            path = QPainterPath(QPointF(m.left() + pts[0][0] * m.width(), m.top() + pts[0][1] * m.height()))
            for fx, fy in pts[1:]:
                path.lineTo(m.left() + fx * m.width(), m.top() + fy * m.height())
            p.setPen(QPen(QColor(colour), width))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)
        trail = ((0.06, 0.82), (0.2, 0.74), (0.34, 0.68), (0.46, 0.58), (0.5, 0.42), (0.56, 0.3))
        colours = (t["BAND_24"], t["BAND_24"], t["BAND_5"], t["BAND_6"], t["BAND_5"], t["BAND_24"])
        for (fx, fy), colour in zip(trail, colours):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.qcolor(colour, 210))
            p.drawEllipse(QPointF(m.left() + fx * m.width(), m.top() + fy * m.height()), 2.6, 2.6)
        here = QPointF(m.left() + 0.56 * m.width(), m.top() + 0.3 * m.height())
        p.setBrush(theme.qcolor(t["GOLD"], 60))
        p.drawEllipse(here, 7, 7)
        p.setPen(QPen(QColor(t["MARK_EDGE"]), 1.2))
        p.setBrush(QColor(t["GOLD"]))
        p.drawEllipse(here, 3.4, 3.4)
        # A primary button and an alert pill over the map.
        box(QRectF(m.right() - 34, m.bottom() - 13, 30, 10), t["GOLD"], radius=5)
        box(QRectF(m.right() - 29, m.bottom() - 9, 20, 2.5), t["ON_ACCENT"], radius=1)
        box(QRectF(m.left() + 4, m.bottom() - 13, 26, 10), t["BAD_BG"], t["BAD_LINE"], radius=5)
        box(QRectF(m.left() + 9, m.bottom() - 9, 16, 2.5), t["RED"], radius=1)
        p.restore()
        p.setClipping(False)
        p.setPen(QPen(QColor(t["LINE"]), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(frame, 8, 8)
        p.end()


class ThemeTile(QFrame):
    """One theme: its picture, its name and a line about it. Clicking chooses it."""

    chosen = Signal(str)

    def __init__(self, key, name, about, parent=None):
        super().__init__(parent)
        self.key = key
        self.setObjectName("themeCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        # Small enough never to hold the page open sideways; the grid keeps tiles near TILE_MIN by column count.
        self.setMinimumWidth(110)
        self.setToolTip("Use the %s theme" % name)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 9)
        lay.setSpacing(6)
        lay.addWidget(Preview(key))
        row = QHBoxLayout()
        row.setSpacing(6)
        self.name = label(name, None, 10.5, QFont.Weight.DemiBold)
        row.addWidget(self.name)
        row.addStretch(1)
        self.tag = label("", "muted", 8.5, QFont.Weight.DemiBold)
        row.addWidget(self.tag)
        lay.addLayout(row)
        self.about = label(about, "help", 8.5, wrap=True)
        lay.addWidget(self.about)

    def set_state(self, picked, active):
        self.setProperty("chosen", "true" if picked else "false")
        self.tag.setText("✓ In use" if active else ("Chosen" if picked else ""))
        self.tag.setStyleSheet("color: %s;" % (theme.GOLD if picked or active else theme.MUTED))
        self.style().unpolish(self)
        self.style().polish(self)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.chosen.emit(self.key)
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.chosen.emit(self.key)
            return
        super().keyPressEvent(event)


class AppearanceCard(QFrame):
    """Settings > Appearance. The theme in use is the one the app was opened with (theme.NAME); a different one
    chosen here is saved straight away and comes on when the app reopens, which it offers to do at once."""

    def __init__(self, ctl, parent=None):
        super().__init__(parent)
        self.ctl = ctl
        self.setObjectName("card")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)
        lay.addWidget(label("APPEARANCE", "section", 9.5))
        lay.addWidget(label("Choose how Quartermaster looks. Every page, map and chart follows the theme.", "help",
                            9, wrap=True))
        self.grid_holder = QWidget()
        self.grid = QGridLayout(self.grid_holder)
        self.grid.setContentsMargins(0, 2, 0, 2)
        self.grid.setSpacing(10)
        self.tiles = []
        for key, name, about in theme.names():
            tile = ThemeTile(key, name, about)
            tile.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            tile.chosen.connect(self.choose)
            self.tiles.append(tile)
        self.cols = 0
        lay.addWidget(self.grid_holder)
        # Shown once a theme other than the one in use is chosen.
        self.apply_box, al = card(QHBoxLayout, margins=(12, 9, 12, 9), spacing=10)
        self.apply_box.setObjectName("applyBar")
        self.apply_text = label("", None, 9.5, wrap=True)
        al.addWidget(self.apply_text, 1)
        self.b_keep = button("Keep %s" % theme.THEMES[theme.NAME]["name"], None, lambda: self.choose(theme.NAME))
        al.addWidget(self.b_keep)
        self.b_apply = button("Reopen now", "primary", self.reopen)
        al.addWidget(self.b_apply)
        lay.addWidget(self.apply_box)
        self.picked = ctl.prefs.get("theme", theme.DEFAULT)
        if self.picked not in theme.THEMES or os.environ.get("QMDESK_THEME"):
            self.picked = theme.NAME
        self._place()
        self.refresh()

    def _place(self):
        n = len(self.tiles)
        fit = max(1, min(n, (self.width() - 2) // (TILE_MIN + 10) if self.width() > 0 else 4))
        rows = -(-n // fit)
        cols = -(-n // rows)          # rows as even as they can be: 4 + 3, never 5 + 2
        if cols == self.cols:
            return
        self.cols = cols
        for tile in self.tiles:
            self.grid.removeWidget(tile)
        for i, tile in enumerate(self.tiles):
            self.grid.addWidget(tile, i // cols, i % cols)
        for c in range(len(self.tiles)):
            self.grid.setColumnStretch(c, 1 if c < cols else 0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place()

    def choose(self, key):
        if key not in theme.THEMES:
            return
        self.picked = key
        self.ctl.prefs.set("theme", key)
        self.refresh()

    def refresh(self):
        for tile in self.tiles:
            tile.set_state(tile.key == self.picked, tile.key == theme.NAME)
        pending = self.picked != theme.NAME
        self.apply_box.setVisible(pending)
        if not pending:
            return
        name = theme.THEMES[self.picked]["name"]
        busy = bool(getattr(self.ctl, "wardriving", False) or getattr(self.ctl, "recon_running", False))
        if busy:
            self.apply_text.setText("%s is saved. A scan is running: it comes on the next time you open "
                                    "Quartermaster, or now if you stop the scan and reopen (its log is saved)." % name)
            self.b_apply.setText("Stop scan and reopen")
        else:
            self.apply_text.setText("%s is saved. Quartermaster reopens in it, back on this page, in about two "
                                    "seconds." % name)
            self.b_apply.setText("Reopen now")

    def reopen(self):
        window = self.window()
        if hasattr(window, "reopen"):
            window.reopen()
