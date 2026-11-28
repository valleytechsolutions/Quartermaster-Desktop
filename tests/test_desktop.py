"""The desktop app drives the real Quartermaster engine through a made-up drive."""

import os
import time

import pytest
from PySide6.QtWidgets import QApplication

from quartermaster import config, wigle

from qmdesk import enginefit
from qmdesk.core import Controller, DemoGps, distance_m
from qmdesk.tilemap import latlon, world_px


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def run(app, seconds, window=None):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.02)
        if window is not None:
            window.ctl.tick()


def test_projection_round_trip():
    for zoom in (3, 12, 18):
        x, y = world_px(39.96, -82.99, zoom)
        lat, lon = latlon(x, y, zoom)
        assert abs(lat - 39.96) < 1e-6 and abs(lon + 82.99) < 1e-6


def test_demo_gps_moves_along_its_streets():
    now = [0.0]
    gps = DemoGps(clock=lambda: now[0])
    first = gps.snapshot()
    now[0] = 30.0
    later = gps.snapshot()
    assert first["valid"] and later["valid"]
    assert 200 < distance_m((first["latitude"], first["longitude"]), (later["latitude"], later["longitude"])) < 400


def test_log_header_names_the_desktop_app():
    enginefit.apply()
    header = wigle.pre_header("Parrot 6.2", display_profile="desktop")
    assert header[0] == "WigleWifi-1.6"
    assert header[1].startswith("appRelease=Quartermaster Desktop ")
    assert wigle.pre_header(display_profile="cardputer")[2] == "model=CardputerZero"


def test_wardrive_logs_a_wigle_file_and_builds_the_map(app, tmp_path):
    from qmdesk.window import MainWindow
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    ctl.gps.speed = 40.0
    window = MainWindow(ctl, splash=False)
    window.resize(1280, 800)
    window.show()
    window.pages["Wardrive"].toggle()
    assert ctl.wardriving
    run(app, 8, window)
    window.refresh()
    status = ctl.status()
    assert status["wifi"] > 50 and status["ble"] > 0
    assert len(ctl.route) >= 3 and ctl.heat
    assert window.pages["Wardrive"].model.rowCount() > 0
    for name in ("Recon", "Aircraft", "Logs", "Uploads", "Hardware", "Nodes", "Settings", "About"):
        window.open_page(name)
        window.refresh()
    window.pages["Wardrive"].toggle()
    assert not ctl.wardriving
    logs = list((tmp_path / "logs").glob(wigle.LOG_GLOB))
    assert len(logs) == 1
    lines = logs[0].read_text().splitlines()
    assert lines[0].startswith("WigleWifi-1.6,appRelease=Quartermaster Desktop")
    assert lines[1].startswith("MAC,SSID,AuthMode")
    assert len(lines) > 50
    ctl.close()


def test_settings_follow_the_engine_list_and_lock_while_driving(app, tmp_path):
    from qmdesk.settingspage import LOCKED_WHILE_SCANNING, SettingsPage
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    page = SettingsPage(ctl)
    page.refresh()
    shown = set(page.combos) | set(page.values)
    every = {key for _, entries in config.SECTIONS for key, _, _, _ in entries}
    assert shown == every - {"lora", "gps_power"}
    combo = page.combos["drive_alert_volume"]
    combo.setCurrentIndex(combo.values.index("high"))
    assert ctl.cfg["drive_alert_volume"] == "high"
    hub = page.combos["hub_power"]
    hub.setCurrentIndex(1)
    assert ctl.cfg["hub_power"] is True
    ctl.start_wardrive()
    page.refresh()
    assert "wifi_bands" in LOCKED_WHILE_SCANNING and not page.combos["wifi_bands"].isEnabled()
    ctl.close()


def test_recon_finds_flagged_devices(app, tmp_path):
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    ctl.start_recon()
    run(app, 6)
    summary = ctl.recon.summary()
    assert summary["wifi"] > 0
    ctl.close()
