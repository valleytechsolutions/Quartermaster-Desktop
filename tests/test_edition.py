"""The handheld edition (edition.py): found on a HackberryPi CM5 or a uConsole, every page still there and fitting
their screens, and nothing changed anywhere else."""

import importlib
import os
import subprocess
import sys
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from quartermaster import config
from qmdesk import edition
from qmdesk.core import Controller

HERE = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def desktop_after():
    """Every test leaves the app as a laptop has it."""
    yield
    edition.apply(False)
    edition._state.update(device="", tuned=False, applied=False)


def model_file(tmp_path, text):
    path = tmp_path / ("model-%d" % abs(hash(text)))
    path.write_bytes(text.encode() + b"\x00")
    return path


def found(tmp_path, screen, model=None, env=None, marked=None):
    device_file = tmp_path / "device"
    if marked is not None:
        device_file.write_text(marked + "\n")
    elif device_file.exists():
        device_file.unlink()
    return edition.device(screen, model_path=model_file(tmp_path, model) if model else tmp_path / "no-model",
                          device_file=device_file, env=env or {})


# Nothing changes on a laptop

def test_the_desktop_values_are_the_ones_in_the_code():
    """The table's desktop column is what every module holds when nothing is applied: a laptop runs on exactly
    the values it had before the handheld edition existed."""
    for module, name, desktop, handheld in edition.TUNING:
        mod = importlib.import_module(module)
        assert getattr(mod, name) == desktop, (module, name)
        assert handheld != desktop


def test_a_fresh_process_on_a_laptop_changes_nothing():
    """The way the app starts, in a new Python: a laptop (no board model, a laptop screen) gets no tuning and keeps
    the garbage collector as Python sets it."""
    code = """
import gc, importlib, os, sys
sys.path.insert(0, %r)
import qmdesk
from qmdesk import edition
before = gc.get_threshold()
assert edition.start(None, (1920, 1080), model_path='/nonexistent', device_file='/nonexistent', env={}) is False
assert gc.get_threshold() == before
for module, name, desktop, _ in edition.TUNING:
    assert getattr(importlib.import_module(module), name) == desktop
assert edition.name() == '' and not edition.tuned()
print('same')
""" % str(HERE)
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    env.pop("QMDESK_DEVICE", None)
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=120)
    assert out.stdout.strip().endswith("same"), out.stderr


def test_laptops_and_other_boards_are_not_handhelds(tmp_path):
    assert found(tmp_path, (1920, 1080)) == ""
    assert found(tmp_path, (1280, 800)) == ""
    assert found(tmp_path, (1280, 800), "ClockworkPi DevTerm") == ""
    assert found(tmp_path, (1280, 720)) == ""                 # a 720p laptop screen, no Compute Module
    assert found(tmp_path, (720, 720)) == ""                  # a square monitor on a laptop
    assert found(tmp_path, (1280, 720), "Raspberry Pi 5 Model B Rev 1.0") == ""     # a Pi 5 on a 720p screen
    assert found(tmp_path, (1920, 1080), "Raspberry Pi Compute Module 5 Rev 1.0") == ""   # a CM5 on a monitor
    assert found(tmp_path, (720, 720), "Raspberry Pi Compute Module 4 Rev 1.0") == ""     # no HackberryPi has a CM4
    assert found(tmp_path, None, "Raspberry Pi Compute Module 5 Rev 1.0") == ""     # screen not known yet


# Found on the two handhelds

def test_found_by_board_and_screen(tmp_path):
    cm5, cm4 = "Raspberry Pi Compute Module 5 Rev 1.0", "Raspberry Pi Compute Module 4 Rev 1.0"
    assert found(tmp_path, (720, 720), cm5) == edition.HACKBERRY
    assert found(tmp_path, (1280, 720), cm4) == edition.UCONSOLE
    assert found(tmp_path, (1280, 720), cm5) == edition.UCONSOLE
    assert found(tmp_path, (720, 1280), cm4) == edition.UCONSOLE      # the panel before it is turned
    assert found(tmp_path, None, "ClockworkPi uConsole CM4") == edition.UCONSOLE


def test_the_installers_mark_and_the_environment_win(tmp_path):
    assert found(tmp_path, (1920, 1080), marked="uconsole") == edition.UCONSOLE
    assert found(tmp_path, (1920, 1080), marked="hackberry") == edition.HACKBERRY
    assert found(tmp_path, (1920, 1080), marked="something-else") == ""
    cm5 = "Raspberry Pi Compute Module 5 Rev 1.0"
    assert found(tmp_path, (720, 720), cm5, env={"QMDESK_DEVICE": "none"}) == ""
    assert found(tmp_path, (1920, 1080), env={"QMDESK_DEVICE": "uconsole"}) == edition.UCONSOLE
    assert found(tmp_path, (720, 720), marked="uconsole", env={"QMDESK_DEVICE": "hackberry"}) == edition.HACKBERRY


