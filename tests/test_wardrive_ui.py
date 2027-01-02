"""The Wardrive page on a small screen, its counters, and the app-wide pieces that make 960x600 work."""

import os
import time

import pytest
from PySide6.QtWidgets import QApplication, QLabel

from quartermaster import config

from qmdesk import units
from qmdesk.core import Controller
from qmdesk.drivesummary import facts
from qmdesk.wardrive import COL, Rate


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def run(app, seconds, window):
    end = time.time() + seconds
    while time.time() < end:
        t = time.time()
        while time.time() - t < 0.3:
            app.processEvents()
            time.sleep(0.02)
        window.ctl.tick()
        window.refresh()


def test_rate_counts_the_last_minute_only():
    now = [0.0]
    rate = Rate(clock=lambda: now[0])
    total = 0
    for second in range(0, 181):
        now[0] = float(second)
        total += 2 if second < 120 else 0       # two a second for two minutes, then nothing
        rate.add(total)
    assert rate.per_minute() == 0
    assert rate.peak == 120
    steps = rate.history()
    assert max(steps) == 60 and steps[-1] == 0 and len(steps) <= 20


def test_rate_never_guesses_from_a_few_seconds():
    now = [0.0]
    rate = Rate(clock=lambda: now[0])
    rate.add(0)
    now[0] = 5.0
    rate.add(300)                               # the first burst of a drive
    assert rate.per_minute() == 300
    assert rate.peak == 0                       # not a whole minute yet


def test_units():
    assert units.distance(1609.344, True) == "1.0 mi"
    assert units.distance(2500) == "2.5 km"
    assert units.speed(10, False) == "36 km/h"
    assert units.speed(10, True) == "22 mph"
    assert units.compass(0) == "N" and units.compass(100) == "E" and units.compass(350) == "N"
    assert units.imperial({"country": "US"}, {"units": "auto"})
    assert not units.imperial({"country": "DE"}, {"units": "auto"})
    assert units.imperial({"country": "DE"}, {"units": "imperial"})


def test_summary_facts():
    st = {"wifi": 200, "ble": 40, "bands": {"2.4": 120, "5": 60, "6": 20}, "security": {"OPEN": 18, "WEP": 2},
          "elapsed": 1800, "rows": 900, "sightings": 5000, "watch": {"alerts": 3}}
    found = {name: (value, detail) for name, value, _c, detail in facts(st, 12000, 55)}
    assert found["Wi-Fi networks"][0] == "200"
    assert found["Open Wi-Fi"] == ("20", "10% of Wi-Fi")
    assert found["Distance"] == ("12.0 km", "average 24 km/h")
    assert found["Time"][1] == "400 networks an hour"
    assert found["Best minute"][0] == "55"


def test_small_screen_side_bar_and_list(app, tmp_path):
    from qmdesk.window import MainWindow, SIDE_ROW, SIDE_WIDE
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    window = MainWindow(ctl, splash=False)
    window.resize(960, 600)
    window.show()
    run(app, 0.5, window)
    assert window.navs["Wardrive"].text() == "◉   Wardrive" and window.navs["Wardrive"].toolTip() == "Wardrive"
    if window.side_width("row") is None:
        # A font too big for any bar to name the pages (Windows CI): icons only, named in their tool tips.
        assert window._side_mode == "icons"
    else:
        # Compact, and every page still named on its button (0.2.56: it used to be icons only).
        assert window._side_mode == "row" and SIDE_ROW[0] <= window.side.width() <= SIDE_ROW[1]
        assert window.navs["Wardrive"].shown_name() == "Wardrive"
        window.toggle_sidebar()
        assert window.side.width() == SIDE_WIDE and ctl.prefs["sidebar"] == "wide"
        window.toggle_sidebar()
        assert window._side_mode == "row" and window.side.width() < SIDE_WIDE

    page = window.pages["Wardrive"]
    page.toggle()
    try:
        run(app, 4, window)
        assert page.model.rowCount() > 0
        table = page.table
        shown = [c for c in range(page.model.columnCount()) if not table.isColumnHidden(c)]
        assert COL["Name"] in shown and COL["Signal"] in shown
        widths = sum(table.columnWidth(c) for c in shown)
        assert widths <= table.viewport().width() + 2        # never a sideways scroll
        # The user's own choice of columns wins and is kept.
        page._column_shown("Address", False)
        assert table.isColumnHidden(COL["Address"]) and "Address" in ctl.prefs["live_hidden"]
        page._column_shown("Address", True)
        # Open only keeps open and WEP Wi-Fi.
        page.b_open.click()
        for r in range(page.proxy.rowCount()):
            row = page.model.rows[page.proxy.mapToSource(page.proxy.index(r, 0)).row()]
            assert row["kind"] == "WIFI" and row["security"] in ("OPEN", "WEP")
        page.b_open.click()
        # The full-screen map hides the list and keeps the counters, on the map, and comes back.
        page.b_focus.click()
        assert not page.live_box.isVisible() and page.stats_box.isVisible()
        assert page.map.isAncestorOf(page.stats_box)
        page.b_focus.click()
        assert page.live_box.isVisible() and not page.map.isAncestorOf(page.stats_box)
        assert page.s_wifi.total.text() != "0"
    finally:
        page.toggle()
    run(app, 1.2, window)
    assert window.summary is not None and window.summary.values["Wi-Fi networks"] != "0"
    window.summary.close()
    # Turned off, no summary next time.
    ctl.prefs["drive_summary"] = False
    window.summary = None
    page.toggle()
    run(app, 1.2, window)
    page.toggle()
    run(app, 1.2, window)
    assert window.summary is None
    window.close()


