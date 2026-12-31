"""Passive inventory and Desktop controls use fake descriptors; no USB is opened."""

import os
from pathlib import Path
import threading
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication

from quartermaster import adsbee, config, hardware
from quartermaster.nodes import NodeManager
from qmdesk import adsbee_aircraft, devices, hackrf, hackrf_aircraft, sdrtools
from qmdesk.core import Controller
from qmdesk.stickpage import StickPage

SERIAL = "E66368254F123456"
DEVICE = dict(path="COM19", real="COM19", serial=SERIAL, usb_id="2e8a:000a", label="ADSBee 1090")


def test_descriptor_identity_is_required_before_gps_node_and_flash_exclusion(tmp_path):
    tty, dev = tmp_path / "tty", tmp_path / "dev"
    for name, manufacturer, product, serial in (
            ("ttyACM0", "Pants for Birds", "ADSBee 1090", SERIAL),
            ("ttyACM1", "Raspberry Pi", "RP2040", "generic"),
            ("ttyACM2", "Pants for Birds", "USB Bootloader", "boot")):
        usb = tty / name / "device"
        usb.mkdir(parents=True)
        for key, value in dict(manufacturer=manufacturer, product=product, serial=serial,
                               idVendor="2e8a", idProduct="000a").items():
            (usb / key).write_text(value)
    found = hardware.adsbee_receivers(tty, dev, tmp_path / "missing")
    assert len(found) == 1 and found[0]["serial"] == SERIAL
    assert hardware.is_adsbee_serial("ttyACM0", tty)
    assert not hardware.is_adsbee_serial("ttyACM1", tty)
    gps = hardware.gps_candidates(tty, dev, extra=(str(dev / "ttyACM0"),), cardputer=False)
    assert {Path(row["path"]).name for row in gps} == {"ttyACM1", "ttyACM2"}
    manager = object.__new__(NodeManager)
    manager.sys_tty, manager.dev, manager.by_id = tty, dev, tmp_path / "missing"
    assert hardware.serial_key(dev / "ttyACM0") not in manager._present()
    assert devices.serial_ports(tty, dev, tmp_path / "missing") == []


def test_windows_descriptors_preserve_unique_serial_without_opening_port(monkeypatch):
    from serial.tools import list_ports
    fake = SimpleNamespace(device="COM19", vid=0x2e8a, pid=0x000a, manufacturer="Pants for Birds",
                           product="ADSBee 1090", description="USB Serial Device", serial_number=SERIAL)
    monkeypatch.setattr(list_ports, "comports", lambda: [fake])
    ports = hardware.windows_serial()
    assert ports[0]["adsbee"] and ports[0]["serial"] == SERIAL
    assert ports[0]["usb_id"] == "2e8a:000a"
    if os.name == "nt":
        assert hardware.adsbee_receivers()[0]["path"] == "COM19"
        assert hardware.is_adsbee_serial("com19")
        assert hardware.gps_candidates(cardputer=False) == []
        assert devices.serial_ports() == []
        manager = object.__new__(NodeManager)
        manager.sys_tty, manager.dev = hardware.SYS_TTY, Path("/dev")
        assert manager._present() == {}
    fake.manufacturer = "Raspberry Pi"
    assert not hardware.windows_serial()[0]["adsbee"]


@pytest.mark.skipif(os.name != "nt", reason="Windows COM canonicalization")
def test_windows_receiver_keeps_com_port_and_reservation_identity(monkeypatch):
    from test_adsbee import FakeSerial
    opened = []
    fake = FakeSerial()

    def factory(path, **kwargs):
        opened.append((path, kwargs))
        return fake

    rx = adsbee.Receiver(dict(DEVICE, path="com19"), inventory=lambda: [DEVICE], serial_factory=factory)
    try:
        rx.start()
        assert opened[0][0] == "COM19"
        assert hardware.port_holder("com19") == rx.owner
        assert not hardware.hold_port("COM19", "gps")
        assert not hardware.hold_port("com19", "node")
    finally:
        rx.close()
    assert hardware.port_holder("COM19") is None