def test_the_hackberry_battery_gauge_still_follows_its_own_rules(tmp_path):
    """QMDESK_DEVICE=uconsole must not make the app read a HackberryPi's fuel gauge."""
    from qmdesk import hackberry
    assert not hackberry.detect((1280, 720), env={"QMDESK_DEVICE": "uconsole"})
    marker = tmp_path / "device"
    marker.write_text("uconsole")
    assert not hackberry.detect((720, 720), model_file(tmp_path, "Compute Module 5"), marker, env={})
    assert hackberry.detect((720, 720), env={"QMDESK_DEVICE": "hackberry"})


def test_settings_choice_turns_it_on_or_off():
    for device in (edition.HACKBERRY, edition.UCONSOLE):
        assert edition.wanted(device, "auto") and edition.wanted(device, "on") and not edition.wanted(device, "off")
    assert not edition.wanted("", "auto") and not edition.wanted("", "off")
    assert edition.wanted("", "on")             # any small computer can ask for it


def test_apply_sets_every_value_and_off_puts_them_back():
    changed = edition.apply(True)
    assert len(changed) == len(edition.TUNING)
    for module, name, _, handheld in edition.TUNING:
        assert getattr(importlib.import_module(module), name) == handheld
    edition.apply(False)
    for module, name, desktop, _ in edition.TUNING:
        assert getattr(importlib.import_module(module), name) == desktop


def test_start_reads_the_settings_choice(tmp_path):
    marked = tmp_path / "device"
    marked.write_text("uconsole\n")
    kw = dict(model_path=tmp_path / "none", device_file=marked, env={})
    assert edition.start({"handheld": "off"}, (1280, 720), **kw) is False
    assert edition.name() == "ClockworkPi uConsole" and "Off" in edition.describe()
    assert edition.start({"handheld": "auto"}, (1280, 720), **kw) is True
    assert edition.tuned() and "uConsole" in edition.describe()
    import qmdesk.tilemap as tilemap
    assert tilemap.FRAME_MS == 50


# Every page, on their screens, in the handheld edition

def tuned_window(app, tmp_path, size):
    from qmdesk.window import MainWindow
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    w = MainWindow(ctl, splash=False)
    w.resize(*size)
    w.show()
    for _ in range(5):
        app.processEvents()
    return w


def test_timers_take_the_handheld_pace_and_every_page_is_there(app, tmp_path):
    from qmdesk.window import NAV
    edition.apply(True)
    w = tuned_window(app, tmp_path, (1280, 720))
    try:
        assert w.pages["Wardrive"].map._frames.interval() == 50
        assert w.pages["Recon"].radar.timer.interval() == 50
        assert [name for name, *_ in NAV] == list(dict.keys(w.pages))     # no page left out
        for name, *_ in NAV:
            w.open_page(name)
            w.refresh()
            app.processEvents()
    finally:
        w.close()
    edition.apply(False)
    w = tuned_window(app, tmp_path / "laptop", (1280, 800))
    try:
        assert w.pages["Wardrive"].map._frames.interval() == 33      # a laptop's, as before
        assert w.pages["Recon"].radar.timer.interval() == 33
    finally:
        w.close()


@pytest.mark.linux_fonts
def test_every_page_fits_the_handheld_screens(app, tmp_path, monkeypatch):
    """The same checks as tests/test_rotation.py, on the uConsole's 1280 x 720 (and less, under a panel) and the
    HackberryPi's 720 x 720, with the handheld tuning on."""
    import test_rotation
    monkeypatch.setattr(test_rotation, "SIZES", ((1280, 720), (1280, 690), (720, 720), (720, 684), (1280, 720)))
    edition.apply(True)
    test_rotation.test_every_page_fits_every_shape(app, tmp_path / "pages")
    test_rotation.test_log_analyzer_fits_every_shape(app, tmp_path / "logs")
    test_rotation.test_side_bar_names_every_page_in_every_shape(app, tmp_path / "side")


def test_settings_has_handheld_mode(app, tmp_path):
    w = tuned_window(app, tmp_path, (1280, 720))
    try:
        page = w.pages["Settings"]
        box = page.handheld_box
        assert [box.itemData(i) for i in range(box.count())] == ["auto", "on", "off"]
        assert box.currentData() == "auto"
        box.setCurrentIndex(box.findData("on"))
        page._handheld(box.currentIndex())
        assert w.ctl.prefs.get("handheld") == "on"
        assert not page.b_handheld.isHidden() and "on" in page.handheld_state.text()
        box.setCurrentIndex(box.findData("auto"))
        page._handheld(box.currentIndex())
        assert page.b_handheld.isHidden()
    finally:
        w.close()


def test_about_names_the_handheld(tmp_path):
    from qmdesk.pages import system_text
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    assert "Handheld mode" not in system_text(ctl, plain=True)
    marked = tmp_path / "device"
    marked.write_text("uconsole\n")
    edition.start(None, (1280, 720), model_path=tmp_path / "none", device_file=marked, env={})
    text = system_text(ctl, plain=True)
    assert "Device ClockworkPi uConsole" in text and "Handheld mode on" in text


