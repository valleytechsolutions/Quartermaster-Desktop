"""The pictures of the Waterfall tab: the live spectrum with the waterfall under it (Scope), the dial of digits that
tunes it (Dial) and the signal meter (Meter)."""

from collections import deque
import math
import time

import numpy as np
from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (QColor, QEventPoint, QFontMetricsF, QImage, QInputDevice, QLinearGradient, QPainter, QPen,
                           QPolygonF)
from PySide6.QtWidgets import QSizePolicy, QWidget

from . import dsp, theme, touch
from .spectrumpage import mhz_label, nice_step

HISTORY = 700               # spectra kept: as many as the tallest waterfall shows
LOWEST, STEP = -150.0, 0.6  # a level is kept as one byte: this many dB, and this much for each step
EMPTY = 0                   # the byte for "nothing was received here"
SIDE = 36                   # room for the dB numbers
SCALE, BAND = 20, 13        # the frequency scale and the band names between the two pictures
GRAB, TOUCH_GRAB = 7, 18    # how near an edge of the channel counts as on it

# Colours from the weakest to the strongest. None: worked out from the theme that is on.
PALETTES = {
    "theme": ("Theme", None),
    "classic": ("Classic", ((0, "#000020"), (0.2, "#000091"), (0.4, "#0050f0"), (0.55, "#1ec8ff"), (0.68, "#ffff00"),
                            (0.84, "#fe6d16"), (0.94, "#c60000"), (1, "#7a0000"))),
    "inferno": ("Inferno", ((0, "#000004"), (0.25, "#420a68"), (0.5, "#932667"), (0.7, "#dd513a"), (0.87, "#fca50a"),
                            (1, "#fcffa4"))),
    "viridis": ("Viridis", ((0, "#440154"), (0.25, "#3b528b"), (0.5, "#21918c"), (0.75, "#5ec962"), (1, "#fde725"))),
    "ice": ("Ice", ((0, "#02040c"), (0.35, "#0b3b75"), (0.65, "#2fa4e0"), (0.85, "#b5ecff"), (1, "#ffffff"))),
    "green": ("Phosphor", ((0, "#000800"), (0.45, "#035c12"), (0.75, "#28d24a"), (1, "#e6ffe0"))),
    "gray": ("Grey", ((0, "#000000"), (1, "#ffffff"))),
}


def color_stops(key):
    stops = PALETTES.get(key, PALETTES["theme"])[1]
    return stops or ((0.0, theme.PANEL), (0.2, theme.mix(theme.BLUE, theme.PANEL, 0.35)), (0.42, theme.BLUE),
                     (0.6, theme.CYAN), (0.74, theme.GREEN), (0.88, theme.YELLOW), (1.0, theme.RED))


def color_table(key, low, high):
    """256 colours for the 256 levels a byte can be, between low and high dB."""
    stops = color_stops(key)
    out = []
    for i in range(256):
        t = max(0.0, min(1.0, (LOWEST + i * STEP - low) / max(1.0, high - low)))
        if i == EMPTY:
            out.append(QColor(theme.BG).rgb())
            continue
        for (t0, c0), (t1, c1) in zip(stops[:-1], stops[1:]):
            if t <= t1:
                out.append(QColor(theme.mix(c1, c0, (t - t0) / (t1 - t0))).rgb())
                break
    return out


def to_bytes(row):
    return np.clip((row - LOWEST) / STEP, 1, 255).astype(np.uint8)


def hz_text(hz):
    """"101.100 MHz", with as many decimals as it needs."""
    mhz = "%.6f" % (hz / 1e6)
    return mhz[:-3] + mhz[-3:].rstrip("0") + " MHz"


