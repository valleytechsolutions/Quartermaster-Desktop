"""Listen (rtl_fm, receive only), finger scrolling everywhere, military aircraft, the full aircraft details, and the
ways a Flock camera is heard."""

import os
import time
import wave

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractScrollArea, QApplication, QScroller

from quartermaster import config

from qmdesk import enginefit, listen, planeid
from qmdesk.core import Controller

enginefit.apply()


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def window_with(tmp_path, app, size=(960, 600)):
    from qmdesk.window import MainWindow
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    w = MainWindow(ctl, splash=False)
    w.resize(*size)
    w.show()
    app.processEvents()
    return w


def settle(app, seconds=0.3):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


# Listen: tuning words and commands

def test_frequencies_are_read_as_people_type_them():
    assert listen.parse_freqs("121.5") == ["121500000"]
    assert listen.parse_freqs("162.4, 162.55 MHz") == ["162400000", "162550000"]
    assert listen.parse_freqs("118-137:25k") == ["118000000:137000000:25000"]
    assert listen.parse_freqs("118-137") == ["118000000:137000000:25000"]
    for bad in ("", "abc", "0.1", "3000", "137-118", "118-137:0.5", "100-900:1k"):
        with pytest.raises(ValueError):
            listen.parse_freqs(bad)
    assert listen.words_for(["121500000"]) == "121.500 MHz"
    assert listen.words_for(["118000000:137000000:25000"]) == "118.000–137.000 MHz"
    assert listen.words_for(["1", "2", "3"]) == "3 channels"
    for key in listen.PRESET_ORDER:
        name, short, freqs, mode, squelch, about = listen.PRESETS[key]
        assert listen.parse_freqs(", ".join(freqs)) and mode in listen.MODES and name and short and about


def test_the_rtl_fm_command_only_receives_and_a_scan_has_a_squelch():
    cmd = listen.command(1, ["121500000"], "am", 0, "auto", "/usr/bin/rtl_fm")
    assert cmd == ["/usr/bin/rtl_fm", "-d", "1", "-M", "am", "-f", "121500000", "-s", "24000", "-"]
    scan = listen.command(0, ["1", "2"], "fm", 0, "30")
    assert scan[scan.index("-l") + 1] == "40" and scan[scan.index("-g") + 1] == "30"
    wide = listen.command(0, ["101100000"], "wbfm")
    assert "-s" not in wide and wide[wide.index("-M") + 1] == "wbfm"
    assert listen.rate_of("wbfm") == 32000 and listen.rate_of("am") == 24000


def test_the_stick_left_free_is_used():
    assert listen.pick_stick(0) == (None, "Plug in an RTL-SDR stick to listen.")
    assert listen.pick_stick(1) == (0, "")
    assert listen.pick_stick(2) == (1, "")                     # the first stays for aircraft
    assert listen.pick_stick(2, aircraft=True) == (1, "")
    assert listen.pick_stick(3, aircraft=True, sensors=1) == (2, "")
    assert listen.pick_stick(1, aircraft=True)[0] is None
    assert listen.pick_stick(2, aircraft=True, sensors=1)[0] is None
    assert "Sensors" in listen.pick_stick(1, sensors=0)[1]


def test_a_player_is_found_for_the_sound():
    found = {"aplay": "/usr/bin/aplay"}
    player = listen.find_player(found.get)
    assert player(24000)[:2] == ["/usr/bin/aplay", "-q"] and "24000" in player(24000)
    found["paplay"] = "/usr/bin/paplay"
    assert listen.find_player(found.get)(32000)[0] == "/usr/bin/paplay"
    assert listen.find_player({}.get) is None


def test_listening_plays_meters_and_records(tmp_path):
    listener = listen.Listener(0, ["121500000"], "am", launcher=listen.demo_launcher(2), which=lambda name: name)
    path = listener.record(tmp_path)
    assert listener.start()
    end = time.time() + 3
    while listener.state == "running" and time.time() < end:
        time.sleep(0.05)
    assert listener.bytes == 24000 * 2 * 2           # every sample of the fake radio went through
    saved = listener.stop_recording()
    assert saved == path
    with wave.open(str(path)) as out:
        assert out.getframerate() == 24000 and out.getnframes() == 48000
    listener.stop()
    assert listener.status()["label"] == "121.500 MHz AM"
    assert 0 < listen.volume_gain(100) < 2.1 and listen.volume_gain(70) == 1.0 and listen.volume_gain(0) == 0


