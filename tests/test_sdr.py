"""ADS-B and the RTL-SDR tools in one page: the tabs and the names they had as pages of their own, Spectrum
(rtl_power), the Stick's check, measurement and settings (rtl_test), the settings reaching every tool's command
line, and the rules of who gets a stick."""

import os
import subprocess
import threading
import time

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication

from quartermaster import adsb, config

from qmdesk import distro, enginefit, listen, sdrcheck, sdrset, sdrtools, sensors, spectrum, theme
from qmdesk.core import Controller
from qmdesk.sdrpage import NAME

enginefit.apply()

FM = (88_000_000, 108_000_000)
STICK = {"usb_id": "0bda:2838", "label": "Realtek RTL2838UHIDIR", "port": "1-2"}
NAMES = lambda name: name                                   # every program is "installed", under its own name
OLD_USAGE = "Usage:\t[-d device_index (default: 0)]\n\t[-g tuner_gain (default: automatic)]\n"
NEW_433 = '  [-t <settings>] apply a list of keyword=value settings to the SDR device\n' \
          '       for RTL-SDR use "direct_samp[=1]", "offset_tune[=1]", "digital_agc[=1]", "biastee[=1]"\n'


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def ctl(tmp_path):
    sdrcheck.forget()
    controller = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    yield controller
    controller.demo = True
    controller.drive = None
    controller.close()
    sdrset.load({})                                         # the next test starts from the defaults
    sdrcheck.forget()


def until(check, seconds=5.0, app=None):
    """Wait for something a thread brings about, without a fixed sleep."""
    end = time.time() + seconds
    while time.time() < end:
        if check():
            return True
        if app is not None:
            app.processEvents()
        time.sleep(0.01)
    return bool(check())


def window_with(ctl, app, size=(960, 600)):
    from qmdesk.window import MainWindow
    w = MainWindow(ctl, splash=False)
    w.resize(*size)
    w.show()
    app.processEvents()
    return w


def one_stick(ctl, count=1):
    ctl.sensor_dongles = lambda: [STICK] * count


class Tool:
    """Stands in for anything that holds a stick: a listener, a scan, the Aircraft tab's own receiver."""

    def __init__(self, index=0, shared=False):
        self.state, self.index, self.stops, self.shared = "running", index, 0, shared
        self.aircraft = object()                            # as a wardrive: its aircraft receiver

    def stop(self, *args, **kwargs):
        self.state, self.stops = "stopped", self.stops + 1

    def status(self):
        return {"shared": self.shared, "state": self.state, "listening": self.state == "running"}


# The page and its tabs

def test_one_side_bar_item_holds_the_tabs(app, ctl):
    from qmdesk.sdrpage import TABS, SdrPage
    from qmdesk.window import NAV
    names = [name for name, *_ in NAV]
    assert NAME == "RTL-SDR" and NAME in names
    assert not {"Aircraft", "Sensors", "Listen", "Radio", "Spectrum", "Stick"} & set(names)
    assert [tab for tab, _cls in TABS] == ["Aircraft", "Waterfall", "Radio", "Recordings", "Spectrum", "Sensors", "Stick"]
    w = window_with(ctl, app)
    try:
        hub = w.pages[NAME]
        assert isinstance(hub, SdrPage) and hub.title == "RTL-SDR"
        assert list(w.pages) == names and len(w.pages) == len(names)        # going through gives the side bar only
        # Each tab is found under its own name, and Radio under the name it had as a page.
        for tab, cls in TABS:
            assert tab in w.pages and isinstance(w.pages[tab], cls) and w.pages.get(tab) is hub.tabs[tab]
        assert w.pages["Listen"] is w.pages["Radio"] and "Listen" in w.pages
        assert "Nowhere" not in w.pages and w.pages.get("Nowhere") is None
        with pytest.raises(KeyError):
            w.pages["Nowhere"]
        assert "RTL-SDR stick" in sdrtools.summary(ctl)
    finally:
        w.close()


def test_a_tabs_old_name_opens_the_page_on_that_tab(app, ctl):
    from qmdesk.sdrpage import SdrPage
    w = window_with(ctl, app)
    try:
        hub = w.pages[NAME]
        # Radio first: only the tab that is opened wakes up, so the demo's sky is not started on the way.
        w.open_page("Listen")
        app.processEvents()
        assert w.stack.currentWidget() is hub and hub.current == "Radio" and w.navs[NAME].isChecked()
        assert hub.inner.currentWidget() is w.pages["Radio"] and hub.buttons["Radio"].isChecked()
        assert ctl.sky is None and w.title.text() == hub.title
        assert ctl.prefs["sdr_tab"] == "Radio"
        w.open_page("Wardrive")
        w.open_page("ADS-B")                                # the side bar item: the tab last open
        assert hub.current == "Radio"
        for tab in ("Spectrum", "Stick", "Sensors", "Aircraft"):
            w.open_page(tab)
            app.processEvents()
            assert w.stack.currentWidget() is hub and hub.current == tab == ctl.prefs["sdr_tab"]
            assert hub.inner.currentWidget().isVisible()
        assert ctl.sky is not None                          # Aircraft listens by itself once its tab is open
        hub.buttons["Spectrum"].click()                     # a tap on a tab
        assert hub.current == "Spectrum" and ctl.prefs["sdr_tab"] == "Spectrum"
        assert SdrPage(ctl).current == "Spectrum"           # and the next run opens there
        ctl.prefs["sdr_tab"] = "Gone"
        assert SdrPage(ctl).current == "Aircraft"
    finally:
        w.close()


def test_the_header_has_the_open_tabs_buttons_only(app, ctl):
    w = window_with(ctl, app)
    try:
        hub = w.pages[NAME]
        wanted = {"Aircraft": ["Stop listening"], "Waterfall": ["Controls", "Mute", "Record", "Start"],
                  "Radio": ["Mute speaker", "Record", "Listen"], "Spectrum": ["Scan"],
                  "Sensors": ["Listen", "Mine", "My car"], "Stick": ["Check"]}
        every = hub.actions()
        assert hub.actions() == every and len(every) == 13   # asked twice, the same buttons
        for tab, texts in wanted.items():
            w.open_page(tab)
            w.refresh()
            shown = [b for b in every if not b.isHidden()]
            assert [b.text() for b in shown] == texts, tab
            assert shown == hub._actions[tab] and w._current_actions() == every
        hub.buttons["Radio"].click()                        # by the tab itself, too
        assert [b.text() for b in every if not b.isHidden()] == ["Mute speaker", "Record", "Listen"]
        w.open_page("Logs")
        assert all(b.isHidden() for b in every)
    finally:
        w.close()


def test_a_dot_shows_what_runs(app, ctl):
    w = window_with(ctl, app)
    try:
        hub = w.pages[NAME]
        w.open_page("Stick")
        w.refresh()
        assert w.navs[NAME].badge is None and not any(b.running for b in hub.buttons.values())
        assert hub.line.text() == "2 RTL-SDR sticks  ·  all free"
        assert ctl.start_spectrum(*FM) == ""
        w.refresh()
        assert w.navs[NAME].badge == theme.GREEN and hub.buttons["Spectrum"].running
        assert hub.line.text() == "2 RTL-SDR sticks  ·  stick 2: Spectrum"
        assert ctl.start_listen(["121500000"]) == ""
        w.refresh()
        assert hub.buttons["Radio"].running and "stick 1: Radio" in hub.line.text()
        ctl.stop_spectrum()
        listener = ctl.listener
        ctl.stop_listen()
        assert until(lambda: listener.state != "running")
        w.refresh()
        assert w.navs[NAME].badge is None and not hub.buttons["Spectrum"].running
        assert ctl.start_sensors(by_hand=True) == ""
        w.refresh()
        assert w.navs[NAME].badge == theme.GREEN and hub.buttons["Sensors"].running
        w.open_page("Wardrive")                             # the dot shows from any page
        w.refresh()
        assert w.navs[NAME].badge == theme.GREEN
        # A check or a measurement holds a stick too: the side bar shows it as the Stick tab does.
        ctl.stop_sensors()
        w.refresh()
        assert w.navs[NAME].badge is None
        assert ctl.check_stick(0, measure=True) == ""
        w.refresh()
        assert w.navs[NAME].badge == theme.GREEN
        w.open_page("Stick")
        w.refresh()
        assert w.navs[NAME].badge == theme.GREEN and hub.buttons["Stick"].running
        ctl.stop_stick_job()
        w.refresh()
        assert w.navs[NAME].badge is None and not hub.buttons["Stick"].running
    finally:
        w.close()


def test_the_line_says_what_the_sticks_do(ctl):
    one_stick(ctl, 0)
    assert sdrtools.summary(ctl) == "No RTL-SDR stick plugged in"
    one_stick(ctl)
    assert sdrtools.summary(ctl) == "1 RTL-SDR stick  ·  free"
    assert ctl.start_spectrum(*FM) == ""
    assert sdrtools.summary(ctl) == "1 RTL-SDR stick  ·  Spectrum is using it"
    assert sdrtools.uses(ctl) == {0: "Spectrum"}
    ctl.demo, ctl.drive = False, Tool()                     # a wardrive that logs aircraft
    ctl.spectrum.stop()
    assert sdrtools.summary(ctl) == "1 RTL-SDR stick  ·  in use by the wardrive, logging aircraft"


# Spectrum: the numbers

def test_a_sweep_has_600_slices_at_most_of_a_round_width():
    for key, name, lo, hi, mode, raster in spectrum.BANDS:
        lo_hz, hi_hz = spectrum.band_range(key)
        width = spectrum.bin_for(lo_hz, hi_hz)
        assert spectrum.cells_for(lo_hz, hi_hz) <= spectrum.MAX_BINS, name
        assert str(int(width)).rstrip("0") in ("1", "2", "25", "5"), (name, width)      # 1, 2, 2.5 or 5 times ten
        assert spectrum.cells_for(lo_hz, hi_hz) >= 100, name                            # and never a coarse few
    assert spectrum.bin_for(*FM) == 50_000 and spectrum.cells_for(*FM) == 400
    assert spectrum.bin_for(162_400_000, 162_550_000) == 1000              # never finer than a kHz
    assert spectrum.bin_for(24_000_000, 524_000_000) == 1_000_000
    assert [key for key, *_ in spectrum.BANDS] == ["fm", "air", "2m", "marine", "weather", "70cm", "ism433", "frs",
                                                   "ism868", "ism915", "adsb", "sweep1", "sweep2", "sweep3"]
    assert spectrum.BAND["adsb"][3] is None and spectrum.BAND["air"][3] == "am" and spectrum.BAND["fm"][3] == "wbfm"


