"""Turning the screen (display.py, rotation.py) and every page fitting a portrait, landscape or small screen."""

import os
import sys
import time

import pytest
from PySide6.QtWidgets import (QAbstractScrollArea, QApplication, QPushButton, QScrollArea, QStyle,
                               QStyleOptionButton, QWidget)

from quartermaster import config

from qmdesk import display
from qmdesk.core import Controller
from qmdesk.widgets import Reflow, shape_of


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


class Runner:
    """Stands in for the display tools: answers from a table and remembers what was asked."""

    def __init__(self, answers):
        self.answers, self.calls = answers, []

    def __call__(self, command, timeout=None):
        self.calls.append(list(command))
        for start, answer in self.answers.items():
            if " ".join(command).startswith(start):
                return answer(command) if callable(answer) else answer
        return 0, ""


XRANDR = """Screen 0: minimum 320 x 200, current 800 x 1280, maximum 16384 x 16384
eDP-1 connected primary 800x1280+0+0 left (normal left inverted right x axis y axis) 108mm x 172mm
   1280x800      60.00*+
HDMI-1 disconnected (normal left inverted right x axis y axis)
DP-1 connected 1920x1080+800+0 (normal left inverted right x axis y axis) 527mm x 296mm
"""


# The words of each tool
def test_angles_and_choices():
    assert display.turned(270, 90) == 0 and display.turned(90, 180) == 270
    assert display.portrait(90) and display.portrait(270) and not display.portrait(180)
    assert display.normalize("auto") == "auto" and display.normalize(" System ") == "system"
    assert display.normalize("90") == "90" and display.normalize(450) == "90"
    assert display.normalize("45") == "system" and display.normalize("sideways") == "system"
    assert display.describe(90) == "Portrait right (90°)"


def test_xrandr_reads_and_turns_and_maps_the_touch_screen(monkeypatch):
    monkeypatch.setattr(display.shutil, "which", lambda name: "/usr/bin/" + name)
    run = Runner({"xrandr --query": (0, XRANDR),
                  "xinput list": (0, "Virtual core pointer\nGoodix Capacitive TouchScreen\nSYNA Touchpad\n"
                                     "Wacom Pen stylus\nAT Translated Set 2 keyboard\n")})
    tool = display.XRandr(run, {"DISPLAY": ":0"})
    assert tool.usable()
    screens = tool.screens()
    assert [(s.name, s.angle, s.primary) for s in screens] == [("eDP-1", 270, True), ("DP-1", 0, False)]
    s = display.pick(screens)
    assert s.name == "eDP-1"                                    # the built-in panel first
    assert display.pick(screens, hint="DP-1").name == "DP-1"    # unless the app is on another screen
    assert tool.rotate(s, 90) == (True, "")
    assert ["xrandr", "--output", "eDP-1", "--rotate", "right"] in run.calls
    mapped = [c for c in run.calls if c[:2] == ["xinput", "map-to-output"]]
    assert mapped == [["xinput", "map-to-output", "Goodix Capacitive TouchScreen", "eDP-1"],
                      ["xinput", "map-to-output", "Wacom Pen stylus", "eDP-1"]]
    # Not on Wayland, where xrandr only reaches XWayland.
    assert not display.XRandr(run, {"DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-0"}).usable()


def test_xrandr_on_a_bare_x_server():
    out = "Screen 0: minimum 1 x 1, current 1280 x 800, maximum 1280 x 800\nscreen connected 1280x800+0+0 0mm x 0mm\n"
    tool = display.XRandr(Runner({"xrandr --query": (0, out)}), {"DISPLAY": ":7"})
    assert [(s.name, s.angle) for s in tool.screens()] == [("screen", 0)]