def test_listener_says_what_to_install(monkeypatch):
    monkeypatch.setattr(listen, "WINDOWS", False)               # there the app plays the sound itself
    missing = listen.Listener(0, ["121500000"], which=lambda name: None)
    assert not missing.start() and missing.state == "missing" and "rtl-sdr" in missing.error
    no_sound = listen.Listener(0, ["121500000"], which=lambda name: name if name == "rtl_fm" else None)
    assert not no_sound.start() and "alsa-utils" in no_sound.error


def test_the_listen_page_tunes_with_one_tap(app, tmp_path):
    w = window_with(tmp_path, app)
    try:
        page = w.pages["Listen"]
        w.open_page("Listen")
        page.tile_buttons["noaa"].click()
        settle(app)
        assert w.ctl.listening() and w.ctl.listener.mode == "fm" and len(w.ctl.listener.freqs) == 7
        assert w.ctl.listener.index == 1                      # the demo has two sticks: the second is free
        page.refresh()
        assert page.readout.text() == "7 channels FM (narrow)" and page.b_listen.text() == "Stop"
        page.toggle_record()
        assert w.ctl.listener.recording is not None
        page.toggle()
        assert not w.ctl.listening() and page.b_listen.text() == "Listen"
        assert w.ctl.prefs["listen_preset"] == "noaa"
        page.freq.setText("not a frequency")
        page.start()
        assert not w.ctl.listening()
    finally:
        w.ctl.stop_listen()
        w.close()


def test_sensors_never_take_the_stick_listen_has(tmp_path):
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    try:
        assert ctl.start_listen(["121500000"]) == ""
        assert ctl.listener.index == 1
        assert "Radio" in ctl.start_sensors()          # the Radio tab, which was the Listen page
        ctl.stop_listen()
        assert ctl.start_sensors() == ""
        assert ctl.start_listen(["121500000"]) == "" and ctl.listener.index == 0
    finally:
        ctl.stop_listen()
        ctl.stop_sensors()


# Finger scrolling

def test_every_scrolling_area_follows_a_finger(app, tmp_path):
    w = window_with(tmp_path, app)
    try:
        from qmdesk.sdrpage import TABS
        from qmdesk.window import NAV
        for name in [name for name, *_ in NAV] + [tab for tab, _cls in TABS]:      # each tab of the ADS-B page too
            w.open_page(name)
            app.processEvents()
        w.touch.sweep()
        for tab in ("Waterfall", "Radio", "Spectrum", "Sensors", "Stick"):
            inside = w.pages[tab].findChildren(QAbstractScrollArea)
            assert inside and all(QScroller.hasScroller(a.viewport()) for a in inside), tab
        areas = [a for a in w.findChildren(QAbstractScrollArea) if a.viewport() is not None]
        assert len(areas) > 20
        missing = [type(a).__name__ for a in areas if not QScroller.hasScroller(a.viewport())]
        assert not missing, missing
        assert w.touch.sweep() == 0                           # done once, never again
        w.ctl.prefs["touch_drag"] = "mouse"
        assert w.touch.redo() >= len(areas)
    finally:
        w.close()


