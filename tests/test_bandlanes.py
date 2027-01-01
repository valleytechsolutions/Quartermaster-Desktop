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


def state(*rows, pooled=True, **bands):
    return {"pooled": pooled, "rows": list(rows), "bands": {k.strip("_").replace("_", "."): {"every": v}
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
    assert bar.goal == 1.0 and bar.radio == "wlan1" and 0 < bar.height < 1      # it glides to its height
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


@pytest.mark.parametrize("width", (240, 430, 560, 1040))
@pytest.mark.parametrize("name", theme.ORDER)
def test_painted_at_every_width_and_theme(app, width, name):
    before = theme.NAME
    theme.apply(name)
    try:
        lanes = BandLanes(lambda: None)
        lanes.resize(width, bandlanes.HEIGHT)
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
        page.full_screen(True)
        run(0.3)
        assert page.lanes.isVisible() and page.map.isAncestorOf(page.lanes)
        assert any(bar.radio for lane in page.lanes.lanes.values() for bar in lane.values())
        page.full_screen(False)
        run(0.1)
        assert page.lanes.isVisible() == shown and page.root.indexOf(page.lanes) == 1
        page.toggle()
        run(0.3)
        assert not page.lanes.isVisible()
    finally:
        window.close()
