"""Listen: tune an RTL-SDR stick and hear it. Airband, weather radio, marine, family radios, the 2 m calling channel,
FM radio or any frequency, with a squelch, a scanner, a signal meter and recording. Receive only."""


from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath
from PySide6.QtWidgets import (QComboBox, QFrame, QGridLayout, QHBoxLayout, QLineEdit, QScrollArea, QSizePolicy,
                               QSlider, QToolButton, QVBoxLayout, QWidget)

from . import hackrf_listen, listen, theme
from .widgets import Chip, FitLabel, Page, Reflow, button, card, label


class LevelBar(QWidget):
    """How loud the radio is now: a bar that fills green, amber when the squelch is open."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.level, self.open = 0.0, False
        self.setFixedHeight(12)
        self.setMinimumWidth(60)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_level(self, level, is_open):
        level = max(0.0, min(1.0, level))
        if abs(level - self.level) > 0.01 or is_open != self.open:
            self.level, self.open = level, is_open
            self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(0, 0, w, h), h / 2, h / 2)
        p.setClipPath(clip)
        p.fillRect(self.rect(), QColor(theme.LINE))
        p.fillRect(QRectF(0, 0, w * self.level, h), QColor(theme.AMBER if self.open else theme.GREEN))
        p.end()


class ListenPage(Page):
    title = "Listen"

    def __init__(self, ctl, parent=None):
        super().__init__(ctl, parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(scroll)
        inner = QWidget()
        scroll.setWidget(inner)
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(12)
        lay.addWidget(label("Hear the radio with an RTL-SDR stick, or a HackRF on Linux: airband, weather radio, marine, "
                            "family radios, ham calling, AM and FM. It only receives. A stick that is free is used, so a second stick "
                            "lets you listen while the first one logs aircraft; with one stick, what was using it "
                            "stops while you listen.", "help", 9.5, wrap=True))

        # What is on now: the frequency, the state, the signal.
        now, nl = card()
        top = QHBoxLayout()
        self.readout = FitLabel("121.500 MHz", 26)
        self.readout.setStyleSheet("color: %s;" % theme.GOLD)
        # The frequency shrinks its letters to fit; the state beside it always stays whole.
        self.readout.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        top.addWidget(self.readout, 1)
        self.state = Chip("Not listening")
        # As wide as its longest word, so it does not jump about as Scanning and Signal take turns.
        self.state.setMinimumWidth(self.state.sizeHint().width())
        top.addWidget(self.state, 0, Qt.AlignmentFlag.AlignVCenter)
        nl.addLayout(top)
        self.meter = LevelBar()
        nl.addWidget(self.meter)
        self.note = label("", "muted", 9, wrap=True)
        nl.addWidget(self.note)
        lay.addWidget(now)

        # One tap tunes and listens: made for a finger.
        lay.addWidget(label("CHANNELS", "section", 9))
        self.tiles = Reflow(min_width=128)
        self.tile_buttons = {}
        for key in listen.PRESET_ORDER:
            name, short, freqs, mode, _sq, about = listen.PRESETS[key]
            b = QToolButton()
            b.setObjectName("rotTile")
            b.setCheckable(True)
            b.setText("%s\n%s" % (short, listen.MODES[mode][0].split(" ")[0]))
            b.setToolTip("%s: %s" % (name, about))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
            b.setMinimumHeight(46)
            b.clicked.connect(lambda _=False, k=key: self.pick(k, start=True))
            self.tile_buttons[key] = b
            self.tiles.add(b)
        lay.addWidget(self.tiles)

        # Tuning by hand.
        tune, g = card(QGridLayout, spacing=10)
        g.setColumnStretch(1, 1)
        g.addWidget(label("TUNE", "section", 9), 0, 0, 1, 3)
        g.addWidget(label("Frequency", None, 10, QFont.Weight.DemiBold), 1, 0)
        self.freq = QLineEdit()
        self.freq.setPlaceholderText("MHz, such as 121.5, or 118-137:25k to scan")
        self.freq.returnPressed.connect(self.start)
        g.addWidget(self.freq, 1, 1, 1, 2)
        g.addWidget(label("Mode", None, 10, QFont.Weight.DemiBold), 2, 0)
        self.mode = QComboBox()
        for key in listen.MODE_ORDER:
            self.mode.addItem(listen.MODES[key][0], key)
        g.addWidget(self.mode, 2, 1, 1, 2)
        g.addWidget(label("Squelch", None, 10, QFont.Weight.DemiBold), 3, 0)
        self.squelch = QSlider(Qt.Orientation.Horizontal)
        self.squelch.setRange(0, 300)
        self.squelch.setSingleStep(5)
        self.squelch.setPageStep(20)
        self.squelch.setMinimumHeight(28)
        g.addWidget(self.squelch, 3, 1)
        self.squelch_value = label("", "muted", 9.5)
        self.squelch_value.setMinimumWidth(44)
        g.addWidget(self.squelch_value, 3, 2)
        self.squelch.valueChanged.connect(self._squelch_moved)
        self.squelch.sliderReleased.connect(self._retune_if_on)
        g.addWidget(label("Gain", None, 10, QFont.Weight.DemiBold), 4, 0)
        self.gain = QComboBox()
        for value in listen.GAINS:
            self.gain.addItem("Automatic" if value == "auto" else "%s dB" % value, value)
        g.addWidget(self.gain, 4, 1, 1, 2)
        g.addWidget(label("Volume", None, 10, QFont.Weight.DemiBold), 5, 0)
        self.volume = QSlider(Qt.Orientation.Horizontal)
        self.volume.setRange(0, 100)
        self.volume.setMinimumHeight(28)
        g.addWidget(self.volume, 5, 1)
        self.volume_value = label("", "muted", 9.5)
        self.volume_value.setMinimumWidth(44)
        g.addWidget(self.volume_value, 5, 2)
        self.volume.valueChanged.connect(self._volume_moved)
        self.volume.sliderReleased.connect(lambda: self._volume_moved(self.volume.value()))
        # Only where there is a choice: with a HackRF connected, or chosen before.
        self.receiver_name = label("Receiver", None, 10, QFont.Weight.DemiBold)
        g.addWidget(self.receiver_name, 6, 0)
        self.receiver = QComboBox()
        self.receiver.activated.connect(lambda _i: self._receiver_picked())
        g.addWidget(self.receiver, 6, 1, 1, 2)
        self._receivers = None
        self.about = label("", "help", 9, wrap=True)
        g.addWidget(self.about, 7, 0, 1, 3)
        lay.addWidget(tune)

        files = QHBoxLayout()
        self.files_note = label("What you record is kept on the Recordings tab, as WAV files in %s." % self._folder(),
                                "muted", 9, wrap=True)
        files.addWidget(self.files_note, 1)
        self.b_folder = button("Recordings", None, lambda: self.window().open_page("Recordings"))
        files.addWidget(self.b_folder, 0, Qt.AlignmentFlag.AlignTop)
        lay.addLayout(files)
        lay.addStretch(1)

        self.b_listen = button("Listen", "primary", self.toggle)
        self.b_record = button("Record", None, self.toggle_record)
        self.b_mute = button("Mute speaker", None, self.toggle_mute)
        self.b_mute.setToolTip("Mute playback while reception and recording continue")
        # The meter moves ten times a second while the page is on screen and the radio is on.
        self.meter_timer = QTimer(self)
        self.meter_timer.setInterval(100)
        self.meter_timer.timeout.connect(self._meter)
        self._load()

    # Settings kept between runs
    def _load(self):
        prefs = self.ctl.prefs
        key = prefs.get("listen_preset", "air_guard")
        self.preset = key if key in listen.PRESETS else "air_guard"
        name, _short, freqs, mode, squelch, _about = listen.PRESETS[self.preset]
        self.freq.setText(prefs.get("listen_freq") or ", ".join(freqs))
        self.mode.setCurrentIndex(max(0, self.mode.findData(prefs.get("listen_mode") or mode)))
        self.squelch.setValue(int(prefs.get("listen_squelch") or 0))
        self.gain.setCurrentIndex(max(0, self.gain.findData(str(prefs.get("listen_gain") or "auto"))))
        self.volume.setValue(int(prefs.get("listen_volume", 70)))
        self._squelch_moved(self.squelch.value())
        self._volume_moved(self.volume.value())
        self._mark_tile()
        self._show_receivers()

    # Which receiver
    def _show_receivers(self):
        """Fill the choice of receiver, and leave it out where an RTL-SDR stick is all there is."""
        chosen = self.ctl.prefs.get("listen_receiver", "auto")
        found = hackrf_listen.hackrf.devices() if hackrf_listen.hackrf_aircraft.LINUX and not self.ctl.demo else []
        self._hackrfs = found
        choices = [("RTL-SDR stick", "auto")]
        for device in found:
            choices.append(("%s · …%s" % (device.get("label", "HackRF"), device["serial"][-6:]),
                            hackrf_listen.CHOICE + device["serial"]))
        if chosen not in [value for _text, value in choices]:
            choices.append(("HackRF · …%s, not connected" % chosen[-6:], chosen))
        if (choices, chosen) != self._receivers:
            self._receivers = (choices, chosen)
            self.receiver.clear()
            for text, value in choices:
                self.receiver.addItem(text, value)
            self.receiver.setCurrentIndex(max(0, self.receiver.findData(chosen)))
        self.receiver_name.setVisible(len(choices) > 1)
        self.receiver.setVisible(len(choices) > 1)
        # The HackRF's own demodulator has no squelch.
        self.squelch.setEnabled(chosen == "auto")
        self.squelch.setToolTip("" if chosen == "auto" else "Squelch works with an RTL-SDR stick")

    def _receiver_picked(self):
        on = self.ctl.listening()
        if on:
            self.ctl.stop_listen()
        self.ctl.prefs.set("listen_receiver", self.receiver.currentData())
        self._show_receivers()
        self.refresh()

    def _parse(self):
        """The frequencies typed, read against what the chosen receiver hears."""
        serial = hackrf_listen.chosen(self.ctl.prefs)
        if not serial:
            return listen.parse_freqs(self.freq.text())
        device = hackrf_listen.find(serial, self._hackrfs)
        return listen.parse_freqs(self.freq.text(), hackrf_listen.low_mhz(device), hackrf_listen.HIGH_MHZ, "A HackRF")

    def _save(self):
        prefs = self.ctl.prefs
        for key, value in (("listen_preset", self.preset), ("listen_freq", self.freq.text().strip()),
                           ("listen_mode", self.mode.currentData()), ("listen_squelch", self.squelch.value()),
                           ("listen_gain", self.gain.currentData()), ("listen_volume", self.volume.value())):
            if prefs.get(key) != value:
                prefs.set(key, value)

    def pick(self, key, start=False):
        """A channel tile: its frequencies, mode and squelch, and listen to it at once."""
        self.preset = key
        _name, _short, freqs, mode, squelch, _about = listen.PRESETS[key]
        self.freq.setText(", ".join(freqs))
        self.mode.setCurrentIndex(max(0, self.mode.findData(mode)))
        self.squelch.setValue(squelch)
        self._mark_tile()
        if key in ("air_custom", "fm_radio", "custom") and not start:
            self.freq.setFocus()
            self.freq.selectAll()
        if start:
            self.start()

    def tune(self, freq, mode):
        """Tuned from outside (Spectrum's Listen here): this frequency in this mode, heard at once."""
        self.preset = "custom"
        self.freq.setText(freq)
        self.mode.setCurrentIndex(max(0, self.mode.findData(mode)))
        self.squelch.setValue(0)
        self._mark_tile()
        self.start()

    def _mark_tile(self):
        for key, b in self.tile_buttons.items():
            b.setChecked(key == self.preset)
        self.about.setText(listen.PRESETS[self.preset][5])

    def _squelch_moved(self, value):
        self.squelch_value.setText("Off" if value == 0 else str(value))

    def _volume_moved(self, value):
        self.volume_value.setText("%d%%" % value)
        if self.ctl.listener is not None:
            self.ctl.listener.set_volume(value)
        if self.ctl.prefs.get("listen_volume") != value and not self.volume.isSliderDown():
            self.ctl.prefs.set("listen_volume", value)

    def _retune_if_on(self):
        if self.ctl.listening():
            self.start()

    # Listening
    def actions(self):
        return [self.b_mute, self.b_record, self.b_listen]

    def toggle_mute(self):
        if self.ctl.listener is not None:
            listener = self.ctl.listener
            listener.set_muted(not listener.muted)
        self.refresh()

    def toggle(self):
        if self.ctl.listening():
            self.stop()
        else:
            self.start()

    def start(self):
        try:
            freqs = self._parse()
        except ValueError as exc:
            self.window().toast(str(exc), theme.AMBER, 6)
            return
        self._save()
        why = self.ctl.start_listen(freqs, self.mode.currentData(), self.squelch.value(), self.gain.currentData(),
                                    self.volume.value())
        if why:
            self.window().toast(why, theme.AMBER, 7)
        self.refresh()
        return not why

    def stop(self):
        self.ctl.stop_listen()
        self.refresh()

    def toggle_record(self):
        if not self.ctl.listening() and not self.start():
            return
        listener = self.ctl.listener
        if listener.recording:
            path = listener.stop_recording()
            self.window().toast("Saved %s. It is on the Recordings tab" % path.name if path and path.exists() else
                                "Nothing was heard, so nothing was saved")
        else:
            try:
                path = listener.record(self._folder())
            except OSError as exc:
                self.window().toast("Could not record: %s" % (exc.strerror or exc), theme.RED, 6)
                return
            first = int(listener.freqs[0].split(":")[0])
            self.ctl.recordings.begun(path, first, listener.mode,
                                      scan=listen.words_for(listener.freqs) if listen.scanning(listener.freqs) else "")
            self.window().toast("Recording to %s" % path.name)
        self.refresh()

    def _folder(self):
        return self.ctl.root / "listen"

    def _meter(self):
        listener = self.ctl.listener
        if listener is None or not self.isVisible():
            self.meter_timer.stop()
            self.meter.set_level(0.0, False)
            return
        st = listener.status()
        self.meter.set_level(st["level"], st["open"])

    def hideEvent(self, event):
        super().hideEvent(event)
        self.meter_timer.stop()

    def set_shape(self, shape):
        super().set_shape(shape)
        self.tiles.set_min_width(112 if shape == "narrow" else 128)

    def refresh(self):
        ctl = self.ctl
        listener = ctl.listener
        on = ctl.listening()
        self._show_receivers()
        self.b_mute.setEnabled(on)
        self.b_mute.setText("Unmute speaker" if getattr(listener, "muted", False) else "Mute speaker")
        self.b_listen.setText("Stop" if on else "Listen")
        self.b_listen.setObjectName("danger" if on else "primary")
        self.b_listen.style().unpolish(self.b_listen)
        self.b_listen.style().polish(self.b_listen)
        recording = bool(on and listener.recording)
        self.b_record.setText("Stop recording" if recording else "Record")
        self.b_record.setObjectName("danger" if recording else "")
        self.b_record.style().unpolish(self.b_record)
        self.b_record.style().polish(self.b_record)
        if listener is None:
            try:
                freqs = self._parse()
                self.readout.setText(listen.words_for(freqs))
            except ValueError:
                self.readout.setText("—")
            self.state.set("Not listening")
            self.meter.set_level(0.0, False)
            self.note.setText(ctl.listen_note or "Pick a channel, or type a frequency and press Listen.")
            return
        st = listener.status()
        if st["state"] == "running" and not self.meter_timer.isActive() and self.isVisible():
            self.meter_timer.start()
        self.readout.setText(st["label"])
        if st["state"] == "running":
            if st["checking"]:
                self.state.set("Starting")
            elif st["scanning"]:
                self.state.set("Signal" if st["open"] else "Scanning", "ok" if st["open"] else "")
            else:
                self.state.set("Signal" if st["open"] else "Listening", "ok")
            words = [st["receiver"]]
            if st["recording"]:
                words.append("recording to %s" % st["recording"].rsplit("/", 1)[-1])
            if st["error"]:
                words.append(st["error"])
            if ctl.listen_note:
                words.append(ctl.listen_note)
            self.note.setText("  ·  ".join(words))
        else:
            self.state.set("Stopped", "bad")
            self.note.setText(st["error"] or ctl.listen_note or "rtl_fm stopped")
        self.meter.set_level(st["level"], st["open"])