def test_kscreen_doctor(monkeypatch):
    data = ('{"outputs": [{"id": 1, "name": "eDP-1", "connected": true, "enabled": true, "rotation": 8, '
            '"type": 7, "priority": 1}, {"id": 2, "name": "HDMI-A-1", "connected": false, "enabled": false, '
            '"rotation": 1}]}')
    run = Runner({"kscreen-doctor -j": (0, "kscreen.doctor: some log line\n" + data)})
    tool = display.KScreen(run, {})
    screens = tool.screens()
    assert [(s.name, s.angle, s.internal) for s in screens] == [("eDP-1", 90, True)]
    assert tool.rotate(screens[0], 270) == (True, "")
    assert run.calls[-1] == ["kscreen-doctor", "output.eDP-1.rotation.left"]
    assert tool.rotate(screens[0], 0)[0] and run.calls[-1] == ["kscreen-doctor", "output.eDP-1.rotation.normal"]


def test_wlr_randr_json_and_text():
    run = Runner({"wlr-randr --json": (0, '[{"name": "DSI-1", "enabled": true, "transform": "270"}]')})
    tool = display.Wlr(run, {"WAYLAND_DISPLAY": "wayland-1"})
    assert [(s.name, s.angle) for s in tool.screens()] == [("DSI-1", 270)]
    tool.rotate(tool.screens()[0], 180)
    assert run.calls[-1] == ["wlr-randr", "--output", "DSI-1", "--transform", "180"]
    old = Runner({"wlr-randr --json": (1, "unknown option"),
                  "wlr-randr": (0, 'HDMI-A-1 "Some Monitor"\n  Enabled: yes\n  Transform: 90\n')})
    assert [(s.name, s.angle) for s in display.Wlr(old, {}).screens()] == [("HDMI-A-1", 90)]


def test_the_right_tool_for_each_desktop(monkeypatch):
    monkeypatch.setattr(display.shutil, "which", lambda name: "/usr/bin/" + name)
    kde = display.choose(Runner({}), {"XDG_CURRENT_DESKTOP": "KDE", "WAYLAND_DISPLAY": "wayland-0"})
    assert isinstance(kde, display.KScreen)
    assert isinstance(display.choose(Runner({}), {"XDG_CURRENT_DESKTOP": "XFCE", "DISPLAY": ":0"}), display.XRandr)
    assert isinstance(display.choose(Runner({}), {"XDG_CURRENT_DESKTOP": "labwc:wlroots",
                                                  "WAYLAND_DISPLAY": "wayland-0"}), display.Wlr)
    gnome = {"XDG_CURRENT_DESKTOP": "GNOME", "WAYLAND_DISPLAY": "wayland-0", "XDG_SESSION_TYPE": "wayland"}
    assert display.choose(Runner({}), gnome) is None
    d = display.Display(Runner({}), gnome)
    assert not d.can_rotate and "GNOME" in d.why_not()
    assert d.rotate(90)[0] is False
    monkeypatch.setattr(display.shutil, "which", lambda name: None)
    assert display.choose(Runner({}), {"XDG_CURRENT_DESKTOP": "XFCE", "DISPLAY": ":0"}) is None


def test_display_turns_only_when_needed(monkeypatch):
    monkeypatch.setattr(display.shutil, "which", lambda name: "/usr/bin/" + name)
    run = Runner({"xrandr --query": (0, XRANDR),
                  "xrandr --output": (1, "xrandr: output eDP-1 cannot use rotation \"right\" reflection \"none\"")})
    d = display.Display(run, {"DISPLAY": ":0", "XDG_CURRENT_DESKTOP": "MATE"})
    assert d.current() == 270
    assert d.rotate(270) == (True, "", "eDP-1")
    assert not any(c[:2] == ["xrandr", "--output"] for c in run.calls)
    ok, message, name = d.rotate(90)
    assert not ok and "cannot use rotation" in message and name == "eDP-1"
    assert d.rotate(45)[0] is False


# Automatic
@pytest.mark.parametrize("x, y, z, want", [
    (0.0, -9.8, 0.0, 0),        # held the usual way
    (9.8, 0.0, 0.0, 270),       # left edge up
    (-9.8, 0.0, 0.0, 90),       # right edge up
    (0.0, 9.8, 0.0, 180),       # upside down
    (6.9, -6.9, 0.0, None),     # halfway: stays as it was
    (0.3, -0.2, 9.8, None),     # lying flat on the desk
])
def test_which_way_up(x, y, z, want):
    assert display.orientation_from(x, y, z, last=None) == want