def test_long_titles_end_in_dots(app):
    from qmdesk.widgets import StatCard
    card = StatCard("A very long title for a small card")
    card.resize(90, 80)
    card.show()
    app.processEvents()
    assert card.title.text() == "A VERY LONG TITLE FOR A SMALL CARD"
    assert QLabel.text(card.title).endswith("…")
    assert card.title.toolTip() == "A VERY LONG TITLE FOR A SMALL CARD"
    card.close()


def test_discard_stops_without_saving(app, tmp_path):
    from qmdesk.window import MainWindow
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    window = MainWindow(ctl, splash=False)
    window.resize(960, 600)
    window.show()
    page = window.pages["Wardrive"]
    page.toggle()
    run(app, 3, window)
    assert page.b_discard.isVisible()
    logs = ctl.status().get("log")
    assert logs
    page.discard(ask=False)
    run(app, 1.2, window)
    assert not ctl.wardriving and not page.b_discard.isVisible()
    assert window.summary is None and ctl.last_summary is None
    assert not os.path.exists(logs)
    assert not [f for f in ctl.log_files() if f["kind"] == "Wi-Fi + BT"]
    window.close()


def test_api_keys_live_in_settings(app, tmp_path):
    from qmdesk.window import MainWindow
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    window = MainWindow(ctl, splash=False)
    window.resize(960, 600)
    window.show()
    assert "Uploads" not in window.pages
    window.open_api_keys()
    run(app, 0.5, window)
    settings = window.pages["Settings"]
    assert window.stack.currentWidget() is settings
    assert settings.keys.fields and settings.keys.visibleRegion().isEmpty() is False
    window.close()


def test_empty_tables_say_what_to_do(app):
    from PySide6.QtGui import QStandardItem, QStandardItemModel
    from PySide6.QtWidgets import QTableView
    from qmdesk.widgets import EmptyHint
    model = QStandardItemModel(0, 2)
    view = QTableView()
    view.setModel(model)
    view.resize(400, 200)
    view.show()
    hint = EmptyHint(view, "Nothing yet. Press Listen.")
    app.processEvents()
    assert hint.isVisible() and hint.text() == "Nothing yet. Press Listen."
    model.appendRow([QStandardItem("a"), QStandardItem("b")])
    app.processEvents()
    assert not hint.isVisible()
    model.removeRows(0, 1)
    app.processEvents()
    assert hint.isVisible()
    view.close()


def test_about_page_has_the_basics(app, tmp_path):
    from qmdesk import __version__
    from qmdesk.pages import system_text
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    text = system_text(ctl, plain=True)
    assert __version__ in text and "Python" in text and "Qt" in text