@pytest.mark.parametrize("size,model", [((720, 720), "Compute Module 5"), ((1280, 720), "Compute Module 4")])
def test_handheld_mode_survives_restart(tmp_path, size, model):
    from qmdesk.prefs import Prefs
    from qmdesk import tilemap
    path = tmp_path / "desktop.json"
    kw = dict(model_path=model_file(tmp_path, model), device_file=tmp_path / "missing", env={})
    for choice, enabled in (("off", False), ("on", True), ("auto", True), ("off", False)):
        assert Prefs(path).set("handheld", choice)
        reopened = Prefs(path)
        assert reopened["handheld"] == choice
        assert edition.start(reopened, size, **kw) is enabled
        assert tilemap.FRAME_MS == (50 if enabled else 33)


def test_automatic_uses_the_screen_detected_at_start(app, tmp_path):
    assert edition.start(None, (720, 720), model_path=model_file(tmp_path, "Compute Module 5"),
                         device_file=tmp_path / "missing", env={})
    w = tuned_window(app, tmp_path, (720, 720))
    try:
        page = w.pages["Settings"]
        box = page.handheld_box
        for choice, restart in (("off", True), ("auto", False)):
            box.setCurrentIndex(box.findData(choice))
            page._handheld(box.currentIndex())
            assert page.b_handheld.isHidden() is not restart
        w.ctl.prefs.path = tmp_path   # cannot replace a directory with the settings file
        box.setCurrentIndex(box.findData("off"))
        page._handheld(box.currentIndex())
        assert box.currentData() == w.ctl.prefs["handheld"] == "auto"
        assert "Could not save" in page.handheld_state.text() and page.b_handheld.isHidden()
    finally:
        w.close()


def test_tile_bursts_share_one_redraw_and_ignore_hidden_maps(app, tmp_path):
    from qmdesk import tilemap
    edition.apply(True)
    m = tilemap.TileMap(cache=tmp_path, online=False)
    try:
        timer = m._tile_timer
        assert timer.isSingleShot() and timer.interval() == 50
        tilemap.renderer().ready.emit()
        assert not timer.isActive()
        m.show()
        app.processEvents()
        tilemap.renderer().ready.emit()
        assert timer.isActive()
        first = timer.timerId()
        for _ in range(20):
            tilemap.renderer().ready.emit()
        assert timer.timerId() == first
        m.repaint()   # a pan painted the whole viewport already
        assert not timer.isActive()
        assert not m._frames.isActive()
    finally:
        m.close()


def test_decoded_image_cache_counts_pixels_and_reuses_recent_tiles():
    from PySide6.QtGui import QImage
    from qmdesk.tilecache import TileCache
    small = QImage(16, 16, QImage.Format.Format_ARGB32)
    large = QImage(32, 32, QImage.Format.Format_ARGB32)
    cache = TileCache(8, small.sizeInBytes() * 5)
    for key in range(4):
        cache.keep(key, small)
    assert cache.get(1) is small
    cache.keep(4, large)
    assert list(cache.images) == [1, 4] and cache.used == cache.max_bytes
    cache.keep(4, small)
    assert cache.used == 2 * small.sizeInBytes()
    cache.clear()
    assert cache.used == 0 and cache.get(1) is None
    desktop = TileCache(2)
    for key in range(3):
        desktop.keep(key, large)
    assert list(desktop.images) == [1, 2]


def test_uconsole_installer():
    if os.name != "nt":
        subprocess.run(["bash", "-n", str(HERE / "uconsole.sh")], check=True)
    text = (HERE / "uconsole.sh").read_text()
    assert 'bash "$src/install.sh"' in text
    assert "sudo " not in text.split("bash \"$src/install.sh\"")[1].replace("sudo systemctl enable --now bluetooth", "")
    assert "config.txt" not in text          # never touches how the computer boots


@pytest.mark.linux_only
@pytest.mark.parametrize("device", ("hackberry", "uconsole"))
def test_installer_marks_only_after_success(tmp_path, device):
    # Run both wrappers in a disposable home. Stand in for the shared installer and all system changes.
    script = tmp_path / (device + ".sh")
    script.write_bytes((HERE / script.name).read_bytes().replace(b"\r\n", b"\n"))
    (tmp_path / "qmdesk").mkdir()
    (tmp_path / "install.sh").write_bytes(b'exit "$RESULT"\n')
    marker = tmp_path / "quartermaster-desktop" / "device"
    marker.parent.mkdir()
    marker.write_text("existing\n")
    env = dict(os.environ, HOME=str(tmp_path), XDG_CONFIG_HOME=str(tmp_path), QMDESK_AUTOSTART="0")
    harness = """
id() { echo 1000; }
uname() { echo aarch64; }
getconf() { echo "$BITS"; }
apt-get() { return 1; }
sudo() { return 0; }
systemctl() { return 0; }
git() { return 1; }
source "./$1"
"""
    for bits, result, success in [("32", "0", False), ("64", "1", False), ("64", "0", True)]:
        run = subprocess.run(["bash", "-c", harness, "test", script.name], cwd=tmp_path,
                             env=dict(env, RESULT=result, BITS=bits),
                             capture_output=True, text=True, timeout=15)
        assert (run.returncode == 0) is success, run.stdout + run.stderr
        assert marker.read_text().strip() == (device if success else "existing")
