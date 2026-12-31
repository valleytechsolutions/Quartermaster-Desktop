"""Stick: the RTL-SDR stick itself. Which sticks are plugged in and what each is doing, whether a stick is good
(rtl_test: its tuner, its gains, samples lost on the way), how far off its clock runs, the three settings every
tool shares (the frequency correction, the gain for aircraft, the bias tee), and whether the programs the tools
need are installed. sdrcheck.py does the asking; this page shows it."""

import os
import shutil

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout, QScrollArea,
                               QSpinBox, QVBoxLayout, QWidget)

from . import distro, hackrf_aircraft, sdrcheck, sdrset, sdrtools, theme
from .widgets import BackgroundRead, Chip, Page, Regrid, button, card, label


def _capabilities(which=None, runner=None):
    """Plain data only: subprocess help never runs on the Qt event thread."""
    from . import adsbfit
    which = which or shutil.which
    bias = sdrcheck.bias_tee_tools(which, **({"runner": runner} if runner else {}))
    dump = adsbfit.find_dump1090(which, runner)
    return bias, dump, which("rtl_adsb") or ""


# What a stick is doing, short enough for a chip (sdrtools.holders has the long words).
SHORT_USE = {"being checked": "Checking", "measuring its frequency error": "Measuring",
             "the wardrive, logging aircraft": "Wardrive: aircraft",
             "the wardrive, listening for sensors": "Wardrive: sensors"}


def _gone(widget):
    """A row that is rebuilt: off the page at once, not only when Qt gets round to deleting it."""
    if widget is not None:
        widget.hide()
        widget.setParent(None)
        widget.deleteLater()


AIR_OPTIONS = (
    ("sky_log", "Save aircraft for WDGWars and Wardrift",
     "Planes heard on the Aircraft tab without a wardrive are kept like a wardrive's and saved in the logs folder "
     "when you stop listening, and every hour while you listen. Uploads sends them on. A wardrive logs its own."),
    ("sky_online", "Look up routes and photos online",
     "For the plane you tap: where its flight comes from and goes (adsbdb.com) and a photo of it "
     "(planespotters.net). Only its address and callsign are sent, never where you are. Kept for later, so it "
     "works offline once seen."),
    ("sky_types_auto", "Get the aircraft list by itself",
     "The free list of registered aircraft (about 10 MB) is fetched the first time planes are heard without it, "
     "so each one shows its exact type, registration and owner."),
    ("sky_reach", "Show how far the stick hears",
     "A dashed outline on the Aircraft map around the furthest planes heard, once they came from enough "
     "directions: an antenna's "
     "blind side, or a hill in the way, shows at a glance."),
    ("sky_by_altitude", "Colour planes by altitude",
     "Off: planes are coloured by what they are (airliner, business jet, light aircraft, helicopter and so on). "
     "On: by how high they fly. Military planes are green and emergencies red either way."))


