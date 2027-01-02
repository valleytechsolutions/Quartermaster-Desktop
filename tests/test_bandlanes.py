"""The Wardrive page's live channel lanes: what they show, where, and that they cost nothing while hidden."""

import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication

from qmdesk import bandlanes, theme
from qmdesk.bandlanes import BandLanes


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def row(freq, band, age=1.0, near=0, radio=None):
    return {"freq": freq, "band": band, "age": age, "near": near, "radio": radio}


def state(*rows, pooled=True, turns=None, **bands):
    return {"pooled": pooled, "rows": list(rows), "turns": turns or {}, "bands": {k.strip("_").replace("_", "."): {"every": v}
                                                            for k, v in bands.items()}}


def test_channel_numbers():
    assert [bandlanes.channel(f) for f in (2412, 2484, 5180, 5825, 5955, 7115)] == [1, 14, 36, 165, 1, 233]


def test_bars_follow_the_radios(app):
    now = [100.0]
    lanes = BandLanes(lambda: None, clock=lambda: now[0])
    lanes.take(state(row(2412, "2.4", near=12, radio="wlan1"), row(5180, "5", near=3), row(5975, "6", age=None),
                     _2_4=1.5))
    assert [len(lanes.lanes[b]) for b in bandlanes.BANDS] == [1, 1, 1]
    bar = lanes.lanes["2.4"][2412]
    assert bar.goal == 1.0 and bar.radio == "wlan1" and bar.height == 0
    lanes.grab()
    now[0] += 0.05
    lanes.grab()
    assert 0 < bar.height < 1                           # it glides to its height
    assert lanes.near("5") == 3 and lanes.lanes["6"][5975].seen is None
    assert lanes.words("2.4", 400) == "12 near  ·  every channel in 1.5 s" and lanes.words("5", 400) == "3 near"
    lanes.take(state(row(2412, "2.4", near=12)))        # the 5 and 6 GHz radio was pulled out
    assert not lanes.lanes["5"] and "no radio" in lanes.words("5", 400)
    lanes.take(None)                                    # a drive that is stopping changes nothing
    assert lanes.lanes["2.4"]


def test_system_picked_channels_show_the_usual_ones(app):
    lanes = BandLanes(lambda: None)
    lanes.take(state(row(2472, "2.4", near=1), pooled=False))
    assert set(lanes.lanes["2.4"]) == set(bandlanes.USUAL["2.4"]) | {2472}
    assert lanes.words("6", 400) == "0 near"            # silence is not said to be a missing radio


def test_the_light_walks_through_a_turn_and_on_to_the_next_band(app):
    now = [100.0]
    lanes = BandLanes(lambda: None, clock=lambda: now[0])
    lanes.resize(1000, bandlanes.BIG)
    lanes.setFixedHeight(bandlanes.BIG)
    five = [row(f, "5", age=0, radio="wlan1") for f in (5180, 5200, 5220)]
    rest = [row(2412, "2.4"), row(5745, "5"), row(5955, "6")]
    lanes.take(state(*five, *rest, turns={"wlan1": [(5180, -0.05), (5200, 0.05), (5220, 0.15)]}))
    lanes.grab()
    beam, cells = lanes.beams["wlan1"], {bar.freq: cell for cell, _band, bar in lanes._cells}
    assert beam.freq(now[0]) == 5180 and cells[5180].contains(beam.x, cells[5180].center().y())
    now[0] += 0.2
    assert beam.freq(now[0]) == 5220
    for _ in range(20):
        now[0] += 0.02
        lanes.grab()
    assert cells[5220].contains(beam.x, cells[5220].center().y())
    lanes.set_radios([{"name": "wlan1", "label": "wlan1", "bands": ["5", "6"], "sweeps": 3, "error": ""}])
    assert lanes.chips() == [("wlan1", "5 GHz  ch 36–44", theme.BAND_COLORS["5"], True)]
    # The next turn is on 6 GHz: the light glides over and takes that band's colour.
    lanes.take(state(row(5955, "6", age=0, radio="wlan1"), *rest[:2], turns={"wlan1": [(5955, 0.0)]}))
    lanes.grab()
    now[0] += 0.05
    lanes.grab()
    assert cells[5220].right() < beam.x < lanes._cells[-1][0].center().x() - 5        # on its way
    for _ in range(20):
        now[0] += 0.05
        lanes.take(state(row(5955, "6", age=0, radio="wlan1"), *rest[:2], turns={"wlan1": [(5955, -1.0)]}))
        lanes.grab()
    assert lanes._cells[-1][0].contains(beam.x, lanes._cells[-1][0].center().y())
    assert lanes.chips()[0][1:3] == ("6 GHz  ch 1", theme.BAND_COLORS["6"])
    now[0] += bandlanes.STAYS + 0.1
    lanes.take(state(*rest))
    assert not lanes.beams                              # a radio that is gone leaves no light behind


