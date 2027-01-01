"""The Wi-Fi bands, alive: a lane each for 2.4, 5 and 6 GHz, a bar per channel, while a wardrive runs.

A bar stands as high as the networks heard on that channel in the last half minute, lights up in its band's colour when
a radio visits it and fades until the next visit, so a channel that is being missed goes dark. A bright foot marks the
channels a radio is on at this moment. Where the system picks the channels itself (Windows), a bar lights up when
something was heard on it instead.
"""

import math
import time

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter
from PySide6.QtWidgets import QSizePolicy, QToolTip, QWidget

from . import theme

FRAME_MS = 100
BANDS = ("2.4", "5", "6")
GLOW_SECONDS = 2.5          # a visited bar fades with this time constant
FLOOR = 0.24                # ... down to this brightness: a channel waiting for its turn is still a channel
FULL = 12                   # networks on one channel that fill a bar
GAP = 10                    # between lanes
HEIGHT = 48
# Drawn where no radio says which channels it may use: the usual ones of each band.
USUAL = {"2.4": tuple(range(2412, 2463, 5)),
         "5": tuple(range(5180, 5321, 20)) + tuple(range(5500, 5721, 20)) + tuple(range(5745, 5826, 20)),
         "6": tuple(range(5975, 7116, 80))}


def channel(freq):
    if freq == 2484:
        return 14
    return (freq - 2407) // 5 if freq < 3000 else (freq - 5000) // 5 if freq < 5925 else (freq - 5950) // 5


def seconds(value):
    return "%.1f s" % value if value < 9.95 else "%d s" % round(value)


class Bar:
    __slots__ = ("freq", "height", "goal", "seen", "radio", "near")

    def __init__(self, freq):
        self.freq, self.height, self.goal, self.near = freq, 0.0, 0.0, 0
        self.seen, self.radio = None, None


