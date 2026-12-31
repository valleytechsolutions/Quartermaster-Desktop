"""Waterfall: a live receiver, the way SDR programs are laid out. The spectrum and the waterfall move many times a
second; click a signal to hear it, drag the edges of its channel, turn the dial, keep frequencies in a list, scan,
record sound or everything received, and play a recording back. receiver.py does the work. Receive only."""

import math
import time

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QBoxLayout, QButtonGroup, QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout,
                               QLineEdit, QListWidget, QListWidgetItem, QScrollArea, QSizePolicy, QSlider, QSpinBox,
                               QStackedWidget, QVBoxLayout, QWidget)

from . import bookmarks, dsp, listen, popups, receiver, sdrset, theme
from .waterfall import PALETTES, Dial, Meter, Scope, hz_text
from .widgets import Chip, ElideLabel, EmptyHint, Page, button, label

FRAME_MS = 40
PANEL_WIDTH = 272
STEPS = (1, 10, 100, 500, 1_000, 2_500, 5_000, 6_250, 8_330, 9_000, 10_000, 12_500, 25_000, 50_000, 100_000, 200_000)
AMERICA = ("US", "CA", "MX", "KR", "BR", "")
# Ranges to scan: key: (name, from MHz, to MHz, step kHz, mode)
RANGES = {
    "airband": ("Airband", 118.0, 136.975, 25.0, "am"),
    "2m": ("2 m ham", 144.0, 148.0, 5.0, "fm"),
    "vhf": ("VHF two-way", 150.8, 156.0, 7.5, "fm"),
    "marine": ("Marine VHF", 156.05, 162.0, 25.0, "fm"),
    "milair": ("Military air", 225.0, 400.0, 25.0, "am"),
    "70cm": ("70 cm ham", 440.0, 450.0, 12.5, "fm"),
    "uhf": ("UHF two-way", 450.0, 470.0, 12.5, "fm"),
    "frs": ("FRS / GMRS", 462.55, 467.725, 12.5, "fm"),
    "ps800": ("800 MHz two-way", 851.0, 861.0, 12.5, "fm"),
    "fm": ("FM radio", 88.1, 107.9, 200.0, "wbfm"),
}


def step_text(hz):
    return "%d Hz" % hz if hz < 1000 else "%g kHz" % (hz / 1000.0)


def rate_text(rate):
    return "%g MHz" % (rate / 1e6)


def size_text(count):
    return "%.1f GB" % (count / 1e9) if count >= 1e9 else "%.0f MB" % (count / 1e6)


class FrequencyEdit(QLineEdit):
    """Where a frequency is typed. Escape leaves it as it was."""

    def __init__(self, done):
        super().__init__()
        self.done = done
        self.setPlaceholderText("MHz, such as 101.1")
        self.returnPressed.connect(lambda: self.done(self.text()))

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.done("")
        else:
            super().keyPressEvent(event)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        if self.isVisible() and event.reason() != Qt.FocusReason.PopupFocusReason:
            self.done("")