def test_no_light_where_the_system_picks_the_channels(app):
    lanes = BandLanes(lambda: None)
    lanes.take(state(row(2412, "2.4", near=4), pooled=False))
    lanes.set_radios([{"name": "w", "label": "Intel AX211", "bands": ["2.4", "5"], "sweeps": 1200, "error": ""},
                      {"name": "x", "label": "x", "bands": ["5"], "sweeps": 0, "error": ""},
                      {"name": "y", "label": "y", "bands": ["5"], "sweeps": 9, "error": "busy"}],
                     {"found": 7, "error": ""})
    assert not lanes.beams and [c[:2] for c in lanes.chips()] == [
        ("Intel AX211", "2.4/5 GHz  ·  sweep 1,200"), ("x", "starting"), ("y", "needs attention"),
        ("Bluetooth", "listening  ·  7 found")]


def test_words_for_a_turn():
    assert bandlanes.span_words([2437]) == "ch 6" and bandlanes.span_words([5180, 5200, 5220, 5240]) == "ch 36–48"
    assert bandlanes.span_words([2412, 2437, 2462]) == "ch 1, 6, 11"


def test_height_leaves_room_for_the_map():
    assert [bandlanes.height_for(room) for room in (420, 500, 639, 2000)] == [
        bandlanes.STRIP, bandlanes.PANEL, bandlanes.BIG, bandlanes.BIGGEST]
    assert bandlanes.height_for(2000, "strip") == bandlanes.STRIP
    assert bandlanes.height_for(420, "big") == bandlanes.PANEL and bandlanes.height_for(560, "big") == bandlanes.BIG


@pytest.mark.parametrize("height", (bandlanes.STRIP, bandlanes.PANEL, bandlanes.BIG))
@pytest.mark.parametrize("width", (240, 430, 560, 1040))
@pytest.mark.parametrize("name", theme.ORDER)
def test_painted_at_every_size_and_theme(app, width, name, height):
    before = theme.NAME
    theme.apply(name)
    try:
        lanes = BandLanes(lambda: None)
        lanes.resize(width, height)
        lanes.setFixedHeight(height)
        lanes.set_radios([{"name": n, "label": n, "bands": ["5"], "sweeps": 1, "error": ""} for n in
                          ("wlan1", "wlan2", "wlan3", "wlan4", "wlan5")], {"found": 3, "error": ""})
        lanes.take(state(*(row(f, b, age=i % 7, near=i % 15, radio="wlan1" if i % 9 == 0 else None)
                           for b in bandlanes.BANDS for i, f in enumerate(bandlanes.USUAL[b]))))
        assert not lanes.grab().isNull()
        assert all(cell.left() >= 0 and cell.right() <= width + 0.01 for cell, _b, _bar in lanes._cells)
        cell, band, bar = lanes._cells[0]
        assert "2.4 GHz channel 1 (2412 MHz)" in lanes.tip(cell.center().toPoint())
        assert "Every Wi-Fi channel" in lanes.tip(QPoint(1, 1))
    finally:
        theme.apply(before)


def test_nothing_is_asked_while_hidden(app):
    asked = []
    lanes = BandLanes(lambda: asked.append(1))
    assert not lanes.timer.isActive()
    lanes.show()
    assert lanes.timer.isActive()
    lanes.hide()
    assert not lanes.timer.isActive() and not asked


@pytest.mark.parametrize("size,shown", (((1280, 800), True), ((960, 600), True), ((600, 960), True), ((720, 720), True),
                                        ((800, 480), False), ((480, 800), False)))
def test_on_the_wardrive_page(app, tmp_path, size, shown):
    from quartermaster import config
    from qmdesk.core import Controller
    from qmdesk.window import MainWindow
    app.setStyleSheet(theme.STYLE)
    window = MainWindow(Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True), splash=False)
    window.showFullScreen = lambda: None
    window.resize(*size)
    window.show()
    page = window.pages["Wardrive"]

    def run(seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            app.processEvents()
            time.sleep(0.01)
        window.refresh()
        app.processEvents()
    try:
        run(0.1)
        assert not page.lanes.isVisible()           # nothing to show before the drive
        page.toggle()
        run(1.5)
        assert page.lanes.isVisible() == shown
        if shown:       # a click makes it a strip, the next one as big as the page allows, and it is remembered
            if page.lanes.height() == bandlanes.STRIP:
                page.lanes.clicked.emit()
            page.lanes.clicked.emit()
            assert page.lanes.height() == bandlanes.STRIP and window.ctl.prefs.get("channel_view") == "strip"
            page.lanes.clicked.emit()
            assert page.lanes.height() > bandlanes.STRIP and page.map.height() >= 150
            assert {c[0] for c in page.lanes.chips()} >= {"wlan0", "Bluetooth"}
        assert page.s_wifi.property("lit") == "total"
        page.full_screen(True)
        run(0.3)
        assert page.lanes.isVisible() and page.map.isAncestorOf(page.lanes)
        assert any(bar.radio for lane in page.lanes.lanes.values() for bar in lane.values())
        page.full_screen(False)
        run(0.1)
        assert page.lanes.isVisible() == shown and page.root.indexOf(page.lanes) == 1
        page.toggle()
        run(0.3)
        assert not page.lanes.isVisible() and not page.s_wifi.property("lit")
    finally:
        window.close()