# The map: pinch, the grip under it, full screen
def test_pinch_zooms_about_the_fingers(app):
    from PySide6.QtCore import QPoint, QPointF
    from PySide6.QtGui import QInputDevice
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QHBoxLayout, QPushButton
    from qmdesk.tilemap import MAX_ZOOM, TileMap

    m = TileMap()
    m.resize(600, 400)
    m.show()
    app.processEvents()
    m.follow(False)
    m.center, m.zoom = (40.0, -100.0), 14
    clicks = []
    m.clicked.connect(lambda lat, lon: clicks.append((lat, lon)))

    # Fingers spread to twice as far apart: one level in, and the place between them stays between them.
    here = m.to_latlon(QPointF(300, 200))
    m.touch({1: QPointF(250, 200), 2: QPointF(350, 200)})
    m.touch({1: QPointF(200, 200), 2: QPointF(400, 200)})
    assert abs(m.zoom - 15) < 1e-9
    spot = m.to_screen(*here)
    assert abs(spot.x() - 300) < 0.01 and abs(spot.y() - 200) < 0.01
    # Moving both fingers drags the map with them; a little more spread is part of a level.
    m.touch({1: QPointF(230, 250), 2: QPointF(470, 250)})
    spot = m.to_screen(*here)
    assert abs(spot.x() - 350) < 0.01 and abs(spot.y() - 250) < 0.01
    assert 15 < m.zoom < 16
    # One finger lifts: the other carries on dragging, without a jump.
    m.touch({2: QPointF(470, 250)})
    before = m.to_screen(*here)
    m.touch({2: QPointF(480, 250)})
    after = m.to_screen(*here)
    assert abs(after.x() - before.x() - 10) < 0.01
    # The last finger lifts: no click, and the zoom glides to a whole level, where tiles are sharp.
    m.touch({})
    QTest.qWait(400)
    assert m.zoom == 15 and isinstance(m.zoom, int) and not clicks

    # A tap is a click; two quick taps zoom in.
    m.touch({7: QPointF(100, 100)})
    m.touch({7: QPointF(104, 102)})         # a finger never stays quite still
    m.touch({})
    assert len(clicks) == 1
    m.touch({8: QPointF(102, 101)})
    m.touch({})
    assert len(clicks) == 1 and 15 <= m.zoom <= 16      # gliding in
    QTest.qWait(400)
    assert m.zoom == 16

    # Pinching never goes past the last level.
    m.touch({1: QPointF(290, 200), 2: QPointF(310, 200)})
    m.touch({1: QPointF(0, 200), 2: QPointF(600, 200)})
    assert m.zoom == MAX_ZOOM
    m.touch({}, cancel=True)

    # While the map follows you, a pinch zooms about you and keeps following.
    m.zoom = 14
    m.set_position(40.0, -100.0)
    m.follow(True)
    m.touch({1: QPointF(100, 100), 2: QPointF(200, 100)})
    m.touch({1: QPointF(50, 100), 2: QPointF(250, 100)})
    m.touch({})
    QTest.qWait(400)
    assert m.following and m.zoom == 15 and m.center == (40.0, -100.0)

    # Real touch screen events, as Qt delivers them.
    m.follow(False)
    device = QTest.createTouchDevice(QInputDevice.DeviceType.TouchScreen)
    QTest.touchEvent(m, device).press(0, QPoint(250, 200), m).press(1, QPoint(350, 200), m).commit()
    QTest.touchEvent(m, device).move(0, QPoint(200, 200), m).move(1, QPoint(400, 200), m).commit()
    assert abs(m.zoom - 16) < 1e-9
    QTest.touchEvent(m, device).release(0, QPoint(200, 200), m).release(1, QPoint(400, 200), m).commit()
    QTest.qWait(400)
    assert m.zoom == 16
    # A button on the map still takes a tap.
    lay = QHBoxLayout(m)
    b = QPushButton("+")
    lay.addWidget(b)
    app.processEvents()
    pressed = []
    b.clicked.connect(lambda: pressed.append(1))
    QTest.touchEvent(m, device).press(0, b.geometry().center(), m).commit()
    QTest.touchEvent(m, device).release(0, b.geometry().center(), m).commit()
    app.processEvents()
    assert pressed == [1] and m.zoom == 16
    m.close()


