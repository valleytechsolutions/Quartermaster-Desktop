"""The Wardrive page's channel analyzer: every channel of 2.4, 5 and 6 GHz as one live spectrum while a drive runs.

A bar stands as high as the networks heard on that channel in the last half minute, lights up in its band's colour when
a radio visits it and fades until the next visit, so a channel that is being missed goes dark. A light behind the bars
is where each radio listens at this moment: it glides from channel to channel and takes the colour of the band it is on.
Inside one turn of several channels its place comes from the radio's usual pace, as no driver reports it.
Where the system picks the channels itself (Windows), nobody knows where the radio is inside a sweep: no light is drawn,
and a bar lights up when something was heard on it instead.

One widget, three sizes, by its height: a strip, a panel, and a panel with a chip for each radio.
"""

import math
import time

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QImage, QLinearGradient, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QSizePolicy, QToolTip, QWidget

from . import theme

FRAME_MS = 50               # between two pictures
ASK_MS = 100                # between two questions to the radios: the picture glides in between
BANDS = ("2.4", "5", "6")
GLOW_SECONDS = 3.0          # a visited bar fades with this time constant
FLOOR = 0.34                # ... down to this brightness: a channel waiting for its turn is still a channel
FULL = 12                   # networks on one channel that fill a bar, until a busier channel sets the scale
GAP = 10                    # between lanes
STAYS = 3.0                 # seconds a radio that rests between turns keeps the words of its last one
HEIGHT = STRIP = 48
PANEL = 112                 # from PANEL_FROM up: a card with the radios' names under the bars
BIG = 194                   # from CHIPS_FROM up: also the channel numbers and a chip for each radio
BIGGEST = 250
PANEL_FROM, CHIPS_FROM = 90, 160
CHIP = 34
# Drawn where no radio says which channels it may use: the usual ones of each band.
USUAL = {"2.4": tuple(range(2412, 2463, 5)),
         "5": tuple(range(5180, 5321, 20)) + tuple(range(5500, 5721, 20)) + tuple(range(5745, 5826, 20)),
         "6": tuple(range(5975, 7116, 80))}
TICKS = {"2.4": (1, 6, 11), "5": (36, 64, 100, 128, 149, 165), "6": (5, 37, 69, 101, 133, 165, 197, 229)}


def channel(freq):
    if freq == 2484:
        return 14
    return (freq - 2407) // 5 if freq < 3000 else (freq - 5000) // 5 if freq < 5925 else (freq - 5950) // 5


def seconds(value):
    return "%.1f s" % value if value < 9.95 else "%d s" % round(value)


def span_words(freqs):
    """The channels of one turn: "ch 6", "ch 1, 6, 11" or "ch 36–48"."""
    numbers = sorted(channel(f) for f in freqs)
    if len(numbers) < 4 and any(b - a > 4 for a, b in zip(numbers, numbers[1:])):
        return "ch " + ", ".join(map(str, numbers))
    return "ch %d" % numbers[0] if len(numbers) == 1 else "ch %d–%d" % (numbers[0], numbers[-1])


def height_for(room, choice="auto"):
    """The analyzer's height on a page with this much height under its counters. The map and the list go first."""
    if choice == "strip":
        return STRIP
    if room >= (540 if choice == "big" else 600):
        return int(min(BIGGEST, max(BIG, room * 0.3)))
    return PANEL if room >= 470 or (choice == "big" and room >= 400) else STRIP


class Bar:
    __slots__ = ("freq", "height", "goal", "peak", "seen", "radio", "near")

    def __init__(self, freq):
        self.freq, self.height, self.goal, self.peak, self.near = freq, 0.0, 0.0, 0.0, 0
        self.seen, self.radio = None, None


class Beam:
    """Where one radio listens: x and width glide to their goal, the colour with them."""
    __slots__ = ("freqs", "band", "turn", "x", "wide", "color", "level", "at")

    def __init__(self):
        self.freqs, self.band, self.turn, self.x, self.wide = (), "", (), None, 0.0
        self.color, self.level, self.at = None, 0.0, 0.0

    def freq(self, now):
        """The channel it is on now, or None when its pace is not known."""
        reached = [freq for freq, at in self.turn if at <= now]
        return reached[-1] if reached else self.turn[0][0] if self.turn else None


