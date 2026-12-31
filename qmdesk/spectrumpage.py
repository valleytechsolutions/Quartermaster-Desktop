"""Spectrum: what is on the air across a band. A chart of the last sweep with the strongest each slice ever was
held above it, a waterfall of the last two minutes, and the signals that stand out, which one tap hands to Radio.
rtl_power does the measuring (spectrum.py). Receive only."""

import math
import time

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (QBoxLayout, QComboBox, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem,
                               QSizePolicy, QVBoxLayout, QWidget)

from . import listen, spectrum, theme
from .pages import page_layout
from .widgets import Chip, ElideLabel, EmptyHint, Page, button, card, label, stack

LEFT, RIGHT = 42, 10        # room for the dB numbers beside the chart; the waterfall keeps the same, to line up


def _write(p, rect, text, color, size=8, align=Qt.AlignmentFlag.AlignLeft, mono=False):
    p.setPen(QColor(color))
    p.setFont(theme.mono_font(size) if mono else theme.ui_font(size))
    p.drawText(rect, int(align | Qt.AlignmentFlag.AlignVCenter), text)


def nice_step(span, most):
    """A round step (1, 2 or 5 times a power of ten) that puts at most `most` marks across span."""
    raw = span / float(max(1, most))
    step = 10 ** math.floor(math.log10(raw)) if raw > 0 else 1.0
    for times in (1, 2, 5, 10):
        if step * times >= raw:
            return step * times
    return step * 10


def mhz_label(mhz, step):
    places = 0 if step >= 1 else 1 if step >= 0.1 else 2 if step >= 0.01 else 3
    return "%.*f" % (places, mhz)