def test_touchpad_pieces_add_up_to_one_zoom_step(app):
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent
    from qmdesk.tilemap import TileMap

    m = TileMap()
    m.resize(400, 300)
    m.follow(False)
    m.zoom = 14

    def wheel(dy):
        m.wheelEvent(QWheelEvent(QPointF(200, 150), QPointF(200, 150), QPoint(0, 0), QPoint(0, dy),
                                 Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                                 Qt.ScrollPhase.NoScrollPhase, False))
    for _ in range(5):
        wheel(20)
    assert m.zoom == 14                     # 100 of 120: not yet
    wheel(20)
    assert m.zoom == 15
    wheel(120)
    assert m.zoom == 16                     # a mouse wheel notch is a step at once
    wheel(-120)
    assert m.zoom == 15


def test_the_grip_resizes_the_map_and_is_remembered(app, tmp_path):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from qmdesk.wardrive import MAP_SHARE, Grip, map_share
    from qmdesk.window import MainWindow

    assert map_share({}) == MAP_SHARE
    assert map_share({"wardrive_split": [300, 200]}) == 0.6        # the pixel sizes of older versions
    assert map_share({"wardrive_map_share": 0.75, "wardrive_split": [300, 200]}) == 0.75
    assert map_share({"wardrive_map_share": 3}) == MAP_SHARE

    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    window = MainWindow(ctl, splash=False)
    window.resize(960, 600)
    window.show()
    run(app, 0.3, window)
    page = window.pages["Wardrive"]
    split = page.split
    grip = split.handle(1)
    assert isinstance(grip, Grip) and grip.isVisible() and grip.height() >= 14
    map_before = page.map.height()
    # Drag the grip down: a bigger map, a smaller list.
    middle = grip.rect().center()
    QTest.mousePress(grip, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, middle)
    for dy in range(10, 50, 10):
        QTest.mouseMove(grip, middle + QPoint(0, dy))
    QTest.mouseRelease(grip, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, middle + QPoint(0, 40))
    app.processEvents()
    assert page.map.height() >= map_before + 35
    assert split.share > MAP_SHARE
    QTest.qWait(500)
    saved = ctl.prefs.get("wardrive_map_share")
    assert saved and abs(saved - split.share) < 0.001
    # The list never goes: its header and some rows stay, however far the grip goes.
    QTest.mousePress(grip, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, middle)
    QTest.mouseMove(grip, middle + QPoint(0, 2000))
    QTest.mouseRelease(grip, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, middle + QPoint(0, 2000))
    app.processEvents()
    assert page.live_box.height() >= page.live_box.minimumSizeHint().height() and page.table.height() > 40
    # The same share after the screen turns, and on the next start.
    share = split.share
    window.resize(600, 960)
    run(app, 0.3, window)
    assert abs(split.sizes()[0] / sum(split.sizes()) - share) < 0.02
    window.close()
    QTest.qWait(500)
    again = MainWindow(ctl, splash=False)
    again.resize(960, 600)
    again.show()
    run(app, 0.3, again)
    sizes = again.pages["Wardrive"].split.sizes()
    assert abs(sizes[0] / sum(sizes) - share) < 0.02
    # Double-click the grip: back to the usual split.
    again.pages["Wardrive"].split.handle(1).mouseDoubleClickEvent(None)
    sizes = again.pages["Wardrive"].split.sizes()
    assert abs(sizes[0] / sum(sizes) - MAP_SHARE) < 0.02
    again.close()