@pytest.mark.linux_only
def test_accelerometer_from_sysfs(tmp_path):
    dev = tmp_path / "iio:device0"
    dev.mkdir()
    for name, value in (("name", "accel_3d"), ("in_accel_x_raw", "0"), ("in_accel_y_raw", "512"),
                        ("in_accel_z_raw", "30"), ("mount_matrix", "1, 0, 0; 0, -1, 0; 0, 0, 1")):
        (dev / name).write_text(value + "\n")
    base = tmp_path / "iio:device1"
    base.mkdir()
    for name, value in (("in_accel_x_raw", "0"), ("in_accel_y_raw", "0"), ("label", "accel-base")):
        (base / name).write_text(value)
    accel = display.Accelerometer(tmp_path)
    assert accel and accel.path == dev
    x, y, z = accel.reading()
    assert (x, y) == (0, -512)                          # the mount matrix puts it the usual way up
    assert display.orientation_from(x, y, z) == 0
    assert not display.Accelerometer(tmp_path / "none")
    assert display.mount_matrix("rubbish") == [[1, 0, 0], [0, 1, 0], [0, 0, 1]]


# The window's side
class FakeDisplay:
    can_rotate = True

    def __init__(self, angle=0, works=True):
        self.angle, self.works, self.turns = angle, works, []
        self.tool = type("T", (), {"name": "a test tool"})()

    def current(self, hint=None):
        return self.angle

    def rotate(self, angle, hint=None):
        if not self.works:
            return False, "the tool said no", "eDP-1"
        self.turns.append(angle)
        self.angle = angle
        return True, "", "eDP-1"

    def why_not(self):
        return ""


def window_with(tmp_path, app):
    from qmdesk.window import MainWindow
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    w = MainWindow(ctl, splash=False)
    w.resize(960, 600)
    w.show()
    app.processEvents()
    return w


def test_turn_keep_and_turn_back(app, tmp_path):
    from qmdesk import rotation
    w = window_with(tmp_path, app)
    try:
        fake = FakeDisplay(0)
        w.rotation.display = fake
        assert w.rotation.choose("90")
        assert fake.angle == 90 and w.ctl.prefs["rotation"] == "90"
        card = w.rotation.confirm
        assert isinstance(card, rotation.KeepCard)
        card._answer(False)                         # "Turn back"
        assert fake.angle == 0 and w.ctl.prefs["rotation"] == "system"
        assert w.rotation.confirm is None

        w.rotation.step(90)                         # Ctrl+Shift+R
        assert fake.angle == 90
        w.rotation.confirm._answer(True)            # "Keep"
        assert fake.angle == 90 and w.ctl.prefs["rotation"] == "90"

        w.rotation.step(90)
        card = w.rotation.confirm
        for _ in range(rotation.CONFIRM_SECONDS):   # nobody answers: it turns back by itself
            card._tick()
        assert fake.angle == 90 and w.ctl.prefs["rotation"] == "90"

        fake.works = False
        assert not w.rotation.choose("270")
        assert w.ctl.prefs["rotation"] == "90" and "said no" in w.rotation.message
    finally:
        w.close()


def test_opening_puts_back_the_turn(app, tmp_path):
    w = window_with(tmp_path, app)
    try:
        fake = FakeDisplay(0)
        w.rotation.display = fake
        w.ctl.prefs["rotation"] = "270"
        w.rotation.start()
        assert fake.turns == [270] and w.rotation.confirm is None     # no question when the app opens
        w.ctl.prefs["rotation"] = "system"
        fake.turns.clear()
        w.rotation.start()
        assert fake.turns == []                                         # left alone
    finally:
        w.close()


