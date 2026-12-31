"""Historical names are display hints, never observed evidence or exported SSIDs."""
import os

import pytest

from quartermaster import config, engine
from quartermaster.recon_engine import Recon
from quartermaster.wifi_names import NameHistory
from qmdesk.core import device_row


AP = "02:00:00:00:00:01"
FIX = {"valid": True, "latitude": 35.0, "longitude": -110.0, "accuracy": 5.0}


class GPS:
    def snapshot(self):
        return dict(FIX)


def network(name=""):
    return {"bssid": AP, "ssid": name, "security": "WPA2", "capabilities": "[WPA2][ESS]",
            "channel": 1, "frequency": 2412, "band": "2.4", "rssi": -50}


def test_wardrive_history_is_display_only_and_never_exported(tmp_path):
    history = NameHistory(tmp_path, clock=lambda: 1000)
    history.observe(AP, "Earlier fixture", 1000)
    cfg = config.load(os.devnull)
    cfg["log_rows"] = "track"
    drive = engine.Wardrive(cfg, GPS(), root=tmp_path, adapters=[], wifi_names=history)
    written = []
    drive._log = lambda kind, row, *args, **kwargs: written.append(row)
    drive._wifi_seen(network(), 1001, FIX, -100)
    device = drive.tracker.find("WIFI", AP)
    row = device_row(device, 1001)
    assert row["name"] == "" and row["previous_name"] == "Earlier fixture"
    assert written and written[0]["name"] == ""
    assert "previous_name" not in written[0]
    drive._wifi_seen(network("Actual fixture"), 1002, FIX, -100)
    assert device_row(device, 1002)["previous_name"] == ""
    assert history.lookup(AP, 1002) == "Actual fixture"


def test_ignored_and_filtered_wifi_does_not_populate_history(tmp_path):
    history = NameHistory(tmp_path, clock=lambda: 1000)
    cfg = config.load(os.devnull)
    cfg["ignore"] = [AP]
    drive = engine.Wardrive(cfg, GPS(), root=tmp_path, adapters=[], wifi_names=history)
    drive._wifi_seen(network("Ignored fixture"), 1000, None, -100)
    assert history.lookup(AP, 1000) == ""
    cfg["ignore"] = []
    drive = engine.Wardrive(cfg, GPS(), root=tmp_path, adapters=[], wifi_names=history)
    drive._wifi_seen(network("Filtered fixture"), 1000, None, -20)
    assert history.lookup(AP, 1000) == ""


def test_recon_historical_name_does_not_create_a_detection(tmp_path):
    history = NameHistory(tmp_path, clock=lambda: 1000)
    history.observe(AP, "Flock-123456", 1000)
    cfg = config.load(os.devnull)
    scan = Recon(cfg, GPS(), root=tmp_path, adapters=[], wifi_names=history)
    scan.observe("wifi", network(), now=1001)
    device = scan.devices[("wifi", AP)]
    assert device["name"] == ""
    assert device["previous_name"] == "Flock-123456"
    assert device["category"] is None and not scan.alerts
    assert not (tmp_path / "wifi-names.json").exists()


def test_ignored_bssid_case_is_normalized_before_remembering(tmp_path):
    history = NameHistory(tmp_path, clock=lambda: 1000)
    cfg = config.load(os.devnull)
    cfg["ignore"] = ["02:AB:00:00:00:01"]
    drive = engine.Wardrive(cfg, GPS(), root=tmp_path, adapters=[], wifi_names=history)
    drive._wifi_seen(dict(network("Ignored fixture"), bssid="02:ab:00:00:00:01"), 1000, None, -100)
    assert history.lookup("02:AB:00:00:00:01", 1000) == ""
    assert drive.tracker.find("WIFI", "02:AB:00:00:00:01").ignored


def test_names_and_audio_close_even_if_another_shutdown_step_fails(monkeypatch):
    from types import SimpleNamespace
    from qmdesk.core import Controller
    controller = object.__new__(Controller)
    closed = []
    controller.player = SimpleNamespace(stop=lambda: closed.append("audio"))
    controller.wifi_names = SimpleNamespace(close=lambda: closed.append("names"))

    def fail():
        raise RuntimeError("shutdown fixture")

    monkeypatch.setattr(controller, "_close", fail)
    with pytest.raises(RuntimeError, match="shutdown fixture"):
        controller.close()
    assert closed == ["audio", "names"]


def test_remembered_names_are_labeled_in_both_live_views():
    from qmdesk.reconpage import display_name
    from qmdesk.wardrive import LiveModel
    row = {"name": "", "previous_name": "Earlier fixture", "address": AP, "mac": AP, "kind": "WIFI"}
    assert display_name(row) == "Earlier fixture (remembered)"
    model = LiveModel()
    assert model._text(row, model.COLUMNS.index("Name")) == "Earlier fixture (remembered)"