class Scope(QWidget):
    """Spectrum over waterfall, one frequency scale between them.

    Click or drag: the channel goes there. Drag its edge: wider or narrower. Drag the scale: move along the band.
    The wheel tunes by one step; with Ctrl, or over the scale, it zooms. Two fingers pinch and move."""

    tuned = Signal(object)          # Hz: listen there (as object: more than a 32-bit number holds)
    widened = Signal(int)           # Hz: this wide
    moved = Signal(object)          # Hz: move the receiver, its middle there
    zoomed = Signal()
    stepped = Signal(int)           # steps up or down, from the wheel or the keys

    def __init__(self, parent=None):
        super().__init__(parent)
        self.center, self.rate = 0, 0           # what the receiver sees
        self.low, self.high = 0.0, 0.0          # what is shown of it
        self.vfo, self.mode, self.width_hz, self.snap = 0, "fm", 12_500, 12_500
        self.db = [-100.0, -30.0]
        self.auto = True
        self.palette_key = "theme"
        self.smooth = 0.5                       # how much of the last spectrum stays in the line
        self.show_peaks = True
        self.show_bands = True
        self.show_marks = True
        self.bands_in = self.marks_in = None    # what to ask for the bands and bookmarks between two frequencies
        self.line = self.peaks = None
        self.floor = -100.0
        self.hint = ""
        self.fixed = False                      # a recording: the receiver cannot be moved
        self.rows = deque(maxlen=HISTORY)       # (when, centre, rate, bytes), the newest last
        self._cells = None                      # the waterfall's pixels, a ring of rows
        self._head = 0
        self._key = None                        # what the pixels were drawn for
        self._colors = self._colors_for = None
        self._drag = None
        self._hover = None
        self._fingers = None
        self._mark_rects = []
        self._auto_at = 0.0
        self.setMinimumSize(200, 170)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_AcceptTouchEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setAccessibleName("Spectrum and waterfall")

    # Where things are
    def areas(self):
        """(spectrum, scale, bands, waterfall)"""
        w, h = max(20.0, self.width() - SIDE - 1.0), float(self.height())
        band = BAND if self.show_bands else 0
        top = max(80.0, min(260.0, round((h - SCALE - band) * 0.4)))
        chart = QRectF(SIDE, 6, w, top - 6)
        scale = QRectF(SIDE, top, w, SCALE)
        bands = QRectF(SIDE, scale.bottom(), w, band)
        return chart, scale, bands, QRectF(SIDE, bands.bottom(), w, max(10.0, h - bands.bottom()))

    def x_of(self, hz):
        return SIDE + (self.width() - SIDE - 1.0) * (hz - self.low) / max(1.0, self.high - self.low)

    def hz_at(self, x):
        return self.low + (self.high - self.low) * (x - SIDE) / max(1.0, self.width() - SIDE - 1.0)

    @property
    def zoom(self):
        return self.rate / max(1.0, self.high - self.low) if self.rate else 1.0

    # What is received
    def set_band(self, center, rate):
        """The receiver is here now. The view moves along with it, and keeps its zoom."""
        if (center, rate) == (self.center, self.rate):
            return
        if rate != self.rate or not self.rate:
            self.low, self.high = center - rate / 2.0, center + rate / 2.0
        else:
            self.low += center - self.center
            self.high += center - self.center
        self.center, self.rate = center, rate
        self.line = self.peaks = None
        self._inside()
        self.update()

    def add(self, rows):
        """New spectra: [(centre, rate, dB)]."""
        now = time.monotonic()
        for center, rate, row in rows:
            self.set_band(center, rate)
            self.rows.append((now, center, rate, to_bytes(row)))
            if self.line is None or len(self.line) != len(row):
                self.line, self.peaks = row, row.copy()
            else:
                self.line = self.smooth * self.line + (1.0 - self.smooth) * row
                self.peaks = np.maximum(self.peaks, self.line)
            self._push(self.rows[-1])
        if rows:
            self.floor = dsp.floor_of(self.line)
            if self.auto and now - self._auto_at > 0.5:
                self._auto_at = now
                self.fit_levels()
            self.update()

    def clear(self):
        self.rows.clear()
        self.line = self.peaks = self._cells = self._key = None
        self.center = self.rate = 0
        self.update()

    def reset_peaks(self):
        self.peaks = None if self.line is None else self.line.copy()
        self.update()

    def fit_levels(self):
        """The scale and the colours, set to what is on the air: noise at the bottom, the strongest near the top."""
        if self.line is None:
            return
        want = (self.floor - 7.0, max(self.floor + 32.0, float(self.line.max()) + 6.0))
        low, high = self.db
        # Steady while it still fits: a scale that moves all the time cannot be read.
        if abs(want[0] - low) > 5.0:
            low = want[0]
        if want[1] > high or want[1] < high - 14.0:
            high = want[1]
        if [low, high] != self.db:
            self.db = [low, high]

    # The view
    def _inside(self):
        if not self.rate:
            return
        span = max(min(self.high - self.low, float(self.rate)), self.rate / 400.0, 2_000.0)
        middle = (self.low + self.high) / 2.0
        first, last = self.center - self.rate / 2.0, self.center + self.rate / 2.0
        low = max(first, min(last - span, middle - span / 2.0))
        self.low, self.high = low, low + span

    def set_zoom(self, zoom, about=None):
        """Show 1/zoom of the band; `about` (Hz) stays where it is on the screen."""
        if not self.rate:
            return
        about = self.vfo if about is None and self.low <= self.vfo <= self.high else about
        about = (self.low + self.high) / 2.0 if about is None else about
        share = (about - self.low) / (self.high - self.low)
        span = self.rate / max(1.0, zoom)
        self.low = about - share * span
        self.high = self.low + span
        self._inside()
        self.zoomed.emit()
        self.update()

    def pan(self, hz):
        """Look hz further up. At the end of what the receiver sees, the receiver itself moves."""
        if not self.rate:
            return
        before = self.low
        self.low += hz
        self.high += hz
        self._inside()
        left = hz - (self.low - before)
        if abs(left) >= 1.0 and not self.fixed:
            self.moved.emit(int(round(self.center + left)))
        self.update()

    # The waterfall's pixels
    def _size(self):
        fall = self.areas()[3]
        return int(max(16, round(fall.width() * self.devicePixelRatioF()))), int(max(4, fall.height()))

    def _line_of(self, row, width):
        _when, center, rate, levels = row
        spacing = rate / float(len(levels))
        first = center - rate / 2.0
        low, high = (self.low - first) / spacing, (self.high - first) / spacing
        if high <= 0 or low >= len(levels):
            return np.zeros(width, dtype=np.uint8)
        return np.maximum(dsp.shrink(levels, low, high, width), EMPTY).astype(np.uint8)

    def _fresh_key(self):
        return self._size() + (round(self.low, 1), round(self.high, 1))

    def _push(self, row):
        """One more line, without drawing the others again."""
        if self._cells is None or self._key != self._fresh_key():
            return                              # drawn whole when it is painted
        self._head = (self._head - 1) % self._cells.shape[0]
        self._cells[self._head] = self._line_of(row, self._cells.shape[1])

    def _fill(self):
        """Every line again, after a zoom or a move: older ones slide along with the scale."""
        key = self._fresh_key()
        if self._cells is not None and self._key == key:
            return
        width, height = key[0], key[1]
        cells = np.zeros((height, width), dtype=np.uint8)
        for i, row in enumerate(reversed(self.rows)):
            if i >= height:
                break
            cells[i] = self._line_of(row, width)
        self._cells, self._head, self._key = cells, 0, key

    # Drawing
    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(theme.BG))
        chart, scale, bands, fall = self.areas()
        p.fillRect(chart, QColor(theme.PANEL))
        if not self.rate or not self.rows:
            p.fillRect(fall, QColor(theme.PANEL))
            p.setPen(QColor(theme.MUTED))
            p.setFont(theme.ui_font(10))
            p.drawText(QRectF(SIDE + 12, 0, self.width() - SIDE - 24, self.height()),
                       int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap), self.hint)
            p.end()
            return
        self._paint_fall(p, fall)
        self._paint_grid(p, chart, scale)
        if bands.height():
            self._paint_bands(p, bands)
        self._paint_line(p, chart)
        self._paint_channel(p, chart, fall)
        self._mark_rects = []
        if self.show_marks and self.marks_in is not None:
            self._paint_marks(p, chart)
        self._paint_hover(p, chart, fall)
        p.end()

    def _paint_fall(self, p, area):
        self._fill()
        wanted = (self.palette_key, round(self.db[0]), round(self.db[1]), theme.PANEL)
        if self._colors_for != wanted:
            # The noise sits a few dB above the bottom of the scale: in the waterfall it is still the quietest colour.
            self._colors = color_table(self.palette_key, self.db[0] + 6.0, self.db[1])
            self._colors_for = wanted
        cells, head = self._cells, self._head
        rows, width = cells.shape
        top = area.top()
        for first, last in ((head, rows), (0, head)):
            if last <= first:
                continue
            part = cells[first:last]
            image = QImage(part.data, width, last - first, width, QImage.Format.Format_Indexed8)
            image.setColorTable(self._colors)
            p.drawImage(QRectF(area.left(), top, area.width(), last - first), image)
            top += last - first
        # How long ago, down the side.
        p.setFont(theme.ui_font(7))
        p.setPen(QColor(theme.FAINT))
        now, said = self.rows[-1][0], 0
        every = 5 if area.height() < 400 else 10
        for i, row in enumerate(reversed(self.rows)):
            age = now - row[0]
            if i >= area.height() - 10:
                break
            if age >= said + every:
                said = int(age // every) * every
                p.drawText(QRectF(0, area.top() + i - 7, SIDE - 5, 14),
                           int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), "%d s" % said)

    def y_of(self, db, chart):
        low, high = self.db
        return chart.bottom() - chart.height() * (min(max(db, low), high) - low) / max(1.0, high - low)

    def _paint_grid(self, p, chart, scale):
        low, high = self.db
        step = next(s for s in (5.0, 10.0, 20.0, 50.0) if s == 50.0 or chart.height() * s / max(1.0, high - low) >= 17)
        p.setFont(theme.mono_font(7))
        db = math.ceil(low / step) * step
        while db <= high:
            y = self.y_of(db, chart)
            p.setPen(QPen(QColor(theme.LINE), 1))
            p.drawLine(QPointF(chart.left(), y), QPointF(chart.right(), y))
            if chart.top() + 2 < y < chart.bottom() - 2:
                p.setPen(QColor(theme.FAINT))
                p.drawText(QRectF(0, y - 8, SIDE - 5, 16),
                           int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), "%d" % db)
            db += step
        p.fillRect(QRectF(0, scale.top(), self.width(), scale.height()), QColor(theme.RAISED))
        p.setFont(theme.mono_font(8))
        metrics = QFontMetricsF(p.font())
        a, b = self.low / 1e6, self.high / 1e6
        every = nice_step(b - a, max(2, int(scale.width() // 86)))
        n = math.ceil(a / every - 1e-9)
        while n * every <= b + every * 1e-6:
            x = self.x_of(n * every * 1e6)
            p.setPen(QPen(QColor(theme.LINE), 1, Qt.PenStyle.DotLine))
            p.drawLine(QPointF(x, chart.top()), QPointF(x, chart.bottom()))
            p.setPen(QPen(QColor(theme.FAINT), 1))
            p.drawLine(QPointF(x, scale.top()), QPointF(x, scale.top() + 4))
            text = mhz_label(n * every, every)
            wide = metrics.horizontalAdvance(text) + 6
            left = min(max(x - wide / 2.0, scale.left() - 6.0), self.width() - wide)
            p.setPen(QColor(theme.MUTED))
            p.drawText(QRectF(left, scale.top() + 4, wide, scale.height() - 4), int(Qt.AlignmentFlag.AlignCenter), text)
            n += 1
        p.setPen(QColor(theme.FAINT))
        p.setFont(theme.ui_font(7))
        p.drawText(QRectF(0, scale.top() + 4, SIDE - 5, scale.height() - 4),
                   int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), "MHz")

    KINDS = {"broadcast": "ORANGE", "ham": "GREEN", "air": "CYAN", "public": "BLUE", "space": "VIOLET", "data": "PINK"}

    def _paint_bands(self, p, area):
        p.fillRect(QRectF(0, area.top(), self.width(), area.height()), QColor(theme.PANEL))
        p.setFont(theme.ui_font(7))
        for low, high, name, _mode, kind in (self.bands_in(self.low, self.high) if self.bands_in is not None else ()):
            left, right = max(area.left(), self.x_of(low * 1e6)), min(area.right(), self.x_of(high * 1e6))
            box = QRectF(left, area.top() + 1, max(1.0, right - left), area.height() - 2)
            color = getattr(theme, self.KINDS.get(kind, "BLUE"))
            p.fillRect(box, theme.qcolor(color, 60))
            if p.fontMetrics().horizontalAdvance(name) + 8 < box.width():
                p.setPen(QColor(theme.TEXT))
                p.drawText(box, int(Qt.AlignmentFlag.AlignCenter), name)

    def _paint_line(self, p, chart):
        if self.line is None:
            return
        width = int(chart.width())
        spacing = self.rate / float(len(self.line))
        first = self.center - self.rate / 2.0
        low, high = (self.low - first) / spacing, (self.high - first) / spacing
        xs = chart.left() + (np.arange(width) + 0.5) * chart.width() / width

        def points(values):
            share = np.clip((dsp.shrink(values, low, high, width) - self.db[0]) / max(1.0, self.db[1] - self.db[0]),
                            0.0, 1.0)
            ys = chart.bottom() - chart.height() * share
            return [QPointF(x, y) for x, y in zip(xs.tolist(), ys.tolist())]
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        line = points(self.line)
        fill = QLinearGradient(0, chart.top(), 0, chart.bottom())
        fill.setColorAt(0.0, theme.qcolor(theme.CYAN, 150))
        fill.setColorAt(1.0, theme.qcolor(theme.CYAN, 22))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(fill)
        p.drawPolygon(QPolygonF([QPointF(chart.left(), chart.bottom())] + line +
                                [QPointF(chart.right(), chart.bottom())]))
        p.setBrush(Qt.BrushStyle.NoBrush)
        if self.show_peaks and self.peaks is not None:
            p.setPen(QPen(theme.qcolor(theme.AMBER, 170), 1.0))
            p.drawPolyline(QPolygonF(points(self.peaks)))
        p.setPen(QPen(QColor(theme.CYAN), 1.2))
        p.drawPolyline(QPolygonF(line))
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)

    def channel(self):
        """(left, right) of the channel, in pixels."""
        low, high = dsp.edges(self.mode, self.width_hz)
        return self.x_of(self.vfo + low), self.x_of(self.vfo + high)

    def _paint_channel(self, p, chart, fall):
        left, right = self.channel()
        middle = self.x_of(self.vfo)
        if right < SIDE or left > self.width():
            # Out of view: an arrow at the side it is on.
            p.setPen(QColor(theme.GOLD))
            p.setFont(theme.ui_font(9))
            side = Qt.AlignmentFlag.AlignLeft if right < SIDE else Qt.AlignmentFlag.AlignRight
            p.drawText(chart.adjusted(4, 0, -4, 0), int(side | Qt.AlignmentFlag.AlignVCenter),
                       "‹ tuned" if right < SIDE else "tuned ›")
            return
        p.save()
        p.setClipRect(QRectF(SIDE, 0, self.width() - SIDE, self.height()))
        box = QRectF(left, chart.top(), max(1.0, right - left), chart.height())
        p.fillRect(box, theme.qcolor(theme.GOLD, 46))
        p.fillRect(QRectF(left, fall.top(), max(1.0, right - left), fall.height()), theme.qcolor(theme.GOLD, 22))
        p.setPen(QPen(theme.qcolor(theme.GOLD, 150), 1))
        for x in (left, right):
            p.drawLine(QPointF(x, chart.top()), QPointF(x, chart.bottom()))
        p.setPen(QPen(QColor(theme.GOLD), 1.6))
        p.drawLine(QPointF(middle, chart.top()), QPointF(middle, chart.bottom()))
        p.setPen(QPen(theme.qcolor(theme.GOLD, 110), 1))
        p.drawLine(QPointF(middle, fall.top()), QPointF(middle, fall.bottom()))
        p.restore()

    def _paint_marks(self, p, chart):
        p.setFont(theme.ui_font(7.5))
        ends = [-1e9, -1e9]
        for mark in self.marks_in(self.low, self.high):
            x = self.x_of(mark["hz"])
            wide = p.fontMetrics().horizontalAdvance(mark["name"]) + 10
            left = min(max(SIDE + 1.0, x - wide / 2.0), self.width() - wide - 1.0)
            line = next((i for i, end in enumerate(ends) if left > end + 3), None)
            p.setPen(QPen(theme.qcolor(theme.LIME, 130), 1, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(x, chart.top()), QPointF(x, chart.bottom()))
            if line is None:
                continue                        # no room for its name: the line is there, and zooming in shows it
            ends[line] = left + wide
            box = QRectF(left, chart.top() + 1 + line * 16, wide, 15)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.qcolor(theme.LIME, 225))
            p.drawRoundedRect(box, 3, 3)
            p.setPen(QColor(theme.BG if theme.DARK else theme.PANEL))
            p.drawText(box, int(Qt.AlignmentFlag.AlignCenter), mark["name"])
            self._mark_rects.append((box, mark))
        p.setBrush(Qt.BrushStyle.NoBrush)

    def _paint_hover(self, p, chart, fall):
        if self._hover is None or self._drag is not None or self._hover.x() < SIDE:
            return
        x = self._hover.x()
        p.setPen(QPen(theme.qcolor(theme.TEXT, 90), 1))
        p.drawLine(QPointF(x, chart.top()), QPointF(x, fall.bottom()))
        hz = self.hz_at(x)
        text = hz_text(round(hz / 100.0) * 100)
        count = len(self.line) if self.line is not None else 0
        at = int((hz - self.center + self.rate / 2.0) / self.rate * count)
        if 0 <= at < count:
            text += "  %.0f dB" % self.line[at]
        p.setFont(theme.mono_font(8))
        wide = p.fontMetrics().horizontalAdvance(text) + 12
        left = x + 8 if x + 8 + wide < self.width() else x - 8 - wide
        box = QRectF(left, chart.bottom() - 22, wide, 18)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.qcolor(theme.RAISED, 235))
        p.drawRoundedRect(box, 4, 4)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QColor(theme.TEXT))
        p.drawText(box, int(Qt.AlignmentFlag.AlignCenter), text)

    # Hands
    def snapped(self, hz):
        return int(round(hz / float(self.snap)) * self.snap) if self.snap > 1 else int(round(hz))

    def _what_at(self, pos, reach):
        """"edge", "scale" or "tune": what a press here takes hold of."""
        _chart, scale, bands, _fall = self.areas()
        if scale.top() <= pos.y() < bands.bottom():
            return "scale"
        left, right = self.channel()
        # On a channel only a few pixels wide there is no telling its edges from its middle.
        if right - left >= reach * 2:
            for x, side in ((left, -1), (right, 1)):
                if abs(pos.x() - x) <= reach and not (x == self.x_of(self.vfo)):
                    return "edge+" if side > 0 else "edge-"
        return "tune"

    def press(self, pos, reach=GRAB):
        if not self.rate or not self.rows:
            return
        for box, mark in self._mark_rects:
            if box.contains(pos):
                self._drag = None
                self.tuned.emit(mark)           # a bookmark: its mode and width come with it
                return
        what = self._what_at(pos, reach)
        self._drag = {"what": what, "x": pos.x(), "last": pos.x()}
        if what == "tune":
            self.tuned.emit(self.snapped(self.hz_at(pos.x())))
        self.update()

    def drag(self, pos):
        d = self._drag
        if d is None:
            return
        if d["what"] == "scale":
            self.pan((d["last"] - pos.x()) * (self.high - self.low) / max(1.0, self.width() - SIDE))
        elif d["what"] == "tune":
            hz = self.snapped(self.hz_at(min(max(pos.x(), SIDE), self.width())))
            if hz != self.vfo:
                self.tuned.emit(hz)
        else:
            off = abs(self.hz_at(pos.x()) - self.vfo)
            self.widened.emit(int(round(off * (1 if self.mode in ("usb", "lsb") else 2) / 100.0) * 100))
        d["last"] = pos.x()
        self.update()

    def release(self):
        self._drag = None
        self.update()

    def mousePressEvent(self, event):
        self.setFocus()
        if event.button() == Qt.MouseButton.LeftButton:
            touch.hold_page(self)
            self.press(event.position())
        elif event.button() in (Qt.MouseButton.MiddleButton, Qt.MouseButton.RightButton) and self.rate:
            self._drag = {"what": "scale", "x": event.position().x(), "last": event.position().x()}

    def mouseMoveEvent(self, event):
        self._hover = event.position()
        if self._drag is not None:
            self.drag(event.position())
            return
        what = self._what_at(event.position(), GRAB) if self.rate else "tune"
        self.setCursor(Qt.CursorShape.SizeHorCursor if what.startswith("edge") else Qt.CursorShape.OpenHandCursor
                       if what == "scale" else Qt.CursorShape.CrossCursor)
        self.update()

    def mouseReleaseEvent(self, event):
        self.release()

    def leaveEvent(self, event):
        self._hover = None
        self.update()

    def wheelEvent(self, event):
        turn = event.angleDelta().y() or event.angleDelta().x()
        if not turn or not self.rate:
            return
        _chart, scale, bands, _fall = self.areas()
        over = scale.top() <= event.position().y() < bands.bottom()
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier or over:
            self.set_zoom(self.zoom * 1.25 ** (turn / 120.0), self.hz_at(event.position().x()))
        else:
            self._turned = getattr(self, "_turned", 0) + turn      # touchpads send many small turns
            steps = int(self._turned / 120.0)
            if steps:
                self._turned -= steps * 120
                self.stepped.emit(steps)
        event.accept()

    def keyPressEvent(self, event):
        key, many = event.key(), 10 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1
        if key in (Qt.Key.Key_Right, Qt.Key.Key_Left):
            self.stepped.emit(many if key == Qt.Key.Key_Right else -many)
        elif key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self.set_zoom(self.zoom * 1.5)
        elif key in (Qt.Key.Key_Minus, Qt.Key.Key_Underscore):
            self.set_zoom(self.zoom / 1.5)
        elif key in (Qt.Key.Key_PageUp, Qt.Key.Key_PageDown):
            self.pan((self.high - self.low) * (0.5 if key == Qt.Key.Key_PageUp else -0.5))
        else:
            super().keyPressEvent(event)

    # Touch: one finger does what the mouse does, two zoom and move
    def event(self, event):
        kind = event.type()
        if kind in (QEvent.Type.TouchBegin, QEvent.Type.TouchUpdate, QEvent.Type.TouchEnd, QEvent.Type.TouchCancel):
            device = event.device()
            if device is not None and device.type() != QInputDevice.DeviceType.TouchScreen:
                event.ignore()
                return False
            if kind == QEvent.Type.TouchBegin:
                touch.hold_page(self)
            points = [QPointF(pt.position()) for pt in event.points() if pt.state() != QEventPoint.State.Released]
            self.touched([] if kind == QEvent.Type.TouchCancel else points)
            event.accept()
            return True
        if kind == QEvent.Type.NativeGesture and event.gestureType() == Qt.NativeGestureType.ZoomNativeGesture:
            self.set_zoom(self.zoom * (1.0 + event.value()), self.hz_at(event.position().x()))
            return True
        return super().event(event)

    def touched(self, points):
        before = self._fingers
        self._hover = None
        if len(points) >= 2 and self.rate:
            a, b = points[0].x(), points[1].x()
            middle, apart = (a + b) / 2.0, max(20.0, abs(a - b))
            if before is None or before[0] != 2:
                self._drag = None
                self._fingers = (2, self.hz_at(middle), apart, self.zoom)
                return
            _two, held, first, zoom = before
            self.set_zoom(zoom * apart / first)
            self.pan(held - self.hz_at(middle))
        elif len(points) == 1:
            if before is None:
                self._fingers = (1,)
                self.press(points[0], TOUCH_GRAB)
            elif before[0] == 1:
                self.drag(points[0])
            # Down to one after two: the pinch is over, and the finger left must not tune anywhere.
        else:
            self._fingers = None
            self.release()