def test_automatic_follows_the_sensor(app, tmp_path, monkeypatch):
    from qmdesk import popups, rotation
    w = window_with(tmp_path, app)
    try:
        fake = FakeDisplay(0)
        w.rotation.display = fake

        class Sensor:
            def __init__(self):
                self.value = 0

            def __bool__(self):
                return True

            def angle(self):
                return self.value

            def release(self):
                pass

        sensor = Sensor()
        monkeypatch.setattr(rotation, "SensorProxy", lambda: sensor)
        clock = [100.0]
        monkeypatch.setattr(rotation.time, "monotonic", lambda: clock[0])
        assert w.rotation.choose("auto")
        assert w.ctl.prefs["rotation"] == "auto"
        sensor.value = 90
        w.rotation._follow()
        clock[0] += 0.5
        w.rotation._follow()
        assert fake.turns == []                     # not yet: it has to stay there a moment
        clock[0] += rotation.SETTLE
        w.rotation._follow()
        assert fake.turns == [90] and w.ctl.prefs["rotation"] == "auto" and w.rotation.confirm is None
        w.rotation.choose("0")
        assert not w.rotation.auto_timer.isActive()
        assert w.rotation.confirm is not None       # a hand-picked turn asks "Keep?"
        w.rotation._show_confirm()
        assert popups._modal[-1].dialog is w.rotation.confirm
    finally:
        w.close()
    assert w.rotation.confirm is None               # closing the window takes the modal card with it
    assert not popups._modal and popups._guard is None


# Every page on every shape
# 960x600 and 1280x800 are both wide, but a tab of the ADS-B page is short in the first: the tabs must follow a
# window that only changed its height, so the two come one after the other, each way.
SIZES = ((720, 720), (720, 684), (600, 960), (960, 600), (1280, 800), (960, 600), (480, 800), (800, 480), (800, 1280))


def overflow(page):
    """Widgets that stick out past the page's right edge, or the bottom of a page that does not scroll."""
    bad = []
    for w in page.findChildren(QWidget):
        if not w.isVisibleTo(page) or w.width() <= 0 or w.height() <= 0:
            continue
        if isinstance(w, QPushButton) and w.text():
            # The room for the words inside the button's padding, as the style draws it.
            opt = QStyleOptionButton()
            w.initStyleOption(opt)
            room = w.style().subElementRect(QStyle.SubElement.SE_PushButtonContents, opt, w).width()
            if max(map(w.fontMetrics().horizontalAdvance, w.text().split("\n"))) > room + 1:
                bad.append("button %r cut off: %d px for its words" % (w.text(), room))
        top_left = w.mapTo(page, w.rect().topLeft())
        right = top_left.x() + w.width()
        area = None
        p = w.parentWidget()
        while p is not None and p is not page:
            if isinstance(p, QAbstractScrollArea):
                area = p
                break
            p = p.parentWidget()
        if area is not None:
            # In a scrolling page, down is fine but sideways is not.
            if isinstance(area, QScrollArea) and area.widget() is not None and area.widget().isAncestorOf(w):
                x = w.mapTo(area.viewport(), w.rect().topLeft()).x()
                if x + w.width() > area.viewport().width() + 1:
                    bad.append("%s %s past the side of its scroll area by %d px, in %s" % (
                        type(w).__name__, w.objectName() or "", x + w.width() - area.viewport().width(),
                        " < ".join(type(q).__name__ + ("#" + q.objectName() if q.objectName() else "")
                                   for q in (w.parentWidget(), w.parentWidget() and w.parentWidget().parentWidget())
                                   if q is not None)))
            continue
        if right > page.width() + 1 or top_left.y() + w.height() > page.height() + 1:
            bad.append("%s %s at %d,%d %dx%d" % (type(w).__name__, w.objectName() or "", top_left.x(), top_left.y(),
                                                  w.width(), w.height()))
    return bad


