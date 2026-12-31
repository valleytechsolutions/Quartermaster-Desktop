"""Cross-platform LoRa inventory and controls, with synthetic ports only."""
import time
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication
from serial.tools import list_ports
from serial.tools.list_ports_common import ListPortInfo

from quartermaster import hardware
from qmdesk import lora, meshsetup
from qmdesk.loratabs import RadioTab, STATUS_WORDS


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def dispose(widget):
    widget.close()
    widget.deleteLater()
    QCoreApplication.sendPostedEvents(widget, QEvent.Type.DeferredDelete)


def wait_for(app, condition):
    end = time.monotonic() + 3
    while time.monotonic() < end:
        app.processEvents()
        if condition():
            return
        time.sleep(.005)
    assert condition()


def platform(monkeypatch, name):
    monkeypatch.setattr(lora, "WINDOWS", name == "windows")
    monkeypatch.setattr(lora, "MACOS", name == "macos")


def record(path, usb_id="10c4:ea60", label="Synthetic companion", **extra):
    return dict(path=path, name=path.rsplit("/", 1)[-1], real=hardware.serial_key(path),
                usb_id=usb_id, label=label, **extra)


@pytest.mark.parametrize("name", ["windows", "macos"])
def test_native_serial_inventory_deduplicates_and_does_not_offer_spi_or_adsbee(monkeypatch, tmp_path, name):
    platform(monkeypatch, name)
    prefix = "COM" if name == "windows" else "/dev/cu.usbmodem"
    one = record(prefix + "7")
    records = [one, dict(one), record(prefix + "8", "2e8a:000a", adsbee=True),
               record(prefix + "9", "1a86:5512"), record(prefix + "10", "", "Built-in serial")]
    monkeypatch.setattr(hardware if name == "windows" else lora,
                        "windows_serial" if name == "windows" else "mac_serial_ports", lambda: records)
    hub = lora.Hub(tmp_path, threads=False)
    assert [p[1] for p in hub.candidates()] == [prefix + "7"]
    assert [p[1] for p in hub.candidates(everything=True)] == [prefix + "7", prefix + "10"]


@pytest.mark.parametrize("name", ["windows", "macos"])
def test_native_discovery_respects_gps_node_flash_and_unknown_device_conflicts(monkeypatch, tmp_path, name):
    platform(monkeypatch, name)
    prefix = "COM" if name == "windows" else "/dev/cu.usbmodem"
    paths = [prefix + str(number) for number in range(71, 78)]
    records = [record(path) for path in paths[:4]] + [record(paths[4], "2e8a:000a", adsbee=True),
                record(paths[5], "", "Native UART"), record(paths[6], "303a:1001", "GNSS GPS receiver")]
    monkeypatch.setattr(hardware if name == "windows" else lora,
                        "windows_serial" if name == "windows" else "mac_serial_ports", lambda: records)
    # Use the test host's canonical absolute path. Python 3.14 on Windows
    # intentionally does not classify a POSIX '/dev/...' string as absolute.
    hub = lora.Hub(tmp_path, threads=False, gps_source=lambda: records[0]["real"], serial_factory=lambda **kwargs: None)
    calls = []
    hub.probe = lambda path, real, product: calls.append(path) or False
    hardware.mark_port(paths[1], "node")
    hardware.hold_port(paths[2], "flash")
    hardware.mark_port(paths[6], "gps")
    try:
        hub._seen = {r["real"]: time.monotonic() - lora.SETTLE_SECONDS - 1 for r in records}
        hub.scan()
        assert calls == [paths[3]]
        assert hub.reports[records[0]["real"]]["state"] == "gps"
        assert hub.reports[records[1]["real"]]["state"] == "node"
        assert hub.reports[records[2]["real"]]["state"] == "wait"
        assert hub.reports[records[5]["real"]]["state"] == "other"
        assert records[4]["real"] not in hub.reports
    finally:
        hardware.mark_port(paths[1], None)
        hardware.let_go_port(paths[2], "flash")
        hardware.mark_port(paths[6], None)