class SpectrumChart(QWidget):
    """The last sweep, filled, with the peaks held as a thin line over it. Tap it to mark a frequency."""

    picked = Signal(float)      # Hz, where it was tapped
    wanted = Signal(float)      # Hz, tapped twice: listen there

    def __init__(self, parent=None):
        super().__init__(parent)
        self.lo = self.hi = None
        self.current = self.peak = None
        self.floor = None
        self.marker = None
        self.clean = None       # the sweep of the place marked clean, drawn as a green dashed line
        self.range = None       # (lowest, highest) dB drawn, kept steady while the sweeps come
        self.hint = ""
        self.setMinimumHeight(96)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setCursor(Qt.CursorShape.CrossCursor)

    def area(self):
        return QRectF(LEFT, 8, max(10, self.width() - LEFT - RIGHT), max(10, self.height() - 8 - 20))

    def set(self, lo, hi, current, peak):
        if (lo, hi) != (self.lo, self.hi):
            self.range = None
        self.lo, self.hi, self.current, self.peak = lo, hi, current, peak
        if current is not None:
            self.floor = spectrum.noise_floor(current)
            top = float(np.max(peak if peak is not None else current))
            want = (10.0 * math.floor((self.floor - 6.0) / 10.0), 10.0 * math.ceil((top + 3.0) / 10.0))
            want = (want[0], max(want[1], want[0] + 30.0))
            # Only as much as the signals need: the scale moves when they leave it, or shrink far inside it.
            if self.range is None or want[0] < self.range[0] or want[1] > self.range[1] or \
                    self.range[1] - want[1] >= 20.0 or want[0] - self.range[0] >= 20.0:
                self.range = want
        self.update()

    def clear(self, hint=""):
        self.current = self.peak = self.floor = self.range = None
        self.hint = hint
        self.update()

    def x_of(self, hz, area):
        return area.left() + area.width() * (hz - self.lo) / float(self.hi - self.lo)

    def hz_at(self, x):
        area = self.area()
        share = max(0.0, min(1.0, (x - area.left()) / area.width()))
        return self.lo + share * (self.hi - self.lo)

    def mousePressEvent(self, event):
        if self.lo is not None and event.button() == Qt.MouseButton.LeftButton:
            self.picked.emit(self.hz_at(event.position().x()))

    def mouseDoubleClickEvent(self, event):
        if self.lo is not None and event.button() == Qt.MouseButton.LeftButton:
            self.wanted.emit(self.hz_at(event.position().x()))

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        area = self.area()
        if self.lo is None or self.current is None or self.range is None:
            _write(p, QRectF(self.rect()), self.hint, theme.FAINT, 9.5, Qt.AlignmentFlag.AlignHCenter)
            p.end()
            return
        low, high = self.range

        def y_of(db):
            return area.bottom() - area.height() * (min(max(db, low), high) - low) / (high - low)

        # The grid: dB across, MHz down.
        step = 10.0 if (high - low) / 10.0 * 16 <= area.height() else 20.0
        db = low
        while db <= high + 0.1:
            y = y_of(db)
            p.setPen(QPen(QColor(theme.LINE), 1))
            p.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
            _write(p, QRectF(0, y - 8, LEFT - 6, 16), "%d" % db, theme.FAINT, 7.5, Qt.AlignmentFlag.AlignRight)
            db += step
        lo_mhz, hi_mhz = self.lo / 1e6, self.hi / 1e6
        every = nice_step(hi_mhz - lo_mhz, max(2, int(area.width() // 70)))
        mark = math.ceil(lo_mhz / every - 1e-9) * every
        while mark <= hi_mhz + every * 1e-6:
            x = self.x_of(mark * 1e6, area)
            p.setPen(QPen(QColor(theme.LINE), 1, Qt.PenStyle.DotLine))
            p.drawLine(QPointF(x, area.top()), QPointF(x, area.bottom()))
            text = mhz_label(mark, every)
            wide = p.fontMetrics().horizontalAdvance(text) + 8
            left = min(max(x - wide / 2.0, area.left() - 4.0), self.width() - wide)   # clear of "MHz"
            _write(p, QRectF(left, area.bottom() + 3, wide, 16), text, theme.MUTED, 7.5,
                   Qt.AlignmentFlag.AlignHCenter)
            mark += every
        _write(p, QRectF(0, area.bottom() + 3, LEFT - 6, 16), "MHz", theme.FAINT, 7, Qt.AlignmentFlag.AlignRight)

        count = len(self.current)
        xs = area.left() + area.width() * (np.arange(count) + 0.5) / count
        # The sweep now: filled down to the bottom.
        shape = QPolygonF([QPointF(area.left(), area.bottom())] +
                          [QPointF(float(x), y_of(float(v))) for x, v in zip(xs, self.current)] +
                          [QPointF(area.right(), area.bottom())])
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.qcolor(theme.CYAN, 70))
        p.drawPolygon(shape)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(theme.CYAN), 1.3))
        p.drawPolyline(QPolygonF([QPointF(float(x), y_of(float(v))) for x, v in zip(xs, self.current)]))
        if self.peak is not None:
            p.setPen(QPen(theme.qcolor(theme.GOLD, 215), 1.0))
            p.drawPolyline(QPolygonF([QPointF(float(x), y_of(float(v))) for x, v in zip(xs, self.peak)]))
        if self.clean is not None and len(self.clean) == count:
            p.setPen(QPen(QColor(theme.GREEN), 1.2, Qt.PenStyle.DashLine))
            p.drawPolyline(QPolygonF([QPointF(float(x), y_of(float(v))) for x, v in zip(xs, self.clean)]))
        if self.floor is not None:
            y = y_of(self.floor)
            p.setPen(QPen(QColor(theme.FAINT), 1, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
        if self.marker is not None and self.lo <= self.marker <= self.hi:
            x = self.x_of(self.marker, area)
            p.setPen(QPen(QColor(theme.GOLD), 1.4))
            p.drawLine(QPointF(x, area.top()), QPointF(x, area.bottom()))
            text = "%s MHz" % spectrum.mhz_text(self.marker)
            p.setFont(theme.mono_font(8, True))
            wide = p.fontMetrics().horizontalAdvance(text) + 10
            left = x + 5 if x + 5 + wide <= area.right() else x - 5 - wide
            box = QRectF(left, area.top() + 2, wide, 16)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.qcolor(theme.PANEL, 225))
            p.drawRoundedRect(box, 4, 4)
            p.setPen(QColor(theme.GOLD))
            p.drawText(box, int(Qt.AlignmentFlag.AlignCenter), text)
        p.end()


def ramp():
    """256 colours from the quietest to the strongest, in the colours of the theme that is on."""
    stops = ((0.0, theme.PANEL), (0.22, theme.BLUE), (0.48, theme.CYAN), (0.68, theme.GREEN), (0.85, theme.YELLOW),
             (1.0, theme.RED))
    table = np.zeros(256, dtype=np.uint32)
    for i in range(256):
        t = i / 255.0
        for (t0, c0), (t1, c1) in zip(stops[:-1], stops[1:]):
            if t <= t1:
                c = QColor(theme.mix(c1, c0, (t - t0) / (t1 - t0)))
                table[i] = (255 << 24) | (c.red() << 16) | (c.green() << 8) | c.blue()
                break
    return table


class Waterfall(QWidget):
    """The sweeps of the last two minutes, the newest on top: a signal that comes and goes shows as a broken line."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows = []
        self.range = None
        self._image = self._bytes = None
        self._colors = None
        self.setMinimumHeight(54)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set(self, rows, db_range):
        self.rows, self.range = rows, db_range
        self._image = None
        self.update()

    def clear(self):
        self.set([], None)

    def image(self):
        if self._image is None and self.rows and self.range is not None:
            if self._colors is None:
                self._colors = ramp()
            low, high = self.range
            levels = np.stack(self.rows[::-1])
            share = np.clip((levels - low) / max(1.0, high - low), 0.0, 1.0)
            pixels = np.ascontiguousarray(self._colors[(share * 255).astype(np.uint8)])
            self._bytes = pixels.tobytes()
            self._image = QImage(self._bytes, pixels.shape[1], pixels.shape[0], pixels.shape[1] * 4,
                                 QImage.Format.Format_RGB32)
        return self._image

    def paintEvent(self, event):
        p = QPainter(self)
        area = QRectF(LEFT, 0, max(10, self.width() - LEFT - RIGHT), self.height())
        p.fillRect(area, QColor(theme.PANEL))
        image = self.image()
        if image is not None:
            # Each sweep is at least two pixels high, and the rows fill down from the top as they come.
            high = min(area.height(), max(len(self.rows) * 2.0, area.height() * len(self.rows) / spectrum.HISTORY))
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, image.width() > area.width())
            p.drawImage(QRectF(area.left(), area.top(), area.width(), high), image)
            _write(p, QRectF(0, 0, LEFT - 6, 14), "now", theme.FAINT, 7, Qt.AlignmentFlag.AlignRight)
        p.setPen(QPen(QColor(theme.LINE), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(area.adjusted(0, 0, -1, -1))
        p.end()


CLEAN_SWEEPS = 3            # sweeps a place is watched before it can be marked clean


def fmt_day(epoch):
    return time.strftime("%d %b %H:%M", time.localtime(epoch))


class SpectrumPage(Page):
    title = "Spectrum"

    def __init__(self, ctl, parent=None):
        super().__init__(ctl, parent)
        lay = page_layout(self)
        lay.setSpacing(8)
        self.help = label("See what is on the air across a band: the sweep now, the strongest each frequency has "
                          "been, and a waterfall of the last two minutes. Tap a signal and press Listen here to "
                          "hear it on the Radio tab. It only receives.", "help", 9.5, wrap=True)
        lay.addWidget(self.help)

        # What to look at: a band of the list, or your own start and end.
        self.controls = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.controls.setSpacing(8)
        first = QHBoxLayout()
        first.setSpacing(8)
        self.band = QComboBox()
        self.band.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.band.setMinimumContentsLength(14)
        for key, name, lo, hi, _mode, _raster in spectrum.BANDS:
            self.band.addItem("%s  ·  %g–%g MHz" % (name, lo, hi), key)
        self.band.addItem("Your own start and end", spectrum.CUSTOM)
        self.band.setToolTip("The band to look at")
        first.addWidget(self.band, 1)
        self.start_mhz, self.end_mhz = QLineEdit(), QLineEdit()
        for box, hint in ((self.start_mhz, "Start MHz"), (self.end_mhz, "End MHz")):
            box.setPlaceholderText(hint)
            box.setToolTip("%s, from %g to %g, at most %d MHz apart" % (hint, listen.LOW_MHZ, listen.HIGH_MHZ,
                                                                         spectrum.MAX_SPAN_HZ // 10**6))
            box.setMinimumWidth(64)
            box.setMaximumWidth(96)
            box.returnPressed.connect(self.start)
            first.addWidget(box)
        self.controls.addLayout(first, 1)
        second = QHBoxLayout()
        second.setSpacing(8)
        self.gain = QComboBox()
        for value in listen.GAINS:
            self.gain.addItem("Gain: automatic" if value == "auto" else "Gain: %s dB" % value, value)
        self.gain.setToolTip("How much the stick amplifies. Automatic suits most bands; less helps beside a strong "
                             "station.")
        second.addWidget(self.gain)
        second.addStretch(1)
        self.b_reset = button("Reset peaks", None, self.reset_peaks)
        self.b_reset.setToolTip("Forget the strongest values held so far (the thin line) and hold from now")
        second.addWidget(self.b_reset)
        self.b_save = button("Save", None, self.save)
        self.b_save.setToolTip("Write the sweep now and the peaks held to a CSV file")
        second.addWidget(self.b_save)
        self.controls.addLayout(second)
        lay.addLayout(self.controls)

        status = QHBoxLayout()
        status.setSpacing(8)
        self.state = Chip("Not scanning")
        status.addWidget(self.state)
        self.note = ElideLabel("")
        self.note.setObjectName("muted")
        self.note.setFont(theme.ui_font(9))
        status.addWidget(self.note, 1)
        lay.addLayout(status)

        # The pictures, and the signals that stand out beside them (under them on a portrait screen).
        self.body = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.body.setSpacing(10)
        pictures = QVBoxLayout()
        pictures.setSpacing(4)
        self.chart = SpectrumChart()
        self.chart.picked.connect(self.mark)
        self.chart.wanted.connect(self._listen_at)
        pictures.addWidget(self.chart, 3)
        self.fall = Waterfall()
        pictures.addWidget(self.fall, 2)
        self.body.addLayout(pictures, 1)
        self.side, sl = card(margins=(10, 8, 10, 10), spacing=6)
        head = QHBoxLayout()
        self.list_title = label("STRONGEST", "section", 9)
        head.addWidget(self.list_title)
        head.addStretch(1)
        self.floor_note = label("", "muted", 8.5)
        self.floor_note.setToolTip("The noise floor: the level most of the band sits at")
        head.addWidget(self.floor_note)
        sl.addLayout(head)
        self.list = QListWidget()
        self.list.setFont(theme.mono_font(10))
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setMinimumHeight(74)
        self.list.itemSelectionChanged.connect(self._row_picked)
        self.list.itemDoubleClicked.connect(lambda _item: self.listen_here())
        self.list_hint = EmptyHint(self.list, "Signals that stand 6 dB or more above the noise show here.")
        sl.addWidget(self.list, 1)
        self.b_hear = button("Listen here", "primary", self.listen_here)
        self.b_hear.setMinimumHeight(36)
        sl.addWidget(self.b_hear)
        # Counter-surveillance: remember a place you trust, then whatever is new elsewhere stands out.
        self.b_clean = button("Mark clean", None, self.toggle_clean)
        self.b_clean.setToolTip("In a place you trust, after a few sweeps: remember what is on the air here. Then "
                                "sweep anywhere else on the same band, and every signal that was not here is "
                                "listed in red as new. A bug sweep band covers 500 MHz at a time.")
        self.b_clean.setMinimumHeight(34)
        both = QHBoxLayout()
        both.setSpacing(6)
        self.b_live = button("Waterfall", None, self.open_waterfall)
        self.b_live.setToolTip("Look at the marked signal live on the Waterfall tab, and hear it there")
        self.b_live.setMinimumHeight(34)
        for b in (self.b_live, self.b_clean):
            b.setStyleSheet("padding: 6px 4px;")
            both.addWidget(b, 1)
        sl.addLayout(both)
        self.body.addWidget(self.side)
        lay.addLayout(self.body, 1)

        self.b_scan = button("Scan", "primary", self.toggle)
        self.marker = None          # Hz: the signal tapped, in the list or on the chart
        self.clean = spectrum.Clean(None if ctl.demo else ctl.root / "spectrum" / "clean.json")
        self._clean_now = None      # the clean sweep the scan is compared with, or None
        self._new = 0               # signals that were not in the clean place
        self._peaks = []
        self._drawn = (None, -1)    # the scan and the sweep last drawn
        # Sweeps come once a second; looked for a few times a second while the tab is on screen and scanning.
        self.timer = QTimer(self)
        self.timer.setInterval(300)
        self.timer.timeout.connect(self._tick)
        self.band.activated.connect(self._band_picked)
        self.gain.activated.connect(lambda _i: self._save())
        self._load()
        self.set_shape(self.shape)

    # Settings kept between runs
    def _load(self):
        prefs = self.ctl.prefs
        self.band.setCurrentIndex(max(0, self.band.findData(prefs.get("spectrum_band", "fm"))))
        self.start_mhz.setText(str(prefs.get("spectrum_start") or ""))
        self.end_mhz.setText(str(prefs.get("spectrum_end") or ""))
        self.gain.setCurrentIndex(max(0, self.gain.findData(str(prefs.get("spectrum_gain") or "auto"))))
        self._show_custom()

    def _save(self):
        prefs = self.ctl.prefs
        for key, value in (("spectrum_band", self.band.currentData()), ("spectrum_start", self.start_mhz.text().strip()),
                           ("spectrum_end", self.end_mhz.text().strip()), ("spectrum_gain", self.gain.currentData())):
            if prefs.get(key) != value:
                prefs.set(key, value)

    def _show_custom(self):
        own = self.band.currentData() == spectrum.CUSTOM
        self.start_mhz.setVisible(own)
        self.end_mhz.setVisible(own)

    def _band_picked(self, _index):
        self._show_custom()
        if self.band.currentData() == spectrum.CUSTOM:
            self.start_mhz.setFocus()
        elif self.ctl.scanning_spectrum():
            self.start()            # another band while scanning: look at that one now
        self._save()

    def wanted_range(self):
        """(start Hz, end Hz) of what is chosen. ValueError says what is wrong with a typed range."""
        key = self.band.currentData()
        if key == spectrum.CUSTOM:
            return spectrum.custom_range(self.start_mhz.text(), self.end_mhz.text())
        return spectrum.band_range(key)

    # Scanning
    def actions(self):
        return [self.b_scan]

    def toggle(self):
        if self.ctl.scanning_spectrum():
            self.stop()
        else:
            self.start()

    def start(self):
        try:
            lo, hi = self.wanted_range()
        except ValueError as exc:
            self.window().toast(str(exc), theme.AMBER, 6)
            return
        self._save()
        why = self.ctl.start_spectrum(lo, hi, self.gain.currentData(), self.band.currentData())
        if why:
            self.window().toast(why, theme.AMBER, 7)
        else:
            self.marker = None
            self.chart.marker = None
        self.refresh()

    def stop(self):
        self.ctl.stop_spectrum()
        self.refresh()

    def reset_peaks(self):
        scan = self.ctl.spectrum
        if scan is None or scan.data.current is None:
            self.window().toast("Nothing held yet: press Scan first", theme.AMBER)
            return
        scan.data.reset_peaks()
        self._drawn = (None, -1)
        self.refresh()

    def save(self):
        scan = self.ctl.spectrum
        if scan is None:
            self.window().toast("Nothing to save yet: press Scan first", theme.AMBER)
            return
        try:
            path = scan.save(self.ctl.root / "spectrum")
        except ValueError as exc:
            self.window().toast(str(exc), theme.AMBER)
            return
        except OSError as exc:
            self.window().toast("Could not save: %s" % (exc.strerror or exc), theme.RED, 6)
            return
        self.window().toast("Saved %s" % path.name)
        self.saved = path

    saved = None

    def _clean_for(self, scan):
        data = scan.data
        return self.clean.get(data.lo, data.hi, data.bin, data.count)

    def toggle_clean(self):
        """Mark the place clean with what the scan has held so far, or forget the place marked for this band."""
        scan = self.ctl.spectrum
        if scan is None:
            self.window().toast("Scan first: a place is marked clean from its sweeps", theme.AMBER)
            return
        data = scan.data
        clean, _when = self._clean_for(scan)
        if clean is not None:
            self.clean.forget(data.lo, data.hi, data.bin, data.count)
            self.window().toast("Forgot the clean place for this band")
        else:
            current, peak, _history, count = data.snapshot()
            if current is None or count < CLEAN_SWEEPS:
                self.window().toast("Let it sweep %d times first, so whatever comes and goes here is caught" %
                                    CLEAN_SWEEPS, theme.AMBER, 6)
                return
            self.clean.mark(data.lo, data.hi, data.bin, peak if peak is not None else current)
            self.window().toast("Marked clean. Sweep the place to check on the same band: what is new shows red.")
        self._drawn = (None, -1)
        self.refresh()

    # A signal, and hearing it
    def mark(self, hz):
        """A tap on the chart: the signal of the list nearest to it, or the very frequency tapped."""
        scan = self.ctl.spectrum
        if scan is None:
            return
        near = min(self._peaks, key=lambda peak: abs(peak["hz"] - hz), default=None)
        if near is not None and abs(near["hz"] - hz) <= (scan.hi - scan.lo) * 0.02:
            hz = near["hz"]
        self.marker = hz
        self.chart.marker = hz
        self.chart.update()
        self._select_marker()
        self._hear_button()

    def _row_picked(self):
        row = self.list.currentRow()
        if 0 <= row < len(self._peaks) and self.list.selectedItems():
            self.marker = self.chart.marker = self._peaks[row]["hz"]
            self.chart.update()
        self._hear_button()

    def _select_marker(self):
        self.list.blockSignals(True)
        row = next((i for i, peak in enumerate(self._peaks) if self.marker is not None and
                    abs(peak["hz"] - self.marker) < 1.0), -1)
        if row >= 0:
            self.list.setCurrentRow(row)
        else:
            self.list.clearSelection()
            self.list.setCurrentRow(-1)
        self.list.blockSignals(False)

    def _hear_button(self):
        scan = self.ctl.spectrum
        band = scan.band if scan is not None else self.band.currentData()
        nothing = band in spectrum.BAND and spectrum.BAND[band][3] is None
        if nothing:
            self.b_hear.setText("Nothing to hear here")
            self.b_hear.setToolTip("Aircraft send data at 1090 MHz, not sound: the Aircraft tab reads it.")
        elif self.marker is not None:
            text, _mode = spectrum.tune_for(self.marker, band)
            self.b_hear.setText("Listen at %s MHz" % text)
            self.b_hear.setToolTip("Stop the scan and hear this frequency on the Radio tab")
        else:
            self.b_hear.setText("Listen here")
            self.b_hear.setToolTip("Tap a signal first, in the list or on the chart")
        self.b_hear.setEnabled(self.marker is not None and not nothing)

    def _listen_at(self, hz):
        self.mark(hz)
        self.listen_here()

    def listen_here(self):
        """Hand the marked signal to Radio: the scan stops, so the stick is free, and Radio tunes to it."""
        scan = self.ctl.spectrum
        if self.marker is None or scan is None:
            self.window().toast("Tap a signal first, in the list or on the chart", theme.AMBER)
            return
        text, mode = spectrum.tune_for(self.marker, scan.band)
        if text is None:
            self.window().toast("Nothing to hear at 1090 MHz: the Aircraft tab reads what planes send there.",
                                theme.AMBER, 6)
            return
        self.ctl.stop_spectrum()
        window = self.window()
        radio = window.pages["Radio"]
        window.open_page("Radio")
        radio.tune(text, mode)

    def open_waterfall(self):
        """The marked signal, or the middle of the band, live: the scan stops, so the stick is free."""
        scan = self.ctl.spectrum
        band = scan.band if scan is not None else self.band.currentData()
        hz = self.marker
        if hz is None:
            try:
                hz = sum(self.wanted_range()) // 2
            except ValueError as exc:
                self.window().toast(str(exc), theme.AMBER, 6)
                return
        text, mode = spectrum.tune_for(hz, band)
        self.ctl.stop_spectrum()
        window = self.window()
        live = window.pages["Waterfall"]
        window.open_page("Waterfall")
        live.listen_to(round(float(text) * 1e6) if text else int(hz), mode or "fm")

    # Drawing
    def _tick(self):
        if not self.isVisible() or not self.ctl.scanning_spectrum():
            self.timer.stop()
        self._draw()

    def hideEvent(self, event):
        super().hideEvent(event)
        self.timer.stop()

    def set_shape(self, shape):
        """Portrait: the choices in two rows and the signals under the pictures. A short screen drops the words
        on top, so the pictures keep the room."""
        super().set_shape(shape)
        narrow = shape == "narrow"
        stack(self.controls, narrow)
        stack(self.body, narrow)
        self.side.setMinimumWidth(0 if narrow else 214)
        self.side.setMaximumWidth(16777215 if narrow else 260)
        self._list_height()
        self.side.setSizePolicy(QSizePolicy.Policy.Preferred,
                                QSizePolicy.Policy.Maximum if narrow else QSizePolicy.Policy.Preferred)

    def _list_height(self):
        """The pictures come first. A short screen drops the words on top; a small portrait one drops them too
        and keeps the list of signals to a few rows, which scroll."""
        small = self.shape == "narrow" and self.height() < 700
        self.help.setVisible(self.shape != "short" and not small)
        if self.shape == "narrow":
            self.list.setMaximumHeight(118 if small else 150 if self.height() < 800 else 262)
        else:
            self.list.setMaximumHeight(16777215)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._list_height()

    def _draw(self):
        scan = self.ctl.spectrum
        if scan is None:
            return
        current, peak, history, count = scan.data.snapshot()
        if self._drawn == (scan, count):
            return
        self._drawn = (scan, count)
        if current is None:
            self.chart.lo, self.chart.hi = scan.lo, scan.hi
            self.chart.clear("Waiting for the first sweep…" if scan.state == "running" else "")
            self.fall.clear()
            self._peaks = []
            self.list.clear()
            return
        self.chart.set(scan.lo, scan.hi, current, peak)
        floor = spectrum.noise_floor(current)
        # A little above the floor is still the quietest colour, so the noise does not sparkle.
        self.fall.set(history, (floor + 3.0, max(self.chart.range[1], floor + 13.0)))
        self.floor_note.setText("floor %.0f dB" % floor)
        clean, when = self._clean_for(scan)
        self._clean_now = clean
        self.chart.clean = clean
        if clean is not None:
            where = scan.data.where if scan.data.where is not None else scan.data.freqs
            self._peaks = spectrum.new_signals(current, clean, where)
            self._new = len(self._peaks)
            self.list_title.setText("NEW HERE")
            self.list_title.setToolTip("Signals at least %d dB stronger than in the place marked clean%s" % (
                spectrum.NEW_OVER_DB, " on %s" % fmt_day(when) if when else ""))
            self.list_hint.source = "Nothing new: everything on the air here was in the place marked clean."
        else:
            self._peaks = scan.data.peaks()
            self._new = 0
            self.list_title.setText("STRONGEST")
            self.list_title.setToolTip("")
            self.list_hint.source = "Signals that stand 6 dB or more above the noise show here."
        self.list.blockSignals(True)
        self.list.clear()
        for found in self._peaks:
            if clean is not None:
                item = QListWidgetItem("%9s MHz  %3s new" % (spectrum.mhz_text(found["hz"]), "+%.0f" % found["over"]))
                item.setForeground(QColor(theme.RED))
                item.setToolTip("%.1f dB now, %.0f dB stronger than in the place marked clean. Tap it and press "
                                "Listen to hear it; walk around with the scan running and watch it rise as you "
                                "get closer." % (found["db"], found["over"]))
            else:
                item = QListWidgetItem("%9s MHz  %3s dB" % (spectrum.mhz_text(found["hz"]), "+%.0f" % found["over"]))
                item.setToolTip("%.1f dB, %.0f dB above the noise floor" % (found["db"], found["over"]))
            self.list.addItem(item)
        self.list.blockSignals(False)
        self._select_marker()

    def refresh(self):
        ctl, scan = self.ctl, self.ctl.spectrum
        on = ctl.scanning_spectrum()
        self.b_scan.setText("Stop" if on else "Scan")
        name = "danger" if on else "primary"
        if self.b_scan.objectName() != name:
            self.b_scan.setObjectName(name)
            self.b_scan.style().unpolish(self.b_scan)
            self.b_scan.style().polish(self.b_scan)
        if on and self.isVisible() and not self.timer.isActive():
            self.timer.start()
        if scan is None:
            self.b_clean.setText("Mark clean")
            self.state.set("Not scanning")
            self.note.setText(ctl.spectrum_note or "Pick a band and press Scan.")
            if self.chart.current is None:
                self.chart.hint = "Pick a band and press Scan."
                self.chart.update()
            self._hear_button()
            return
        st = scan.status()
        span = "%s–%s MHz in %s slices" % (spectrum.mhz_text(st["lo"]), spectrum.mhz_text(st["hi"]),
                                           "%g kHz" % (st["bin"] / 1000.0) if st["bin"] < 10**6 else
                                           "%g MHz" % (st["bin"] / 1e6))
        clean, _when = self._clean_for(scan)
        self.b_clean.setText("Forget clean" if clean is not None else "Mark clean")
        if on:
            new = clean is not None and self._new
            self.state.set("%d new" % self._new if new else "Scanning", "bad" if new else "ok")
            words = ["Stick %d" % (st["index"] + 1), span]
            words.append("sweep %d" % st["sweeps"] if st["sweeps"] else
                         "first sweep %d%%" % round(st["progress"] * 100))
            if clean is not None:
                words.append("compared with the place marked clean")
            self.note.setText("  ·  ".join(words))
        elif st["state"] in ("failed", "missing"):
            self.state.set("Stopped", "bad")
            self.note.setText(st["error"] or "rtl_power stopped")
        else:
            self.state.set("Stopped")
            self.note.setText(ctl.spectrum_note or "%s  ·  %d sweep%s. Save keeps them; Scan looks again." % (
                span, st["sweeps"], "" if st["sweeps"] == 1 else "s"))
        self._draw()
        self._hear_button()