@pytest.mark.linux_fonts
def test_every_page_fits_every_shape(app, tmp_path):
    from qmdesk import sdrcheck, theme
    from qmdesk.sdrpage import NAME as SDR, TABS
    from qmdesk.window import NAV
    app.setStyleSheet(theme.STYLE)          # with the app's own padding and fonts, as people see it
    w = window_with(tmp_path, app)
    try:
        w.ctl.start_wardrive()
        # The Stick tab with a check to tell of, then Spectrum with a sweep to draw and signals in its list. (One
        # after the other: the wardrive's sensors have the demo's second stick, so both would want the first.)
        assert w.ctl.check_stick(0, launcher=sdrcheck.demo_launcher(finite=True), which=lambda name: name) == ""
        deadline = time.time() + 5
        while w.ctl.stick_job.state == "running" and time.time() < deadline:
            time.sleep(0.02)
        assert w.ctl.start_spectrum(88_000_000, 108_000_000, band="fm") == ""
        while w.ctl.spectrum.data.sweeps < 1 and time.time() < deadline:
            time.sleep(0.02)
        assert w.ctl.stick_job.state == "done" and w.ctl.spectrum.data.sweeps >= 1
        for size in SIZES:
            w.resize(*size)
            for _ in range(5):
                app.processEvents()
                time.sleep(0.01)
            assert w.width() == size[0] and w.height() == size[1]
            want = shape_of(w.stack.width(), w.stack.height())
            assert w.shape == want
            if size[1] > size[0]:
                assert w.shape == "narrow" and w._rail
            for name, *_ in NAV:
                w.open_page(name)
                w.refresh()
                for _ in range(3):
                    app.processEvents()
                page = w.pages[name]
                assert page.shape == w.shape
                assert page.minimumSizeHint().width() <= page.width(), (name, size)
                bad = overflow(page)
                assert not bad, (name, size, bad[:5])
            # The header never runs off the window either.
            assert not overflow(w.topbar), (size, overflow(w.topbar)[:5])
            # Every tab of the ADS-B page, with something in it and its own buttons in the header.
            hub = w.pages[SDR]
            for tab, _cls in TABS:
                w.open_page(tab)
                w.refresh()
                for _ in range(3):
                    app.processEvents()
                inside = w.pages[tab]
                assert w.stack.currentWidget() is hub and hub.inner.currentWidget() is inside
                assert hub.shape == w.shape and inside.shape == hub.inner_shape == hub.shape_inside(w.shape)
                assert hub.minimumSizeHint().width() <= hub.width(), (tab, size)
                bad = overflow(hub)
                assert not bad, (tab, size, bad[:5])
                assert not overflow(w.topbar), (tab, size, overflow(w.topbar)[:5])
    finally:
        w.ctl.stop_spectrum()
        w.ctl.stop_stick_job()
        w.ctl.stop_wardrive()
        w.close()
        app.setStyleSheet("")


def test_time_and_place_fits_every_shape(app, tmp_path):
    """The second tab of Device History, with devices found and a place picked."""
    from qmdesk import theme
    app.setStyleSheet(theme.STYLE)
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "quartermaster_20261201-120000.wigle.csv").write_text(
        "MAC,SSID,AuthMode,FirstSeen,Channel,Frequency,RSSI,CurrentLatitude,CurrentLongitude,Type\n" + "".join(
            "40:11:22:33:44:%02X,A rather long recorded name %d,[X],2026-12-01 12:00:%02d,0,2402,-60,40.0,-83.0,BLE\n"
            % (n, n, n) for n in range(30)))
    w = window_with(tmp_path, app)

    def settle(check, seconds=8):
        end = time.time() + seconds
        while time.time() < end and not check():
            app.processEvents()
            time.sleep(0.01)
        assert check()

    try:
        w.open_page("Device History")
        page = w.pages["Device History"]
        settle(lambda: page._started and not page._syncing)
        page.show_moment(None, 40.0, -83.0)
        pane = page.moment
        settle(lambda: pane._answer and pane.stay_model.rows)
        pane.devices.selectRow(0)
        for size in SIZES:
            w.resize(*size)
            for _ in range(5):
                app.processEvents()
                time.sleep(0.01)
            for empty in (False, True):
                if empty:
                    pane.clear()
                else:
                    page.show_moment(None, 40.0, -83.0)
                    settle(lambda: pane._answer and pane.stay_model.rows)
                    pane.devices.selectRow(0)
                for _ in range(3):
                    app.processEvents()
                assert page.minimumSizeHint().width() <= page.width(), (size, empty)
                assert not overflow(page), (size, empty, overflow(page)[:5])
                assert pane.devices.height() >= 90, (size, empty)
    finally:
        w.close()
        app.setStyleSheet("")