class StickPage(Page):
    title = "Stick"
    which = None                # a test's stand-ins for finding a program and asking for its help
    runner = None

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
        lay.setContentsMargins(16, 14, 16, 20)
        lay.setSpacing(12)

        # The sticks, and what each is doing.
        sticks, self.sticks_box = card(spacing=6)
        self.sticks_box.addWidget(label("STICKS", "section", 9))
        self.stick_rows = QVBoxLayout()
        self.stick_rows.setSpacing(6)
        self.sticks_box.addLayout(self.stick_rows)
        self.sticks_note = label("", "help", 9, wrap=True)
        self.sticks_box.addWidget(self.sticks_note)
        lay.addWidget(sticks)
        self._sticks_sig = None
        self._use_chips = []

        # Is it good?
        check, cl = card(spacing=8)
        top = QHBoxLayout()
        top.addWidget(label("CHECK THE STICK", "section", 9))
        top.addStretch(1)
        self.pick = QComboBox()
        self.pick.setToolTip("The stick to check or measure")
        top.addWidget(self.pick)
        cl.addLayout(top)
        cl.addWidget(label("Check listens for four seconds with rtl_test and tells which tuner the stick has, the "
                           "gains it offers, and whether samples get lost on the way to the computer. What is "
                           "using the stick stops for it, unless a wardrive is.", "help", 9, wrap=True))
        row = QHBoxLayout()
        row.setSpacing(8)
        self.check_chip = Chip("Not checked yet")
        row.addWidget(self.check_chip, 0, Qt.AlignmentFlag.AlignTop)
        self.check_words = label("Press Check, at the top.", "muted", 9.5, wrap=True)
        row.addWidget(self.check_words, 1)
        cl.addLayout(row)
        self.gains_words = label("", "muted", 8.5, wrap=True)
        self.gains_words.hide()
        cl.addWidget(self.gains_words)
        lay.addWidget(check)

        # How far off is it?
        measure, ml = card(spacing=8)
        ml.addWidget(label("MEASURE THE FREQUENCY ERROR", "section", 9))
        ml.addWidget(label("A stick's clock runs a little fast or slow, so everything it tunes is a little off: "
                           "so many parts per million (ppm). This measures it against the computer's clock for up "
                           "to two minutes; the number settles as it runs. A stick with a TCXO reads close to 0.",
                           "help", 9, wrap=True))
        row = QHBoxLayout()
        row.setSpacing(10)
        self.ppm_value = label("—", None, 20, QFont.Weight.Bold)
        self.ppm_value.setStyleSheet("color: %s;" % theme.GOLD)
        self.ppm_value.setMinimumWidth(104)
        row.addWidget(self.ppm_value)
        self.measure_words = label("Press Measure. Nothing else can use the stick while it runs.", "muted", 9.5,
                                   wrap=True)
        row.addWidget(self.measure_words, 1)
        ml.addLayout(row)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.b_measure = button("Measure", None, self.toggle_measure)
        self.b_measure.setMinimumHeight(36)
        row.addWidget(self.b_measure)
        self.b_use = button("Use this correction", "primary", self.use_measured)
        self.b_use.setMinimumHeight(36)
        self.b_use.setEnabled(False)
        row.addWidget(self.b_use)
        row.addStretch(1)
        ml.addLayout(row)
        lay.addWidget(measure)

        # What every tool is started with.
        settings, g = card(QGridLayout, spacing=10)
        g.setColumnStretch(1, 1)
        g.addWidget(label("SETTINGS FOR EVERY TOOL", "section", 9), 0, 0, 1, 3)
        g.addWidget(label("Frequency correction", None, 10.5, QFont.Weight.DemiBold), 1, 0)
        g.addWidget(label("The stick's frequency error in ppm, as measured above. Every tool of this "
                          "page tunes that much the other way. 0 for a stick with a TCXO.", "help", 9,
                          wrap=True), 1, 1)
        stepper = QWidget()
        sl = QHBoxLayout(stepper)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(4)
        self.ppm = QSpinBox()
        self.ppm.setRange(sdrset.PPM_LOW, sdrset.PPM_HIGH)
        self.ppm.setSuffix(" ppm")
        self.ppm.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.ppm.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.ppm.setMinimumWidth(84)
        self.ppm.setMinimumHeight(36)
        # Two buttons a finger can hit, in place of the spin box's own small arrows.
        for text, step in (("−", -1), ("+", 1)):
            b = button(text, None, lambda _=False, s=step: self.ppm.setValue(self.ppm.value() + s))
            b.setFixedSize(40, 36)
            b.setAutoRepeat(True)
            b.setToolTip("One ppm %s" % ("less" if step < 0 else "more"))
            sl.addWidget(b)
            if step < 0:
                sl.addWidget(self.ppm)
        g.addWidget(stepper, 1, 2)
        g.addWidget(label("Gain for aircraft", None, 10.5, QFont.Weight.DemiBold), 2, 0)
        g.addWidget(label("How much the stick amplifies while it listens for aircraft. Automatic lets the tuner "
                          "choose. Maximum hears the furthest planes with a small antenna; less helps when a strong "
                          "signal nearby drowns the rest. Radio and Spectrum have a gain of their own.", "help", 9,
                          wrap=True), 2, 1)
        self.gain = QComboBox()
        self.gain.setMinimumHeight(36)
        g.addWidget(self.gain, 2, 2)
        g.addWidget(label("Decoder for aircraft", None, 10.5, QFont.Weight.DemiBold), 3, 0)
        self.decoder_help = label("", "help", 9, wrap=True)
        g.addWidget(self.decoder_help, 3, 1)
        self.decoder = QComboBox()
        self.decoder.setMinimumHeight(36)
        self.decoder.addItem("dump1090 (best)", "auto")
        self.decoder.addItem("rtl_adsb", "rtl_adsb")
        self.decoder.setCurrentIndex(max(0, self.decoder.findData(ctl.prefs.get("sky_decoder", "auto"))))
        self.decoder.activated.connect(self._decoder_picked)
        g.addWidget(self.decoder, 3, 2)
        self.bias_name = label("Bias tee", None, 10.5, QFont.Weight.DemiBold)
        g.addWidget(self.bias_name, 4, 0)
        self.bias_help = label("", "help", 9, wrap=True)
        g.addWidget(self.bias_help, 4, 1)
        self.bias = QCheckBox("On")
        self.bias.setMinimumHeight(32)
        g.addWidget(self.bias, 4, 2)
        self.settings_note = label("A change is used the next time a tool starts: stop what is running and start "
                                   "it again.", "muted", 9, wrap=True)
        g.addWidget(self.settings_note, 5, 0, 1, 3)
        lay.addWidget(settings)
        self.grid = Regrid(g)

        # Aircraft: what is kept and looked up for the planes the Aircraft tab hears.
        air, al = card(spacing=6)
        al.addWidget(label("AIRCRAFT", "section", 9))
        al.addWidget(label("Receiver for aircraft", None, 10.5, QFont.Weight.DemiBold))
        self.aircraft_source = QComboBox()
        self.aircraft_source.setMinimumHeight(36)
        self.aircraft_source.addItem("Auto (RTL-SDR or system feed)", "auto")
        self.aircraft_source.addItem("HackRF / PortaPack HRF (experimental)", "hackrf")
        self.aircraft_source.addItem("ADSBee USB (experimental)", "adsbee")
        self.aircraft_source.setCurrentIndex(max(0, self.aircraft_source.findData(
            hackrf_aircraft.source(ctl.prefs))))
        self.aircraft_source.activated.connect(self._source_picked)
        al.addWidget(self.aircraft_source)
        self.hackrf_device = QComboBox()
        self.hackrf_device.setMinimumHeight(36)
        self.hackrf_device.activated.connect(lambda _i: self.ctl.set_sdr(
            "adsb_hackrf_serial", self.hackrf_device.currentData()))
        al.addWidget(self.hackrf_device)
        self.hackrf_help = label("", "help", 9, wrap=True)
        al.addWidget(self.hackrf_help)
        self._hackrf_choices = None
        self.adsbee_device = QComboBox()
        self.adsbee_device.setMinimumHeight(36)
        self.adsbee_device.activated.connect(lambda _i: self.ctl.set_sdr(
            "adsb_adsbee_serial", self.adsbee_device.currentData()))
        al.addWidget(self.adsbee_device)
        self._adsbee_choices = None
        self._show_hackrf()
        self.air_boxes = {}
        for key, text, about in AIR_OPTIONS:
            box = QCheckBox(text)
            box.setMinimumHeight(30)
            box.setChecked(bool(ctl.prefs.get(key, True)))
            box.toggled.connect(lambda on, k=key: self.ctl.prefs.set(k, bool(on)))
            al.addWidget(box)
            al.addWidget(label(about, "help", 9, wrap=True))
            self.air_boxes[key] = box
        lay.addWidget(air)

        # The programs behind the tools.
        programs, self.programs_box = card(spacing=6)
        self.programs_box.addWidget(label("PROGRAMS", "section", 9))
        self.program_rows = QGridLayout()
        self.program_rows.setHorizontalSpacing(10)
        self.program_rows.setVerticalSpacing(6)
        self.program_rows.setColumnStretch(1, 1)
        self.programs_box.addLayout(self.program_rows)
        self.install_row = QWidget()
        il = QHBoxLayout(self.install_row)
        il.setContentsMargins(0, 4, 0, 0)
        il.setSpacing(8)
        self.install_words = label("", "muted", 9, wrap=True)
        il.addWidget(self.install_words, 1)
        self.b_copy = button("Copy", None, self.copy_install)
        self.b_copy.setToolTip("Copy the setup instructions")
        il.addWidget(self.b_copy, 0, Qt.AlignmentFlag.AlignTop)
        self.programs_box.addWidget(self.install_row)
        lay.addWidget(programs)
        lay.addStretch(1)

        self.b_check = button("Check", "primary", self.check)
        self.measured = None        # the ppm of the last measurement
        self._probed = False
        self._decoder_info = ("", "")
        self._capability_reader = BackgroundRead(self)
        self._capability_reader.ready.connect(self._capabilities_ready)
        self._job_seen = None
        self._jobs = {}             # the last check and the last measurement: each has a card of its own
        self._ended = {}            # and what each said when it ended, read once
        self._bias = {}
        self._fill_gain()
        self.ppm.setValue(sdrset.clean_ppm(ctl.prefs.get("sdr_ppm", 0)))
        self.bias.setChecked(bool(ctl.prefs.get("sdr_bias_tee", False)))
        self.ppm.valueChanged.connect(lambda value: self.ctl.set_sdr("sdr_ppm", int(value)))
        self.gain.activated.connect(lambda _i: self.ctl.set_sdr("adsb_gain", self.gain.currentData()))
        self.bias.toggled.connect(self._bias_toggled)
        self._show_bias()
        self._show_decoder()

    def actions(self):
        return [self.b_check]

    def set_shape(self, shape):
        """Portrait: each setting's name and control on one line, and what it does under them."""
        super().set_shape(shape)
        self.grid.set_narrow(shape == "narrow")

    # The settings
    def _fill_gain(self):
        """Automatic, Maximum, and each gain the stick offers: its own list once a check has read it."""
        prefs = self.ctl.prefs
        chosen = sdrset.clean_gain(prefs.get("adsb_gain", "auto"))
        gains = [str(x) for x in prefs.get("sdr_gains") or sdrset.USUAL_GAINS]
        self.gain.blockSignals(True)
        self.gain.clear()
        self.gain.addItem("Automatic", "auto")
        self.gain.addItem("Maximum (%s dB)" % sdrset.MAX_GAIN, "max")
        for value in gains:
            self.gain.addItem("%s dB" % value, sdrset.clean_gain(value))
        if self.gain.findData(chosen) < 0:
            self.gain.addItem("%s dB" % chosen, chosen)
        self.gain.setCurrentIndex(max(0, self.gain.findData(chosen)))
        self.gain.blockSignals(False)

    def _decoder_picked(self, _index):
        self.ctl.set_sdr("sky_decoder", self.decoder.currentData())
        self._show_decoder()

    def _show_decoder(self):
        """What hears the aircraft now, in words, under the choice."""
        from . import adsbfit
        dump, rtl = self._decoder_info
        now = os.path.basename(dump) if dump and adsbfit.wanted() else "rtl_adsb" if rtl else ""
        words = "The program that turns the stick's signal into aircraft. dump1090 hears far more planes than " \
                "rtl_adsb and mends damaged messages. "
        if not dump:
            words += ("Windows uses the installed rtl_adsb receiver. A native dump1090 build must support explicit "
                      "USB serial selection." if os.name == "nt" else
                      "dump1090 is not installed, so rtl_adsb is used: %s  (or run the installer again)." %
                      distro.dump1090_hint())
        elif now:
            words += "In use: %s." % now
            if now == "rtl_adsb" and self.ctl.prefs.get("sdr_bias_tee") and \
                    self.ctl.prefs.get("sky_decoder", "auto") != "rtl_adsb":
                words += " (dump1090 cannot switch the bias tee on.)"
        self.decoder_help.setText(words)

    def _bias_toggled(self, on):
        self.ctl.set_sdr("sdr_bias_tee", bool(on))
        self._show_bias()
        self._show_decoder()

    def _show_bias(self):
        """The bias tee is only offered when an installed rtl_adsb or rtl_fm can switch it on."""
        able = [name for name in ("rtl_adsb", "rtl_fm", "rtl_power", "rtl_tcp", "rtl_433") if self._bias.get(name)]
        shown = bool(self._bias.get("rtl_adsb") or self._bias.get("rtl_fm"))
        for w in (self.bias_name, self.bias_help, self.bias):
            w.setVisible(shown)
        tools = {"rtl_adsb": "Aircraft", "rtl_fm": "Radio", "rtl_power": "Spectrum", "rtl_tcp": "Waterfall",
                 "rtl_433": "Sensors"}
        self.bias_help.setText(
            "Puts 4.5 V on the antenna lead, to feed an amplifier (LNA) at the antenna, for an RTL-SDR Blog V3 or "
            "V4 stick. It must stay off with a plain antenna: one that is a short circuit to DC can damage the "
            "stick. Used by %s. Turning it off here stops the tools from switching it on; unplug the stick to be "
            "sure the power is gone." % ", ".join(tools[name] for name in able))
        self.bias.setText("On: 4.5 V on the lead" if self.bias.isChecked() else "Off")

    def probe(self):
        """Look for the programs, and ask each what it can do. Once when the tab is first opened, and after
        Check, in case one was installed since."""
        ctl = self.ctl
        which = self.which or ((lambda name: name) if ctl.demo else None)
        rows = sdrcheck.programs(which) if which is not None else sdrcheck.programs()
        if ctl.demo or self.which is not None or self.runner is not None:
            self._capabilities_ready(_capabilities(which, self.runner or (sdrcheck.demo_runner if ctl.demo else None)))
        else:
            self._capability_reader.start(_capabilities)
        self._probed = True
        while self.program_rows.count():
            _gone(self.program_rows.takeAt(0).widget())
        for i, row in enumerate(rows):
            name = label(row["name"], None, 10, QFont.Weight.DemiBold)
            name.setFont(theme.mono_font(9.5, True))
            self.program_rows.addWidget(name, i, 0)
            use = label(row["use"] + (" (optional)" if row["optional"] else ""), "muted", 9, wrap=True)
            self.program_rows.addWidget(use, i, 1)
            if row["path"]:
                chip = Chip("Installed", "ok")
                chip.setToolTip(row["path"])
            else:
                chip = Chip("Not installed", "" if row["optional"] else "bad")
            self.program_rows.addWidget(chip, i, 2, Qt.AlignmentFlag.AlignRight)
        lacking = sdrcheck.missing(rows)
        self.install_row.setVisible(bool(lacking))
        self.install_words.setText("Missing: %s. Install with:  %s" % (", ".join(lacking), sdrcheck.INSTALL_LINE))
        self._show_bias()
        return rows

    def _capabilities_ready(self, result):
        self._bias, dump, rtl = result
        self._decoder_info = (dump, rtl)
        self._show_bias()
        self._show_decoder()

    def copy_install(self):
        QApplication.clipboard().setText(sdrcheck.INSTALL_LINE)
        self.window().toast("Copied: %s" % sdrcheck.INSTALL_LINE)

    # Check and measure
    def _index(self):
        index = self.pick.currentData()
        return int(index) if index is not None else 0

    def check(self):
        why = self.ctl.check_stick(self._index())
        if why:
            self.window().toast(why, theme.AMBER, 7)
        self.refresh()

    def toggle_measure(self):
        job = self.ctl.stick_job
        if job is not None and job.measure and job.state == "running":
            self.ctl.stop_stick_job()
        else:
            why = self.ctl.check_stick(self._index(), measure=True)
            if why:
                self.window().toast(why, theme.AMBER, 7)
        self.refresh()

    def use_measured(self):
        if self.measured is None:
            return
        value = sdrset.clean_ppm(self.measured)
        self.ppm.setValue(value)
        self.ctl.set_sdr("sdr_ppm", value)
        self.window().toast("Frequency correction set to %+d ppm, for every tool from its next start" % value)

    def shown(self):
        if not self._probed:
            self.probe()
        self.refresh()

    # What is shown
    def _source_picked(self, _index):
        self.ctl.set_sdr("adsb_source", self.aircraft_source.currentData())
        self._show_hackrf()

    def _show_hackrf(self):
        ctl = self.ctl
        chosen = hackrf_aircraft.serial(ctl.prefs)
        found = hackrf_aircraft.hackrf.devices() if hackrf_aircraft.LINUX else []
        choices = [("", "Only connected HackRF")]
        choices += [(row["serial"], "%s · %s" % (row["label"], row["serial"][-8:])) for row in found]
        if chosen and not any(value == chosen for value, _ in choices):
            choices.append((chosen, "Not connected · " + chosen[-8:]))
        if (choices, chosen) != self._hackrf_choices:
            self._hackrf_choices = (choices, chosen)
            self.hackrf_device.clear()
            for value, text in choices:
                self.hackrf_device.addItem(text, value)
            self.hackrf_device.setCurrentIndex(max(0, self.hackrf_device.findData(chosen)))
        active = ctl.wardriving or ctl.sky is not None
        selected = hackrf_aircraft.source(ctl.prefs) == "hackrf"
        selected_adsbee = hackrf_aircraft.source(ctl.prefs) == "adsbee"
        self.aircraft_source.setCurrentIndex(max(0, self.aircraft_source.findData(
            hackrf_aircraft.source(ctl.prefs))))
        self.aircraft_source.setEnabled(not active)
        self.aircraft_source.model().item(self.aircraft_source.findData("hackrf")).setEnabled(hackrf_aircraft.LINUX)
        self.hackrf_device.setVisible(selected)
        self.hackrf_device.setEnabled(hackrf_aircraft.LINUX and not active)
        adsbee_chosen = hackrf_aircraft.adsbee_aircraft.serial(ctl.prefs)
        adsbees = getattr(ctl.hw, "adsbees", ())
        adsbee_choices = [("", "Only connected ADSBee")]
        adsbee_choices += [(row["serial"], "%s · %s" % (row["label"], row["serial"][-8:]))
                          for row in adsbees if row.get("serial")]
        if adsbee_chosen and not any(value == adsbee_chosen for value, _ in adsbee_choices):
            adsbee_choices.append((adsbee_chosen, "Not connected · " + adsbee_chosen[-8:]))
        if (adsbee_choices, adsbee_chosen) != self._adsbee_choices:
            self._adsbee_choices = (adsbee_choices, adsbee_chosen)
            self.adsbee_device.clear()
            for value, text in adsbee_choices:
                self.adsbee_device.addItem(text, value)
            self.adsbee_device.setCurrentIndex(max(0, self.adsbee_device.findData(adsbee_chosen)))
        self.adsbee_device.setVisible(selected_adsbee)
        self.adsbee_device.setEnabled(not active)
        words = ("Native HackRF reception requires Linux." if selected and not hackrf_aircraft.LINUX else
                 "Stop Aircraft and the wardrive to change receivers." if active else
                 "ADSBee reads decoded aircraft over USB. Keep the host GPS connected separately. "
                 "Select its unique USB serial; console output settings are changed temporarily and restored on close. "
                 "No firmware or saved device settings are changed. RTL-SDR gain and bias tee do not apply." if selected_adsbee else
                 "HackRF is receive-only at 1090 MHz. Put a PortaPack in HRF mode. Install hackrf and "
                 "dump1090-fa; compatibility is checked when listening starts. The experimental 2.4 MS/s "
                 "path has not been measured for sensitivity. RTL-SDR gain and bias tee do not apply." if selected else
                 "Auto keeps the existing RTL-SDR and system-feed behavior. HackRF and ADSBee are selected separately." +
                 (" An ADSBee is connected; select ADSBee USB to use it." if adsbees else ""))
        self.hackrf_help.setText(words)

    def _show_sticks(self):
        ctl = self.ctl
        try:
            sticks = list(ctl.sensor_dongles())
        except OSError:
            sticks = []
        uses = sdrtools.uses(ctl)
        sig = [(s.get("usb_id"), s.get("label"), s.get("port"), s.get("driver"),
                s.get("problem"), s.get("selection_error")) for s in sticks]
        if sig != self._sticks_sig:
            self._sticks_sig = sig
            while self.stick_rows.count():
                item = self.stick_rows.takeAt(0)
                if item.layout() is not None:
                    while item.layout().count():
                        _gone(item.layout().takeAt(0).widget())
            self._use_chips = []
            for i, stick in enumerate(sticks):
                # Its number and what it is doing on one line, what it is under them: whole on a narrow screen too.
                row = QGridLayout()
                row.setHorizontalSpacing(8)
                row.setVerticalSpacing(1)
                row.setColumnStretch(0, 1)
                row.addWidget(label("Stick %d" % (i + 1), None, 10.5, QFont.Weight.DemiBold), 0, 0)
                chip = Chip("Free")
                row.addWidget(chip, 0, 1, Qt.AlignmentFlag.AlignRight)
                description = "%s  ·  %s  ·  %s" % (stick.get("label") or "RTL-SDR",
                                                      stick.get("location") or stick.get("port", "?"),
                                                      stick.get("usb_id", ""))
                if "ready" in stick:
                    from quartermaster.winsdr import problem_words
                    description += "\n" + (stick.get("selection_error") or problem_words(stick))
                about = label(description, "muted", 9, wrap=True)
                row.addWidget(about, 1, 0, 1, 2)
                self._use_chips.append(chip)
                self.stick_rows.addLayout(row)
            chosen = self._index()
            self.pick.blockSignals(True)
            self.pick.clear()
            for i in range(len(sticks)):
                self.pick.addItem("Stick %d" % (i + 1), i)
            self.pick.setCurrentIndex(chosen if chosen < len(sticks) else 0)
            self.pick.blockSignals(False)
            self.pick.setVisible(len(sticks) > 1)
            self.sticks_note.setText(
                "No RTL-SDR stick plugged in. Any RTL2832U stick works, such as an RTL-SDR Blog V3 or V4 or a "
                "Nooelec NESDR: plug one in and it shows here." if not sticks else
                "One stick does one thing at a time. With one stick, the tool you start last gets it and the one "
                "before stops; a wardrive keeps its stick until it ends. A second stick lets two tools run."
                if len(sticks) == 1 else
                "One stick does one thing at a time. A tool takes the last stick that is free, so the first stays "
                "for aircraft; a wardrive keeps its sticks until it ends.")
        for i, chip in enumerate(self._use_chips):
            words = uses.get(i)
            blocked = sticks[i].get("selection_error") or sticks[i].get("ready") is False
            chip.set(SHORT_USE.get(words, words) if words else "Setup needed" if blocked else "Free",
                     "ok" if words else "warn" if blocked else "")
            chip.setToolTip("Stick %d: %s" % (i + 1, words) if words else "Nothing is using this stick")

    def refresh(self):
        ctl = self.ctl
        self._show_hackrf()
        self._show_sticks()
        job = ctl.stick_job
        running = job is not None and job.state == "running"
        measuring = running and job.measure
        self.b_check.setEnabled(not (running and not job.measure))
        self.b_check.setText("Checking…" if running and not job.measure else "Check")
        self.b_measure.setText("Stop" if measuring else "Measure")
        name = "danger" if measuring else ""
        if self.b_measure.objectName() != name:
            self.b_measure.setObjectName(name)
            self.b_measure.style().unpolish(self.b_measure)
            self.b_measure.style().polish(self.b_measure)
        if job is not None:
            self._jobs[job.kind] = job
        # Each card from its own job: a check that Measure cut short, or the other way round, still says how it
        # ended and is not left saying that it runs.
        measure, check = self._jobs.get("measure"), self._jobs.get("check")
        if measure is not None:
            st = self._status(measure)
            running = st["state"] == "running"
            if st["ppm"] is not None:
                self.ppm_value.setText("%+d ppm" % st["ppm"])
            elif running:
                self.ppm_value.setText("…")
            words = st["words"]
            if running:
                words += "  %d s left." % round(st["left"])
            self.measure_words.setText(words)
            # Offered only when it can be trusted: a full run with no samples lost.
            self.measured = st["ppm"] if not running and st["level"] == "ok" else None
            self.b_use.setEnabled(self.measured is not None)
        if check is not None:
            st = self._status(check)
            running = st["state"] == "running"
            self.check_chip.set({"ok": "Good", "warn": "Works, with a warning", "bad": "Not working"}.get(
                st["level"], "Checking…"), st["level"])
            self.check_words.setText(st["words"])
            if st["gains"]:
                self.gains_words.setText("Gains, in dB: %s" % "  ".join(st["gains"]))
                self.gains_words.show()
            if not running and self._job_seen is not check:
                # Once for each check: the gains this very stick offers are what the aircraft gain is picked from.
                self._job_seen = check
                if st["gains"] and list(ctl.prefs.get("sdr_gains") or []) != st["gains"]:
                    ctl.prefs.set("sdr_gains", st["gains"])
                    self._fill_gain()
                self.probe()

    def _status(self, job):
        """What a job says now. One that has ended and been read to its last line says the same from then on."""
        kept = self._ended.get(job.kind)
        if kept is not None and kept[0] is job:
            return kept[1]
        st = job.status()
        if st["state"] != "running" and job.ended is not None:
            self._ended[job.kind] = (job, st)
        return st