class ReceiverPage(Page):
    title = "Waterfall"

    def __init__(self, ctl, parent=None):
        super().__init__(ctl, parent)
        prefs = ctl.prefs
        self.marks = bookmarks.Bookmarks(None if ctl.demo else ctl.root / "spectrum" / "bookmarks.json")
        self.hz = int(prefs.get("rx_hz") or 101_100_000)
        self.mode = prefs.get("rx_mode") if prefs.get("rx_mode") in dsp.MODES else "wbfm"
        self.width_hz = dsp.clean_width(self.mode, prefs.get("rx_width"))
        self.squelch = prefs.get("rx_squelch")
        self.playing = ""               # the IQ recording being played, instead of a receiver
        self._seen = (None, 0)          # the receiver and the number of the last spectrum taken from it
        self._filling = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 10)
        lay.setSpacing(6)

        # The dial, the meter, and what is heard.
        self.top = QHBoxLayout()
        self.top.setSpacing(12)
        self.dial = Dial()
        self.dial.turned.connect(self.tune)
        self.dial.typing.connect(self.type_frequency)
        self.top.addWidget(self.dial)
        self.edit = FrequencyEdit(self._typed)
        self.edit.setFont(theme.mono_font(15, True))
        self.edit.hide()
        self.top.addWidget(self.edit)
        self.meter = Meter()
        self.meter.squelched.connect(self.set_squelch)
        self.top.addWidget(self.meter, 1)
        self.state = Chip("Off")
        self.top.addWidget(self.state, 0, Qt.AlignmentFlag.AlignVCenter)
        lay.addLayout(self.top)
        self.note = ElideLabel("")
        self.note.setObjectName("muted")
        self.note.setFont(theme.ui_font(9.5))
        lay.addWidget(self.note)

        self.body = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.body.setSpacing(8)
        self.scope = Scope()
        self.scope.bands_in = bookmarks.bands_between
        self.scope.marks_in = self.marks.between
        self.scope.tuned.connect(self._tuned)
        self.scope.widened.connect(self.set_width)
        self.scope.moved.connect(self._moved)
        self.scope.stepped.connect(self._stepped)
        self.scope.zoomed.connect(self._zoomed)
        self.body.addWidget(self.scope, 1)

        self.panel = QFrame()
        self.panel.setObjectName("card")
        self.panel.setStyleSheet(
            "QCheckBox::indicator { border: 1px solid %s; border-radius: 4px; background: %s; }"
            "QCheckBox::indicator:checked { border-color: %s; background: %s; }" % (
                theme.FAINT, theme.RAISED, theme.GOLD, theme.GOLD))
        pl = QVBoxLayout(self.panel)
        pl.setContentsMargins(8, 8, 8, 8)
        pl.setSpacing(6)
        self.pills, self._columns = QGridLayout(), 0
        self.pills.setSpacing(4)
        pl.addLayout(self.pills)
        self.pages = QStackedWidget()
        pl.addWidget(self.pages, 1)
        self.pill_buttons, self.sections = {}, {}
        group = QButtonGroup(self)
        group.setExclusive(True)
        for name, build in (("Tune", self._build_tune), ("View", self._build_view), ("List", self._build_list),
                            ("Scan", self._build_scan), ("Record", self._build_record), ("Source", self._build_source)):
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            inside = QWidget()
            column = QVBoxLayout(inside)
            column.setContentsMargins(2, 2, 8, 2)
            column.setSpacing(7)
            build(column)
            column.addStretch(1)
            scroll.setWidget(inside)
            self.sections[name] = scroll
            self.pages.addWidget(scroll)
            b = button(name, "filter", lambda _=False, n=name: self.open_section(n), checkable=True)
            b.setMinimumSize(40, 30)             # six in a row on a phone-sized screen, too
            b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            group.addButton(b)
            self.pill_buttons[name] = b
        self.body.addWidget(self.panel)
        lay.addLayout(self.body, 1)

        self.b_run = button("Start", "primary", self.toggle)
        self.b_mute = button("Mute", None, self.toggle_mute, checkable=True)
        self.b_mute.setToolTip("Silence the speaker. What is recorded is not changed")
        self.b_record = button("Record", None, self.toggle_sound)
        self.b_record.setToolTip("Keep what you hear. The Record section has more, and Recordings has what was kept")
        self.b_panel = button("Controls", None, self.toggle_panel, checkable=True)
        self.b_panel.setToolTip("Show or hide the controls beside the waterfall")
        self.b_panel.setChecked(bool(prefs.get("rx_panel", True)))
        self.timer = QTimer(self)
        self.timer.setInterval(FRAME_MS)
        self.timer.timeout.connect(self._frame)
        self._last_words = 0.0
        self.open_section("Tune")
        self._pills(3)
        self._load()
        self._show_channel()
        self.set_shape(self.shape)

    # The controls
    @staticmethod
    def _name(text):
        return label(text, "muted", 9)

    def _slider(self, low, high, moved, released=None):
        s = QSlider(Qt.Orientation.Horizontal)
        s.setRange(low, high)
        s.setMinimumHeight(26)
        s.valueChanged.connect(moved)
        if released is not None:
            s.sliderReleased.connect(released)
        return s

    def _named(self, column, text, widget, value=None):
        """A name with its value beside it, and the control under them."""
        head = QHBoxLayout()
        head.addWidget(self._name(text))
        head.addStretch(1)
        if value is not None:
            head.addWidget(value)
        column.addLayout(head)
        column.addWidget(widget)

    @staticmethod
    def _combo():
        box = QComboBox()
        box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        box.setMinimumContentsLength(8)
        return box

    def _check(self, text, key, changed=None, tip=""):
        box = QCheckBox(text)
        box.setFont(theme.ui_font(9.5))
        box.setMinimumHeight(24)
        box.setToolTip(tip)
        box.setChecked(bool(self.ctl.prefs.get(key)))

        def keep(on):
            self.ctl.prefs.set(key, bool(on))
            if changed is not None:
                changed(bool(on))
        box.toggled.connect(keep)
        return box

    def _build_tune(self, column):
        grid = QGridLayout()
        grid.setSpacing(4)
        self.mode_buttons = {}
        group = QButtonGroup(self)
        for i, key in enumerate(dsp.MODE_ORDER):
            b = button(dsp.MODES[key][0], "filter", lambda _=False, k=key: self.set_mode(k), checkable=True)
            b.setToolTip(dsp.MODES[key][1])
            b.setMinimumHeight(30)
            b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            group.addButton(b)
            self.mode_buttons[key] = b
            grid.addWidget(b, i // 4, i % 4)
        column.addLayout(grid)
        self.width_value = label("", None, 9)
        self.width_slider = self._slider(0, 100, self._width_moved)
        self._named(column, "Bandwidth", self.width_slider, self.width_value)
        self.step = self._combo()
        for hz in STEPS:
            self.step.addItem(step_text(hz), hz)
        self.step.setToolTip("How far the wheel and the arrow keys move, and what a click on the waterfall snaps to")
        self.step.activated.connect(lambda _i: self._step_picked())
        self._named(column, "Tuning step", self.step)
        self.squelch_value = label("", None, 9)
        self.squelch_slider = self._slider(-101, 0, self._squelch_moved)
        self.squelch_slider.setToolTip("Silence until a signal is stronger than this. All the way left: always open")
        self._named(column, "Squelch", self.squelch_slider, self.squelch_value)
        self.b_squelch = button("Squelch just above the noise", None, self.auto_squelch)
        self.b_squelch.setToolTip("Tune to a quiet place first: the squelch goes a little above what is there now")
        column.addWidget(self.b_squelch)
        self.volume_value = label("", None, 9)
        self.volume = self._slider(0, 100, self._volume_moved)
        self._named(column, "Volume", self.volume, self.volume_value)
        self.quiet = self._check("Noise reduction", "rx_quiet", self._quiet, "Turns down steady hiss behind a voice")
        self.stereo = self._check("Stereo", "rx_stereo", self._stereo,
                                  "FM broadcast in stereo. Off is quieter for a weak station")
        self.auto_mode = self._check("Pick the mode by band", "rx_auto_mode",
                                     tip="Tuning into another band takes the mode used there: AM in the airband, wide "
                                         "FM for radio")
        self.centered = self._check("Keep the signal centred", "rx_centered",
                                    lambda on: self.tune(self.hz) if on else None,
                                    "The receiver moves with every change, so what you hear stays in the middle")
        for box in (self.quiet, self.stereo, self.auto_mode, self.centered):
            column.addWidget(box)

    def _build_view(self, column):
        prefs = self.ctl.prefs
        self.zoom_value = label("1×", None, 9)
        self.zoom = self._slider(0, 100, self._zoom_moved)
        self._named(column, "Zoom", self.zoom, self.zoom_value)
        self.auto_levels = self._check("Set the levels automatically", "rx_auto_levels", self._auto_levels)
        column.addWidget(self.auto_levels)
        self.high_value, self.low_value = label("", None, 9), label("", None, 9)
        self.high_slider = self._slider(-120, 10, lambda v: self._level_moved(1, v))
        self.low_slider = self._slider(-140, -20, lambda v: self._level_moved(0, v))
        self._named(column, "Strongest shown", self.high_slider, self.high_value)
        self._named(column, "Weakest shown", self.low_slider, self.low_value)
        self.palette_box = self._combo()
        for key, (name, _stops) in PALETTES.items():
            self.palette_box.addItem(name, key)
        self.palette_box.setCurrentIndex(max(0, self.palette_box.findData(prefs.get("rx_palette"))))
        self.palette_box.activated.connect(lambda _i: self._view_picked())
        self._named(column, "Colours", self.palette_box)
        self.detail = self._combo()
        for size in dsp.Spectrum.SIZES:
            self.detail.addItem("{:,}".format(size), size)
        self.detail.setCurrentIndex(max(0, self.detail.findData(prefs.get("rx_size"))))
        self.detail.setToolTip("How many slices the band is cut into. More shows finer detail when you zoom in, and "
                               "costs more work")
        self.detail.activated.connect(lambda _i: self._view_picked())
        self._named(column, "Detail (FFT size)", self.detail)
        self.speed = self._combo()
        for rows, name in ((25, "Fast, 25 lines a second"), (12, "Medium, 12 lines a second"),
                           (5, "Slow, 5 lines a second"), (2, "Very slow, 2 lines a second")):
            self.speed.addItem(name, rows)
        self.speed.setCurrentIndex(max(0, self.speed.findData(prefs.get("rx_speed"))))
        self.speed.activated.connect(lambda _i: self._view_picked())
        self._named(column, "Waterfall speed", self.speed)
        self.smooth_value = label("", None, 9)
        self.smooth = self._slider(0, 95, self._smooth_moved)
        self._named(column, "Smoothing", self.smooth, self.smooth_value)
        self.peaks = self._check("Hold the peaks", "rx_peaks", self._view_checks)
        self.bands = self._check("Band names", "rx_bands", self._view_checks)
        self.show_marks = self._check("Bookmarks on the spectrum", "rx_marks", self._view_checks)
        for box in (self.peaks, self.bands, self.show_marks):
            column.addWidget(box)
        column.addWidget(button("Reset peaks", None, self.scope.reset_peaks))

    def _build_list(self, column):
        self.b_keep = button("Keep this frequency", "primary", self.keep)
        column.addWidget(self.b_keep)
        self.keep_name = QLineEdit()
        self.keep_name.setPlaceholderText("Name for it")
        self.keep_name.setMaxLength(40)
        self.keep_name.returnPressed.connect(self.keep)
        column.addWidget(self.keep_name)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search the list")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _t: self._fill_list())
        column.addWidget(self.search)
        self.list = QListWidget()
        self.list.setFont(theme.ui_font(9.5))
        self.list.setMinimumHeight(150)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.itemClicked.connect(lambda item: self.open_mark(item.data(Qt.ItemDataRole.UserRole)))
        self.list_hint = EmptyHint(self.list, "Nothing here yet. Tune to something and keep it.")
        column.addWidget(self.list, 1)
        row = QHBoxLayout()
        row.setSpacing(4)
        self.b_forget = button("Remove", None, self.forget)
        self.b_forget.setToolTip("Take the chosen frequency off the list")
        row.addWidget(self.b_forget)
        for text, call, tip in (("Import", self.import_marks, "Add the bookmarks of an SDR++ frequency manager file"),
                                ("Export", self.export_marks, "Write the list as a file SDR++ can import")):
            b = button(text, None, call)
            b.setToolTip(tip)
            row.addWidget(b)
        for i in range(row.count()):
            row.itemAt(i).widget().setStyleSheet("padding: 6px 4px;")
        column.addLayout(row)

    def _build_scan(self, column):
        prefs = self.ctl.prefs
        self.scan_what = self._combo()
        self.scan_what.setToolTip("What to look through")
        self.scan_what.activated.connect(lambda _i: self._scan_picked())
        self._named(column, "Look through", self.scan_what)
        self.own = QWidget()
        own = QGridLayout(self.own)
        own.setContentsMargins(0, 0, 0, 0)
        own.setSpacing(5)
        self.scan_from, self.scan_to, self.scan_step = QLineEdit(), QLineEdit(), QLineEdit()
        self.scan_mode = self._combo()
        for key in dsp.MODE_ORDER:
            self.scan_mode.addItem(dsp.MODES[key][0], key)
        for i, (name, widget) in enumerate((("From, MHz", self.scan_from), ("To, MHz", self.scan_to),
                                            ("Step, kHz", self.scan_step), ("Mode", self.scan_mode))):
            widget.setMinimumWidth(40)
            own.addWidget(self._name(name), i // 2 * 2, i % 2)
            own.addWidget(widget, i // 2 * 2 + 1, i % 2)
        column.addWidget(self.own)
        self.trigger_value, self.linger_value = label("", None, 9), label("", None, 9)
        self.trigger = self._slider(5, 40, self._scan_moved)
        self.trigger.setToolTip("How far a signal must stand out of the noise to stop the scan")
        self._named(column, "Stop on signals above noise by", self.trigger, self.trigger_value)
        self.linger = self._slider(1, 15, self._scan_moved)
        self.linger.setToolTip("How long to wait for an answer after the signal ends")
        self._named(column, "Wait for a reply", self.linger, self.linger_value)
        self.longest_value = label("", None, 9)
        self.longest = self._slider(1, 13, self._scan_moved)        # steps of 5 seconds; the last is no limit
        self.longest.setToolTip("How long to stay on a signal that does not end. It is passed over for two minutes "
                                "after that, or until it ends")
        self._named(column, "Longest stay", self.longest, self.longest_value)
        self.longest.setValue(int(prefs.get("rx_longest", 3)))
        self.trigger.setValue(int(prefs.get("rx_trigger", 12)))
        self.linger.setValue(int(prefs.get("rx_linger", 3)))
        self.b_scan = button("Start scan", "primary", self.toggle_scan)
        self.b_scan.setMinimumHeight(34)
        column.addWidget(self.b_scan)
        row = QHBoxLayout()
        self.b_skip = button("Skip", None, lambda: self._skip(False))
        self.b_skip.setToolTip("On to the next signal")
        self.b_lock = button("Lock out", None, lambda: self._skip(True))
        self.b_lock.setToolTip("Go on, and do not stop here again during this scan")
        row.addWidget(self.b_skip)
        row.addWidget(self.b_lock)
        column.addLayout(row)
        self.heard = QListWidget()
        self.heard.setFont(theme.ui_font(9))
        self.heard.setMinimumHeight(110)
        self.heard.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.heard.itemClicked.connect(self._heard_picked)
        self.heard_hint = EmptyHint(self.heard, "What the scan hears is listed here.")
        column.addWidget(self.heard, 1)
        self._heard_key = None
        self._fill_scan()

    def _build_record(self, column):
        self.b_sound = button("Record sound", None, self.toggle_sound)
        self.b_sound.setMinimumHeight(34)
        self.b_sound.setToolTip("Keep what you hear as a WAV file")
        column.addWidget(self.b_sound)
        self.only_open = self._check("Leave out the silence", "rx_only_open", self._only_open,
                                     "Record only while the squelch is open. Good with a scan")
        column.addWidget(self.only_open)
        self.split = self._check("A file for each signal", "rx_split", self._split,
                                 "Start a new recording each time the squelch opens, named after its frequency. Good "
                                 "with a scan")
        column.addWidget(self.split)
        self.b_iq = button("Record everything (IQ)", None, self.toggle_iq)
        self.b_iq.setMinimumHeight(34)
        self.b_iq.setToolTip("Keep all the receiver sees, not only what you hear. Play it here later and tune around "
                             "in it, or open it in SDR++ and other programs")
        column.addWidget(self.b_iq)
        self.iq_note = label("", "help", 9, wrap=True)
        column.addWidget(self.iq_note)
        column.addWidget(label("PLAY A RECORDING", "section", 9))
        self.files = QListWidget()
        self.files.setFont(theme.ui_font(9))
        self.files.setMinimumHeight(90)
        self.files.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.files.itemDoubleClicked.connect(lambda item: self.play(item.data(Qt.ItemDataRole.UserRole)))
        self.files_hint = EmptyHint(self.files, "IQ recordings show here.")
        column.addWidget(self.files, 1)
        row = QHBoxLayout()
        row.setSpacing(4)
        for text, call, tip in (("Play", self.play_picked, "Play the chosen recording"),
                                ("Other…", self.play_other, "Play an IQ recording from another folder"),
                                ("Folder", self.open_folder, "Show the recordings in the file manager")):
            b = button(text, None, call)
            b.setToolTip(tip)
            b.setStyleSheet("padding: 6px 4px;")
            row.addWidget(b)
        column.addLayout(row)

    def _build_source(self, column):
        prefs = self.ctl.prefs
        self.source = self._combo()
        self.source.addItem("RTL-SDR stick", "stick")
        self.source.addItem("Stick on another computer", "net")
        self.source.setCurrentIndex(max(0, self.source.findData(prefs.get("rx_source"))))
        self.source.activated.connect(lambda _i: self._source_picked())
        self._named(column, "Receive with", self.source)
        self.address = QLineEdit(str(prefs.get("rx_address") or ""))
        self.address.setPlaceholderText("192.168.1.20:1234")
        self.address.setToolTip("The computer with the stick, where rtl_tcp is running: rtl_tcp -a 0.0.0.0")
        self.address.returnPressed.connect(self.start)
        self.address_name = self._name("Its address")
        column.addWidget(self.address_name)
        column.addWidget(self.address)
        self.rate_box = self._combo()
        for rate in receiver.RATES:
            self.rate_box.addItem(rate_text(rate) + ("  (may lose samples)" if rate > receiver.SURE_RATE else ""), rate)
        self.rate_box.setToolTip("How much of the band is seen at once. Less needs less of the computer")
        self.rate_box.activated.connect(lambda _i: self._rate_picked())
        self._named(column, "Width of the view (sample rate)", self.rate_box)
        self.gain_value = label("", None, 9)
        self.gain = self._slider(0, 1, self._gain_moved)
        self.gain.setToolTip("How much the stick amplifies. Automatic suits most places; turn it down when strong "
                             "stations appear where there are none")
        self._named(column, "Gain", self.gain, self.gain_value)
        self.ppm = QSpinBox()
        self.ppm.setRange(sdrset.PPM_LOW, sdrset.PPM_HIGH)
        self.ppm.setSuffix(" ppm")
        self.ppm.setToolTip("Turn it until a station you know sits exactly on its frequency. The other tools "
                            "use it too")
        self.ppm.valueChanged.connect(self._ppm_changed)
        self._named(column, "Frequency correction", self.ppm)
        self.source_note = label("", "help", 9, wrap=True)
        column.addWidget(self.source_note)
        self._show_gains()

    # Settings kept between runs
    def _load(self):
        prefs = self.ctl.prefs
        self._filling = True
        self.volume.setValue(int(prefs.get("rx_volume", 70)))
        self.smooth.setValue(int(prefs.get("rx_smooth", 50)))
        self.squelch_slider.setValue(-101 if self.squelch is None else int(self.squelch))
        self.high_slider.setValue(int(prefs.get("rx_high", -30)))
        self.low_slider.setValue(int(prefs.get("rx_low", -100)))
        self.rate_box.setCurrentIndex(max(0, self.rate_box.findData(self.rate())))
        self.ppm.setValue(sdrset.clean_ppm(prefs.get("sdr_ppm", 0)))
        self._filling = False
        self._volume_moved(self.volume.value())
        self._smooth_moved(self.smooth.value())
        self._squelch_words()
        self.scope.db = [float(self.low_slider.value()), float(self.high_slider.value())]
        self._auto_levels(self.auto_levels.isChecked())
        self._view_picked()
        self._view_checks()
        self._show_source()
        self._fill_list()

    def rate(self):
        rate = self.ctl.prefs.get("rx_rate")
        return rate if rate in receiver.RATES else receiver.DEFAULT_RATE

    def _keep_tuning(self):
        prefs = self.ctl.prefs
        for key, value in (("rx_hz", self.hz), ("rx_mode", self.mode), ("rx_width", self.width_hz),
                           ("rx_squelch", self.squelch)):
            if prefs.get(key) != value:
                prefs.set(key, value)

    @property
    def live(self):
        """The receiver while it runs, or None."""
        return self.ctl.receiver if self.ctl.receiving() else None

    # Starting and stopping
    def actions(self):
        return [self.b_panel, self.b_mute, self.b_record, self.b_run]

    def toggle(self):
        if self.ctl.receiving():
            self.stop()
        else:
            self.start()

    def start(self, recording=""):
        ctl, prefs = self.ctl, self.ctl.prefs
        address = ""
        if not recording and self.source.currentData() == "net":
            address = self.address.text().strip()
            prefs.set("rx_address", address)
            if not address:
                self.open_section("Source")
                self.window().toast("Type the address of the computer with the stick first", theme.AMBER, 6)
                return False
        self._keep_tuning()
        rate = self.rate()
        # Not right on the signal: some sticks have a false one in the very middle of what they see.
        center = self.hz if self.centered.isChecked() else self.hz - rate // 8
        if self.hz >= receiver.LOW_HZ > center:
            center = self.hz
        america = str(ctl.cfg.get("country", "") or "").upper() in AMERICA
        why = ctl.start_receiver(center, rate, prefs.get("rx_gain", "auto"), address=address, recording=recording,
                                 vfo=self.hz, mode=self.mode, width=self.width_hz, squelch=self.squelch,
                                 volume=self.volume.value(), tau=75e-6 if america else 50e-6, america=america,
                                 size=self.detail.currentData())
        self.playing = "" if why else recording
        if why:
            self.window().toast(why, theme.AMBER, 7)
            self.refresh()
            return False
        live = ctl.receiver
        live.muted, live.stereo = self.b_mute.isChecked(), self.stereo.isChecked()
        live.reduce_noise, live.only_open = self.quiet.isChecked(), self.only_open.isChecked()
        self._pace()
        self.scope.clear()
        self.scope.fixed = live.source.fixed
        if live.source.fixed and not live.source.low <= self.hz <= live.source.high:
            self.tune(live.source.center)
        self.refresh()
        return True

    def stop(self):
        self._keep_tuning()
        self.ctl.stop_receiver()
        self.playing = ""
        self.refresh()

    def toggle_mute(self):
        self.b_mute.setText("Unmute" if self.b_mute.isChecked() else "Mute")
        if self.live is not None:
            self.live.muted = self.b_mute.isChecked()

    def toggle_panel(self):
        self.ctl.prefs.set("rx_panel", self.b_panel.isChecked())
        self.panel.setVisible(self.b_panel.isChecked())

    def open_section(self, name):
        self.pages.setCurrentWidget(self.sections[name])
        self.pill_buttons[name].setChecked(True)
        if name == "Record":
            self._fill_files()

    # Tuning
    def tune(self, hz, mode=None, width=None):
        live = self.live
        low, high = (live.source.low, live.source.high) if live is not None else (receiver.HF_LOW_HZ, receiver.HIGH_HZ)
        hz = int(max(low, min(high, hz)))
        if mode is None and self.auto_mode.isChecked():
            before, now = bookmarks.band_at(self.hz), bookmarks.band_at(hz)
            if now is not None and now is not before and now[3] is not None:
                mode = now[3]
        self.hz = hz
        if mode is not None and (mode != self.mode or width is not None):
            self._take_mode(mode, width)
        if live is not None:
            if live.scanner is not None:
                live.stop_scan()            # a hand on the dial ends the scan
            live.tune(hz, self.centered.isChecked())
        self._show_channel()

    def listen_to(self, hz, mode, width=None):
        """Tuned from another tab: this frequency, heard at once."""
        self.tune(hz, mode, width or dsp.MODES[mode][2])
        if self.live is None:
            self.start()

    def _tuned(self, what):
        if isinstance(what, dict):
            self.open_mark(what)
        else:
            self.tune(what)

    def _stepped(self, steps):
        step = self.scope.snap
        self.tune((round(self.hz / step) + steps) * step)

    def _moved(self, center):
        """The scale was dragged past the end of the view: the receiver follows."""
        live = self.live
        if live is None or live.scanner is not None:
            return
        live.set_center(center)
        # What is listened to must stay within what is received.
        reach = live.rate * 0.46
        if abs(self.hz - live.want_center) > reach:
            hz = int(live.want_center + (reach if self.hz > live.want_center else -reach))
            step = self.scope.snap
            snapped = (hz // step if hz > live.want_center else -(-hz // step)) * step      # towards the middle
            self.hz = snapped if abs(snapped - live.want_center) <= reach else hz
            live.vfo = self.hz
            self._show_channel()

    def _take_mode(self, mode, width=None):
        self.mode, self.width_hz = mode, dsp.clean_width(mode, width)
        if self.live is not None:
            self.live.set_mode(mode, self.width_hz)

    def set_mode(self, mode):
        self._take_mode(mode)
        self._show_channel()

    def set_width(self, width):
        self.width_hz = dsp.clean_width(self.mode, width)
        if self.live is not None:
            self.live.set_width(self.width_hz)
        self._show_channel()

    def _width_moved(self, value):
        if not self._filling:
            low, high = dsp.MODES[self.mode][3:5]
            width = low * (high / low) ** (value / 100.0)
            step = 10 if width < 1000 else 100 if width < 20_000 else 1000
            self.set_width(round(width / step) * step)

    def _step(self):
        steps = self.ctl.prefs.get("rx_steps") or {}
        step = steps.get(self.mode)
        return step if step in STEPS else dsp.MODES[self.mode][5]

    def _step_picked(self):
        steps = dict(self.ctl.prefs.get("rx_steps") or {})
        steps[self.mode] = self.step.currentData()
        self.ctl.prefs.set("rx_steps", steps)
        self._show_channel()

    def _show_channel(self):
        """What is tuned, everywhere it shows."""
        scope = self.scope
        scope.vfo, scope.mode, scope.width_hz, scope.snap = self.hz, self.mode, self.width_hz, self._step()
        scope.update()
        self.dial.set_hz(self.hz)
        self._filling = True
        low, high = dsp.MODES[self.mode][3:5]
        self.width_slider.setValue(round(100 * math.log(self.width_hz / low) / math.log(high / low)))
        self._filling = False
        self.width_value.setText(step_text(self.width_hz))
        self.mode_buttons[self.mode].setChecked(True)
        self.step.setCurrentIndex(self.step.findData(scope.snap))
        self.stereo.setEnabled(self.mode == "wbfm")
        self.quiet.setEnabled(self.mode != "wbfm")
        mark = self.marks.at(self.hz, max(50, self.width_hz / 4))
        self.keep_name.setPlaceholderText("Name for %s" % hz_text(self.hz))
        self._mark = mark
        self._words()

    def type_frequency(self):
        self.dial.hide()
        self.edit.setFixedWidth(max(150, self.dial.width()))
        self.edit.setText("")
        self.edit.show()
        self.edit.setFocus()

    def _typed(self, text):
        if self.edit.isHidden():
            return
        self.edit.hide()
        self.dial.show()
        text = text.strip().lower().replace(",", ".").replace("mhz", "").strip()
        if not text:
            return
        scale = 1e6
        if text.endswith("khz") or text.endswith("k"):
            text, scale = text.rstrip("hzk").strip(), 1e3
        try:
            hz = float(text) * scale
            if not receiver.HF_LOW_HZ <= hz <= receiver.HIGH_HZ:
                raise ValueError
        except ValueError:
            self.window().toast("Type a frequency in MHz from %g to %g, such as 101.1" % (
                listen.HF_LOW_MHZ, listen.HIGH_MHZ), theme.AMBER, 6)
            return
        self.tune(round(hz))

    # Sound
    def set_squelch(self, db):
        self.squelch = db
        self._filling = True
        self.squelch_slider.setValue(-101 if db is None else int(db))
        self._filling = False
        self._squelch_words()
        if self.live is not None:
            self.live.squelch = db

    def _squelch_moved(self, value):
        if not self._filling:
            self.set_squelch(None if value <= -101 else value)

    def _squelch_words(self):
        self.squelch_value.setText("Always open" if self.squelch is None else "%d dB" % self.squelch)

    def auto_squelch(self):
        if self.live is None:
            self.window().toast("Press Start first", theme.AMBER)
            return
        self.set_squelch(int(min(0, round(self.live.power + 5))))

    def _volume_moved(self, value):
        self.volume_value.setText("%d%%" % value)
        if self.live is not None:
            self.live.volume = value
        if not self._filling:
            self.ctl.prefs.set("rx_volume", value)

    def _quiet(self, on):
        if self.live is not None:
            self.live.reduce_noise = on

    def _stereo(self, on):
        if self.live is not None:
            self.live.stereo = on

    # The view
    def _zoom_moved(self, value):
        zoom = 200.0 ** (value / 100.0)
        if not self._filling:
            self.scope.set_zoom(zoom)

    def _zoomed(self):
        zoom = max(1.0, self.scope.zoom)
        self._filling = True
        self.zoom.setValue(round(100 * math.log(zoom) / math.log(200.0)))
        self._filling = False
        self.zoom_value.setText("%.0f×" % zoom if zoom >= 10 else "%.1f×" % zoom)

    def _auto_levels(self, on):
        self.scope.auto = on
        for w in (self.high_slider, self.low_slider):
            w.setEnabled(not on)
        self._level_words()

    def _level_moved(self, which, value):
        if self._filling:
            return
        self.scope.db[which] = float(value)
        if self.scope.db[1] - self.scope.db[0] < 10:        # the other one gives way
            self.scope.db[1 - which] = value + (10 if which == 0 else -10)
        self.ctl.prefs.set("rx_low", int(self.scope.db[0]))
        self.ctl.prefs.set("rx_high", int(self.scope.db[1]))
        self._level_words()
        self.scope.update()

    def _level_words(self):
        low, high = self.scope.db
        self._filling = True
        self.low_slider.setValue(int(low))
        self.high_slider.setValue(int(high))
        self._filling = False
        self.low_value.setText("%.0f dB" % low)
        self.high_value.setText("%.0f dB" % high)

    def _view_picked(self):
        prefs = self.ctl.prefs
        for key, value in (("rx_palette", self.palette_box.currentData()), ("rx_size", self.detail.currentData()),
                           ("rx_speed", self.speed.currentData())):
            if prefs.get(key) != value:
                prefs.set(key, value)
        self.scope.palette_key = self.palette_box.currentData()
        self._pace()
        self.scope.update()

    def _pace(self):
        if self.live is not None:
            self.live.size = self.detail.currentData()
            self.live.every = max(2, round(dsp.BLOCKS / self.speed.currentData()))

    def _smooth_moved(self, value):
        self.smooth_value.setText("Off" if value == 0 else "%d%%" % value)
        self.scope.smooth = value / 100.0
        if not self._filling:
            self.ctl.prefs.set("rx_smooth", value)

    def _view_checks(self, _on=None):
        self.scope.show_peaks = self.peaks.isChecked()
        self.scope.show_bands = self.bands.isChecked()
        self.scope.show_marks = self.show_marks.isChecked()
        self.scope.update()

    # The list of frequencies
    def _fill_list(self):
        words = self.search.text().lower().split()
        chosen = self._picked_mark()
        self.list.blockSignals(True)
        self.list.clear()
        for mark in self.marks.items:
            text = "%s %s %.4f %s" % (mark["name"], mark["group"], mark["hz"] / 1e6, dsp.MODES[mark["mode"]][0])
            if all(word in text.lower() for word in words):
                item = QListWidgetItem("%s\n%s  ·  %s" % (mark["name"], hz_text(mark["hz"]),
                                                          dsp.MODES[mark["mode"]][0]))
                item.setData(Qt.ItemDataRole.UserRole, mark)
                item.setToolTip(mark["group"])
                self.list.addItem(item)
                if chosen is not None and mark == chosen:
                    self.list.setCurrentItem(item)
        self.list.blockSignals(False)
        self.list_hint.check()

    def _picked_mark(self):
        item = self.list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else None

    def _saved(self, change):
        """A change to the list, with words when the disk refused it."""
        try:
            return change()
        except OSError as exc:
            self.window().toast("Could not save the list: %s" % (exc.strerror or exc), theme.RED, 6)
        except ValueError as exc:
            self.window().toast(str(exc), theme.AMBER, 6)
        return None

    def keep(self):
        rds = self.live.status()["rds"] if self.live is not None else {}
        name = self.keep_name.text().strip() or rds.get("name") or hz_text(self.hz)
        row = self._saved(lambda: self.marks.add(name=name, hz=self.hz, mode=self.mode, width=self.width_hz))
        self.keep_name.clear()
        self._marks_changed()
        if row is not None:
            self.window().toast("Kept %s" % row["name"])

    def _marks_changed(self):
        self._fill_list()
        self._fill_scan()
        self._show_channel()

    def forget(self):
        chosen = self._picked_mark()
        mark = next((m for m in self.marks.items if m == chosen), None)
        if mark is None:
            self.window().toast("Pick a frequency in the list first", theme.AMBER)
            return
        self._saved(lambda: self.marks.remove(mark))
        self._marks_changed()

    def open_mark(self, mark):
        self.tune(mark["hz"], mark["mode"], mark["width"])
        if self.live is None:
            self.start()

    def import_marks(self):
        path, _filter = popups.open_file(self, "Import SDR++ bookmarks", "", "Bookmarks (*.json);;All files (*)")
        if path:
            count = self._saved(lambda: self.marks.take_sdrpp(path))
            self._marks_changed()
            if count:
                self.window().toast("Added %d bookmark%s" % (count, "" if count == 1 else "s"))

    def export_marks(self):
        path, _filter = popups.save_file(self, "Export bookmarks", "quartermaster-bookmarks.json", "Bookmarks (*.json)")
        if path:
            count = self._saved(lambda: self.marks.write_sdrpp(path if path.endswith(".json") else path + ".json"))
            if count is not None:
                self.window().toast("Wrote %d bookmark%s" % (count, "" if count == 1 else "s"))

    # Scanning
    def _fill_scan(self):
        prefs = self.ctl.prefs
        box, chosen = self.scan_what, self.scan_what.currentData() or prefs.get("rx_scan_range", "airband")
        box.blockSignals(True)
        box.clear()
        for key, (name, *_rest) in RANGES.items():
            box.addItem(name, key)
        box.addItem("Every bookmark", "list:")
        for group in self.marks.groups():
            box.addItem("Bookmarks: %s" % group, "list:" + group)
        box.addItem("Your own range", "own")
        box.setCurrentIndex(max(0, box.findData(chosen)))
        box.blockSignals(False)
        self._scan_picked(save=False)

    def _scan_picked(self, save=True):
        key = self.scan_what.currentData()
        self.own.setVisible(key == "own")
        if save:
            self.ctl.prefs.set("rx_scan_range", key)
            if self.live is not None and self.live.scanner is not None:
                self.start_scan()

    def _longest(self):
        """Seconds, or None for no limit."""
        return None if self.longest.value() > 12 else self.longest.value() * 5.0

    def _scan_moved(self, _value=None):
        self.trigger_value.setText("%d dB" % self.trigger.value())
        self.linger_value.setText("%d s" % self.linger.value())
        longest = self._longest()
        self.longest_value.setText("No limit" if longest is None else "%d s" % longest)
        scanner = self.live.scanner if self.live is not None else None
        if scanner is not None:
            scanner.longest = longest
            scanner.trigger, scanner.linger = float(self.trigger.value()), float(self.linger.value())
        for key, value in (("rx_trigger", self.trigger.value()), ("rx_linger", self.linger.value()),
                           ("rx_longest", self.longest.value())):
            if self._built() and self.ctl.prefs.get(key) != value:
                self.ctl.prefs.set(key, value)

    def _built(self):
        return hasattr(self, "_heard_key")

    def scan_channels(self):
        """The channels chosen. ValueError says what is wrong."""
        key = self.scan_what.currentData()
        if key.startswith("list:"):
            group = key[5:]
            found = [(m["hz"], m["mode"], m["width"], m["name"]) for m in self.marks.items
                     if not group or m["group"] == group]
            if not found:
                raise ValueError("There are no bookmarks to scan yet")
            return found
        if key == "own":
            try:
                low, high, step = (float(box.text().replace(",", ".")) for box in (self.scan_from, self.scan_to,
                                                                                    self.scan_step))
            except ValueError:
                raise ValueError("Type where to scan: from and to in MHz, and the step in kHz") from None
            mode = self.scan_mode.currentData()
        else:
            _name, low, high, step, mode = RANGES[key]
        return bookmarks.channels(low * 1e6, high * 1e6, step * 1e3, mode, dsp.MODES[mode][2])

    def toggle_scan(self):
        if self.live is not None and self.live.scanner is not None:
            self.live.stop_scan()
            self.refresh()
        else:
            self.start_scan()

    def start_scan(self):
        try:
            channels = self.scan_channels()
        except ValueError as exc:
            self.window().toast(str(exc), theme.AMBER, 6)
            return
        if self.live is None and not self.start():
            return
        why = self.live.scan(channels, self.trigger.value(), self.linger.value(), self._longest())
        if why:
            self.window().toast(why, theme.AMBER, 6)
        self.refresh()

    def _skip(self, lock):
        scanner = self.live.scanner if self.live is not None else None
        if scanner is not None:
            scanner.ask = "lock" if lock else "skip"

    def _heard_picked(self, item):
        hz, mode, width = item.data(Qt.ItemDataRole.UserRole)
        self.tune(hz, mode, width)

    def _fill_heard(self):
        live = self.ctl.receiver
        scanner = live.scanner if live is not None else None
        if scanner is None:
            return
        rows = list(scanner.log)[::-1]
        key = (scanner, len(rows), rows[0]["at"] if rows else 0, rows[0]["done"] if rows else True)
        if key == self._heard_key:
            return
        self._heard_key = key
        by_hz = {c[0]: c for c in scanner.channels}
        self.heard.clear()
        for row in rows[:60]:
            name = row["name"] or hz_text(row["hz"])
            much = "%.0f s" % row["seconds"] if row["done"] else "now"
            if row.get("why"):
                much += ", " + row["why"]
            item = QListWidgetItem("%s  %s\n%s  ·  +%.0f dB" % (time.strftime("%H:%M:%S", time.localtime(row["at"])),
                                                              name, much, row["over"]))
            item.setData(Qt.ItemDataRole.UserRole, by_hz[row["hz"]][:3])
            self.heard.addItem(item)
        self.heard_hint.check()

    # Recording
    def folder(self):
        return self.ctl.root / "listen"

    def toggle_sound(self):
        if self.live is None and not self.start():
            return
        live = self.live
        if live.recording:
            path = live.stop_recording()
            self.window().toast("Nothing was heard, so nothing was saved" if path is None else
                                ("Saved %d recording%s on the Recordings tab" % (live.made, "" if live.made == 1 else "s"))
                                if path.is_dir() else "Saved %s. It is on the Recordings tab" % path.name)
            live.split = self.split.isChecked()
        else:
            live.split = self.split.isChecked()
            live.began = self._sound_began
            try:
                path = live.record(self.folder())
                self.window().toast("Recording. Each signal gets a file of its own" if live.split else
                                    "Recording to %s" % path.name)
            except OSError as exc:
                self.window().toast("Could not record: %s" % (exc.strerror or exc), theme.RED, 6)
        self.refresh()

    def toggle_iq(self):
        if self.live is None and not self.start():
            return
        live = self.live
        if live.iq is not None:
            path = live.stop_iq()
            self.window().toast("Saved %s" % (path.name if path else "the recording"))
            self._fill_files()
        else:
            try:
                path = live.record_iq(self.folder())
                self.ctl.recordings.begun(path, live.center, "")
                self.window().toast("Recording to %s" % path.name)
            except OSError as exc:
                self.window().toast("Could not record: %s" % (exc.strerror or exc), theme.RED, 6)
        self.refresh()

    def _sound_began(self, path, hz, mode):
        """On the thread that records: a name is worth keeping where the station or the list gave one."""
        live = self.ctl.receiver
        station = ""
        if live is not None and mode == "wbfm":
            station = (live.status()["rds"] or {}).get("name", "")
        self.ctl.recordings.begun(path, hz, mode, station=station)

    def _split(self, on):
        if self.live is not None and not self.live.recording:
            self.live.split = on

    def _only_open(self, on):
        if self.live is not None:
            self.live.only_open = on

    def _fill_files(self):
        self.files.clear()
        try:
            found = sorted(self.folder().glob("baseband_*.wav"), key=lambda p: p.stat().st_mtime, reverse=True)[:100]
            for path in found:
                item = QListWidgetItem("%s\n%s  ·  %s" % (
                    hz_text(receiver.frequency_in(path.name)),
                    time.strftime("%d %b %H:%M", time.localtime(path.stat().st_mtime)), size_text(path.stat().st_size)))
                item.setData(Qt.ItemDataRole.UserRole, str(path))
                item.setToolTip(path.name)
                self.files.addItem(item)
        except OSError:
            pass
        self.files_hint.check()

    def play_picked(self):
        item = self.files.currentItem()
        if item is None:
            self.window().toast("Pick a recording in the list first", theme.AMBER)
        else:
            self.play(item.data(Qt.ItemDataRole.UserRole))

    def play_other(self):
        path, _filter = popups.open_file(self, "Play an IQ recording", str(self.folder()),
                                         "Recordings (*.wav);;All files (*)")
        if path:
            self.play(path)

    def play(self, path):
        self.start(recording=path)

    def open_folder(self):
        folder = self.folder()
        folder.mkdir(parents=True, exist_ok=True)
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder.resolve()))):
            self.window().toast(str(folder))

    # Where the samples come from
    def _source_picked(self):
        self.ctl.prefs.set("rx_source", self.source.currentData())
        self._show_source()
        if self.live is not None and not self.playing:
            self.stop()
            if self.source.currentData() == "stick" or self.address.text().strip():
                self.start()

    def _show_source(self):
        net = self.source.currentData() == "net"
        self.address.setVisible(net)
        self.address_name.setVisible(net)
        self.source_note.setText(
            "On the computer with the stick, run rtl_tcp -a 0.0.0.0. Use it only on a network you trust: anyone who "
            "can reach that computer can use its stick." if net else
            "The bias tee and the check of the stick are on the Stick tab.")

    def _rate_picked(self):
        self.ctl.prefs.set("rx_rate", self.rate_box.currentData())
        if self.live is not None:
            self.live.set_rate(self.rate_box.currentData())

    def _show_gains(self):
        gains = [str(g) for g in (self.ctl.prefs.get("sdr_gains") or sdrset.USUAL_GAINS)]
        self.gains = ["auto"] + gains
        self._filling = True
        self.gain.setRange(0, len(self.gains) - 1)
        now = str(self.ctl.prefs.get("rx_gain") or "auto")
        self.gain.setValue(self.gains.index(now) if now in self.gains else 0)
        self._filling = False
        self.gain_value.setText("Automatic" if self.gain.value() == 0 else "%s dB" % self.gains[self.gain.value()])

    def _gain_moved(self, value):
        if self._filling:
            return
        gain = self.gains[value]
        self.gain_value.setText("Automatic" if gain == "auto" else "%s dB" % gain)
        self.ctl.prefs.set("rx_gain", gain)
        if self.live is not None:
            self.live.set_gain(gain)

    def _ppm_changed(self, value):
        if not self._filling:
            self.ctl.set_sdr("sdr_ppm", value)

    # Drawing
    def _frame(self):
        live = self.live
        if live is None or not self.isVisible():
            self.timer.stop()
            if live is not None:
                live.watched = False
            if self.isVisible():
                self.refresh()
            return
        if live.scanner is not None or live.vfo != self.hz:
            self._follow(live)
        last = self._seen[1] if self._seen[0] is live else -1
        rows = [row for row in list(live.rows) if row[0] > last]
        if rows:
            self._seen = (live, rows[-1][0])
            self.scope.add([row[1:] for row in rows])
            if self.scope.auto:
                self._level_words()
        now = time.monotonic()
        self.meter.set(live.power, self._snr(), live.open, self.squelch)
        if now - self._last_words > 0.25:
            self._last_words = now
            self._words()
            self._fill_heard()

    def _follow(self, live):
        """The scan moves the dial."""
        if (live.vfo, live.mode, live.width) != (self.hz, self.mode, self.width_hz):
            self.hz, self.mode, self.width_hz = live.vfo, live.mode, live.width
            self._show_channel()

    def _snr(self):
        scope = self.scope
        if scope.line is None or not scope.rate:
            return None
        low, high = dsp.edges(self.mode, self.width_hz)
        spacing = scope.rate / float(len(scope.line))
        first = scope.center - scope.rate / 2.0
        a, b = int((self.hz + low - first) / spacing), int((self.hz + high - first) / spacing) + 1
        inside = scope.line[max(0, a):max(0, b)]
        return float(inside.max()) - scope.floor if len(inside) else None

    def _words(self):
        """The state beside the meter, and the line under the dial."""
        ctl, live = self.ctl, self.ctl.receiver
        if live is None:
            self.state.set("Off")
            self.note.setText(ctl.receiver_note or "Press Start, then click a signal to hear it.")
            return
        st = live.status()
        if st["state"] == "starting":
            self.state.set("Starting")
            self.note.setText("Opening %s…" % st["receiver"])
            return
        if st["state"] != "running":
            self.state.set("Stopped", "bad" if st["error"] else "")
            self.note.setText(st["error"] or ctl.receiver_note or "Press Start to receive again.")
            return
        if st["scanning"]:
            self.state.set("Signal" if st["held"] else "Scanning", "ok" if st["held"] else "")
        else:
            self.state.set("Playing" if self.playing else "On" if st["open"] else "Squelched",
                           "ok" if st["open"] else "")
        words = []
        if st["warning"] or st["behind"] or st["sound"]:
            words.append(st["warning"] or (st["sound"] if not st["behind"] else
                                           "This computer cannot keep up: pick a smaller sample rate on Source"))
        rds = st["rds"]
        if rds:
            words += [w for w in (rds["name"], rds["text"], rds["kind"]) if w]
        elif self._mark is not None:
            words.append(self._mark["name"])
        band = bookmarks.band_at(self.hz)
        if band is not None and not rds:
            words.append(band[2])
        words.append(dsp.MODES[self.mode][0] + (" stereo" if st["stereo"] and self.stereo.isChecked() else ""))
        if st["tone"]:
            words.append("CTCSS %.1f" % st["tone"])
        if st["recording"]:
            words.append("recording each signal, %d so far" % st["recorded"] if live.split else "recording sound")
        elif st["record_note"]:
            words.append(st["record_note"])
        if st["iq"]:
            words.append("recording IQ, %s" % size_text(st["iq_bytes"]))
        words.append(st["receiver"])
        text = "  ·  ".join(words)
        if text != self.note.text():
            self.note.setText(text)

    @staticmethod
    def _paint(b, text, name):
        if b.text() != text:
            b.setText(text)
        if b.objectName() != name:
            b.setObjectName(name)
            b.style().unpolish(b)
            b.style().polish(b)

    def refresh(self):
        live = self.live
        on = live is not None
        self._paint(self.b_run, "Stop" if on else "Start", "danger" if on else "primary")
        scanning = on and live.scanner is not None
        self._paint(self.b_scan, "Stop scan" if scanning else "Start scan", "danger" if scanning else "primary")
        self.b_skip.setEnabled(scanning)
        self.b_lock.setEnabled(scanning)
        self._paint(self.b_sound, "Stop recording" if on and live.recording else "Record sound",
                    "danger" if on and live.recording else "")
        self._paint(self.b_record, "Stop recording" if on and live.recording else "Record",
                    "danger" if on and live.recording else "")
        self._paint(self.b_iq, "Stop recording" if on and live.iq is not None else "Record everything (IQ)",
                    "danger" if on and live.iq is not None else "")
        rate = live.rate if on else self.rate()
        self.iq_note.setText(live.iq_note if on and live.iq_note else
                             "All %s around the dial, about %s a minute." % (rate_text(rate), size_text(rate * 4 * 60)))
        ppm = sdrset.clean_ppm(self.ctl.prefs.get("sdr_ppm", 0))
        if ppm != self.ppm.value() and not self.ppm.hasFocus():
            self._filling = True
            self.ppm.setValue(ppm)
            self._filling = False
        self.rate_box.setEnabled(not (on and live.source.fixed))
        if on and self.isVisible():
            live.watched = True
            if not self.timer.isActive():
                self.timer.start()
        if not on:
            last = self.ctl.receiver
            self.scope.hint = last.error if last is not None and last.error else \
                "Press Start to see and hear what is on the air.\n\nClick a signal to tune to it. Drag the frequency " \
                "scale to move along the band, and turn the wheel over it to zoom."
            self.meter.set(Meter.LOW, None, False, self.squelch)
            self.scope.update()
        self._words()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._keep_tuning()
        self.timer.stop()
        if self.live is not None:
            self.live.watched = False       # nobody looks: only the sound is worked out
        self._heights()

    # The shape of the window
    def _pills(self, columns):
        if columns == self._columns:
            return
        self._columns = columns
        for i, b in enumerate(self.pill_buttons.values()):
            self.pills.addWidget(b, i // columns, i % columns)

    def set_shape(self, shape):
        """Portrait: the controls go under the waterfall."""
        super().set_shape(shape)
        narrow = shape == "narrow"
        self.body.setDirection(QBoxLayout.Direction.TopToBottom if narrow else QBoxLayout.Direction.LeftToRight)
        if narrow:
            self.panel.setMinimumWidth(0)
            self.panel.setMaximumWidth(16777215)
        else:
            self.panel.setFixedWidth(PANEL_WIDTH)
        self.panel.setVisible(self.b_panel.isChecked())
        self._heights()

    def _heights(self):
        self.panel.setMaximumHeight(max(170, int(self.height() * 0.36)) if self.shape == "narrow" else 16777215)
        # Out of sight it asks for the least: its width is an old one then, and would keep a window from getting smaller.
        width = self.width() if self.isVisible() else 0
        self._pills(6 if self.shape == "narrow" and width >= 560 else 3)
        self.dial.set_points(23 if width >= 700 else 18 if width >= 560 else 15)

    def showEvent(self, event):
        super().showEvent(event)
        self._heights()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._heights()