def test_a_finger_drag_scrolls_the_settings_page(app, tmp_path):
    w = window_with(tmp_path, app, (960, 600))
    try:
        w.open_page("Settings")
        settle(app)
        w.touch.sweep()
        page = w.pages["Settings"]
        area = next(a for a in page.findChildren(QAbstractScrollArea)
                    if a.verticalScrollBar().maximum() > 500)
        bar = area.verticalScrollBar()
        bar.setValue(0)
        viewport = area.viewport()
        device = QTest.createTouchDevice()
        start = QPoint(viewport.width() // 2, viewport.height() - 40)
        QTest.touchEvent(viewport, device).press(0, start, viewport)
        for step in range(1, 16):
            QTest.qWait(16)
            QTest.touchEvent(viewport, device).move(0, start - QPoint(0, step * 20), viewport)
        QTest.touchEvent(viewport, device).release(0, start - QPoint(0, 300), viewport)
        settle(app, 0.8)
        assert bar.value() > 100, bar.value()
    finally:
        w.close()


# Aircraft: military, and everything a plane says

def test_military_from_callsign_address_or_type():
    assert planeid.military_why("a12345", "RCH871")[0] == "US Air Force (Reach)"
    assert planeid.military_why("a12345", "SPAR19")[0] == "US Air Force VIP (Spar)"
    assert planeid.military_why("ae1234")[0] == "US military or government"
    assert planeid.military_why("3f5000")[0] == "German military"
    assert planeid.military_why("c2abcd")[0] == "Canadian military"
    assert planeid.military_why("a12345", "", "C17")[0] == "Military"
    assert planeid.military_why("a12345", "UAL123", "B738") == ("", "")
    assert planeid.military_why("a12345", "RCH") == ("", "")          # a name alone, with no flight number
    assert planeid.military_why("a12345", "SAMSUNG") == ("", "")
    info = planeid.describe("a12345", "UAL123", "A3", "1200", {"military": 1})
    assert info["military"] == "Military" and "aircraft list" in info["military_why"]
    assert planeid.describe("a12345", "N123", "A1", "1200")["squawk_words"] == "VFR (US)"


def test_the_aircraft_page_marks_and_filters_military(app, tmp_path):
    from qmdesk import skypage
    w = window_with(tmp_path, app)
    try:
        page = w.pages["Aircraft"]
        w.open_page("Aircraft")
        if w.ctl.sky is None:
            w.ctl.sky_open()
        page.refresh()
        names = page.list.names()
        assert len(names) == 8 and sum(n.startswith("★") for n in names) == 1
        assert "1 military" in page.count.text()
        assert any(p[7] for p in page.map.planes)       # the military flag; the last one says "on the ground"
        page.kinds.buttons["military"].click()
        assert page.list.names() == ["★ RCH871"] and len(page.map.planes) == 1
        page.list.itemClicked.emit(page.list.item(0))
        text = page.detail.text()
        for words in ("WHO", "FLYING", "WHERE", "HEARD", "US Air Force (Reach)", "callsign RCH871", "GPS altitude",
                      "Bearing from you", "Elevation", "Messages"):
            assert words in text, words
        page._unpick()
        page.kinds.buttons["civil"].click()
        assert page.list.count() == 7
        assert w.ctl.prefs["sky_filter"] == "civil"
        page.kinds.buttons["heli"].click()
        assert page.list.names() == ["N911LH"]
        page.kinds.buttons["heli"].click()                  # tapped again: every aircraft
        assert page.list.count() == 8 and w.ctl.prefs["sky_filter"] == "all"
        assert skypage.elevation(30000, 10) > 30 and skypage.elevation(1000, 200) < 0
    finally:
        w.ctl.sky_close()
        w.close()


# Flock

def test_flock_ways_are_listed(tmp_path):
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    ctl.hw.refresh()
    ways = dict((way, (on, words)) for way, on, words in ctl.flock_ways())
    assert set(ways) == {"Wi-Fi", "Bluetooth", "Deep scan"}
    assert ways["Wi-Fi"][0]
    ctl.cfg["deep_scan"] = False
    assert "Off in Settings" in dict((w, words) for w, _, words in ctl.flock_ways())["Deep scan"]


def test_settings_api_keys_are_the_last_card(app, tmp_path):
    w = window_with(tmp_path, app)
    try:
        page = w.pages["Settings"]
        lay = page.keys.parentWidget().layout()
        last = next(lay.itemAt(i).widget() for i in reversed(range(lay.count())) if lay.itemAt(i).widget())
        assert last is page.keys
        assert page.touch_box.currentData() == "touch"
    finally:
        w.close()


@pytest.mark.linux_only
def test_a_finger_on_a_slider_moves_the_slider_not_the_page(app, tmp_path):
    w = window_with(tmp_path, app, (600, 960))
    try:
        w.open_page("Listen")
        settle(app)
        w.touch.sweep()
        page = w.pages["Listen"]
        slider = page.volume
        slider.setValue(0)
        area = next(a for a in page.findChildren(QAbstractScrollArea) if a.isAncestorOf(slider))
        area.ensureWidgetVisible(slider)
        w.move(0, -200)                 # the made-up screen is 800 high: a finger lands on nothing below that
        settle(app, 0.2)
        before = area.verticalScrollBar().value()
        device = QTest.createTouchDevice()
        start = QPoint(8, slider.height() // 2)
        QTest.touchEvent(slider, device).press(0, start, slider)
        for step in range(1, 12):
            QTest.qWait(16)
            QTest.touchEvent(slider, device).move(0, start + QPoint(step * (slider.width() // 14), step), slider)
        QTest.touchEvent(slider, device).release(0, start + QPoint(slider.width() - 10, 11), slider)
        settle(app, 0.5)
        assert slider.value() > 50, slider.value()
        assert abs(area.verticalScrollBar().value() - before) < 5
    finally:
        w.close()