class BandLanes(QWidget):
    """source() gives Wardrive.channel_activity() or None. Asked and painted only while it is on the screen."""

    def __init__(self, source, parent=None, clock=time.monotonic):
        super().__init__(parent)
        self.source, self.clock = source, clock
        self.lanes = {band: {} for band in BANDS}       # band: {freq: Bar}
        self.every, self.pooled = {}, False
        self._cells = []                                # (QRectF, band, Bar) as last painted
        self.glass = False
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(HEIGHT)
        self.setMinimumWidth(240)
        self.setAccessibleName("Wi-Fi channels by band")
        self.timer = QTimer(self)
        self.timer.setInterval(FRAME_MS)
        self.timer.timeout.connect(self.step)

    def set_glass(self, on):
        """Over the full-screen map: a backing of its own, so the bars read on any map."""
        self.glass = bool(on)
        self.update()

    def showEvent(self, event):
        super().showEvent(event)
        self.timer.start(FRAME_MS)

    def hideEvent(self, event):
        super().hideEvent(event)
        self.timer.stop()

    def step(self):
        if self.visibleRegion().isEmpty():
            return
        self.take(self.source())
        self.update()

    def take(self, state):
        """Set the bars to what the radios say now; heights glide there over the next frames."""
        if state is None:
            return
        now = self.clock()
        self.pooled = bool(state.get("pooled"))
        self.every = {band: row.get("every") for band, row in (state.get("bands") or {}).items()}
        rows = {band: {} for band in BANDS}
        for row in state.get("rows") or ():
            if row["band"] in rows:
                rows[row["band"]][row["freq"]] = row
        for band in BANDS:
            lane, mine = self.lanes[band], rows[band]
            wanted = set(mine) if self.pooled else set(mine) | set(USUAL[band])
            for freq in [f for f in lane if f not in wanted]:
                del lane[freq]
            for freq in wanted:
                bar = lane.get(freq)
                if bar is None:
                    bar = lane[freq] = Bar(freq)
                row = mine.get(freq)
                bar.near = row["near"] if row else 0
                bar.radio = row["radio"] if row else None
                age = row["age"] if row else None
                bar.seen = None if age is None else now - age
                bar.goal = min(1.0, math.sqrt(bar.near / FULL)) if bar.near else 0.0
                bar.height += (bar.goal - bar.height) * 0.3

    def near(self, band):
        return sum(bar.near for bar in self.lanes[band].values())

    def words(self, band, width):
        """What stands beside a lane's name, as much as fits."""
        lane = self.lanes[band]
        if not lane:
            return "no radio on this band" if width > 150 else "off"
        near = self.near(band)
        every = self.every.get(band)
        if every is None:
            return "%d near" % near
        if width > 210:
            return "%d near  ·  every channel in %s" % (near, seconds(every))
        return "%d near  ·  %s" % (near, seconds(every)) if width > 110 else "%d near" % near

    def _widths(self, total):
        """Each lane's width: room for its name, the rest shared out by channels."""
        counts = {band: max(6, len(self.lanes[band])) for band in BANDS}
        least = min(96.0, total * 0.22)
        spare, all_ = total - 3 * least, sum(counts.values())
        return {band: least + spare * counts[band] / all_ for band in BANDS}

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        now, height, side = self.clock(), self.height(), 0.0
        if self.glass:
            back = QColor(theme.BG)
            back.setAlphaF(0.86)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(back)
            p.drawRoundedRect(QRectF(self.rect()), 8, 8)
            side, height = 8.0, height - 4
        top = 17.0
        name_font, word_font = theme.ui_font(9, QFont.Weight.Bold), theme.ui_font(8, QFont.Weight.DemiBold)
        widths = self._widths(self.width() - 2.0 * GAP - 2 * side)
        self._cells = []
        x = side
        for band in BANDS:
            width, lane = widths[band], self.lanes[band]
            color = QColor(theme.BAND_COLORS[band])
            on = any(bar.radio for bar in lane.values())
            # The name, with a light that burns while a radio is on the band.
            lamp = QColor(color)
            lamp.setAlphaF(1.0 if on else 0.35)
            p.setPen(Qt.PenStyle.NoPen)
            if on:
                halo = QColor(color)
                halo.setAlphaF(0.25)
                p.setBrush(halo)
                p.drawEllipse(QPointF(x + 5, 7.5), 5, 5)
            p.setBrush(lamp)
            p.drawEllipse(QPointF(x + 5, 7.5), 2.8, 2.8)
            p.setFont(name_font)
            p.setPen(color if lane else QColor(theme.MUTED))
            title = "%s GHz" % band if width > 84 else band
            p.drawText(QRectF(x + 13, 0, width - 13, 15), Qt.AlignmentFlag.AlignVCenter, title)
            used = 13 + p.fontMetrics().horizontalAdvance(title) + 8
            p.setFont(word_font)
            p.setPen(QColor(theme.MUTED))
            words, room = self.words(band, width), width - used
            if p.fontMetrics().horizontalAdvance(words) > room:
                words = self.words(band, 120)
            if p.fontMetrics().horizontalAdvance(words) > room:
                words = self.words(band, 0)
            if p.fontMetrics().horizontalAdvance(words) <= room:
                p.drawText(QRectF(x + used, 0, room, 15), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                           words)
            p.setPen(Qt.PenStyle.NoPen)
            self._lane(p, band, [lane[f] for f in sorted(lane)], QRectF(x, top, width, height - top), color, now)
            x += width + GAP
        p.end()

    def _lane(self, p, band, bars, box, color, now):
        base = QColor(color)
        base.setAlphaF(0.10)
        p.setBrush(base)
        p.drawRoundedRect(box, 4, 4)
        if not bars:
            return
        inner = box.adjusted(3, 2, -3, -2)
        step = inner.width() / len(bars)
        gap = 1.0 if step < 6 else 2.0
        foot = 2.5
        tall = inner.height() - foot - 1
        for i, bar in enumerate(bars):
            cell = QRectF(inner.x() + i * step, inner.y(), step, inner.height())
            self._cells.append((cell, band, bar))
            glow = 0.0 if bar.seen is None else math.exp(-max(0.0, now - bar.seen) / GLOW_SECONDS)
            if bar.radio:
                glow = 1.0
            left, wide = cell.x() + gap / 2, max(1.0, step - gap)
            tall_now = max(0.10, bar.height) * tall
            body = QRectF(left, inner.y() + tall - tall_now, wide, tall_now)
            radius = min(2.0, wide / 2)
            if glow > 0.05:             # the visit's flash fills the channel's whole column, faintly
                flash = QColor(color)
                flash.setAlphaF(0.22 * glow)
                p.setBrush(flash)
                p.drawRoundedRect(QRectF(left, inner.y(), wide, tall), radius, radius)
            bright = FLOOR + (1.0 - FLOOR) * glow
            head, tail = QColor(color), QColor(color)
            if theme.DARK:
                head = head.lighter(100 + int(45 * glow))
            head.setAlphaF(bright)
            tail.setAlphaF(bright * 0.55)
            fill = QLinearGradient(body.topLeft(), body.bottomLeft())
            fill.setColorAt(0, head)
            fill.setColorAt(1, tail)
            p.setBrush(fill)
            p.drawRoundedRect(body, radius, radius)
            if bar.radio:
                p.setBrush(QColor(theme.TEXT))
                p.drawRect(QRectF(left, inner.bottom() - foot, wide, foot))

    def bar_at(self, point):
        return next(((band, bar) for cell, band, bar in self._cells if cell.contains(QPointF(point))), None)

    def event(self, event):
        if event.type() == QEvent.Type.ToolTip:
            QToolTip.showText(event.globalPos(), self.tip(event.pos()), self)
            return True
        return super().event(event)

    def tip(self, point):
        found = self.bar_at(point)
        if found is None:
            return ("Every Wi-Fi channel your radios cover. A bar lights up when its channel is visited and is taller "
                    "the more networks are near.")
        band, bar = found
        words = "%s GHz channel %d (%d MHz)\n%d network%s in the last half minute" % (
            band, channel(bar.freq), bar.freq, bar.near, "" if bar.near == 1 else "s")
        if bar.radio:
            words += "\n%s is on it now" % bar.radio
        elif bar.seen is not None:
            words += "\n%s %s ago" % ("Visited" if self.pooled else "Last heard",
                                      seconds(max(0.0, self.clock() - bar.seen)))
        return words