class Dial(QWidget):
    """The frequency, digit by digit. The wheel over a digit, or a tap on its upper or lower half, turns that digit
    up or down; the arrow keys do the same for the one that is marked. Double click or press Enter to type one."""

    turned = Signal(object)         # Hz
    typing = Signal()
    DIGITS = 10

    def __init__(self, parent=None):
        super().__init__(parent)
        self.hz = 100_000_000
        self.at = None              # the digit under the pointer, 0 is the units of Hz
        self.points = 23
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Turn the wheel over a digit, or tap its upper or lower half. Double click to type a frequency")
        self.setAccessibleName("Frequency")
        self.set_points(self.points)

    def set_points(self, points):
        self.points = points
        self.metrics = QFontMetricsF(theme.mono_font(points, True))
        self.digit = math.ceil(self.metrics.horizontalAdvance("0")) + 1
        self.dot = math.ceil(self.digit * 0.45)
        self.setFixedSize(self.digit * self.DIGITS + self.dot * 3 + 4, math.ceil(self.metrics.height()) + 6)
        self.update()

    def set_hz(self, hz):
        if hz != self.hz:
            self.hz = int(hz)
            self.setAccessibleDescription(hz_text(self.hz))
            self.update()

    def places(self):
        """[(digit number, x)] from the left."""
        out, x = [], 2
        for n in range(self.DIGITS - 1, -1, -1):
            out.append((n, x))
            x += self.digit + (self.dot if n in (9, 6, 3) else 0)
        return out

    def digit_at(self, x):
        return min(self.places(), key=lambda place: abs(place[1] + self.digit / 2.0 - x))[0]

    def paintEvent(self, event):
        p = QPainter(self)
        p.setFont(theme.mono_font(self.points, True))
        text = "%010d" % max(0, self.hz)
        lead = len(text) - len(text.lstrip("0"))
        for i, (n, x) in enumerate(self.places()):
            box = QRectF(x, 0, self.digit, self.height())
            if n == self.at:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(theme.qcolor(theme.GOLD, 40))
                p.drawRoundedRect(box, 4, 4)
            p.setPen(QColor(theme.FAINT if i < lead else theme.GOLD))
            p.drawText(box, int(Qt.AlignmentFlag.AlignCenter), text[i])
            if n in (9, 6, 3):
                p.drawText(QRectF(x + self.digit - 2, 0, self.dot + 4, self.height()),
                           int(Qt.AlignmentFlag.AlignCenter), ".")
        p.end()

    def turn(self, digit, steps):
        hz = self.hz + steps * 10 ** digit
        if 0 < hz < 10 ** self.DIGITS:
            self.turned.emit(hz)

    def mouseMoveEvent(self, event):
        at = self.digit_at(event.position().x())
        if at != self.at:
            self.at = at
            self.update()

    def leaveEvent(self, event):
        if not self.hasFocus():
            self.at = None
            self.update()

    def mousePressEvent(self, event):
        self.setFocus()
        self.at = self.digit_at(event.position().x())
        if event.button() == Qt.MouseButton.LeftButton:
            self.turn(self.at, 1 if event.position().y() < self.height() / 2.0 else -1)
        elif event.button() == Qt.MouseButton.RightButton:
            self.hz_zeroed()

    def hz_zeroed(self):
        """The digits from this one down to zero, as a right click does in other receivers."""
        size = 10 ** (self.at + 1)
        if self.hz - self.hz % size > 0:
            self.turned.emit(self.hz - self.hz % size)

    def mouseDoubleClickEvent(self, event):
        # The first click of the two has turned the digit: that is taken back.
        self.turn(self.digit_at(event.position().x()), -1 if event.position().y() < self.height() / 2.0 else 1)
        self.typing.emit()

    def wheelEvent(self, event):
        steps = event.angleDelta().y() / 120.0
        if abs(steps) >= 0.5:
            self.turn(self.digit_at(event.position().x()), int(math.copysign(max(1, round(abs(steps))), steps)))
        event.accept()

    def keyPressEvent(self, event):
        key = event.key()
        at = self.at if self.at is not None else 3
        if key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            self.turn(at, 1 if key == Qt.Key.Key_Up else -1)
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            self.at = max(0, min(self.DIGITS - 1, at + (1 if key == Qt.Key.Key_Left else -1)))
            self.update()
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) or event.text().isdigit():
            self.typing.emit()
        else:
            super().keyPressEvent(event)