def test_your_own_start_and_end_are_checked():
    assert spectrum.custom_range("430", "440") == (430_000_000, 440_000_000)
    assert spectrum.custom_range(" 144,5 ", "146") == (144_500_000, 146_000_000)       # a comma for the point
    assert spectrum.custom_range(24, 524) == (24_000_000, 524_000_000)
    for start, end, words in (("", "440", "Type a start"), ("abc", "5", "Type a start"), ("10", "30", "24 to 1766"),
                              ("1700", "1800", "24 to 1766"), ("440", "430", "above the start"),
                              ("440", "440", "above the start"), ("100", "700", "At most 500 MHz"),
                              ("100", "100.001", "At least 20 kHz"), ("nan", "5", "Type a start")):
        with pytest.raises(ValueError, match=words):
            spectrum.custom_range(start, end)


def test_the_command_line():
    assert spectrum.command(0, *FM) == ["rtl_power", "-d", "0", "-f", "88000000:108000000:50000", "-i", "1", "-c",
                                        "20%", "-"]
    args = spectrum.command(1, 433_050_000, 434_790_000, gain="49.6", ppm=-12, bias=True, binary="/usr/bin/rtl_power")
    assert args == ["/usr/bin/rtl_power", "-d", "1", "-f", "433050000:434790000:5000", "-i", "1", "-c", "20%",
                    "-g", "49.6", "-p", "-12", "-T", "-"]


def test_a_line_of_rtl_power_is_read_and_junk_is_not():
    low, high, step, values = spectrum.parse_line("2026-12-01, 10:15:36, 88000000, 90000000, 500000.00, 8, "
                                                  "-50.1, -49.8, -20.5, -50.0, -50.0\n")
    assert (low, high, step) == (88e6, 90e6, 5e5) and list(values) == [-50.1, -49.8, -20.5, -50.0, -50.0]
    for junk in ("", "\n", "Number of frequency hops: 9", "date, time, Hz low, Hz high, Hz step, samples, dB",
                 "2026-12-01, 10:15:36, 88000000, 90000000, 500000.00, 8", "a,b,c,d,e,f,g",
                 "2026-12-01, 10:15:36, 90000000, 88000000, 500000.00, 8, -50.0",     # ends before it starts
                 "2026-12-01, 10:15:36, 88000000, 90000000, 0, 8, -50.0",
                 "2026-12-01, 10:15:36, 88000000, 90000000, 500000.00, 8, -50.0, oops"):
        assert spectrum.parse_line(junk) is None, junk


def line(low, high, step, values):
    return "2026-12-01, 10:15:36, %d, %d, %.2f, 8, %s\n" % (low, high, step, ", ".join("%.2f" % v for v in values))


def test_lines_are_put_together_into_whole_sweeps():
    s = spectrum.Sweeps(88_000_000, 90_000_000, 250_000)    # eight slices
    assert s.count == 8 and s.current is None
    # A sweep comes as one line for each step across the band, the last value of each line said twice.
    assert s.feed(line(88_000_000, 89_000_000, 250_000, [-50, -49, -30, -50, -50])) is False
    assert s.feed("Number of frequency hops: 2\n") is False and s.feed("garbage, , ,\n") is False
    assert s.sweeps == 0 and s.progress == 0.5
    assert s.feed(line(89_000_000, 90_000_000, 250_000, [-48, -50, -10, -51, -51])) is True     # reached the end
    assert s.sweeps == 1 and list(s.current) == [-50, -49, -30, -50, -48, -50, -10, -51]
    assert s.where[2] == 88_500_000 and s.where[6] == 89_500_000
    # The next sweep: finer than asked for, as the real one is, so the strongest of each slice is kept.
    fine = [-50, -50, -50, -44, -50, -50, -50, -50, -50]
    assert s.feed(line(88_000_000, 89_000_000, 125_000, fine)) is False
    assert s.feed(line(89_000_000, 90_000_000, 125_000, [-52] * 9)) is True
    assert list(s.current) == [-50, -44, -50, -50, -52, -52, -52, -52] and s.where[1] == 88_375_000
    # The peaks held are the strongest each slice ever was; the waterfall has every sweep, the oldest first.
    assert list(s.peak) == [-50, -44, -30, -50, -48, -50, -10, -51]
    current, peak, history, count = s.snapshot()
    assert count == 2 and len(history) == 2 and list(history[0])[6] == -10 and list(history[1]) == list(current)
    s.reset_peaks()
    assert list(s.peak) == list(s.current)


def test_a_sweep_that_stops_short_is_whole_when_the_frequency_goes_back_down():
    s = spectrum.Sweeps(88_000_000, 90_000_000, 250_000)
    # This rtl_power never quite reaches the end, and leaves a slice out, with a value that is not a number.
    assert s.feed(line(88_000_000, 88_750_000, 250_000, [-50, -40, -50, -50])) is False
    assert s.feed("2026-12-01, 10:15:36, 89000000, 89750000, 250000.00, 8, -46.00, nan, -42.00, -42.00\n") is False
    assert s.sweeps == 0
    assert s.feed(line(88_000_000, 88_750_000, 250_000, [-51, -41, -51, -51])) is True
    assert s.sweeps == 1
    # Slices nothing fell in take what their neighbours had.
    assert list(s.current) == [-50, -40, -50, -48, -46, -44, -42, -42]
    assert s.feed(line(89_000_000, 90_000_000, 250_000, [-47, -47, -47, -47, -47])) is True
    assert s.sweeps == 2 and list(s.current)[:3] == [-51, -41, -51]
    # Lines from outside the band (another program's file, a wrong range) change nothing.
    assert s.feed(line(400_000_000, 401_000_000, 250_000, [-1, -1, -1, -1, -1])) is False and s.sweeps == 2
    many = spectrum.Sweeps(88_000_000, 90_000_000, 250_000)
    for i in range(spectrum.HISTORY + 30):
        many.feed(line(88_000_000, 90_000_000, 250_000, [-50 - i % 3] * 9))
    assert many.sweeps == spectrum.HISTORY + 30 and len(many.history) == spectrum.HISTORY


def test_the_strongest_signals_are_found():
    row = np.full(200, -50.0) + np.sin(np.arange(200)) * 0.5
    for cell, db in ((20, -20.0), (21, -24.0), (22, -30.0),         # one signal with a shoulder
                     (60, -41.0), (100, -10.0), (140, -45.5),       # the last: under 6 dB over the floor
                     (199, -30.0)):
        row[cell] = db
    freqs = 88e6 + np.arange(200) * 100e3
    found = spectrum.find_peaks(row, freqs)
    assert [p["cell"] for p in found] == [100, 20, 199, 60]         # strongest first; no shoulder, no weak one
    assert found[0]["hz"] == 98e6 and round(found[0]["over"]) == 40 and found[0]["db"] == -10.0
    assert abs(spectrum.noise_floor(row) + 50) < 0.6
    busy = np.full(300, -50.0)
    busy[10::20] = -20.0 - np.arange(15)
    assert len(spectrum.find_peaks(busy, np.arange(300))) == spectrum.PEAKS == 8
    assert spectrum.find_peaks(None, None) == [] and spectrum.find_peaks(np.full(50, -50.0), np.arange(50)) == []


def test_a_peak_is_tuned_on_its_channel():
    assert spectrum.tune_for(101_087_500, "fm") == ("101.1", "wbfm")
    assert spectrum.tune_for(121_487_500, "air") == ("121.5", "am")
    assert spectrum.tune_for(462_561_000, "frs") == ("462.5625", "fm")
    assert spectrum.tune_for(162_402_000, "weather") == ("162.4", "fm")
    assert spectrum.tune_for(1_090_000_000, "adsb") == (None, None)             # data, not sound
    # Your own range: the mode from where it is, the frequency to the kHz.
    assert spectrum.tune_for(99_900_400) == ("99.9", "wbfm")
    assert spectrum.tune_for(127_850_300) == ("127.85", "am")
    assert spectrum.tune_for(446_006_250) == ("446.006", "fm")
    assert spectrum.mhz_text(100_000_000) == "100.0"


# Spectrum: as rtl_power itself prints

def rtl_power_lines(lower, upper, asked, level, crop=0.2):
    """The lines rtl_power prints for one pass of -f lower:upper:asked -c 20%, worked out as its own source does
    (frequency_range and csv_dbm in rtl_power.c): the steps across the band, the FFT size, and for each step
    "Hz low, Hz high, Hz step, samples" and then the FFT bins around the frequency it tuned, the last said twice.
    level(frequencies) gives the dB at each."""
    most, least = 2_800_000, 1_000_000
    for count in range(1, 1500):
        seen = (upper - lower) // count
        used = int(seen / (1.0 - crop))
        if used <= most:
            break
    down = 1
    if used < least:
        count, down = 1, most // used
        used *= down
    for power in range(1, 22):
        if used / ((1 << power) * down) <= asked:
            break
    if asked >= least:
        seen = used = asked
        count, power, crop = (upper - lower) // seen, 0, 0.0
    size = 1 << power
    lines = []
    for hop in range(count):
        tuned = lower + hop * seen + seen // 2
        half = int(used * int(size * (1.0 - crop)) / (size * 2 * down))
        step = used / float(size * down)
        first = int(size * crop * 0.5)
        last = size - 1 - first
        at = tuned + (np.arange(first, last + 1) - size / 2.0) * step if power else np.full(1, float(tuned))
        values = list(level(at))
        lines.append(line(tuned - half, tuned + half, step, values + values[-1:]))
    return lines


def carriers(at, floor=-50.0, over=30.0, width=900.0):
    """A level for rtl_power_lines: a flat floor with a narrow signal on each frequency of `at`."""
    def level(freqs):
        out = np.full(len(freqs), floor)
        for hz in at:
            # What an FFT bin shows of a carrier: all of it in the bin it falls in, a little in the next.
            step = freqs[1] - freqs[0] if len(freqs) > 1 else 1e6
            out = np.maximum(out, floor + over * np.exp(-0.5 * ((freqs - hz) / max(width, step * 0.55)) ** 2))
        return out
    return level