_MASK = []


def _light(color):
    """Light from below in one colour, fading to the sides and upward."""
    size = 48
    if not _MASK:                       # the shape is worked out once, each colour is only poured into it
        mask = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
        for y in range(size):
            for x in range(size):
                across = (x - (size - 1) / 2) / (size * 0.31)
                mask.setPixelColor(x, y, QColor(0, 0, 0, round(184 * math.exp(-across * across * 1.6) *
                                                               (0.25 + 0.75 * y / size))))
        _MASK.append(mask)
    image = _MASK[0].copy()
    p = QPainter(image)
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    p.fillRect(image.rect(), color)
    p.end()
    return QPixmap.fromImage(image)


class BandLanes(QWidget):
    """source() gives Wardrive.channel_activity() or None. Asked and painted only while it is on the screen."""

    clicked = Signal()

    def __init__(self, source, parent=None, clock=time.monotonic):
        super().__init__(parent)
        self.source, self.clock = source, clock
        self.lanes = {band: {} for band in BANDS}       # band: {freq: Bar}
        self.every, self.pooled = {}, False
        self.beams = {}                                 # radio: Beam
        self.radios, self.blue = [], None               # set_radios()
        self._cells = []                                # (QRectF, band, Bar) as last painted
        self._lights = {}
        self._asked = self._drawn = None
        self.glass = False
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(HEIGHT)
        self.setMinimumWidth(240)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName("Wi-Fi channels by band")
        self.timer = QTimer(self)
        self.timer.setInterval(FRAME_MS)
        self.timer.timeout.connect(self.step)

    def set_glass(self, on):
        """Over the full-screen map: a backing of its own, so the bars read on any map."""
        self.glass = bool(on)
        # The map would take a finger on it as a tap on the map: it lets this have the touch, which Qt makes a click.
        self.setProperty("map_tap", self.glass)
        self.update()

    def set_radios(self, radios, blue=None):
        """radios: [{"name", "label", "bands", "sweeps", "error"}] of the drive; blue: {"found", "error"} or None."""
        self.radios, self.blue = list(radios), blue

    def showEvent(self, event):
        super().showEvent(event)
        self._asked = None
        self.timer.start(FRAME_MS)

    def hideEvent(self, event):
        super().hideEvent(event)
        self.timer.stop()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
        event.accept()

    def mousePressEvent(self, event):
        event.accept()

    def step(self):
        if self.visibleRegion().isEmpty():
            return
        now = self.clock()
        if self._asked is None or now - self._asked >= ASK_MS / 1000 - 0.005:
            self._asked = now
            self.take(self.source())
        self.update()

    def take(self, state):
        """Set the bars and the lights to what the radios say now; both glide there over the next frames."""
        if state is None:
            return
        now = self.clock()
        self.pooled = bool(state.get("pooled"))
        self.every = {band: row.get("every") for band, row in (state.get("bands") or {}).items()}
        rows, on = {band: {} for band in BANDS}, {}
        for row in state.get("rows") or ():
            if row["band"] in rows:
                rows[row["band"]][row["freq"]] = row
                if row["radio"]:
                    on.setdefault(row["radio"], []).append(row["freq"])
        full = max([FULL] + [row["near"] for mine in rows.values() for row in mine.values()])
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
                bar.goal = min(1.0, math.sqrt(bar.near / full)) if bar.near else 0.0
        turns = state.get("turns") or {}
        for name, freqs in on.items():
            beam = self.beams.setdefault(name, Beam())
            beam.freqs, beam.at = tuple(sorted(freqs)), now
            beam.turn = tuple((freq, now + wait) for freq, wait in turns.get(name, ()) if freq in freqs)
            beam.band = next(band for band in BANDS if beam.freqs[0] in rows[band])
        for name in [n for n, beam in self.beams.items() if now - beam.at > STAYS]:
            del self.beams[name]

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

    def coverage(self, band, width):
        """The line under a band's name on the big panel."""
        lane = self.lanes[band]
        if not lane:
            return "no radio on this band"
        every = self.every.get(band)
        if not self.pooled:
            return "the system picks the channels" if width > 170 else "all channels"
        words = "%d channels" % len(lane)
        return words + ("  ·  each every %s" % seconds(every) if every is not None and width > 190 else
                        "  ·  " + seconds(every) if every is not None else "")

    def chips(self):
        """[(name, what it does now, colour, busy)] for every radio of the drive, Bluetooth last."""
        out = []
        for radio in self.radios:
            beam = self.beams.get(radio["name"])
            bands = "/".join(radio.get("bands") or ())
            if radio.get("error"):
                out.append((radio["label"], "needs attention", theme.AMBER, False))
            elif beam is not None:
                out.append((radio["label"], "%s GHz  %s" % (beam.band, span_words(beam.freqs)),
                            theme.BAND_COLORS[beam.band], True))
            elif radio.get("sweeps"):
                out.append((radio["label"], "%s  ·  sweep %s" % ("%s GHz" % bands if bands else "scanning",
                                                                  format(radio["sweeps"], ",")), theme.GOLD, True))
            else:
                out.append((radio["label"], "starting", theme.MUTED, False))
        if self.blue is not None:
            if self.blue.get("error"):
                out.append(("Bluetooth", "needs attention", theme.AMBER, False))
            else:
                out.append(("Bluetooth", "listening  ·  {:,} found".format(self.blue.get("found", 0)),
                            theme.BLE_COLOR, True))
        return out

    def _widths(self, total):
        """Each lane's width: room for its name, the rest shared out by channels."""
        counts = {band: max(6, len(self.lanes[band])) for band in BANDS}
        least = min(96.0, total * 0.22)
        spare, all_ = total - 3 * least, sum(counts.values())
        return {band: least + spare * counts[band] / all_ for band in BANDS}

    # Painting
    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        now, height = self.clock(), self.height()
        passed = 0.0 if self._drawn is None else min(0.25, max(0.0, now - self._drawn))
        self._drawn = now
        panel, big = height >= PANEL_FROM, height >= CHIPS_FROM
        side, bottom = 0.0, float(height)
        if panel:
            self._card(p, QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5))
            side = 14.0
        elif self.glass:
            back = QColor(theme.BG)
            back.setAlphaF(0.86)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(back)
            p.drawRoundedRect(QRectF(self.rect()), 8, 8)
            side, bottom = 8.0, height - 4.0
        gap = 18.0 if panel else float(GAP)
        widths = self._widths(self.width() - 2 * gap - 2 * side)
        if big:
            chips = self.chips()
            if chips:
                self._chips(p, chips, QRectF(side - 4, height - CHIP - 8, self.width() - 2 * side + 8, CHIP))
                bottom -= CHIP + 13
        top = 48.0 if big else 30.0 if panel else 17.0
        foot = (28.0 if big else 19.0) if panel else 0.0        # the radios' names, and the channel numbers
        self._cells, boxes, x = [], {}, side
        for band in BANDS:
            self._head(p, band, x, widths[band], panel, big)
            boxes[band] = QRectF(x, top, widths[band], max(8.0, bottom - top - foot))
            x += widths[band] + gap
        spots = self._place(boxes, 0.0 if panel else 3.0)
        p.setPen(Qt.PenStyle.NoPen)
        for band in BANDS:
            self._ground(p, band, boxes[band], panel)
        self._beams(p, spots, boxes, now, passed, panel)
        self._bars(p, spots, boxes, now, passed)
        if big:
            self._ticks(p, spots, boxes, bottom)
        p.end()

    def _card(self, p, box):
        """A raised surface with a little light from above, as the counters have."""
        face = QLinearGradient(box.topLeft(), box.bottomLeft())
        upper, lower = QColor(theme.RAISED), QColor(theme.PANEL)
        if self.glass:
            upper.setAlphaF(0.90)
            lower.setAlphaF(0.90)
        face.setColorAt(0, upper)
        face.setColorAt(0.7, lower)
        p.setPen(QPen(QColor(theme.LINE), 1))
        p.setBrush(face)
        p.drawRoundedRect(box, 12, 12)

    def _head(self, p, band, x, width, panel, big):
        lane, color = self.lanes[band], QColor(theme.BAND_COLORS[band])
        ink = color if lane else QColor(theme.MUTED)
        if not panel:
            on = any(bar.radio for bar in lane.values())
            # The name, with a light that burns while a radio is on the band.
            lamp = QColor(color)
            lamp.setAlphaF(1.0 if on else 0.35)
            p.setPen(Qt.PenStyle.NoPen)
            if on:
                p.setBrush(theme.qcolor(color, 64))
                p.drawEllipse(QPointF(x + 5, 7.5), 5, 5)
            p.setBrush(lamp)
            p.drawEllipse(QPointF(x + 5, 7.5), 2.8, 2.8)
            x, width, line, top, size = x + 13, width - 13, 15, 0, 9
        else:
            line, top, size = 20, 8, 13 if big else 11
        p.setFont(theme.ui_font(size, QFont.Weight.Bold))
        p.setPen(ink)
        title = "%s GHz" % band if width > 71 else band
        p.drawText(QRectF(x, top, width, line), Qt.AlignmentFlag.AlignVCenter, title)
        room = width - p.fontMetrics().horizontalAdvance(title) - 8
        right = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight
        if big:
            if lane:
                small, large = theme.ui_font(8, QFont.Weight.DemiBold), theme.ui_font(14, QFont.Weight.Bold)
                number = "{:,}".format(self.near(band))
                p.setFont(small)
                wide = p.fontMetrics().horizontalAdvance("near") + 5
                p.setFont(large)
                if p.fontMetrics().horizontalAdvance(number) + wide > room:
                    wide = 0
                p.setPen(QColor(theme.TEXT))
                p.drawText(QRectF(x, top, width - wide, line), right, number)
                if wide:
                    p.setFont(small)
                    p.setPen(QColor(theme.MUTED))
                    p.drawText(QRectF(x, top + 2, width, line), right, "near")
            p.setFont(theme.ui_font(8.5))
            p.setPen(QColor(theme.MUTED))
            p.drawText(QRectF(x, top + line, width, 15), Qt.AlignmentFlag.AlignVCenter, p.fontMetrics().elidedText(
                self.coverage(band, width), Qt.TextElideMode.ElideRight, int(width)))
            return
        p.setFont(theme.ui_font(8, QFont.Weight.DemiBold))
        p.setPen(QColor(theme.MUTED))
        for words in (self.words(band, width + 13), self.words(band, 120), self.words(band, 0)):
            if p.fontMetrics().horizontalAdvance(words) <= room:
                p.drawText(QRectF(x, top, width, line), right, words)
                break

    def _place(self, boxes, inset):
        """{freq: (left, width, band, Bar)} of every bar, and the cells the mouse finds them by."""
        spots = {}
        for band, box in boxes.items():
            freqs = sorted(self.lanes[band])
            if not freqs:
                continue
            step = (box.width() - 2 * inset) / len(freqs)
            gap = 1.0 if step < 6 else 2.0 if step < 20 else 3.0
            for i, freq in enumerate(freqs):
                left, bar = box.x() + inset + i * step, self.lanes[band][freq]
                spots[freq] = (left + gap / 2, max(1.0, step - gap), band, bar)
                self._cells.append((QRectF(left, box.y(), step, box.height()), band, bar))
        return spots

    def _ground(self, p, band, box, panel):
        color = QColor(theme.BAND_COLORS[band] if self.lanes[band] else theme.FAINT)
        if panel:
            color.setAlphaF(0.38)
            p.setBrush(color)
            p.drawRect(QRectF(box.x(), box.bottom(), box.width(), 1.5))
        else:
            color.setAlphaF(0.10)
            p.setBrush(color)
            p.drawRoundedRect(box, 4, 4)

    def _beams(self, p, spots, boxes, now, passed, panel):
        ease, glide = 1 - math.exp(-passed * 7), 1 - math.exp(-passed * 14)
        p.setFont(theme.ui_font(7.5, QFont.Weight.Bold))
        taken = []
        for name, beam in sorted(self.beams.items()):
            here = [spots[f] for f in beam.freqs if f in spots]
            if here:
                spot = spots.get(beam.freq(now))
                # One channel at a time where the pace is known, the whole turn where it is not.
                left = spot[0] if spot else min(s[0] for s in here)
                right = spot[0] + spot[1] if spot else max(s[0] + s[1] for s in here)
                goal, wide = (left + right) / 2, max(16.0, right - left)
                color = QColor(theme.BAND_COLORS[beam.band]).getRgbF()[:3]
                if beam.x is None:
                    beam.x, beam.wide, beam.color = goal, wide, color
                beam.x += (goal - beam.x) * glide
                beam.wide += (wide - beam.wide) * glide
                beam.color = tuple(a + (b - a) * glide for a, b in zip(beam.color, color))
            beam.level += ((1.0 if here and now - beam.at < 0.6 else 0.0) - beam.level) * ease
            if beam.x is None or beam.level < 0.03:
                continue
            box = boxes[beam.band]
            reach = beam.wide * 1.3 + 44
            # The colours are few: each step of the glide between two of them is kept.
            key = tuple(round(v * 15) for v in beam.color)
            light = self._lights.get(key)
            if light is None:
                if len(self._lights) > 200:
                    self._lights.clear()
                ink = QColor.fromRgbF(*(v / 15 for v in key))
                light = self._lights[key] = _light(ink.lighter(112) if theme.DARK else ink)
            p.setOpacity(beam.level)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.save()
            p.setClipRect(QRectF(0, box.y(), self.width(), box.height()))
            p.drawPixmap(QRectF(beam.x - reach / 2, box.y(), reach, box.height()), light, QRectF(light.rect()))
            p.restore()
            if panel:
                ink = QColor.fromRgbF(*beam.color)
                p.setBrush(ink)
                p.drawRoundedRect(QRectF(beam.x - beam.wide / 2, box.bottom() + 3, beam.wide, 2.5), 1.2, 1.2)
                wide = p.fontMetrics().horizontalAdvance(name)
                x = max(boxes["2.4"].x(), min(boxes["6"].right() - wide, beam.x - wide / 2))
                if all(x > b + 4 or x + wide < a - 4 for a, b in taken):    # two radios side by side: the first is named
                    taken.append((x, x + wide))
                    p.setPen(ink)
                    p.drawText(QRectF(x, box.bottom() + 6, wide + 2, 12), Qt.AlignmentFlag.AlignVCenter, name)
                    p.setPen(Qt.PenStyle.NoPen)
            p.setOpacity(1.0)

    def _bars(self, p, spots, boxes, now, passed):
        ease = 1 - math.exp(-passed * 7)
        white = QColor(theme.TEXT)
        for left, wide, band, bar in spots.values():
            box, color = boxes[band], QColor(theme.BAND_COLORS[band])
            bar.height += (bar.goal - bar.height) * ease
            bar.peak = max(bar.height, bar.peak - passed * 0.18)
            glow = 0.0 if bar.seen is None else math.exp(-max(0.0, now - bar.seen) / GLOW_SECONDS)
            if bar.radio:
                glow = 1.0
            tall, floor = box.height() - 4, box.bottom()
            high = max(2.5, bar.height * tall)
            bright = FLOOR + (1.0 - FLOOR) * glow
            head, tail = QColor(color), QColor(color)
            if theme.DARK and glow > 0.05:
                head = head.lighter(100 + int(30 * glow))
            head.setAlphaF(bright)
            tail.setAlphaF(bright * 0.42)
            body = QRectF(left, floor - high, wide, high)
            fill = QLinearGradient(body.topLeft(), body.bottomLeft())
            fill.setColorAt(0, head)
            fill.setColorAt(1, tail)
            p.fillRect(body, fill)
            if glow > 0.3 and bar.near:                 # the edge of a bar just visited catches the light
                white.setAlphaF(0.85 * glow)
                p.fillRect(QRectF(left, floor - high, wide, 1.5), white)
            top = bar.peak * tall
            if top > high + 3:                          # where it stood before it fell
                color.setAlphaF(0.55)
                p.fillRect(QRectF(left, floor - top, wide, 1.2), color)
            if bar.radio:                               # the channels of this very turn
                white.setAlphaF(1.0)
                p.fillRect(QRectF(left, floor - 2, wide, 2), white)

    def _ticks(self, p, spots, boxes, bottom):
        p.setFont(theme.ui_font(7.5))
        p.setPen(QColor(theme.MUTED))
        numbers = {(band, channel(freq)): left + wide / 2 for freq, (left, wide, band, _bar) in spots.items()}
        for band in BANDS:
            last = -99.0
            for number in TICKS[band]:
                x = numbers.get((band, number))
                if x is not None and x - last > 26:
                    at = max(boxes[band].x(), min(boxes[band].right() - 24, x - 12))
                    p.drawText(QRectF(at, bottom - 11, 24, 11), Qt.AlignmentFlag.AlignCenter, str(number))
                    last = x
        p.setPen(Qt.PenStyle.NoPen)

    def _chips(self, p, chips, box):
        most = max(1, int((box.width() + 8) // 138))
        if len(chips) > most:                           # Bluetooth and as many adapters as fit
            hidden = len(chips) - most + 1
            chips = chips[:most - 1] + [("+%d more" % hidden, "see Hardware", theme.MUTED, False)]
        wide = (box.width() - 8 * (len(chips) - 1)) / len(chips)
        name_font, word_font = theme.ui_font(8.5, QFont.Weight.Bold), theme.ui_font(8, QFont.Weight.DemiBold)
        for i, (name, words, ink, busy) in enumerate(chips):
            cell, color = QRectF(box.x() + i * (wide + 8), box.y(), wide, box.height()), QColor(ink)
            p.setPen(QPen(theme.qcolor(ink, 130 if busy else 70), 1))
            p.setBrush(theme.qcolor(ink, 26 if busy else 12))
            p.drawRoundedRect(cell.adjusted(0.5, 0.5, -0.5, -0.5), 9, 9)
            p.setPen(Qt.PenStyle.NoPen)
            dot = QPointF(cell.x() + 15, cell.center().y())
            if busy:
                p.setBrush(theme.qcolor(ink, 60))
                p.drawEllipse(dot, 7, 7)
            p.setBrush(color)
            p.drawEllipse(dot, 3.5, 3.5)
            left, room = cell.x() + 28, int(wide - 34)
            for font, text, pen, y in ((name_font, name, theme.TEXT, 3), (word_font, words, ink, 17)):
                p.setFont(font)
                p.setPen(QColor(pen))
                p.drawText(QRectF(left, cell.y() + y, room, 14), Qt.AlignmentFlag.AlignVCenter,
                           p.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, room))
        p.setPen(Qt.PenStyle.NoPen)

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
                    "the more networks are near. The light shows where each radio listens now.\n"
                    "Click to make this bigger or smaller")
        band, bar = found
        words = "%s GHz channel %d (%d MHz)\n%d network%s in the last half minute" % (
            band, channel(bar.freq), bar.freq, bar.near, "" if bar.near == 1 else "s")
        if bar.radio:
            words += "\n%s is on it now" % bar.radio
        elif bar.seen is not None:
            words += "\n%s %s ago" % ("Visited" if self.pooled else "Last heard",
                                      seconds(max(0.0, self.clock() - bar.seen)))
        return words
