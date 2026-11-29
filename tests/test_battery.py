"""The battery chip: read from the kernel's power supply folder, hidden when there is no battery."""

import os
import time

import pytest

from quartermaster import config

from qmdesk import battery


def supply(root, name, **files):
    folder = root / name
    folder.mkdir(parents=True)
    for key, value in files.items():
        (folder / key).write_text("%s\n" % value)
    return folder


def test_no_battery_on_a_cyberdeck(tmp_path):
    assert battery.read(tmp_path / "missing") is None
    supply(tmp_path, "AC", type="Mains", online=1)
    assert battery.read(tmp_path) is None
    # A wireless mouse's battery is not the laptop's.
    supply(tmp_path, "hidpp_battery_0", type="Battery", scope="Device", capacity=40, status="Discharging")
    assert battery.read(tmp_path) is None


def test_energy_and_time_left(tmp_path):
    supply(tmp_path, "BAT0", type="Battery", status="Discharging", capacity=61,
           energy_now=24_000_000, energy_full=40_000_000, power_now=8_000_000)
    b = battery.read(tmp_path)
    assert b == {"percent": 60, "state": "discharging", "minutes": 180}
    text, color, tip = battery.describe(b)
    assert text == "60%" and color == "" and tip == "Battery 60%, about 3 h 00 min left"


def test_charge_counting_battery_and_charging(tmp_path):
    supply(tmp_path, "BAT1", type="Battery", status="Charging",
           charge_now=3_000_000, charge_full=4_000_000, current_now=2_000_000)
    b = battery.read(tmp_path)
    assert b == {"percent": 75, "state": "charging", "minutes": 30}
    assert battery.describe(b) == ("⚡ 75%", "ok", "Battery 75%, charging, 30 min to full")


def test_capacity_only_and_two_batteries(tmp_path):
    supply(tmp_path, "BAT0", type="Battery", status="Discharging", capacity=50)
    supply(tmp_path, "BAT1", type="Battery", status="Unknown", capacity=30)
    b = battery.read(tmp_path)
    assert b["percent"] == 40 and b["state"] == "discharging" and b["minutes"] is None


def test_not_charging_on_the_charger(tmp_path):
    supply(tmp_path, "AC", type="Mains", online=1)
    supply(tmp_path, "BAT0", type="Battery", status="Not charging", capacity=80)
    assert battery.read(tmp_path)["state"] == "plugged"


def test_colours_and_warnings():
    low = {"percent": 18, "state": "discharging", "minutes": 25}
    assert battery.describe(low)[1] == "warn"
    assert battery.describe({"percent": 8, "state": "discharging", "minutes": None})[1] == "bad"
    assert battery.warning(None, low) is None           # the first reading never warns
    assert battery.warning(21, low).startswith("Battery at 18% (about 25 min left)")
    assert battery.warning(18, low) is None             # once per threshold
    assert battery.warning(25, dict(low, state="charging")) is None
    assert "4%" in battery.warning(6, {"percent": 4, "state": "discharging", "minutes": 6})


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_chip_in_the_top_bar(app, tmp_path):
    from qmdesk import theme
    from qmdesk.core import Controller
    from qmdesk.window import MainWindow
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path / "home", demo=True)
    window = MainWindow(ctl, splash=False)
    window.setStyleSheet(theme.STYLE)
    window.battery_root = tmp_path / "none"
    window.show()
    window.resize(960, 600)
    window.refresh_battery(force=True)
    assert window.chip_battery.isHidden()

    power = tmp_path / "power"
    bat = supply(power, "BAT0", type="Battery", status="Discharging", capacity=22)
    window.battery_root = power
    window.refresh_battery(force=True)
    app.processEvents()
    assert window.chip_battery.isVisible() and window.chip_battery.text() == "22%"
    (bat / "capacity").write_text("19\n")
    window.refresh_battery(force=True)
    assert window.chip_battery.objectName() == "chipWarn"
    assert window.toast_label.isVisible() and "19%" in window.toast_label.text()
    # The whole bar fits the 8-inch screen with the battery shown.
    for page in ("Wardrive", "Recon", "Stats"):
        window.open_page(page)
        app.processEvents()
        time.sleep(0.05)
        app.processEvents()
        clock = window.chip_clock
        assert clock.mapTo(window, clock.rect().topRight()).x() < window.width()
        assert window.title.width() >= window.title.minimumSizeHint().width() or window.title.text() == ""
    window.close()
    ctl.close()