def test_portrait_stacks_side_by_side_parts(app, tmp_path):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QBoxLayout
    w = window_with(tmp_path, app)
    try:
        w.resize(600, 960)
        app.processEvents()
        assert w.shape == "narrow" and not overflow(w.topbar)
        assert w.pages["Recon"].body.direction() == QBoxLayout.Direction.TopToBottom
        assert w.pages["Aircraft"].split.orientation() == Qt.Orientation.Vertical
        assert w.pages["Foxhunt"].root.direction() == QBoxLayout.Direction.BottomToTop
        assert w.pages["Wardrive"].counters.columns == 4
        w.resize(960, 600)
        app.processEvents()
        assert w.shape == "wide" and w.topbar.height() == 58
        assert w.pages["Recon"].body.direction() == QBoxLayout.Direction.LeftToRight
        assert w.pages["Aircraft"].split.orientation() == Qt.Orientation.Horizontal
        assert w.pages["Wardrive"].counters.columns == 7          # every counter in one row on the 8" laptop
    finally:
        w.close()


def test_reflow_rows_are_even(app):
    box = Reflow(min_width=100, spacing=8)
    for _ in range(6):
        box.add(QWidget())
    assert box.fits(1000) == 6
    assert box.fits(600) == 3            # 5 would fit, but 3 + 3 beats 5 + 1
    assert box.fits(300) == 2
    assert box.fits(50) == 1


def test_the_choice_is_kept_between_runs(tmp_path):
    from qmdesk.prefs import Prefs
    path = tmp_path / "desktop.json"
    Prefs(path).set("rotation", "270")
    assert Prefs(path)["rotation"] == "270"
    assert Prefs(tmp_path / "new.json")["rotation"] == "system"


@pytest.mark.linux_fonts
def test_card_names_shrink_together_before_they_are_cut(app):
    from qmdesk.widgets import StatCard
    row = Reflow(min_width=100)
    cards = [StatCard(name) for name in ("Flagged now", "Strong signatures", "Bluetooth around", "Watching for")]
    for card in cards:
        row.add(card)
    row.resize(560, 120)
    row.show()
    app.processEvents()
    sizes = {card.title.font().pointSizeF() for card in cards}
    assert len(sizes) == 1 and sizes.pop() < 8.0           # one smaller size for the whole row
    assert all(card.title.toolTip() == "" for card in cards)   # nothing ends in …
    row.resize(1400, 120)
    app.processEvents()
    assert {card.title.font().pointSizeF() for card in cards} == {8.0}   # back to full size when there is room
    row.close()


@pytest.mark.linux_fonts
def test_log_analyzer_fits_every_shape(app, tmp_path):
    """The Logs page with a drive open: every section and view, at every size, nothing cut off."""
    from qmdesk import theme
    from qmdesk.window import MainWindow
    from test_logs import write_drive
    app.setStyleSheet(theme.STYLE)
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path / "data", demo=True)
    write_drive(ctl.root)
    w = MainWindow(ctl, splash=False)
    w.resize(960, 600)
    w.show()
    try:
        w.open_page("Logs")
        page = w.pages["Logs"]
        page.refresh()
        page.table.selectRow(next(i for i, f in enumerate(page._paths) if f["kind"] == "Wi-Fi + BT"))
        page.open_logs()
        an = page.analyzer
        an.open(an.paths, wait=True)
        for size in SIZES:
            w.resize(*size)
            for _ in range(5):
                app.processEvents()
                time.sleep(0.01)
            for key in an.buttons:
                an.open_section(key)
                for view in (("list", "both", "map") if key != "overview" else ("both",)):
                    if key != "overview":
                        an.set_view(view)
                    for _ in range(3):
                        app.processEvents()
                    assert page.minimumSizeHint().width() <= page.width(), (key, view, size)
                    bad = overflow(page)
                    assert not bad, (key, view, size, bad[:5])
                    assert not an.table.isVisible() or an.table.horizontalScrollBar().maximum() == 0, (key, size)
    finally:
        w.close()
        app.setStyleSheet("")


