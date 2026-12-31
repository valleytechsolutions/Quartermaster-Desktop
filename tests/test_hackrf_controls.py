"""HackRF is explicit, keeps its USB identity and does not reserve an RTL-SDR."""

import os
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication

from quartermaster import config
from qmdesk import hackrf, hackrf_aircraft, sdrtools
from qmdesk.core import Controller
from qmdesk.prefs import Prefs
from qmdesk.stickpage import StickPage

SERIAL = "0123456789abcdef0123456789abcdef"
DEVICE = dict(kind="hackrf", serial=SERIAL, port="1-2", label="HackRF")


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def ctl(tmp_path, monkeypatch):
    monkeypatch.setattr(hackrf_aircraft, "LINUX", True)
    made = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    yield made
    made.demo, made.drive, made.sky = True, None, None
    made.close()


def test_source_controls_are_opt_in_remember_disconnected_serial_and_lock_when_active(app, ctl, monkeypatch):
    monkeypatch.setattr(hackrf, "devices", lambda: [DEVICE])

    def forbidden(*args, **kwargs):
        raise AssertionError("Opening Settings must not probe or open HackRF")

    monkeypatch.setattr(hackrf, "probe", forbidden)
    monkeypatch.setattr(hackrf, "Transport", forbidden)
    assert ctl.prefs["adsb_source"] == "auto"
    page = StickPage(ctl)
    assert page.aircraft_source.currentData() == "auto"
    assert ctl.set_sdr("adsb_source", "hackrf")
    assert ctl.set_sdr("adsb_hackrf_serial", "F" * 32)
    page._show_hackrf()
    assert page.hackrf_device.currentData() == "f" * 32
    assert "Not connected" in page.hackrf_device.currentText()
    ctl.sky = SimpleNamespace(source="hackrf")
    page._show_hackrf()
    assert not page.aircraft_source.isEnabled() and not page.hackrf_device.isEnabled()
    assert not ctl.set_sdr("adsb_source", "auto")
    assert ctl.prefs["adsb_source"] == "hackrf"


@pytest.mark.parametrize("windows", [False, True])
def test_settings_round_trip_and_windows_choice_remains_disabled(app, ctl, tmp_path, monkeypatch, windows):
    path = tmp_path / "desktop.json"
    prefs = Prefs(path)
    prefs.set("adsb_source", "hackrf")
    prefs.set("adsb_hackrf_serial", SERIAL)
    assert Prefs(path)["adsb_hackrf_serial"] == SERIAL
    monkeypatch.setattr(hackrf_aircraft, "LINUX", False)
    monkeypatch.setattr(hackrf_aircraft, "WINDOWS", windows)
    page = StickPage(ctl)
    assert page.aircraft_source.isEnabled()
    assert not page.aircraft_source.model().item(page.aircraft_source.findData("hackrf")).isEnabled()
    assert not ctl.set_sdr("adsb_source", "hackrf")
    options = hackrf_aircraft.drive_options(prefs)
    if windows:
        from quartermaster import adsb
        from qmdesk import winrtl
        assert set(options) == {"receiver"}
        assert options["receiver"].func is adsb.Receiver
        assert options["receiver"].keywords == {"launcher": winrtl.aircraft_launcher}
    else:
        assert options == {}


def test_hackrf_viewer_and_drive_leave_rtl_radio_ownership_untouched(ctl, monkeypatch):
    ctl.demo = False
    ctl.prefs.update(adsb_source="hackrf", adsb_hackrf_serial=SERIAL)
    ctl.sensor_dongles = lambda: [dict(port="1-3", usb_id="0bda:2838")]
    stopped = []
    ctl.listener = SimpleNamespace(index=0, state="running", stop=lambda: stopped.append("radio"))
    ctl.sky = SimpleNamespace(source="hackrf", status=lambda: {"state": "running", "shared": False})
    assert not sdrtools.viewer_listens(ctl) and not ctl.aircraft_on_stick()
    assert sdrtools.free_for_aircraft(ctl) == "" and not stopped
    assert not sdrtools.clear_first_stick(ctl) and not stopped
    assert [holder.name for holder in sdrtools.holders(ctl)] == [sdrtools.RADIO]
    ctl.drive = SimpleNamespace(state="running", aircraft=object(), cfg={"adsb": "auto"})
    assert not sdrtools.wardrive_listens(ctl)
    monkeypatch.setattr(hackrf, "devices", lambda: [DEVICE])
    options = hackrf_aircraft.drive_options(ctl.prefs)
    assert options["sdr"]() is True
    monkeypatch.setattr(hackrf, "devices", lambda: [dict(DEVICE, serial="f" * 32)])
    assert options["sdr"]() is False
    ctl.listener = None


def test_aircraft_quiet_hint_describes_selected_receiver():
    from qmdesk.skypage import empty_map_words
    words = empty_map_words({"listening": True, "raw": True, "source": "hackrf"}, True, 0, 0, 0, None)
    assert "HRF mode" in words and "2.4 MS/s" in words and "Gain is on the Stick tab" not in words