@pytest.mark.linux_fonts
@pytest.mark.parametrize("size", [(960, 600), (600, 960), (800, 480), (1280, 800)])
def test_full_screen_map_keeps_the_counters_on_top(app, tmp_path, size):
    from qmdesk import theme
    from qmdesk.window import MainWindow
    from test_rotation import overflow

    app.setStyleSheet(theme.STYLE)
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    window = MainWindow(ctl, splash=False)
    window.showFullScreen = lambda: None        # the test screen is one size; the page must fit any
    window.resize(*size)
    window.show()
    page = window.pages["Wardrive"]
    page.toggle()
    try:
        run(app, 1.5, window)
        page.b_focus.click()
        run(app, 0.6, window)
        assert page.full and page.b_focus.isChecked() and "Exit" in page.b_focus.text()
        assert not window.side.isVisible() and not window.topbar.isVisible() and not page.live_box.isVisible()
        assert page.map.width() == window.width()
        # The counters sit on the map, across its top, above the map tools.
        assert page.map.isAncestorOf(page.stats_box) and page.stats_box.isVisible()
        top = page.stats_box.mapTo(page.map, page.stats_box.rect().topLeft())
        assert top.y() < 20 and page.b_focus.mapTo(page.map, page.b_focus.rect().topLeft()).y() > top.y()
        assert page.s_wifi.total.text() != "0" and page.s_alerts.isVisible()
        assert all(card.property("overlay") for card in page.stats_box.widgets())
        assert page.b_focus.mapTo(page.map, page.b_focus.rect().topRight()).x() > page.map.width() - 30
        assert overflow(page) == []
        # Esc comes back, with everything where it was.
        page._escape()
        run(app, 0.4, window)
        assert not page.full and window.side.isVisible() and window.topbar.isVisible()
        assert page.live_box.isVisible() and page.root.indexOf(page.stats_box) == 0
        assert not page.stats_box.widgets()[0].property("overlay")
        assert overflow(page) == []
        # F11 and opening another page leave it too.
        page.full_screen(True)
        window.toggle_full_screen()
        assert not page.full and window.side.isVisible()
        page.full_screen(True)
        window.open_page("Settings")
        app.processEvents()
        assert not page.full and window.side.isVisible() and window.topbar.isVisible()
    finally:
        page.toggle()
        window.close()


def test_full_screen_puts_the_window_back(app, tmp_path):
    from qmdesk.window import MainWindow
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    window = MainWindow(ctl, splash=False)
    window.resize(960, 600)
    window.show()
    app.processEvents()
    page = window.pages["Wardrive"]
    page.full_screen(True)
    app.processEvents()
    assert window.isFullScreen()
    page.full_screen(False)
    app.processEvents()
    assert not window.isFullScreen()
    # Already full screen (F11): it stays so afterwards.
    window.showFullScreen()
    app.processEvents()
    page.full_screen(True)
    page.full_screen(False)
    app.processEvents()
    assert window.isFullScreen() and window.side.isVisible()
    # The desktop takes full screen away: the map leaves it too.
    window.showNormal()
    app.processEvents()
    page.full_screen(True)
    app.processEvents()
    window.showNormal()
    app.processEvents()
    assert not page.full and window.side.isVisible()
    window.close()


def test_the_map_follows_you_smoothly_and_comes_back(app, tmp_path):
    from PySide6.QtCore import QPointF
    from PySide6.QtTest import QTest
    from qmdesk.tilemap import TileMap

    def wait_for(happened):
        for _ in range(500):
            if happened():
                return
            QTest.qWait(10)
        raise AssertionError("the map did not get there in five seconds")

    m = TileMap()
    m.resize(600, 400)
    m.show()
    app.processEvents()
    m.glide, m.lead, m.resume_after = True, 0.2, 0.4
    m.zoom = 16
    m.set_position(40.0, -100.0, 0.0)
    assert m.following and m.shown == m.position
    # Heading north: you sit below the middle, with more of the road ahead in view.
    here = m.to_screen(40.0, -100.0)
    assert abs(here.x() - 300) < 1 and abs(here.y() - (200 + 0.2 * 400)) < 1
    # The next fix, 55 m on: the arrow glides there, and the map with it.
    # Fixes a second apart make the glide a second long, so a busy computer still draws some of it.
    QTest.qWait(1000)
    m.set_position(40.0005, -100.0, 0.0)
    wait_for(lambda: m.shown[0] > 40.0)
    assert m.shown != m.position and 40.0 < m.shown[0] < 40.0005
    wait_for(lambda: m.shown == m.position)
    here = m.to_screen(40.0005, -100.0)
    assert abs(here.x() - 300) < 1 and abs(here.y() - 280) < 1
    # A fix far away (a GPS that came back after a tunnel) jumps there.
    m.set_position(40.1, -100.0, 0.0)
    assert m.shown == m.position
    # Dragging the map stops following; a while after the last touch it follows again by itself.
    m.touch({1: QPointF(300, 200)})
    m.touch({1: QPointF(380, 260)})
    m.touch({})
    assert not m.following and m.resume_in() is not None
    QTest.qWait(250)
    m.touch({1: QPointF(300, 200)})           # another drag starts the wait again
    m.touch({1: QPointF(340, 200)})
    m.touch({})
    QTest.qWait(250)
    assert not m.following
    QTest.qWait(1000)
    assert m.following
    here = m.to_screen(40.1, -100.0)
    assert abs(here.x() - 300) < 1 and abs(here.y() - 280) < 1
    # Turning Follow off by choice is left alone.
    m.follow(False)
    assert m.resume_in() is None
    m.close()


