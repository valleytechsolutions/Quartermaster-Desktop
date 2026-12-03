"""The HackberryPi CM5: its square screen, its fuel gauge, how it is recognised, and its installer."""

import os
import subprocess
import time
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from quartermaster import config
from qmdesk import battery, hackberry
from qmdesk.core import Controller
from qmdesk.widgets import is_square, shape_of

HERE = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_a_small_square_screen_is_laid_out_as_portrait():
    # The page area of a 720 x 720 screen, with the folded side bar and one header row taken off.
    assert is_square(658, 662) and shape_of(658, 662) == "narrow"
    assert shape_of(720, 720) == "narrow"
    # Laptops, portrait screens and short screens are as they were.
    assert shape_of(1218, 742) == "wide" and not is_square(1218, 742)
    assert shape_of(898, 542) == "wide" and not is_square(898, 542)
    assert shape_of(738, 422) == "short" and not is_square(738, 422)
    assert shape_of(538, 902) == "narrow" and not is_square(538, 902)
    assert not is_square(1024, 1024)            # a big square monitor keeps its side-by-side pages


def test_recognised_by_its_module_and_screen(tmp_path):
    model = tmp_path / "model"
    model.write_bytes(b"Raspberry Pi Compute Module 5 Rev 1.0\x00")
    none = tmp_path / "none"
    assert hackberry.is_cm5(model)
    assert hackberry.detect((720, 720), model, none, env={})
    assert not hackberry.detect((1920, 1080), model, none, env={})     # a CM5 on a desk monitor
    assert not hackberry.detect(None, model, none, env={})
    pi5 = tmp_path / "pi5"
    pi5.write_text("Raspberry Pi 5 Model B Rev 1.0")
    assert not hackberry.detect((720, 720), pi5, none, env={})
    # The installer's word, and the override either way.
    device = tmp_path / "device"
    device.write_text("hackberry\n")
    assert hackberry.detect((1920, 1080), pi5, device, env={})
    assert not hackberry.detect((720, 720), model, device, env={"QMDESK_DEVICE": "none"})
    assert hackberry.detect(None, pi5, none, env={"QMDESK_DEVICE": "hackberry"})


def gauge(soc_percent, volts, rate_per_hour=None):
    regs = {hackberry.REG_SOC: int(soc_percent * 256), hackberry.REG_VCELL: int(volts / 78.125e-6)}
    if rate_per_hour is not None:
        regs[hackberry.REG_CRATE] = int(round(rate_per_hour / 0.208)) & 0xFFFF

    def word(register):
        if register not in regs:
            raise OSError("no such register")
        return regs[register]
    return word


def test_fuel_gauge():
    b = hackberry.read_gauge(word=gauge(64.5, 3.85, -20))
    assert b["percent"] == 64 or b["percent"] == 65
    assert b["state"] == "discharging" and 180 <= b["minutes"] <= 200          # 64 % at 20 % an hour
    text, color, tip = battery.describe(b)
    assert text.endswith("%") and "left" in tip
    b = hackberry.read_gauge(word=gauge(40, 3.9, 30))
    assert b["state"] == "charging" and b["minutes"] == 120
    assert battery.describe(b)[0].startswith("⚡")
    assert hackberry.read_gauge(word=gauge(100, 4.18, 0))["state"] == "full"
    # A gauge with no rate register still gives the charge, and is taken as on battery so warnings come.
    b = hackberry.read_gauge(word=gauge(15, 3.6))
    assert b["percent"] == 15 and b["state"] == "discharging" and b["minutes"] is None
    # Something on the bus that is not a battery, and no bus at all.
    assert hackberry.read_gauge(word=gauge(50, 0.4)) is None
    assert hackberry.read_gauge(bus=987) is None


def test_the_window_on_a_hackberry(app, tmp_path):
    from qmdesk.window import MainWindow
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    w = MainWindow(ctl, splash=False)
    try:
        assert not w.hackberry          # the demo never reads a real fuel gauge
        w.resize(720, 720)
        w.show()
        ctl.start_wardrive()
        for _ in range(10):
            app.processEvents()
            time.sleep(0.01)
        assert w.shape == "narrow" and w._rail
        assert w.topbar.height() == 58          # one header row: the height goes to the page
        w.open_page("Wardrive")
        for _ in range(5):
            app.processEvents()
        page = w.pages["Wardrive"]
        assert len(page.counters.rows) == 1     # the counters in one slim row
        assert page.map.height() >= 240
        w.open_page("Recon")
        for _ in range(5):
            app.processEvents()
        assert len(w.pages["Recon"].counters.rows) == 1
        assert w.pages["Recon"].radar.height() >= 200

        # Alt+N and Alt+P go round the side bar.
        names = list(w.navs)
        w.open_page(names[-1])
        w.step_page(1)
        assert w.stack.currentWidget() is w.pages[names[0]]
        w.step_page(-1)
        assert w.stack.currentWidget() is w.pages[names[-1]]
        assert all(a <= b for a, b in zip(w.normal_size(), (1280, 800)))
    finally:
        ctl.stop_wardrive()
        w.close()


def test_battery_falls_back_to_the_gauge_only_on_a_hackberry(app, tmp_path, monkeypatch):
    from qmdesk.window import MainWindow
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    w = MainWindow(ctl, splash=False)
    calls = []
    monkeypatch.setattr(hackberry, "read_gauge", lambda: calls.append(1) or
                        {"percent": 55, "state": "discharging", "minutes": 200})
    monkeypatch.setattr(battery, "ROOT", tmp_path / "no-power-supply")
    try:
        w.refresh_battery(force=True)
        assert not calls and not w._battery_shown       # a laptop or a Pi with no battery: nothing read off I2C
        w.hackberry = True
        w.refresh_battery(force=True)
        assert calls and w._battery_shown and "55%" in w.chip_battery.text()
    finally:
        w.close()


def test_installer_scripts_parse():
    if os.name != "nt":
        for script in ("hackberry.sh", "install.sh"):
            subprocess.run(["bash", "-n", str(HERE / script)], check=True)
    text = (HERE / "hackberry.sh").read_text()
    assert "Hackberry app" in text and "install.sh" in text
    assert "QMDESK_BRANCH" in text           # the same branch rule as install.sh