def test_macos_pyserial_inventory_uses_callout_usb_descriptors_without_opening(monkeypatch):
    platform(monkeypatch, "macos")
    paths = ["/dev/cu.usbmodem101", "/dev/tty.usbmodem101", "/dev/cu.Bluetooth-Incoming-Port"]
    ports = []
    for path in paths:
        port = ListPortInfo(path)
        port.vid, port.pid = 0x303A, 0x1001
        port.manufacturer, port.product = "Synthetic", "Companion"
        ports.append(port)
    monkeypatch.setattr(list_ports, "comports", lambda: ports)
    result = lora.mac_serial_ports()
    assert len(result) == 1
    assert result[0]["path"] == paths[0] and result[0]["usb_id"] == "303a:1001"
    assert result[0]["label"] == "Synthetic Companion"


def test_macos_host_status_does_not_query_linux_service_manager(monkeypatch):
    platform(monkeypatch, "macos")
    assert lora.host_platform() == "macos"
    assert lora.meshtasticd_installed(which=lambda _: "/opt/homebrew/bin/meshtasticd")

    def forbidden(*args, **kwargs):
        pytest.fail("macOS must not query systemctl")

    assert lora.meshtasticd_running(runner=forbidden) is None


def test_macos_setup_is_native_host_guidance_without_process_or_pkexec(app, monkeypatch, tmp_path):
    platform(monkeypatch, "macos")

    def forbidden(*args, **kwargs):
        pytest.fail("macOS guide must not create a process or query pkexec")

    monkeypatch.setattr(meshsetup, "QProcess", forbidden)
    dialog = meshsetup.SetupDialog(which=forbidden)
    hub = lora.Hub(tmp_path, threads=False)
    widget = RadioTab(SimpleNamespace(lora=hub))
    try:
        assert dialog.proc is None
        assert "Homebrew" in dialog.intro.text()
        assert meshsetup.command() == meshsetup.MACOS_GUIDE
        assert "sudo bash" not in dialog.log.toPlainText()
        widget._fill_sticks(hub.status())
        assert not widget.sticks.isHidden() and not widget.b_setup.isHidden()
        assert widget.b_setup.text() == "macOS host guide"
        assert "plugged in" not in widget.stick_text.text()
    finally:
        dispose(dialog)
        dispose(widget)


def test_failed_linux_setup_process_restores_close_and_manual_command(app, monkeypatch, tmp_path):
    platform(monkeypatch, "linux")
    missing = str(tmp_path / "nonexistent-synthetic-pkexec")
    dialog = meshsetup.SetupDialog(which=lambda _: missing)
    try:
        wait_for(app, lambda: "could not start" in dialog.state.text())
        assert dialog.b_close.isEnabled()
        assert not dialog.b_copy.isHidden()
        assert "Copy command" in dialog.state.text()
        assert dialog.proc.state() == meshsetup.QProcess.ProcessState.NotRunning
    finally:
        dispose(dialog)


def test_transmit_only_apply_preserves_custom_meshtastic_modulation(app, tmp_path):
    hub = lora.Hub(tmp_path, threads=False)
    radio = lora.DemoRadio("fixture", "fixture", None, hub, "Synthetic companion")
    radio.lora.update(preset_code=None, preset="Custom", transmit=False)
    radio.transmit = False
    hub.radios[radio.real] = radio
    calls = []
    hub.apply = lambda real, **settings: calls.append((real, settings)) or (True, "")
    widget = RadioTab(SimpleNamespace(lora=hub))
    try:
        widget.which.addItem("Synthetic companion", radio.real)
        widget._load(force=True)
        assert widget.preset.currentData() is None
        assert "Custom" in widget.preset.currentText()
        widget.transmit.setChecked(True)
        assert widget.apply()
        assert calls[-1] == (radio.real, {"transmit": True})
        widget.preset.setCurrentIndex(widget.preset.findData(0))
        assert widget.apply()
        assert calls[-1][1] == {"preset": 0, "transmit": True}
    finally:
        dispose(widget)


def test_delivery_status_labels_preserve_uncertainty():
    assert STATUS_WORDS["failed"][0] == "✗ Failed"
    assert STATUS_WORDS["unconfirmed"][0] == "Delivery unconfirmed"