def test_follow_me_button_on_the_wardrive_map(app, tmp_path):
    from PySide6.QtCore import QPointF
    from qmdesk.window import MainWindow
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    window = MainWindow(ctl, splash=False)
    window.resize(960, 600)
    window.show()
    page = window.pages["Wardrive"]
    page.toggle()
    try:
        run(app, 2.0, window)
        assert page.map.following and page.map.glide and not page.b_back.isVisible()
        page.map.touch({1: QPointF(200, 150)})
        page.map.touch({1: QPointF(300, 200)})
        page.map.touch({})
        run(app, 0.4, window)
        assert not page.map.following and page.b_back.isVisible() and " s" in page.b_back.text()
        assert not page.b_follow.isChecked()
        page.b_back.click()
        run(app, 0.4, window)
        assert page.map.following and page.b_follow.isChecked() and not page.b_back.isVisible()
    finally:
        page.toggle()
        window.close()


def test_every_map_in_the_app_pinches(app, tmp_path):
    """Touch screen and touchpad pinch on every map of every page, as the base map does it."""
    from PySide6.QtCore import QPointF, Qt, QVariantAnimation
    from PySide6.QtGui import QNativeGestureEvent
    from PySide6.QtTest import QTest
    from qmdesk.tilemap import TileMap
    from qmdesk.window import MainWindow

    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    window = MainWindow(ctl, splash=False)
    window.resize(960, 600)
    window.show()
    run(app, 0.3, window)
    seen = []

    def settled(m):
        # The glide to the whole level takes 170 ms; on a busy machine the frames come late, so wait for its end.
        QTest.qWait(250)
        for _ in range(60):
            if m._snap.state() != QVariantAnimation.State.Running:
                break
            QTest.qWait(50)

    for name, page in window.pages.items():
        maps = page.findChildren(TileMap)
        if not maps:
            continue
        window.open_page(name)
        app.processEvents()
        for m in maps:
            seen.append(type(m).__name__)
            m.follow(False)
            m.zoom = 12
            w, h = max(m.width(), 200), max(m.height(), 160)
            mid = QPointF(w / 2, h / 2)
            # Two fingers spread to twice as far apart: one level in, then it settles on it.
            m.touch({1: mid - QPointF(30, 0), 2: mid + QPointF(30, 0)})
            m.touch({1: mid - QPointF(60, 0), 2: mid + QPointF(60, 0)})
            assert abs(m.zoom - 13) < 1e-6, (name, type(m).__name__, m.zoom)
            m.touch({})
            settled(m)
            assert m.zoom == 13, (name, type(m).__name__)
            # A touchpad pinch out, as Wayland and X11 (XInput 2.4) report it.
            for _ in range(6):
                event = QNativeGestureEvent(Qt.NativeGestureType.ZoomNativeGesture, QTest.createTouchDevice(),
                                            2, mid, mid, mid, 0.12, QPointF(0, 0))
                assert m.event(event), (name, type(m).__name__)
            assert m.zoom > 13.9
            m.event(QNativeGestureEvent(Qt.NativeGestureType.EndNativeGesture, QTest.createTouchDevice(),
                                        2, mid, mid, mid, 0.0, QPointF(0, 0)))
            settled(m)
            assert m.zoom == 14, (name, type(m).__name__, m.zoom)
    assert {"WardriveMap", "MeshMap", "SightingsMap", "SkyMap", "AnalyzeMap", "LogMap", "TileMap"} <= set(seen), seen
    window.close()


def test_a_log_map_keeps_a_pinched_view(app):
    from PySide6.QtCore import QPointF
    from qmdesk.logview import LogMap
    m = LogMap()
    m._fit_wanted = True
    m.touch({1: QPointF(80, 80), 2: QPointF(120, 80)})
    m.touch({1: QPointF(60, 80), 2: QPointF(140, 80)})
    m.touch({})
    assert not m._fit_wanted