class Meter(QWidget):
    """How strong the channel is, with a mark where the squelch opens. Tap or drag to put the squelch there."""

    squelched = Signal(object)      # dB of full scale, or None for always open
    LOW, HIGH = -100.0, 0.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self.power, self.squelch, self.open, self.snr = self.LOW, None, False, None
        self.held = self.LOW
        self.setMinimumWidth(120)
        self.setFixedHeight(34)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("How strong the signal is. Tap to set the squelch there; tap the far left to switch it off")

    def set(self, power, snr, is_open, squelch):
        self.power, self.snr, self.open, self.squelch = power, snr, is_open, squelch
        self.held = max(power, self.held - 0.6)
        self.update()

    def x_of(self, db):
        return self.width() * (min(max(db, self.LOW), self.HIGH) - self.LOW) / (self.HIGH - self.LOW)

    def paintEvent(self, event):
        p = QPainter(self)
        bar = QRectF(0, 17, self.width(), 9)
        p.fillRect(bar, QColor(theme.LINE))
        fill = QLinearGradient(0, 0, self.width(), 0)
        for at, color in ((0.0, theme.BLUE), (0.4, theme.GREEN), (0.75, theme.YELLOW), (1.0, theme.RED)):
            fill.setColorAt(at, QColor(color))
        p.setOpacity(1.0 if self.open else 0.45)
        p.fillRect(QRectF(0, 17, self.x_of(self.power), 9), fill)
        p.setOpacity(1.0)
        p.fillRect(QRectF(self.x_of(self.held) - 1, 17, 2, 9), QColor(theme.TEXT))
        for db in range(-80, 0, 20):
            p.fillRect(QRectF(self.x_of(db), 28, 1, 4), QColor(theme.FAINT))
        p.setFont(theme.mono_font(8.5))
        p.setPen(QColor(theme.TEXT))
        p.drawText(QRectF(0, 0, self.width(), 15), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                   "%.0f dB" % self.power if self.power > -119 else "")
        if self.snr is not None:
            p.setPen(QColor(theme.MUTED))
            p.drawText(QRectF(0, 0, self.width(), 15), int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                       "SNR %.0f dB" % max(0.0, self.snr))
        if self.squelch is not None:
            x = self.x_of(self.squelch)
            p.setPen(QPen(QColor(theme.GOLD), 2))
            p.drawLine(QPointF(x, 14), QPointF(x, 29))
        p.end()

    def _to(self, x):
        db = self.LOW + (self.HIGH - self.LOW) * x / max(1.0, self.width())
        self.squelched.emit(None if db < self.LOW + 3 else round(min(self.HIGH, db)))

    def mousePressEvent(self, event):
        touch.hold_page(self)
        self._to(event.position().x())

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.MouseButton.LeftButton:
            self._to(event.position().x())
