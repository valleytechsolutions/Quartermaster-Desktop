from types import SimpleNamespace
import time

import pytest
from PySide6.QtWidgets import QApplication, QLabel

from qmdesk.settingspage import SettingsPage, SHARED_USB
from qmdesk.wardrive import WardrivePage


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.mark.parametrize("policy,words", [("shared-idle", "idle"), ("shared-waiting", "handoff")])
def test_shared_idle_is_not_reported_as_a_stalled_radio(app, policy, words):
    line = QLabel()
    ctl = SimpleNamespace(hw=SimpleNamespace(adapters=[]), drive=SimpleNamespace(ble=None))
    page = SimpleNamespace(ctl=ctl, radio_line=line, _sweeps={"wlan1": (20, time.monotonic() - 1000)},
                           _clock=time.monotonic, _nofix_words=lambda _: "", _radio_look=None)
    report = {"adapters": [{"interface": "wlan1", "sweeps": 20, "active_policy": policy,
                            "assigned_channels": 0, "bands": ["2.4"]}],
              "channel_sharing": {"state": "active", "usb_participant_count": 2,
                                  "internal_background_uncontrolled": True}}
    WardrivePage._radio_line(page, report, True)
    assert words in line.toolTip() and "0 assigned channels" in line.toolTip()
    assert "independently" in line.toolTip()
    assert "no sweep has finished" not in line.toolTip()
    assert "USB channels shared" in line.text()
    assert page._sweeps == {}


def test_profile_preserves_monitor_selection_and_adaptive_preference():
    cfg = {"deep_scan_adapter": "wlan3", "adaptive_wardriving": True, "deep_scan": True, "direct_scan": True}
    messages = []
    ctl = SimpleNamespace(wardriving=False, recon_running=False, change=lambda key, value: cfg.update({key: value}))
    page = SimpleNamespace(ctl=ctl, window=lambda: SimpleNamespace(toast=lambda *a: messages.append(a)), refresh=lambda: None)
    SettingsPage._profile(page, SHARED_USB)
    assert not cfg["deep_scan"] and cfg["direct_scan"]
    assert cfg["deep_scan_adapter"] == "wlan3" and cfg["adaptive_wardriving"]
    assert messages[-1][0] == "Every adapter scans now"
    ctl.recon_running = True
    before = dict(cfg)
    SettingsPage._profile(page, {"deep_scan": True})
    assert cfg == before and messages[-1][0] == "Stop scanning first"


def test_shared_channels_are_said_in_one_calm_line():
    shown = {}
    line = SimpleNamespace(**{k: (lambda *a: None) for k in ("hide", "adjustSize", "show", "setStyleSheet")},
                           setText=lambda words: shown.update(text=words), setToolTip=lambda words: shown.update(tip=words))
    ctl = SimpleNamespace(hw=SimpleNamespace(adapters=[{"interface": "wlan1", "six_off": True}]), drive=None,
                          cfg={"country_set": True})
    page = SimpleNamespace(ctl=ctl, radio_line=line, _sweeps={}, _clock=time.monotonic, _nofix_words=lambda _: "",
                           _radio_look=None)
    bands = {"2.4": {"channels": 2, "every": 1.5}, "6": {"channels": 1, "every": None}}
    report = {"adapters": [{"interface": n, "sweeps": 400, "sweep_seconds": .7, "bands": []} for n in ("wlan1", "wlan2")],
              "channel_sharing": {"state": "pooled", "reason": "", "bands": bands, "channels": [{}] * 3,
                                  "radios": {"wlan1": {"channels": 3}, "wlan2": {"channels": 2}}}}
    WardrivePage._radio_line(page, report, True)
    assert shown["text"] == "●  2 Wi-Fi radios  ·  3 channels shared"
    assert "2.4 GHz  ·  2 channels, each visited about every 1.5 s" in shown["tip"]
    assert "6 GHz is off" not in shown["tip"]           # an old reading of the hardware: the pool has 6 GHz channels
    # Nothing new from an adapter for a while is still said.
    page._sweeps["wlan2"] = (400, time.monotonic() - 60)
    WardrivePage._radio_line(page, report, True)
    assert "nothing has come from it for 60 s" in shown["text"]


def test_old_shared_coverage_moves_to_shared_channels():
    from qmdesk import WINDOWS
    from qmdesk.settingspage import upgrade
    old = {"deep_scan": False, "direct_scan": False}
    assert upgrade(old, 7) == ({} if WINDOWS else {"direct_scan": True})
    assert upgrade(dict(old, direct_scan=True), 7) == {} and upgrade(old, 8) == {}


def test_the_monitor_adapter_list_names_every_usb_adapter_and_keeps_the_saved_one(monkeypatch):
    from qmdesk import settingspage
    rows = [{"interface": "wlan0", "external": False, "label": "Built-in", "bands": ["2.4"]},
            {"interface": "wlan1", "external": True, "label": "MT7921AU", "bands": ["2.4", "5", "6"]},
            {"interface": "qmmon0", "external": True, "label": "MT7921AU", "bands": ["2.4"], "type": "803"}]
    monkeypatch.setattr(settingspage.hardware, "wifi_adapters", lambda: rows)
    auto = [("auto", "Auto")]
    found = settingspage.choices_for("deep_scan_adapter", auto, source="wlan3")
    assert [v for v, _ in found] == ["auto", "wlan1", "wlan3"]
    assert found[1][1] == "wlan1 (MT7921AU, 2.4/5/6 GHz)" and "unplugged" in found[2][1]
    assert [v for v, _ in settingspage.choices_for("deep_scan_adapter", auto)] == ["auto", "wlan1"]
    assert settingspage.choices_for("deep_scan_adapter", auto, adapters=[]) == auto


def test_an_adapter_in_monitor_mode_is_said_to_listen(app):
    line = QLabel()
    ctl = SimpleNamespace(hw=SimpleNamespace(adapters=[]), drive=SimpleNamespace(ble=None))
    page = SimpleNamespace(ctl=ctl, radio_line=line, _sweeps={}, _clock=time.monotonic, _nofix_words=lambda _: "",
                           _radio_look=None)
    WardrivePage._radio_line(page, {"adapters": [{"interface": "qmmon0", "original": "wlan1", "method": "monitor",
                                                  "sweeps": 0, "bands": [], "error": "", "channels": 27}]}, True)
    assert "wlan1  ·  monitor mode · listening on 27 channels" in line.toolTip()
    assert line.text().startswith("●  Monitor mode")
    assert "starting" not in line.toolTip() and "No Wi-Fi adapter is scanning" not in line.toolTip()
