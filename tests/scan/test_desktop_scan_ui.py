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
    assert not cfg["deep_scan"] and not cfg["direct_scan"]
    assert cfg["deep_scan_adapter"] == "wlan3" and cfg["adaptive_wardriving"]
    assert messages[-1][0] == "Shared USB coverage is on"
    ctl.recon_running = True
    before = dict(cfg)
    SettingsPage._profile(page, {"deep_scan": True})
    assert cfg == before and messages[-1][0] == "Stop scanning first"