def test_rotation_child_does_not_keep_its_closed_parent_alive():
    """A child process contains a native Qt failure if parent ownership regresses."""
    from pathlib import Path
    import subprocess
    from textwrap import dedent

    script = dedent("""
        import weakref
        from PySide6.QtCore import QCoreApplication, QEvent
        from PySide6.QtWidgets import QApplication, QMainWindow
        from qmdesk.rotation import Rotation

        app = QApplication([])

        def close_window():
            window = QMainWindow()
            window.show()
            rotation = Rotation(window, {})
            rotation.deleteLater()
            window.close()
            return weakref.ref(window)

        for _ in range(5):
            reference = close_window()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            app.processEvents()
            assert reference() is None
    """)
    result = subprocess.run([sys.executable, "-X", "faulthandler", "-c", script],
                            cwd=Path(__file__).resolve().parents[1],
                            env=dict(os.environ, QT_QPA_PLATFORM="offscreen"),
                            capture_output=True, text=True, errors="replace", timeout=30)
    assert result.returncode == 0, result.stderr


def test_a_turned_screen_never_reaches_a_deleted_window(app, tmp_path, monkeypatch):
    """The screens outlive every window. Each window's Rotation used to hang a lambda on screen.geometryChanged that
    was never let go: once that window was deleted, a turn of the screen still ran it and reached the deleted
    window (an access violation inside Qt on Windows). Now the connection goes with the window."""
    from PySide6.QtCore import QCoreApplication, QEvent
    w = window_with(tmp_path, app)
    rot = w.rotation
    fitted = []
    rot.fit_window = lambda: fitted.append(True)
    screen = app.primaryScreen()
    screen.geometryChanged.emit(screen.geometry())
    assert rot.fit_timer.isActive()
    rot.fit_timer.stop()
    w.ctl.close()
    w.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    errors = []
    monkeypatch.setattr(sys, "excepthook", lambda *exc: errors.append(exc[1]))
    calls = []
    sentinel = window_with(tmp_path / "next", app)       # a live window still hears the screen
    sentinel.rotation.fit_window = lambda: calls.append(True)
    try:
        screen.geometryChanged.emit(screen.geometry())
        end = time.time() + 0.6
        while time.time() < end:
            app.processEvents()
            time.sleep(0.01)
        assert calls == [True] and fitted == [] and errors == []
    finally:
        sentinel.close()
        sentinel.ctl.close()