def test_listen_at_names_the_channel_a_signal_is_on_for_every_band():
    """A signal on a channel of each band, scanned as rtl_power would print it: the list and "Listen at" name that
    very channel. The values of a line lie around the frequency rtl_power tuned, not from "Hz low" up, and a band
    with channels is scanned finely enough to tell one channel from the next."""
    rand = np.random.default_rng(11)
    for key, _name, lo, hi, mode, raster in spectrum.BANDS:
        if mode is None or not raster:
            continue        # nothing to hear, or a bug sweep: no channels to name
        lo_hz, hi_hz = spectrum.band_range(key)
        scan = spectrum.Scan(0, lo_hz, hi_hz, band=key)
        assert scan.asked_bin() <= raster // 2 and scan.asked_bin() <= scan.data.bin, key
        first, last = -(-lo_hz // raster) + 2, hi_hz // raster - 2
        for _round in range(4):
            # Six channels well apart, anywhere on the band's raster, and the two at its ends.
            picked = sorted({int(n) for n in rand.integers(first, last, 6)} | {first, last})
            channels = [n * raster for n in picked if all(abs(n - m) * raster > (hi_hz - lo_hz) / 40
                                                          for m in picked if m < n)]
            sweeps = spectrum.Sweeps(lo_hz, hi_hz)
            done = [sweeps.feed(text) for text in rtl_power_lines(lo_hz, hi_hz, scan.asked_bin(), carriers(channels))]
            assert done[-1] is True and sweeps.sweeps == 1, key      # the last line completes the sweep
            found = spectrum.find_peaks(sweeps.current, sweeps.where, limit=20)
            named = {spectrum.tune_for(p["hz"], key)[0] for p in found}
            assert {spectrum.mhz_text(hz) for hz in channels} <= named, (key, channels, sorted(named))
            for p in found:
                nearest = min(channels, key=lambda hz: abs(hz - p["hz"]))
                assert abs(p["hz"] - nearest) < raster / 2.0, (key, p["hz"], nearest)


def test_a_line_as_rtl_power_prints_it_is_read_around_its_middle():
    # 64 bins of 40 kHz around 100 MHz: 52 are printed, from 26 bins under the middle, and "Hz low" is 25.5 under.
    at = 100_000_000 + (np.arange(6, 58) - 32) * 40_000.0
    values = [-50.0] * 52
    values[31] = -20.0                                              # the bin 5 steps above the middle: 100.2 MHz
    assert at[31] == 100_200_000
    text = line(100_000_000 - 1_020_000, 100_000_000 + 1_020_000, 40_000, values + values[-1:])
    sweeps = spectrum.Sweeps(98_960_000, 101_040_000, 40_000)
    assert sweeps.count == 52 and sweeps.feed(text) is True
    peak = sweeps.peaks()[0]
    assert peak["hz"] == 100_200_000 and peak["db"] == -20.0
    assert list(sweeps.where) == list(at)                           # every value at its own bin


def test_a_very_wide_look_ends_on_a_whole_slice():
    """Over 300 MHz rtl_power measures whole 1 MHz slices and stops at the last whole one. The band ends there
    too, so the first sweep is shown when it is made and not one sweep late."""
    lo_hz, hi_hz = spectrum.custom_range("100", "500.6")
    scan = spectrum.Scan(0, lo_hz, hi_hz)
    assert scan.data.bin == 1_000_000 and scan.hi == 500_000_000 and scan.data.count == 400
    assert scan.status()["hi"] == 500_000_000 and scan.asked_bin() == 1_000_000
    lines = rtl_power_lines(lo_hz, hi_hz, scan.asked_bin(), carriers([433_500_000], width=10.0))
    assert len(lines) == 400 and len(spectrum.parse_line(lines[0])[3]) == 2
    done = [scan.data.feed(text) for text in lines]
    assert done.count(True) == 1 and done[-1] is True and scan.data.sweeps == 1
    peak = scan.data.peaks()[0]
    assert peak["hz"] == 433_500_000 and peak["cell"] == 333          # the middle of its slice
    assert spectrum.Sweeps(433_200_000, 868_900_000).hi == 868_200_000
    assert spectrum.Sweeps(100_000_000, 400_000_000).hi == 400_000_000     # 300 MHz and under: as typed
    # The stand-in does the same.
    fake = spectrum.DemoProcess(spectrum.command(0, lo_hz, scan.hi, scan.asked_bin()), sweeps=1, gap=0)
    whole = spectrum.Sweeps(lo_hz, hi_hz)
    assert [whole.feed(text) for text in fake.sweep_lines()].count(True) == 1 and whole.sweeps == 1


def test_stopping_a_scan_does_not_wait_for_the_pass_to_end():
    """Told to stop once, rtl_power finishes its pass across the band, which takes seconds on a wide one; told
    twice it lets go at the next step. The scan tells it twice, and waits until it has gone."""
    class Passing(spectrum.DemoProcess):
        told = 0

        def terminate(self):
            self.told += 1
            if self.told == 1:
                threading.Timer(3.0, self.stopped.set).start()      # the pass it would finish first
            else:
                self.stopped.set()

        def kill(self):
            raise AssertionError("it was killed, and so never closed the stick")

    made = []
    scan = spectrum.Scan(0, 100_000_000, 500_000_000, which=NAMES,
                         launcher=lambda args, **kw: made.append(Passing(args, gap=0.05)) or made[-1])
    assert scan.start() and until(lambda: scan.data.sweeps >= 1)
    started = time.monotonic()
    scan.stop()
    assert time.monotonic() - started < 1.5 and made[0].told == 2 and made[0].stopped.is_set()
    assert scan.state == "stopped" and scan.process is None


# Spectrum: the scan

def test_a_scan_through_a_stand_in_for_rtl_power(tmp_path):
    scan = spectrum.Scan(1, *FM, gain="20", ppm=7, band="fm", launcher=spectrum.demo_launcher(sweeps=4, gap=0),
                         which=NAMES)
    assert scan.status()["state"] == "idle" and scan.status()["cells"] == 400
    with pytest.raises(ValueError, match="first sweep"):
        scan.save(tmp_path)
    assert scan.start() and scan.process.args[:5] == ["rtl_power", "-d", "1", "-f", "88000000:108000000:50000"]
    assert scan.process.args[-5:] == ["-g", "20", "-p", "7", "-"]
    assert until(lambda: scan.data.sweeps == 4)
    current, peak, history, count = scan.data.snapshot()
    assert len(current) == 400 and len(history) == 4 and (peak >= current).all()
    assert abs(spectrum.noise_floor(current) - spectrum.DemoProcess.FLOOR) < 2
    found = scan.data.peaks()
    # The five steady carriers of the stand-in, each on a station's frequency: every one is named as its channel.
    steady = {spectrum.snap(FM[0] + at * (FM[1] - FM[0]), 25_000) for at, _db in spectrum.DemoProcess.STEADY}
    named = {spectrum.tune_for(p["hz"], "fm")[0] for p in found}
    assert {spectrum.mhz_text(hz) for hz in steady} <= named and found[0]["over"] > 25
    # The stand-in lays its lines out as rtl_power does: the first value lies under "Hz low".
    low, high, step, values = spectrum.parse_line(scan.process.sweep_lines()[0])
    assert (high + low) / 2 - (len(values) - 1) / 2 * step < low and len(values) - 1 > (high - low) / step
    path = scan.save(tmp_path / "spectrum", now=1_800_000_000)
    assert path.name == "spectrum_20270115-080000.csv" and path.parent == tmp_path / "spectrum"
    rows = path.read_text().splitlines()
    assert rows[0] == "frequency_mhz,db,peak_db" and len(rows) == 401
    first = rows[1].split(",")
    assert first[0] == "88.025000" and float(first[2]) >= float(first[1])
    assert not list(path.parent.glob(".*"))                 # nothing half written is left behind
    scan.stop()
    assert scan.state in ("stopped", "failed") and scan.process is None


def test_a_scan_says_why_it_could_not_run():
    gone = spectrum.Scan(0, *FM, which=lambda name: None)
    hint = "Windows RTL-SDR tools" if os.name == "nt" else distro.install("rtl-sdr")
    assert not gone.start() and gone.state == "missing" and hint in gone.error

    def refused(args, **kwargs):
        raise OSError(13, "Permission denied")
    denied = spectrum.Scan(0, *FM, launcher=refused, which=NAMES)
    assert not denied.start() and denied.state == "failed" and "Permission denied" in denied.error

    class Busy:
        """rtl_power when another program has the stick: a word of why, and gone."""
        stdout = iter(())
        stderr = iter(("Found 1 device(s):\n", "usb_claim_interface error -6\n", "Failed to open rtlsdr device #0.\n"))
        returncode = 1

        def __init__(self, args, **kwargs):
            pass

        def terminate(self):
            pass

        def wait(self, timeout=None):
            return 1
    busy = spectrum.Scan(0, *FM, launcher=Busy, which=NAMES)
    assert busy.start()
    assert until(lambda: busy.state == "failed")
    assert busy.error == "The RTL-SDR stick is busy with another program"
    busy.stop()


def test_the_spectrum_tab_scans_and_hands_a_signal_to_radio(app, ctl):
    w = window_with(ctl, app)
    try:
        page = w.pages["Spectrum"]
        w.open_page("Spectrum")
        assert page.b_scan.text() == "Scan" and not page.b_hear.isEnabled() and page.list.count() == 0
        assert page.band.currentData() == "fm" and not page.start_mhz.isVisible()
        page.toggle()
        assert ctl.scanning_spectrum() and ctl.spectrum.band == "fm" and (ctl.spectrum.lo, ctl.spectrum.hi) == FM
        assert until(lambda: ctl.spectrum.data.sweeps >= 1)
        w.refresh()
        assert page.b_scan.text() == "Stop" and page.state.text() == "Scanning"
        assert "88.0–108.0 MHz in 50 kHz slices" in page.note.text() and "Stick 2" in page.note.text()
        assert page.chart.current is not None and len(page.chart.current) == 400 and page.fall.rows
        assert 5 <= page.list.count() <= 8 and "MHz" in page.list.item(0).text()
        assert page.floor_note.text().startswith("floor -5")
        page.chart.grab()
        page.fall.grab()
        assert page.fall.image() is not None and page.fall.image().width() == 400
        # A tap in the list marks the signal; the button says where it will listen.
        page.list.setCurrentRow(0)
        strongest = page._peaks[0]["hz"]
        assert page.marker == strongest == page.chart.marker and page.b_hear.isEnabled()
        text, mode = spectrum.tune_for(strongest, "fm")
        assert page.b_hear.text() == "Listen at %s MHz" % text and mode == "wbfm"
        # A tap on the chart near another signal picks that one; anywhere else, the very place tapped.
        second = page._peaks[1]["hz"]
        page.mark(second + 60_000)
        assert page.marker == second and page.list.currentRow() == 1
        page.mark(107_950_000)
        assert page.marker == 107_950_000 and not page.list.selectedItems() and page.b_hear.isEnabled()
        page.mark(strongest)
        # Peaks held, and reset: after it the peaks are the sweep itself, until the next sweep lands.
        data = ctl.spectrum.data
        assert until(lambda: data.sweeps >= 2, 8, app)
        current, peak, _rows, _count = data.snapshot()
        assert (peak >= current).all() and (peak > current).any()      # something was louder a sweep ago
        page.reset_peaks()
        current, peak, _rows, count = data.snapshot()
        assert count > _count or (peak == current).all()
        # Save: the sweep now and the peaks, with the name in a toast.
        page.save()
        assert page.saved.parent == ctl.root / "spectrum" and page.saved.name.startswith("spectrum_")
        assert page.saved.read_text().startswith("frequency_mhz,db,peak_db\n")
        assert "Saved %s" % page.saved.name in w.toast_label.text()
        # Listen here: the scan stops, Radio opens tuned to the signal in the band's mode, and plays.
        page.listen_here()
        radio = w.pages["Radio"]
        assert not ctl.scanning_spectrum() and w.pages[NAME].current == "Radio" and radio.isVisible()
        assert ctl.listening() and ctl.listener.mode == "wbfm"
        assert ctl.listener.freqs == listen.parse_freqs(text) and radio.freq.text() == text
        assert radio.mode.currentData() == "wbfm" and radio.preset == "custom"
        # What was measured stays on the Spectrum tab, stopped.
        w.open_page("Spectrum")
        w.refresh()
        assert page.b_scan.text() == "Scan" and page.state.text() == "Stopped" and page.chart.current is not None
    finally:
        ctl.stop_listen()
        w.close()


def test_the_spectrum_tab_takes_your_own_range_and_knows_what_cannot_be_heard(app, ctl):
    w = window_with(ctl, app)
    try:
        page = w.pages["Spectrum"]
        w.open_page("Spectrum")
        page.band.setCurrentIndex(page.band.findData(spectrum.CUSTOM))
        page._band_picked(0)
        assert page.start_mhz.isVisible() and page.end_mhz.isVisible()
        page.start_mhz.setText("440")
        page.end_mhz.setText("430")
        page.start()
        assert not ctl.scanning_spectrum() and "above the start" in w.toast_label.text()
        page.end_mhz.setText("446")
        page.start()
        assert ctl.scanning_spectrum() and (ctl.spectrum.lo, ctl.spectrum.hi) == (440_000_000, 446_000_000)
        assert ctl.prefs["spectrum_band"] == "custom" and ctl.prefs["spectrum_start"] == "440"
        # Another band picked while scanning: it looks there at once.
        page.band.setCurrentIndex(page.band.findData("adsb"))
        page._band_picked(0)
        assert ctl.scanning_spectrum() and ctl.spectrum.band == "adsb" and not page.start_mhz.isVisible()
        assert until(lambda: ctl.spectrum.data.sweeps >= 1)
        w.refresh()
        page.list.setCurrentRow(0)
        assert page.marker is not None and not page.b_hear.isEnabled()
        assert page.b_hear.text() == "Nothing to hear here"
        page.listen_here()
        assert ctl.scanning_spectrum() and not ctl.listening() and "Aircraft tab" in w.toast_label.text()
        page.toggle()
        assert not ctl.scanning_spectrum()
        w.refresh()
        assert page.b_scan.text() == "Scan"
    finally:
        w.close()


# The stick: what rtl_test says

HEALTHY = "\n".join(sdrcheck.DEMO_HEAD) + "\n"


def test_what_rtl_test_said_is_read():
    good = sdrcheck.parse_test(HEALTHY)
    assert good["tuner"] == "Rafael Micro R820T" and good["device"] == "Generic RTL2832U OEM"
    assert len(good["gains"]) == 29 and good["gains"][0] == "0.0" and good["gains"][-1] == "49.6"
    assert good["losses"] == 0 and good["lost"] == 0 and good["problem"] == "" and good["ppm"] is None
    assert sdrcheck.verdict(good) == ("ok", "Rafael Micro R820T tuner, 29 gain steps up to 49.6 dB, and no samples "
                                            "lost in 4 seconds.")
    lossy = sdrcheck.parse_test(HEALTHY + "lost at least 148 bytes\nlost at least 2000 bytes\n")
    assert (lossy["losses"], lossy["lost"]) == (2, 2148)
    level, words = sdrcheck.verdict(lossy)
    assert level == "warn" and "lost 2 times in 4 seconds (2,148 bytes)" in words and "USB port" in words
    assert "lost once" in sdrcheck.verdict(sdrcheck.parse_test(HEALTHY + "lost at least 148 bytes\n"))[1]
    for said, words in (("usb_claim_interface error -6\nFailed to open rtlsdr device #0.", "busy with another"),
                        ("No supported devices found.", "not found. Is it plugged in"),
                        ("usb_open error -3\nPlease fix the device permissions", "No permission"),
                        # librtlsdr says both of the TV driver, in this order: it is the first that tells.
                        ("Kernel driver is active, or device is claimed by second instance of librtlsdr.\n"
                         "In the first case, please either detach or blacklist the kernel module\n"
                         "(dvb_usb_rtl28xxu), or enable automatic detaching at compile time.\n\n"
                         "usb_claim_interface error -6\nFailed to open rtlsdr device #0.", "TV driver"),
                        # It opens and gives samples, and cannot tune to anything.
                        ("Using device 0: Generic RTL2832U OEM\nNo supported tuner found\n"
                         "Enabled direct sampling mode, input 1\nSupported gain values (1): 0.0 \n"
                         "Sampling at 2048000 S/s.\nReading samples in async mode...", "No tuner was found"),
                        ("", "did not find a tuner")):
        level, told = sdrcheck.verdict(sdrcheck.parse_test(said))
        assert level == "bad" and words in told, said
        assert sdrcheck.parse_test(said)["gains"] == [], said      # the one gain a tunerless stick lists is no gain
    # Radio and Spectrum say the same of the TV driver.
    for tool in (listen.Listener(0, [100.0e6], "wbfm"), spectrum.Scan(0, 88.0e6, 108.0e6)):
        tool._tail = type(tool._tail)(("Kernel driver is active, or device is claimed by second instance of "
                                       "librtlsdr.", "usb_claim_interface error -6",
                                       "Failed to open rtlsdr device #0."))
        assert "TV driver" in tool._explain(), tool
        tool._tail = type(tool._tail)(("usb_claim_interface error -6", "Failed to open rtlsdr device #0."))
        assert "busy with another program" in tool._explain(), tool
    other = sdrcheck.parse_test("Found Elonics E4000 tuner\nSupported gain values (14): -1.0 1.5 4.0 42.0\n")
    assert other["tuner"] == "Elonics E4000" and other["gains"] == ["-1.0", "1.5", "4.0", "42.0"]


def test_the_frequency_error_is_read():
    assert sdrcheck.parse_ppm("real sample rate: 2048081 current PPM: 40 cumulative PPM: 38") == (2048081, 40, 38)
    assert sdrcheck.parse_ppm("real sample rate: 2047960 current PPM: -20 cumulative PPM: -19") == (2047960, -20, -19)
    assert sdrcheck.parse_ppm("Sampling at 2048000 S/s.") is None and sdrcheck.parse_ppm("") is None
    told = sdrcheck.parse_test(HEALTHY + "real sample rate: 2048096 current PPM: 47 cumulative PPM: 47\n"
                                         "real sample rate: 2048081 current PPM: 40 cumulative PPM: 43\n")
    assert told["ppm"] == 43 and told["readings"] == 2      # the one over the whole run, from the last line


def test_a_check_runs_four_seconds_and_is_then_ended():
    seen = []

    def launcher(args, **kwargs):
        seen.append((args, kwargs))
        return sdrcheck.DemoProcess(args)
    job = sdrcheck.Job(1, launcher=launcher, which=lambda name: "/usr/bin/" + name, seconds=1.5)
    assert job.kind == "check" and job.status()["state"] == "idle"
    assert job.start()
    args, kwargs = seen[0]
    # A line at a time, and what it says to either stream in one.
    assert args == ["/usr/bin/stdbuf", "-oL", "/usr/bin/rtl_test", "-d", "1"]
    assert kwargs["stderr"] == subprocess.STDOUT and kwargs["text"] is True
    assert until(lambda: "49.6" in job.text())
    status = job.status()
    assert status["state"] == "running" and status["level"] == "" and "Checking stick 2" in status["words"]
    assert until(lambda: job.state == "done", 8)
    assert job.process.stopped.is_set()                     # rtl_test was told to go
    status = job.status()
    assert status["level"] == "ok" and status["tuner"] == "Rafael Micro R820T" and len(status["gains"]) == 29
    assert status["left"] == 0.0 and status["index"] == 1
    missing = sdrcheck.Job(0, which=lambda name: None)
    hint = "Windows RTL-SDR tools" if os.name == "nt" else distro.install("rtl-sdr")
    assert not missing.start() and missing.status()["level"] == "bad" and hint in missing.status()["words"]
    lossy = sdrcheck.Job(0, launcher=sdrcheck.demo_launcher(finite=True, lost=(148,)),
                         which=lambda name: None if name == "stdbuf" else name)
    assert lossy.start() and until(lambda: lossy.state == "done")
    assert lossy.process.args == ["rtl_test", "-d", "0"] and lossy.status()["level"] == "warn"


def test_a_measurement_settles_and_can_be_stopped(monkeypatch):
    job = sdrcheck.Job(0, measure=True, launcher=sdrcheck.demo_launcher(gap=0, finite=True), which=NAMES)
    assert job.start() and job.process.args[-3:] == ["-d", "0", "-p"] and job.seconds == sdrcheck.MEASURE_SECONDS
    assert until(lambda: job.state == "done")
    status = job.status()
    assert status["kind"] == "measure" and status["ppm"] == 38 and status["readings"] == 12
    assert status["level"] == "ok" and status["words"] == "The stick runs +38 ppm off."
    job.stop()
    # Stopped by hand part of the way: what it had is kept, and it says how sure that is.
    # (Two readings and then silence, so that a slow computer cannot let more of them in before the stop.)
    monkeypatch.setattr(sdrcheck, "DEMO_PPM", (47, 43))
    slow = sdrcheck.Job(0, measure=True, launcher=sdrcheck.demo_launcher(gap=0), which=NAMES)
    assert slow.start()
    assert slow.status()["words"].startswith("Measuring stick 1") or slow.status()["ppm"] is not None
    assert until(lambda: slow.status()["readings"] == 2)
    assert slow.state == "running" and "ppm so far" in slow.status()["words"] and slow.status()["left"] > 100
    slow.stop()
    status = slow.status()
    # Too short a run is not one to set the correction by.
    assert slow.state == "stopped" and status["ppm"] is not None and status["level"] == "warn"
    assert "not settled yet" in status["words"] and "reading" in status["words"]
    early = sdrcheck.Job(0, measure=True, launcher=sdrcheck.demo_launcher(gap=30), which=NAMES)
    assert early.start() and until(lambda: "Sampling" in early.text())
    early.stop()
    assert early.status()["level"] == "warn" and "before the first reading" in early.status()["words"]


def test_a_measurement_that_cannot_be_trusted_is_not_good():
    def measured(text):
        job = sdrcheck.Job(0, measure=True)
        job._lines, job.state = (HEALTHY + text).splitlines(), "done"
        status = job.status()
        return status["level"], status["words"]
    line = "real sample rate: %d current PPM: %d cumulative PPM: %d\n"
    steady = "".join(line % (2048078, 38, 38) for _ in range(7))
    assert measured(steady) == ("ok", "The stick runs +38 ppm off.")
    # One loss right at the start is common, and before the measurement begins.
    assert measured("lost at least 148 bytes\n" + steady)[0] == "ok"
    # Samples lost while it measured: fewer were counted, and the figure falls with them.
    level, words = measured(steady + "lost at least 96000 bytes\n" + line % (2045900, -1028, -1028))
    assert level == "warn" and "Samples were lost" in words and "-1028 ppm cannot be trusted" in words
    assert measured("lost at least 148 bytes\nlost at least 4096 bytes\n" + steady)[0] == "warn"
    # More than any stick is off by.
    level, words = measured("".join(line % (2049000, 488, 488) for _ in range(7)))
    assert level == "warn" and "more than a stick can be off" in words
    assert measured("".join(line % (2048078, 38, 38) for _ in range(5)))[0] == "warn"       # under a minute
    assert measured("usb_claim_interface error -6\n")[0] == "bad"


def test_a_job_keeps_its_stick_until_rtl_test_is_gone():
    """The check's four seconds are over, and rtl_test takes a moment to close the stick: until it has, the stick
    is the check's, so a wardrive or a scan that starts then waits for it and does not open a stick still held."""
    class Slow(sdrcheck.DemoProcess):
        gone = None

        def terminate(self):
            threading.Timer(0.4, lambda: (setattr(self, "gone", time.monotonic()), self.stopped.set())).start()

    made = []
    job = sdrcheck.Job(0, launcher=lambda args, **kw: made.append(Slow(args)) or made[-1], which=NAMES, seconds=0.1)
    assert job.start()
    assert until(lambda: job.state != "running", 3)
    assert made[0].gone is not None and job.state == "done"         # not before it had gone
    # Stopped by hand the same: stop() returns when it is gone, and says that it was stopped.
    job = sdrcheck.Job(0, measure=True, launcher=lambda args, **kw: made.append(Slow(args)) or made[-1], which=NAMES)
    assert job.start() and until(lambda: "Sampling" in job.text())
    job.stop()
    assert made[1].gone is not None and job.state == "stopped"


def test_the_programs_installed_are_told():
    have = {"rtl_fm": "/usr/bin/rtl_fm", "rtl_test": "/usr/bin/rtl_test", "dump1090-fa": "/usr/bin/dump1090-fa"}
    rows = sdrcheck.programs(have.get)
    assert [r["name"] for r in rows] == ["dump1090", "rtl_adsb", "rtl_fm", "rtl_power", "rtl_tcp", "rtl_433",
                                         "rtl_test", "readsb"]
    by = {r["name"]: r for r in rows}
    assert by["rtl_fm"]["path"] == "/usr/bin/rtl_fm" and by["rtl_adsb"]["path"] == ""
    assert by["dump1090"]["path"] == "/usr/bin/dump1090-fa" and by["dump1090"]["optional"]
    assert sdrcheck.missing(rows) == ["rtl_adsb", "rtl_power", "rtl_tcp", "rtl_433"]
    assert sdrcheck.missing(sdrcheck.programs(lambda name: None)) == ["rtl_adsb", "rtl_fm", "rtl_power", "rtl_tcp",
                                                                     "rtl_433", "rtl_test"]       # the optional one never
    assert ("Windows RTL-SDR tools" in sdrcheck.INSTALL_LINE if os.name == "nt" else
            sdrcheck.INSTALL_LINE == distro.install("rtl-sdr", "rtl-433"))


def runner_for(texts, asked=None):
    """A stand-in for running a program with -h: its help, by the program's name."""
    def run(args, **kwargs):
        if asked is not None:
            asked.append(args)
        class Done:
            stdout, stderr, returncode = "", texts.get(os.path.basename(args[0]), ""), 1
        return Done()
    return run


def test_a_bias_tee_is_only_switched_on_by_a_program_that_has_it():
    sdrcheck.forget()
    asked = []
    run = runner_for({"rtl_adsb": sdrcheck.DEMO_USAGE, "rtl_fm": OLD_USAGE, "rtl_433": NEW_433}, asked)
    assert sdrcheck.has_bias_tee("/usr/bin/rtl_adsb", run) and not sdrcheck.has_bias_tee("/usr/bin/rtl_fm", run)
    assert sdrcheck.has_bias_tee("/usr/bin/rtl_433", run)   # its own way: the biastee setting
    assert sdrcheck.has_bias_tee("/usr/bin/rtl_adsb", run) and len(asked) == 3          # each is asked once
    assert asked[0] == ["/usr/bin/rtl_adsb", "-h"]
    assert sdrcheck.bias_tee_tools(lambda name: None if name == "rtl_power" else "/usr/bin/" + name, run) == {
        "rtl_adsb": True, "rtl_fm": False, "rtl_power": False, "rtl_tcp": False, "rtl_433": True}

    def broken(args, **kwargs):
        raise OSError("gone")
    assert not sdrcheck.has_bias_tee("/opt/rtl_fm", broken)
    # A -T that means something else is not a bias tee.
    sdrcheck.forget()
    assert not sdrcheck.has_bias_tee("/usr/bin/rtl_fm", runner_for({"rtl_fm": "\t[-T some other thing]\n"}))
    sdrcheck.forget()


# The settings, in every tool's command line

def test_the_settings_reach_the_engines_rtl_adsb(ctl):
    assert adsb.rtl_command is enginefit.rtl_command
    # Aircraft are heard at the most gain unless another is picked (rtl_adsb hears little on the tuner's own).
    assert ctl.prefs["adsb_gain"] == "max"
    assert adsb.rtl_command("/usr/bin/rtl_adsb") == ["/usr/bin/rtl_adsb", "-d", "0", "-S", "-g", "49.6"]
    ctl.set_sdr("adsb_gain", "auto")
    assert adsb.rtl_command("/usr/bin/rtl_adsb") == ["/usr/bin/rtl_adsb", "-d", "0", "-S"]     # as the engine has it
    ctl.set_sdr("sdr_ppm", 38)
    ctl.set_sdr("adsb_gain", "max")
    assert ctl.prefs["sdr_ppm"] == 38 and sdrset.current == {"ppm": 38, "adsb_gain": "max", "bias_tee": False,
                                                                 "decoder": "auto"}
    assert adsb.rtl_command("/usr/bin/rtl_adsb", ("nice", "-n", "5")) == [
        "nice", "-n", "5", "/usr/bin/rtl_adsb", "-d", "0", "-S", "-g", "49.6", "-p", "38"]
    ctl.set_sdr("adsb_gain", "28.0")
    ctl.set_sdr("sdr_ppm", -4)
    assert adsb.rtl_command("/usr/bin/rtl_adsb")[4:] == ["-g", "28", "-p", "-4"]
    # The bias tee: only when it is on, and only for an rtl_adsb whose own help lists it.
    ctl.set_sdr("adsb_gain", "auto")
    ctl.set_sdr("sdr_ppm", 0)
    ctl.set_sdr("sdr_bias_tee", True)
    sdrcheck._help["/usr/bin/rtl_adsb"] = sdrcheck.DEMO_USAGE
    sdrcheck._help["/opt/old/rtl_adsb"] = OLD_USAGE
    assert adsb.rtl_command("/usr/bin/rtl_adsb") == ["/usr/bin/rtl_adsb", "-d", "0", "-S", "-T"]
    assert adsb.rtl_command("/opt/old/rtl_adsb") == ["/opt/old/rtl_adsb", "-d", "0", "-S"]
    ctl.set_sdr("sdr_bias_tee", False)
    assert adsb.rtl_command("/usr/bin/rtl_adsb") == ["/usr/bin/rtl_adsb", "-d", "0", "-S"]
    # What is typed by hand into the settings file is kept inside what a stick can do.
    assert sdrset.clean_ppm("999") == 200 and sdrset.clean_ppm(-999) == -200 and sdrset.clean_ppm("x") == 0
    assert sdrset.clean_ppm(10 ** 320) == 0 and sdrset.clean_ppm("inf") == 0 and sdrset.clean_ppm("nan") == 0
    assert sdrset.clean_gain("Maximum") == "max" and sdrset.clean_gain("junk") == "auto"
    # A tuner whose gains start below 0 dB gets the one picked; -10 would be read as "automatic" by the tools.
    assert sdrset.clean_gain("-9.9") == "-9.9" and sdrset.clean_gain("-1.0") == "-1" and sdrset.clean_gain(-40) == "-9.9"
    assert sdrset.gain_args("-4.0") == ["-g", "-4"] and sdrset.clean_gain(99) == "60"
    assert sdrset.clean_gain("nan") == "auto" and sdrset.clean_gain("inf") == "auto"
    assert sdrset.gain_args("auto") == [] and sdrset.gain_args("max") == ["-g", "49.6"]
    # A new Controller reads them from its own settings when it starts.
    sdrset.current.update(ppm=99)
    other = Controller(cfg=config.load(os.devnull), root=ctl.root, demo=True)
    assert sdrset.current["ppm"] == 0
    other.close()


def test_the_settings_reach_rtl_fm_rtl_power_and_rtl_433(ctl):
    ctl.set_sdr("sdr_ppm", 38)
    ctl.set_sdr("sdr_bias_tee", True)                       # the demo's programs all list -T
    assert ctl.start_listen(["121500000"], gain="40") == ""
    args = ctl.listener._radio.args
    assert args[0] == "rtl_fm" and args[args.index("-p") + 1] == "38" and "-T" in args and args[-1] == "-"
    assert args[args.index("-g") + 1] == "40"               # Radio's own gain, not the one for aircraft
    assert ctl.start_spectrum(*FM, gain="max") == ""
    args = ctl.spectrum.process.args
    assert args[0] == "rtl_power" and args[args.index("-p") + 1] == "38" and "-T" in args
    assert args[args.index("-g") + 1] == "49.6"
    ctl.stop_spectrum()
    assert ctl.start_sensors(by_hand=True) == ""
    args = ctl.sensor_listener.process.args
    # rtl_433 has another way to say bias tee, and this one's help does not list it: it is left alone.
    assert "rtl_433" in args and args[args.index("-p") + 1] == "38" and "-t" not in args
    ctl.stop_sensors()
    sdrcheck._help["rtl_433"] = NEW_433
    assert ctl.start_sensors(by_hand=True) == ""
    args = ctl.sensor_listener.process.args
    assert args[args.index("-t") + 1] == "biastee=1"
    ctl.stop_sensors()
    ctl.stop_listen()
    # Off and zero: the command lines are as they were before there were settings.
    ctl.set_sdr("sdr_ppm", 0)
    ctl.set_sdr("sdr_bias_tee", False)
    assert ctl.start_listen(["121500000"]) == ""
    assert "-p" not in ctl.listener._radio.args and "-T" not in ctl.listener._radio.args
    assert ctl.start_spectrum(*FM) == ""
    assert ctl.spectrum.process.args == ["rtl_power", "-d", "0", "-f", "88000000:108000000:50000", "-i", "1", "-c",
                                         "20%", "-"]
    assert ctl.start_sensors(by_hand=True) == ""
    args = ctl.sensor_listener.process.args
    at = args.index("rtl_433")                              # after stdbuf, when it is there
    assert "-p" not in args and "-t" not in args and args[at:at + 3] == ["rtl_433", "-d",
                                                                          str(ctl.sensor_listener.index)]
    ctl.stop_sensors()
    assert sensors.command(1, "433")[:11] == ["rtl_433", "-d", "1", "-F", "json", "-M", "level", "-M", "time:unix",
                                              "-M", "protocol"]
    assert listen.command(0, ["121500000"], bias=True)[-2:] == ["-T", "-"]


# The Stick tab

def test_the_stick_tab_checks_measures_and_sets(app, ctl):
    w = window_with(ctl, app)
    try:
        page = w.pages["Stick"]
        w.open_page("Stick")
        assert page.b_check.text() == "Check" and page.check_chip.text() == "Not checked yet"
        assert len(page._use_chips) == 2 and [c.text() for c in page._use_chips] == ["Free", "Free"]
        assert page.pick.isVisible() and page.pick.count() == 2
        # The programs: all there in the demo, so no install line.
        assert page.program_rows.rowCount() == 8 and not page.install_row.isVisible()
        # Check.
        assert ctl.check_stick(0, launcher=sdrcheck.demo_launcher(finite=True), which=NAMES) == ""
        assert until(lambda: ctl.stick_job.state == "done")
        w.refresh()
        assert page.check_chip.text() == "Good" and "R820T tuner, 29 gain steps" in page.check_words.text()
        assert page.gains_words.isVisible() and "49.6" in page.gains_words.text()
        # The gains this stick offers are what the gain for aircraft is picked from.
        assert ctl.prefs["sdr_gains"][-1] == "49.6" and len(ctl.prefs["sdr_gains"]) == 29
        assert page.gain.count() == 31 and page.gain.itemData(0) == "auto" and page.gain.itemData(1) == "max"
        page.gain.setCurrentIndex(page.gain.findData("28"))
        page.gain.activated.emit(page.gain.currentIndex())
        assert ctl.prefs["adsb_gain"] == "28" and sdrset.current["adsb_gain"] == "28"
        # Measure, and use what it found.
        assert not page.b_use.isEnabled() and page.ppm.value() == 0
        assert ctl.check_stick(0, measure=True, launcher=sdrcheck.demo_launcher(gap=0, finite=True),
                               which=NAMES) == ""
        assert until(lambda: ctl.stick_job.state == "done")
        w.refresh()
        assert page.ppm_value.text() == "+38 ppm" and page.b_use.isEnabled() and page.b_measure.text() == "Measure"
        assert "+38 ppm off" in page.measure_words.text()
        page.use_measured()
        assert page.ppm.value() == 38 and ctl.prefs["sdr_ppm"] == 38 and sdrset.current["ppm"] == 38
        assert "+38 ppm" in w.toast_label.text()
        # By hand: a ppm at a time, kept inside what a stick can be off by.
        page.ppm.setValue(page.ppm.value() - 3)
        assert ctl.prefs["sdr_ppm"] == 35
        page.ppm.setValue(5000)
        assert ctl.prefs["sdr_ppm"] == 200
        # The buttons through the page itself: a check that runs, and a measurement stopped by hand.
        page.check()
        assert ctl.stick_job.state == "running" and not ctl.stick_job.measure
        page.refresh()
        assert page.b_check.text() == "Checking…" and not page.b_check.isEnabled()
        assert [c.text() for c in page._use_chips] == ["Checking", "Free"]
        assert page._use_chips[0].toolTip() == "Stick 1: being checked"
        page.toggle_measure()                               # a measurement takes the stick over from the check
        assert ctl.stick_job.measure and ctl.stick_job.state == "running"
        page.refresh()
        assert page.b_measure.text() == "Stop" and page.b_check.isEnabled()
        # The check it cut short says how it ended, and is not left "Checking…".
        assert page.check_chip.text() == "Good" and "Checking stick" not in page.check_words.text()
        page.toggle_measure()
        assert ctl.stick_job.state == "stopped" and page.b_measure.text() == "Measure"
        # Stopped before it settled: nothing to set the correction by.
        assert not page.b_use.isEnabled() and page.measured is None
        # A check started while it measures: the measurement's card says that it stopped, not "so far ... s left".
        assert ctl.check_stick(0, measure=True, launcher=sdrcheck.demo_launcher(gap=0.02), which=NAMES) == ""
        assert until(lambda: ctl.stick_job.status()["readings"] >= 2)
        page.refresh()
        assert "so far" in page.measure_words.text() and "s left" in page.measure_words.text()
        page.check()
        page.refresh()
        assert "so far" not in page.measure_words.text() and "not settled yet" in page.measure_words.text()
        assert not page.b_use.isEnabled()
        # A stick whose gains start below 0 dB: each is its own choice.
        ctl.stop_stick_job()
        ctl.prefs.set("sdr_gains", ["-9.9", "-4.0", "7.1", "17.9", "19.2"])
        page._fill_gain()
        assert [page.gain.itemData(i) for i in range(2, 5)] == ["-9.9", "-4", "7.1"]
    finally:
        ctl.stop_stick_job()
        w.close()


def test_the_bias_tee_is_hidden_when_no_program_has_it(app, ctl):
    from qmdesk.stickpage import StickPage
    w = window_with(ctl, app)
    try:
        page = w.pages["Stick"]
        w.open_page("Stick")
        # The demo's programs are current ones: the setting is there, off, and says what it does.
        assert page.bias.isVisible() and not page.bias.isChecked() and page.bias.text() == "Off"
        assert "4.5 V" in page.bias_help.text() and "must stay off with a plain antenna" in page.bias_help.text()
        assert "Aircraft, Radio, Spectrum" in page.bias_help.text() and "Sensors" not in page.bias_help.text()
        page.bias.setChecked(True)
        assert ctl.prefs["sdr_bias_tee"] is True and sdrset.current["bias_tee"] and "4.5 V" in page.bias.text()
        page.bias.setChecked(False)
        assert ctl.prefs["sdr_bias_tee"] is False and not sdrset.current["bias_tee"]
        # Older programs, without the option: not offered at all.
        sdrcheck.forget()
        page.which, page.runner = (lambda name: "/usr/bin/" + name), runner_for({})
        page.probe()
        assert not page.bias.isVisible() and not page.bias_name.isVisible() and not page.bias_help.isVisible()
        # Only rtl_fm has it: offered, and it says for which tool.
        sdrcheck.forget()
        page.runner = runner_for({"rtl_fm": sdrcheck.DEMO_USAGE})
        page.probe()
        assert page.bias.isVisible() and "Used by Radio." in page.bias_help.text()
        # Some programs missing: the install line, with a button to copy it.
        sdrcheck.forget()
        page.which = lambda name: "/usr/bin/" + name if name in ("rtl_fm", "rtl_test") else None
        page.probe()
        assert page.install_row.isVisible() and sdrcheck.INSTALL_LINE in page.install_words.text()
        assert "rtl_adsb, rtl_power, rtl_tcp, rtl_433" in page.install_words.text()
        page.copy_install()
        assert QApplication.clipboard().text() == sdrcheck.INSTALL_LINE
        assert StickPage.which is None and StickPage.runner is None
    finally:
        w.close()


@pytest.mark.parametrize("dispose", [False, True])
def test_slow_capability_probe_keeps_ui_responsive_and_survives_disposal(app, ctl, monkeypatch, dispose):
    from PySide6.QtCore import QCoreApplication, QEvent, QTimer
    import shiboken6
    from qmdesk import stickpage

    entered, release, finished = threading.Event(), threading.Event(), threading.Event()
    calls, delivered, ticks = [], [], []

    def slow_capabilities():
        calls.append(threading.get_ident())
        entered.set()
        release.wait(3)
        finished.set()
        return {"rtl_fm": True}, "", "rtl_adsb"

    monkeypatch.setattr(stickpage, "_capabilities", slow_capabilities)
    monkeypatch.setattr(sdrcheck, "programs", lambda: [])
    page = stickpage.StickPage(ctl)
    ctl.demo = False
    page._capability_reader.ready.connect(delivered.append)
    try:
        page.probe()
        assert entered.wait(1)
        assert len(calls) == 1 and calls[0] != threading.get_ident()
        page.probe()  # Repeated refreshes do not queue more blocked workers.
        QTimer.singleShot(0, lambda: ticks.append(True))
        assert until(lambda: ticks, app=app)
        assert not finished.is_set() and not delivered
        if dispose:
            page.deleteLater()
            QCoreApplication.sendPostedEvents(page, QEvent.Type.DeferredDelete)
            assert not shiboken6.isValid(page)
        release.set()
        assert finished.wait(1)
        if dispose:
            until(lambda: False, seconds=0.1, app=app)
            assert not delivered
        else:
            assert until(lambda: delivered, app=app)
            assert page._decoder_info == ("", "rtl_adsb")
            assert page._bias == {"rtl_fm": True}
        assert len(calls) == 1
    finally:
        release.set()
        finished.wait(1)
        ctl.demo = True
        if shiboken6.isValid(page):
            page.deleteLater()
            QCoreApplication.sendPostedEvents(page, QEvent.Type.DeferredDelete)


# One stick does one thing

def test_a_free_stick_is_used_first_and_the_last_one_of_them(ctl):
    assert ctl.start_listen(["121500000"]) == "" and ctl.listener.index == 1
    assert ctl.start_spectrum(*FM) == "" and ctl.spectrum.index == 0
    assert ctl.listening() and ctl.scanning_spectrum() and ctl.take_stick_notes() == []
    assert sdrtools.uses(ctl) == {0: "Spectrum", 1: "Radio"}
    # Every stick busy: the tool started last takes over from the one that gives way first, and says so.
    assert ctl.start_sensors(by_hand=True) == "" and ctl.sensor_listener.index == 0
    assert not ctl.scanning_spectrum() and ctl.listening() and ctl.spectrum.state == "stopped"
    assert ctl.take_stick_notes() == ["Spectrum stopped: Sensors has the stick now. Another RTL-SDR stick lets "
                                      "both run."]
    assert ctl.take_stick_notes() == []                     # told once
    # Scanning again: Radio gives way before Sensors does.
    assert ctl.start_spectrum(*FM) == "" and ctl.spectrum.index == 1 and not ctl.listening()
    assert ctl.sensors_running()
    assert "Radio stopped: Spectrum has the stick now." in ctl.take_stick_notes()[0]
    # Retuning or scanning again never counts the tool's own stick as taken.
    assert ctl.start_spectrum(118_000_000, 137_000_000) == "" and ctl.spectrum.index == 1
    assert ctl.take_stick_notes() == [] and ctl.sensors_running()


def test_with_one_stick_radio_and_spectrum_stop_for_each_other(ctl):
    one_stick(ctl)
    assert ctl.start_listen(["121500000"]) == "" and ctl.listener.index == 0
    radio = ctl.listener
    assert ctl.start_spectrum(*FM) == "" and ctl.spectrum.index == 0
    assert radio.state == "stopped" and not ctl.listening() and ctl.listener is None
    assert ctl.take_stick_notes() == ["Radio stopped: Spectrum has the stick now. Another RTL-SDR stick lets both "
                                      "run."]
    scan = ctl.spectrum
    assert ctl.start_listen(["121500000"]) == "" and ctl.listener.index == 0
    assert scan.state == "stopped" and scan.process is None and not ctl.scanning_spectrum()
    # Radio says under its frequency what stopped for it, too.
    assert ctl.listen_note.startswith("Spectrum stopped: Radio has the stick now.")
    assert ctl.take_stick_notes() == [ctl.listen_note]
    # The stick's check takes it over as well, and a tool started during a check ends the check.
    assert ctl.check_stick(0) == "" and not ctl.listening()
    assert ctl.take_stick_notes() == ["Radio stopped while the stick is checked."]
    job = ctl.stick_job
    assert ctl.start_sensors(by_hand=True) == "" and job.state == "stopped"
    assert ctl.take_stick_notes() == ["The stick's check stopped: Sensors has the stick now."]
    # A stick that is not there cannot be checked, and with none plugged in nothing starts.
    ctl.stop_sensors()
    assert ctl.check_stick(3) == "Stick 4 is not plugged in."
    one_stick(ctl, 0)
    for why in (ctl.start_spectrum(*FM), ctl.start_listen(["121500000"]), ctl.start_sensors(by_hand=True),
                ctl.check_stick(0)):
        assert why == "Plug in an RTL-SDR stick first."
    assert ctl.spectrum_note == "Plug in an RTL-SDR stick first."


def test_a_scan_whose_stick_is_pulled_is_ended(ctl):
    """rtl_power does not end when its stick is pulled: it goes on printing the last thing it measured. The scan is
    ended for it, says why, and no longer counts as holding a stick."""
    first, second = dict(STICK, port="1-2"), dict(STICK, port="1-4")
    ctl.sensor_dongles = lambda: [first, second]
    ctl.demo = False
    assert sdrtools.start_spectrum(ctl, *FM, launcher=spectrum.demo_launcher(gap=0.05), which=NAMES) == ""
    scan = ctl.spectrum
    assert scan.index == 1 and scan.port == "1-4" and until(lambda: scan.data.sweeps >= 1)
    assert ctl.take_stick_notes() == [] and scan.state == "running"          # looked at, and still there
    ctl.sensor_dongles = lambda: [first]                                     # the second stick is pulled
    assert ctl.take_stick_notes() == ["Spectrum stopped: its RTL-SDR stick was unplugged."]
    assert scan.state == "failed" and scan.error == "The RTL-SDR stick was unplugged" and scan.process is None
    assert not ctl.scanning_spectrum() and sdrtools.uses(ctl) == {}
    assert scan.data.sweeps >= 1                                             # what it measured stays to look at
    assert ctl.take_stick_notes() == []                                      # said once
    # Plugged into another port while it scans, the other stick still there: the same.
    ctl.sensor_dongles = lambda: [first, second]
    assert sdrtools.start_spectrum(ctl, *FM, launcher=spectrum.demo_launcher(gap=0.05), which=NAMES) == ""
    ctl.sensor_dongles = lambda: [first, dict(STICK, port="1-7")]
    assert sdrtools.watch(ctl) is True and ctl.spectrum.state == "failed"
    ctl.take_stick_notes()
    # The demo has no ports, and a scan there is never ended this way.
    ctl.demo = True
    assert ctl.start_spectrum(*FM) == "" and ctl.spectrum.port is None
    ctl.sensor_dongles = lambda: []
    assert sdrtools.watch(ctl) is False and ctl.scanning_spectrum()
    ctl.stop_spectrum()


def test_the_aircraft_tabs_own_listening_steps_aside_and_comes_back(app, ctl):
    one_stick(ctl)
    ctl.demo = False                                        # the demo's sky is made up and needs no stick
    ctl.cfg["adsb"] = "auto"                                # as installed (the demo turns it off for its drives)
    sky = ctl.sky = Tool()                                  # the Aircraft tab, listening with the stick by itself
    assert sdrtools.viewer_listens(ctl) and ctl.aircraft_on_stick()
    assert sdrtools.summary(ctl) == "1 RTL-SDR stick  ·  Aircraft is using it"
    assert ctl.start_spectrum(*FM, launcher=spectrum.demo_launcher(), which=NAMES) == ""
    assert sky.stops == 1 and ctl.sky is None and ctl.spectrum.index == 0       # ended before rtl_power opened it
    assert ctl.take_stick_notes() == ["Aircraft stopped: Spectrum has the stick now. Another RTL-SDR stick lets "
                                      "both run."]
    # Back on the Aircraft tab: not by itself while something has the stick.
    from qmdesk.skypage import AircraftPage
    page = AircraftPage(ctl)
    opened = []
    ctl.sky_open = lambda for_drive=None: opened.append(1)
    assert not sdrtools.first_stick_free(ctl) and page.listen_if_plugged() is False and not opened
    # Its own Listen takes the stick back: now the scan stops for it.
    scan = ctl.spectrum
    assert sdrtools.free_for_aircraft(ctl) == "" and scan.state == "stopped"
    assert ctl.take_stick_notes() == ["Spectrum stopped: Aircraft has the stick now. Another RTL-SDR stick lets "
                                      "both run."]
    # With nothing on the stick it starts by itself again, unless Stop was pressed there.
    assert sdrtools.first_stick_free(ctl) and page.listen_if_plugged() is True and opened == [1]
    page.stopped = True
    assert page.listen_if_plugged() is False and opened == [1]
    # A tool on the second stick is not in its way: aircraft are only ever heard with the first.
    one_stick(ctl, 2)
    assert ctl.start_spectrum(*FM, launcher=spectrum.demo_launcher(), which=NAMES) == "" and ctl.spectrum.index == 1
    assert sdrtools.first_stick_free(ctl) and sdrtools.free_for_aircraft(ctl) == ""
    assert ctl.scanning_spectrum() and ctl.take_stick_notes() == []
    # A viewer that only reads along with a wardrive's receiver has no stick to give.
    ctl.sky = Tool(shared=True)
    assert not sdrtools.viewer_listens(ctl) and sdrtools.holders(ctl)[0].name == "Spectrum"
    ctl.sky = None


def test_a_wardrives_sticks_are_never_taken(ctl):
    one_stick(ctl)
    ctl.demo = False
    drive = ctl.drive = Tool()                              # a wardrive that logs aircraft with the first stick
    assert ctl.wardriving and sdrtools.wardrive_listens(ctl)
    hooks = {"launcher": spectrum.demo_launcher(), "which": NAMES}
    for why in (ctl.start_spectrum(*FM, **hooks), ctl.start_listen(["121500000"]),
                ctl.start_sensors(by_hand=True), ctl.check_stick(0, **hooks), ctl.check_stick(0, True, **hooks)):
        assert why.startswith("The wardrive is using the only RTL-SDR stick for aircraft, and keeps it until it "
                              "ends. Plug in a second stick to use "), why
    assert not ctl.scanning_spectrum() and not ctl.listening() and not ctl.sensors_running()
    assert ctl.stick_job is None and drive.stops == 0 and ctl.take_stick_notes() == []
    assert ctl.spectrum_note.endswith("to use Spectrum while you drive.")
    assert ctl.listen_note.endswith("to use Radio while you drive.")
    # The Aircraft tab needs no stick of its own then: it reads along with the wardrive's receiver.
    assert sdrtools.free_for_aircraft(ctl) == ""
    # A second stick: the tools use that one, and still never the wardrive's.
    one_stick(ctl, 2)
    assert ctl.start_spectrum(*FM, **hooks) == "" and ctl.spectrum.index == 1
    # Asked for by number, the refusal names that stick: the other one is not the wardrive's.
    assert ctl.check_stick(0, **hooks) == "The wardrive is using stick 1 for aircraft, and keeps it until it ends."
    assert ctl.check_stick(1, launcher=sdrcheck.demo_launcher(), which=NAMES) == "" and not ctl.scanning_spectrum()
    ctl.stop_stick_job()
    ctl.take_stick_notes()
    # The sensors the wardrive started have the second stick: both are the wardrive's now.
    heard = ctl.sensor_listener = Tool(1)
    ctl.sensor_by_drive = True
    why = ctl.start_spectrum(*FM, **hooks)
    assert why == "The wardrive is using every RTL-SDR stick, for aircraft and sensors, and keeps them until it " \
                  "ends. Plug in another stick to use Spectrum while you drive."
    assert heard.stops == 0 and sdrtools.uses(ctl) == {0: "the wardrive, logging aircraft",
                                                       1: "the wardrive, listening for sensors"}
    # Sensors started by hand before the drive are not the wardrive's: they give way like any tool.
    ctl.sensor_by_drive = False
    assert ctl.start_spectrum(*FM, **hooks) == "" and heard.stops == 1 and ctl.spectrum.index == 1
    assert "Sensors stopped: Spectrum has the stick now." in ctl.take_stick_notes()[0]
    ctl.stop_spectrum()
    ctl.sensor_listener = None


def test_a_stick_plugged_in_during_a_wardrive_is_the_wardrives_before_its_receiver_starts(ctl):
    ctl.demo = False
    drive = ctl.drive = Tool()
    # Started with no stick, Aircraft on Auto: no receiver yet. The engine's upkeep starts one a few seconds
    # after a stick is plugged in. A tool started in between must not get there first.
    drive.aircraft, drive._sky_waiting, drive.cfg = None, False, {"adsb": "auto"}
    one_stick(ctl, 0)
    assert not sdrtools.wardrive_listens(ctl)
    one_stick(ctl)
    assert sdrtools.wardrive_listens(ctl)
    drive.cfg = {}                                          # a drive that was never told: Auto, as the engine has it
    assert sdrtools.wardrive_listens(ctl)
    hooks = {"launcher": spectrum.demo_launcher(), "which": NAMES}
    for why in (ctl.start_listen(["121500000"]), ctl.start_spectrum(*FM, **hooks), ctl.check_stick(0, **hooks)):
        assert why.startswith("The wardrive is using the only RTL-SDR stick for aircraft"), why
    assert not ctl.listening() and not ctl.scanning_spectrum() and ctl.stick_job is None
    # With Aircraft off in Settings the wardrive never wants the stick: the tools have it.
    drive.cfg = {"adsb": False}
    assert not sdrtools.wardrive_listens(ctl)
    assert ctl.start_spectrum(*FM, **hooks) == "" and ctl.spectrum.index == 0
    ctl.stop_spectrum()


def test_a_wardrive_start_ends_what_has_the_first_stick(app, ctl, monkeypatch):
    # The engine counts sticks by itself: on a computer with a real one it would start a real rtl_adsb.
    monkeypatch.setattr("quartermaster.hardware.rtl_sdr_dongles", lambda *args, **kwargs: [])
    one_stick(ctl)
    ctl.cfg["adsb"] = "auto"                                # the drive wants the first stick for aircraft
    assert ctl.start_spectrum(*FM) == "" and ctl.spectrum.index == 0
    scan = ctl.spectrum
    ctl.start_wardrive()
    try:
        assert ctl.wardriving and scan.state == "stopped" and scan.process is None and not ctl.scanning_spectrum()
        notes = ctl.take_stick_notes()
        assert notes == ["Spectrum stopped: the wardrive logs aircraft with this stick. Another RTL-SDR stick lets "
                         "both run."]
        assert "the wardrive logs aircraft with this stick" in ctl.spectrum_note
    finally:
        ctl.stop_wardrive(upload=False, save=False)
    # The stick's check and Sensors started by hand let go as well; what is on another stick stays.
    assert ctl.check_stick(0) == ""
    job = ctl.stick_job
    ctl._free_first_stick()
    assert job.state == "stopped" and "The stick's check stopped: the wardrive" in ctl.take_stick_notes()[0]
    assert ctl.start_sensors(by_hand=True) == "" and ctl.sensor_listener.index == 0
    ctl._free_first_stick()
    assert not ctl.sensors_running() and "Sensors stopped: the wardrive" in ctl.take_stick_notes()[0]
    one_stick(ctl, 2)
    assert ctl.start_spectrum(*FM) == "" and ctl.spectrum.index == 1
    ctl._free_first_stick()
    assert ctl.scanning_spectrum() and ctl.take_stick_notes() == []


def test_a_tool_left_on_the_only_stick_gives_way_like_any_other(ctl):
    # Two sticks: Radio takes the second. The other one is pulled, and Radio's is the only stick now, stick 1.
    assert ctl.start_listen(["121500000"]) == "" and ctl.listener.index == 1
    radio = ctl.listener
    one_stick(ctl)
    assert sdrtools.uses(ctl) == {0: "Radio"} and sdrtools.summary(ctl) == "1 RTL-SDR stick  ·  Radio is using it"
    ctl.demo = False                                        # (the demo's sky is made up and needs no stick)
    assert not sdrtools.first_stick_free(ctl)               # the Aircraft tab does not open a busy stick
    ctl.demo = True
    # Another tool takes it over from Radio, instead of being handed a stick that is busy.
    assert ctl.start_spectrum(*FM) == "" and ctl.spectrum.index == 0
    assert radio.state == "stopped" and not ctl.listening()
    assert "Radio stopped: Spectrum has the stick now." in ctl.take_stick_notes()[0]
    ctl.stop_spectrum()
    # A wardrive that starts gets it for aircraft, and Radio says so under its frequency.
    one_stick(ctl, 2)
    assert ctl.start_listen(["121500000"]) == "" and ctl.listener.index == 1
    radio = ctl.listener
    ctl._free_first_stick()
    assert ctl.listening() and ctl.take_stick_notes() == []             # with two sticks both run
    one_stick(ctl)
    ctl._free_first_stick()
    assert radio.state == "stopped" and not ctl.listening() and ctl.listener is None
    assert ctl.listen_note == "Radio stopped: the wardrive logs aircraft with this stick. Plug in a second stick " \
                              "to do both."
    assert ctl.take_stick_notes() == ["Radio stopped: the wardrive logs aircraft with this stick. Another RTL-SDR "
                                      "stick lets both run."]


def test_a_tool_left_on_a_wardrives_only_stick_lets_go(ctl):
    one_stick(ctl, 2)
    ctl.demo = False
    drive = ctl.drive = Tool()                              # logs aircraft with the first of two sticks
    hooks = {"launcher": spectrum.demo_launcher(), "which": NAMES}
    assert ctl.start_spectrum(*FM, **hooks) == "" and ctl.spectrum.index == 1
    scan = ctl.spectrum
    assert ctl.take_stick_notes() == [] and ctl.scanning_spectrum()
    # One of the two is pulled. Whichever it was, the scan's program holds the only stick left, and the drive's
    # receiver would find it busy every half minute for the rest of the drive.
    one_stick(ctl)
    assert ctl.take_stick_notes() == ["Spectrum stopped: the wardrive logs aircraft with this stick. Another "
                                      "RTL-SDR stick lets both run."]
    assert scan.state == "stopped" and not ctl.scanning_spectrum() and drive.stops == 0
    assert ctl.spectrum_note == "Stopped: the wardrive logs aircraft with this stick. Plug in a second stick to " \
                                "do both."
    assert ctl.take_stick_notes() == []
    # The sensors the wardrive itself started are its own: they stay.
    heard = ctl.sensor_listener = Tool(1)
    ctl.sensor_by_drive = True
    assert ctl.take_stick_notes() == [] and heard.stops == 0
    # A drive that logs no aircraft wants no stick: a tool of yours keeps the only one.
    ctl.sensor_listener, ctl.sensor_by_drive = None, False
    drive.aircraft, drive._sky_waiting, drive.cfg = None, False, {"adsb": False}
    assert ctl.start_spectrum(*FM, **hooks) == "" and ctl.spectrum.index == 0
    assert ctl.take_stick_notes() == [] and ctl.scanning_spectrum()
    ctl.stop_spectrum()


def test_nothing_stops_for_a_tool_whose_program_is_missing(ctl, monkeypatch):
    one_stick(ctl)
    assert ctl.start_spectrum(*FM) == ""
    scan = ctl.spectrum
    nothing = lambda name: None
    # The stick's check without rtl_test: the scan goes on, and no line says the stick changed hands.
    assert ctl.check_stick(0, which=nothing) == sdrcheck.INSTALL_HINT
    assert ctl.scanning_spectrum() and ctl.take_stick_notes() == []
    # Radio without rtl_fm, without a sound player, and Sensors without rtl_433: the same.
    real = sdrtools.hooks
    have = set()
    monkeypatch.setattr(sdrtools, "hooks", lambda *args, **kwargs: dict(
        real(*args, **kwargs), which=lambda name: name if name in have else None))
    assert ctl.start_listen(["121500000"]) == listen.INSTALL_HINT == ctl.listen_note
    have.add("rtl_fm")
    monkeypatch.setattr(listen, "WINDOWS", False)       # Windows needs no player program
    assert ctl.start_listen(["121500000"]) == listen.NO_SPEAKER == ctl.listen_note
    assert ctl.start_sensors(by_hand=True) == sensors.INSTALL_HINT
    assert ctl.scanning_spectrum() and scan.state == "running" and ctl.take_stick_notes() == []
    assert not ctl.listening() and not ctl.sensors_running()
    monkeypatch.setattr(sdrtools, "hooks", real)
    # A scan without rtl_power does not end Radio either.
    ctl.stop_spectrum()
    assert ctl.start_listen(["121500000"]) == ""
    assert ctl.start_spectrum(*FM, which=nothing) == spectrum.INSTALL_HINT == ctl.spectrum_note
    assert ctl.listening() and ctl.take_stick_notes() == []
    # With the program there, it takes the stick over as ever.
    assert ctl.start_spectrum(*FM) == "" and not ctl.listening()
    assert "Radio stopped: Spectrum has the stick now." in ctl.take_stick_notes()[0]
    ctl.stop_spectrum()


def test_sensors_a_wardrive_starts_never_take_a_stick_a_tool_has(ctl):
    assert ctl.start_spectrum(*FM) == "" and ctl.spectrum.index == 1
    # Started by the wardrive (not by hand): only its own stick, the second, and that one is scanning.
    why = ctl.start_sensors()
    assert why == "Spectrum is using that RTL-SDR stick. Stop it first, or plug in another stick."
    assert ctl.scanning_spectrum() and not ctl.sensors_running() and ctl.take_stick_notes() == []
    assert ctl.sensor_status()["error"] == why
    ctl.stop_spectrum()
    assert ctl.start_sensors() == "" and ctl.sensor_listener.index == 1


def test_a_stick_changing_hands_is_told_in_a_toast(app, ctl):
    w = window_with(ctl, app)
    try:
        one_stick(ctl)
        w.open_page("Spectrum")
        w.pages["Spectrum"].start()
        w.open_page("Radio")
        w.pages["Radio"].start()
        assert ctl.listening() and not ctl.scanning_spectrum()
        w.refresh()
        assert "Spectrum stopped: Radio has the stick now." in w.toast_label.text()
        assert ctl.stick_notes == [] and "Spectrum stopped" in w.pages["Radio"].note.text()
        # The Sensors tab's own Listen is "by hand": it gets the stick, and Radio stops.
        w.open_page("Sensors")
        w.pages["Sensors"].toggle()
        assert ctl.sensors_running() and not ctl.listening()
        w.refresh()
        assert "Radio stopped: Sensors has the stick now." in w.toast_label.text()
        w.pages["Sensors"].toggle()
        assert not ctl.sensors_running()
    finally:
        w.close()