def test_adsbee_selection_routes_drive_viewer_and_preserves_rtl_ownership(tmp_path, monkeypatch):
    settings = dict(adsb_source="adsbee", adsb_adsbee_serial=SERIAL)
    monkeypatch.setattr(adsbee, "devices", lambda: [DEVICE])
    options = hackrf_aircraft.drive_options(settings)
    assert options["receiver"].func is adsbee_aircraft.Receiver and options["sdr"]()
    assert options["receiver"].keywords["adsbee_serial"] == SERIAL
    view = hackrf_aircraft.viewer(tmp_path, SimpleNamespace(snapshot=lambda: {}), settings, threads=False)
    assert isinstance(view, adsbee_aircraft.Viewer)
    ctl = SimpleNamespace(prefs=settings, demo=False, wardriving=True, drive=SimpleNamespace(aircraft=object()), sky=view)
    assert not sdrtools.wardrive_listens(ctl) and not sdrtools.viewer_listens(ctl)
    assert sdrtools.free_for_aircraft(ctl) == "" and not sdrtools.clear_first_stick(ctl)
    assert sdrtools.first_stick_free(ctl)
    settings["adsb_adsbee_serial"] = "missing"
    assert not hackrf_aircraft.available(settings)


@pytest.mark.parametrize("value", [None, [], "not a valid serial", "\x00"])
def test_corrupt_saved_serial_is_not_replaced_by_only_connected_receiver(monkeypatch, value):
    monkeypatch.setattr(adsbee, "devices", lambda: [DEVICE])
    options = hackrf_aircraft.drive_options(dict(adsb_source="adsbee", adsb_adsbee_serial=value))
    assert not options["sdr"]()


def test_adsbee_source_controls_are_available_on_windows_and_locked_while_active(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(hackrf_aircraft, "LINUX", False)
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    try:
        ctl.hw.adsbees = [DEVICE]
        page = StickPage(ctl)
        assert page.aircraft_source.isEnabled()
        assert ctl.set_sdr("adsb_source", "adsbee")
        assert ctl.set_sdr("adsb_adsbee_serial", SERIAL)
        page._show_hackrf()
        assert page.adsbee_device.currentData() == SERIAL and page.adsbee_device.isEnabled()
        assert not ctl.set_sdr("adsb_adsbee_serial", "bad serial")
        ctl.sky = SimpleNamespace(source="adsbee")
        page._show_hackrf()
        assert not page.aircraft_source.isEnabled() and not page.adsbee_device.isEnabled()
        assert not ctl.set_sdr("adsb_source", "auto")
        page.deleteLater()
        app.processEvents()
    finally:
        ctl.sky = None
        ctl.close()


def test_hackrf_cancel_before_capability_probe_never_starts_child():
    def forbidden(*args, **kwargs):
        pytest.fail("cancelled capability check launched a child")

    with pytest.raises(hackrf.Unavailable, match="cancelled"):
        hackrf.probe("transfer", "decoder", launcher=forbidden, cancelled=lambda: True)


def test_hackrf_cleanup_handles_thread_start_failure():
    receiver = object.__new__(hackrf.Transport)
    receiver._thread = threading.Thread(target=lambda: None)
    receiver._stop, receiver._done = threading.Event(), threading.Event()
    receiver._children = []
    receiver._cleanup = lambda: True
    receiver.stop()
    assert receiver._done.is_set() and receiver.returncode == 0


@pytest.mark.skipif(os.name != "nt", reason="Windows passive USB inventory")
def test_windows_hackrf_inventory_keeps_pro_label_without_enabling_native_transport(monkeypatch):
    from quartermaster import winsdr
    serial = "a" * 32
    monkeypatch.setattr(winsdr, "usb_devices", lambda: [dict(usb_id="1d50:6089", label="HackRF Pro", serial=serial,
                                                           port="fake", ready=True, driver="WinUSB", problem=0)])
    found = hackrf.devices()
    assert found[0]["label"] == "HackRF Pro" and found[0]["serial"] == serial
    assert not hackrf_aircraft.enabled({"adsb_source": "hackrf"})