@pytest.mark.linux_fonts
def test_side_bar_names_every_page_in_every_shape(app, tmp_path):
    """Kal (0.2.56): the folded side bar was icons only, and small. Every button names its page in every shape,
    the whole name fits, and the icons are bigger than the names."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QFontMetrics
    from qmdesk import theme
    from qmdesk.window import NavButton, SIDE_ROW, SIDE_STACK, SIDE_WIDE
    app.setStyleSheet(theme.STYLE)
    w = window_with(tmp_path, app)
    try:
        w._update_found("9.9.9")
        w.navs["Recon"].set_badge(theme.AMBER)          # the running dot takes room from the name
        for size in SIZES:
            w.resize(*size)
            for _ in range(5):
                app.processEvents()
            mode = w._side_mode
            want = "stack" if size[1] > size[0] else ("wide" if size[0] >= 1100 else "row")
            assert mode == want, (size, mode)
            low, high = {"wide": (SIDE_WIDE, SIDE_WIDE), "row": SIDE_ROW, "stack": SIDE_STACK}[mode]
            assert low <= w.side.width() <= high
            for b in list(w.navs.values()) + [w.b_window, w.b_update, w.b_quit]:
                name = b.shown_name()
                assert name and b.name in b.text(), (size, b.text())
                icon_font, name_font = NavButton.fonts(mode)
                assert icon_font.pointSizeF() > name_font.pointSizeF() >= 8
                room = b.name_rect().width()
                fm = QFontMetrics(name_font)
                assert fm.horizontalAdvance(name) <= room, (size, mode, name, room)
                # As it is drawn: whole, never "Full scre…"
                assert fm.elidedText(name, Qt.TextElideMode.ElideRight, int(room)) == name, (size, mode, name)
                assert b.width() <= w.side.width()
            assert w.b_update.shown_name() == ("Update to 9.9.9" if mode == "wide" else "Update")
            assert w.navs["Device History"].shown_name() == ("Device History" if mode == "wide" else "History")
            assert w.navs["Device History"].toolTip() == "Device History"
            # The page's name is in its tool tip too, in every mode.
            assert w.navs["Wardrive"].toolTip() == "Wardrive"
        # Compact chosen on a big screen: names still there.
        w.ctl.prefs["sidebar"] = "narrow"
        w.resize(1280, 800)
        for _ in range(5):
            app.processEvents()
        w._fit_sidebar()
        assert w._side_mode == "row" and w.navs["Settings"].shown_name() == "Settings"
    finally:
        w.close()
        app.setStyleSheet("")


@pytest.mark.linux_fonts
def test_side_bar_edge_drags_between_icons_and_names(app, tmp_path):
    """Kal (0.2.56): drag the side bar's edge in for icons only and out for the names, and it is kept."""
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from qmdesk import theme
    from qmdesk.window import SIDE_ICONS, SIDE_WIDE
    app.setStyleSheet(theme.STYLE)
    w = window_with(tmp_path, app)
    try:
        for _ in range(5):
            app.processEvents()
        grip = w.side_grip
        assert w._side_mode == "row" and grip.isVisible()
        assert grip.geometry().right() == w.side.width() - 1          # on the edge, whatever the bar's width

        def drag(dx):
            start = QPoint(grip.width() // 2, grip.height() // 2)
            QTest.mousePress(grip, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
            # In steps, as a finger moves: the bar snaps as it goes, under the finger.
            origin = grip.mapToGlobal(start)
            # (The finger stays where it is on the screen while the edge snaps under it: each step is placed from
            # where the drag began, not from where the edge is now.)
            for step in range(1, 5):
                QTest.mouseMove(grip, grip.mapFromGlobal(origin + QPoint(dx * step // 4, 0)))
                app.processEvents()
            QTest.mouseRelease(grip, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                               grip.mapFromGlobal(origin + QPoint(dx, 0)))
            app.processEvents()

        drag(-60)
        assert w._side_mode == "icons" and w.side.width() == SIDE_ICONS and w.ctl.prefs["sidebar"] == "icons"
        assert w.navs["Wardrive"].shown_name() == "" and w.navs["Wardrive"].toolTip() == "Wardrive"
        assert w.pages["Settings"].side_box.currentData() == "icons"
        # Icons only fits every shape: no scrolling at 960 x 600, the old icon bar's way.
        for size in SIZES:
            w.resize(*size)
            for _ in range(5):
                app.processEvents()
            assert w._side_mode == "icons" and w.side.width() == SIDE_ICONS
            assert not overflow(w.pages["Wardrive"]), size
        w.resize(960, 600)
        for _ in range(5):
            app.processEvents()
        assert not w.nav_area.verticalScrollBar().isVisible()
        grip = w.side_grip
        drag(70)
        assert w._side_mode == "row" and w.ctl.prefs["sidebar"] == "narrow"
        drag(200)
        assert w._side_mode == "wide" and w.side.width() == SIDE_WIDE and w.ctl.prefs["sidebar"] == "wide"
        # A double tap: from names to icons only, and back.
        QTest.mouseDClick(grip, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                          QPoint(grip.width() // 2, 40))
        assert w._side_mode == "icons"
    finally:
        w.close()
        app.setStyleSheet("")


def test_names_too_big_for_any_side_bar_fall_back_to_icons(app, tmp_path, monkeypatch):
    """A font far bigger than the bar was made for (a high-DPI screen with no Inter, as on Windows): rather than cut
    the names, the bar shows icons only, each named in its tool tip, and the pages keep their room."""
    from qmdesk.window import NavButton, SIDE_ICONS
    monkeypatch.setattr(NavButton, "FONTS", {mode: (icon, 30.0) for mode, (icon, _n) in NavButton.FONTS.items()})
    monkeypatch.setattr(NavButton, "NAME_SIZE", {})
    w = window_with(tmp_path, app)
    try:
        for size in ((960, 600), (600, 960), (1280, 800)):
            w.resize(*size)
            for _ in range(5):
                app.processEvents()
            assert w._side_mode == "icons" and w.side.width() == SIDE_ICONS, size
            assert w.navs["Wardrive"].toolTip() == "Wardrive"
        assert set(w.side_grip.widths()) == {"icons"}
    finally:
        w.close()
