"""Windows descriptor helpers and selection failures use synthetic DLL/process boundaries only."""
import json
from pathlib import Path
import subprocess
import threading
import time
from types import SimpleNamespace

import pytest
from qmdesk import rtl_inventory, winrtl
from test_windows_sdr import row


class Function:
    def __init__(self, callback): self.callback = callback
    def __call__(self, *args): return self.callback(*args)


def result(serial="RADIO-A"):
    return {"version": 1, "count": 1, "devices": [{"index": 0, "serial": serial, "readable": True}]}


def test_native_helper_reads_only_bounded_descriptors_without_opening_radio(tmp_path):
    library = tmp_path / "rtlsdr.dll"
    library.touch()
    calls = []
    def strings(index, vendor, product, serial):
        assert len(vendor) == len(product) == len(serial) == 256
        serial.value = (b"RADIO-A", b"RADIO-B")[index]
        calls.append(index)
        return 0
    dll = SimpleNamespace(rtlsdr_get_device_count=Function(lambda: 2),
                          rtlsdr_get_device_usb_strings=Function(strings))
    def load(path, **kwargs):
        assert path == str(library.resolve()) and kwargs["winmode"] == 0x1100
        return dll
    data = rtl_inventory.enumerate_devices(library, loader=load)
    assert calls == [0, 1] and data["count"] == 2
    assert rtl_inventory.read_result(json.dumps(data)) == (2, [(0, "RADIO-A"), (1, "RADIO-B")])


def test_native_helper_refuses_more_than_64_devices_without_reading_descriptors(tmp_path):
    library = tmp_path / "rtlsdr.dll"
    library.touch()
    dll = SimpleNamespace(rtlsdr_get_device_count=Function(lambda: 65),
        rtlsdr_get_device_usb_strings=Function(lambda *a: pytest.fail("enumerated beyond device budget")))
    with pytest.raises(ValueError, match="Too many"):
        rtl_inventory.enumerate_devices(library, loader=lambda *a, **kw: dll)


@pytest.mark.parametrize("count,index,serial,readable", [(True, 0, "A", True), (1, True, "A", True),
    (1, 1, "A", True), (1, 0, "A" * 256, True), (1, 0, "A\n", True), (1, 0, "A", 1)])
def test_parent_rejects_invalid_descriptor_results(count, index, serial, readable):
    with pytest.raises(ValueError):
        rtl_inventory.read_result(json.dumps({"version":1,"count":count,"devices":[
            {"index": index, "serial": serial, "readable": readable}]}))


@pytest.mark.parametrize("serial", ["+1", "0x1", "01", "-0", "+0", "0X0"])
def test_c_numeric_serial_aliases_cannot_select_another_receiver(serial):
    rows = [row(serial, "one"), row("OTHER", "two")]
    assert "one" not in winrtl.selections(rows, [(0, serial), (1, "OTHER")])


def test_unreadable_descriptor_still_counts_for_numeric_alias_checks():
    assert winrtl.selections([row("1")], [(0, "1")], count=2) == {}
    assert winrtl.selections([row("RADIO-A")], [(0, "RADIO-A")], count=2) == {"one": "RADIO-A"}


def test_helper_mode_returns_before_loading_gui(monkeypatch, tmp_path):
    from qmdesk import __main__
    calls = []
    monkeypatch.setattr(rtl_inventory, "main", lambda library, output: calls.append((library, output)) or 0)
    assert __main__.main(["--sdr-list", "synthetic.dll", "--out", str(tmp_path / "out.json")]) == 0
    assert calls == [("synthetic.dll", str(tmp_path / "out.json"))]


@pytest.fixture
def inventory_environment(monkeypatch, tmp_path):
    binary, library = tmp_path / "rtl_test.exe", tmp_path / "rtlsdr.dll"
    binary.touch()
    library.touch()
    for key, value in {"_key":None, "_mapping":{}, "_working":False, "_finished":0.0, "_error":""}.items():
        monkeypatch.setattr(winrtl, key, value)
    monkeypatch.setattr(winrtl.shutil, "which", lambda _: str(binary))
    yield library
    for worker in threading.enumerate():
        if worker.name == "rtl-device-list":
            worker.join(4)
            assert not worker.is_alive()


def wait_worker():
    deadline = time.monotonic() + 2
    while winrtl._working and time.monotonic() < deadline:
        time.sleep(.005)
    assert not winrtl._working


def test_thread_start_failure_is_reported_then_can_retry(inventory_environment, monkeypatch):
    def run(command, **kwargs):
        assert command[-4] == "--sdr-list" and kwargs["stdout"] == subprocess.DEVNULL
        Path(command[-1]).write_text(json.dumps(result()))
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(winrtl.subprocess, "run", run)
    with monkeypatch.context() as failed:
        failed.setattr(threading.Thread, "start", lambda self: (_ for _ in ()).throw(RuntimeError("no worker")))
        found = winrtl.inventory([row()])
        assert not winrtl._working and "could not start" in found[0]["selection_error"]
    monkeypatch.setattr(winrtl, "_finished", time.monotonic() - 11)
    winrtl.inventory([row()])
    wait_worker()
    assert winrtl.inventory([row()])[0]["selector"] == "RADIO-A"


def test_temporarily_unreadable_descriptors_retry_without_reattaching(inventory_environment, monkeypatch):
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        payload = result()
        if len(calls) == 1:
            payload["devices"][0].update(serial="", readable=False)
        Path(command[-1]).write_text(json.dumps(payload))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(winrtl.subprocess, "run", run)
    winrtl.inventory([row()])
    wait_worker()
    assert winrtl.inventory([row()])[0]["selector"] is None
    for _ in range(5):
        winrtl.inventory([row()])
    assert len(calls) == 1  # No per-refresh process storm while another program is busy.
    monkeypatch.setattr(winrtl, "_finished", time.monotonic() - 11)
    winrtl.inventory([row()])
    wait_worker()
    found = winrtl.inventory([row()])[0]
    assert len(calls) == 2 and found["selector"] == "RADIO-A"
    assert found["selection_error"] == ""


@pytest.mark.parametrize("failure", ["timeout", "oversize", "invalid", "child-crash"])
def test_failed_isolated_inventory_never_admits_a_selector(inventory_environment, monkeypatch, failure):
    def run(command, **kwargs):
        if failure == "timeout":
            raise subprocess.TimeoutExpired(command, kwargs["timeout"])
        output = Path(command[-1])
        output.write_bytes(b"x" * (rtl_inventory.MAX_OUTPUT + 1) if failure == "oversize" else b"{}")
        return SimpleNamespace(returncode=1 if failure == "child-crash" else 0)
    monkeypatch.setattr(winrtl.subprocess, "run", run)
    winrtl.inventory([row()])
    wait_worker()
    found = winrtl.inventory([row()])[0]
    assert found["selector"] is None and "failed or timed out" in found["selection_error"]


def test_native_settings_profiles_do_not_disable_aircraft():
    from qmdesk import settingspage
    assert "adsb" not in settingspage.WINDOWS_UNAVAILABLE
    assert settingspage.MAXIMUM["adsb"] == "auto"
    assert settingspage.DEFAULTS["adsb"] == "auto"



@pytest.mark.parametrize("other", ["RADIO-A-EXTRA", "PREFIX-RADIO-A"])
def test_known_serial_prefix_and_suffix_fallback_collisions_are_refused(other):
    rows = [row("RADIO-A", "one"), row(other, "two")]
    assert "one" not in winrtl.selections(rows, [(0, "RADIO-A"), (1, other)])


def test_aircraft_launch_rechecks_attachment_and_preserves_command_identity(monkeypatch):
    from qmdesk import enginefit
    original = [row(selector="radio-a", selection_error="")]
    current = [dict(original[0])]
    refreshes, calls = [], []
    def inventory(**kwargs):
        refreshes.append(kwargs.get("refresh", False))
        return current
    monkeypatch.setattr(winrtl, "inventory", inventory)
    monkeypatch.setattr(enginefit, "WINDOWS", True)
    monkeypatch.setattr(winrtl.subprocess, "Popen", lambda args, **kwargs: calls.append((args, kwargs)))
    command = enginefit.rtl_command("rtl_adsb.exe")
    assert isinstance(command, winrtl.SelectedCommand)
    winrtl.aircraft_launcher(command)
    assert calls[0][0][2] == "radio-a" and refreshes[-1] is True
    current[:] = [row("OTHER", "two", selector="other", selection_error="")]
    with pytest.raises(OSError, match="connections changed"):
        winrtl.aircraft_launcher(command)
    assert len(calls) == 1


def test_unbound_or_modified_aircraft_commands_cannot_launch(monkeypatch):
    monkeypatch.setattr(winrtl, "inventory", lambda **kwargs: [row(selector="radio-a", selection_error="")])
    monkeypatch.setattr(winrtl.subprocess, "Popen", lambda *a, **kw: pytest.fail("launched unchecked selection"))
    with pytest.raises(OSError, match="no verified"):
        winrtl.aircraft_launcher(["readsb.exe", "--device", "0"])
    command = winrtl.aircraft_command(["rtl_adsb.exe", "-d", "0"], "-d")
    command[2] = "other"
    with pytest.raises(OSError, match="command changed"):
        winrtl.aircraft_launcher(command)


def test_windows_receiver_and_viewer_factories_install_launch_fence(tmp_path, monkeypatch):
    from qmdesk import hackrf_aircraft
    from quartermaster import adsb, skyview
    monkeypatch.setattr(hackrf_aircraft, "WINDOWS", True)
    options = hackrf_aircraft.drive_options({})
    assert options["receiver"].func is adsb.Receiver
    assert options["receiver"].keywords["launcher"] is winrtl.aircraft_launcher
    gps = SimpleNamespace(snapshot=lambda: {"valid": False})
    viewer = hackrf_aircraft.viewer(tmp_path, gps, {}, threads=False)
    assert isinstance(viewer, skyview.Viewer) and viewer.launcher is winrtl.aircraft_launcher
    custom = lambda *a, **kw: None
    assert hackrf_aircraft.viewer(tmp_path, gps, {}, threads=False, launcher=custom).launcher is custom


def test_windows_legacy_dump1090_without_documented_serial_option_falls_back(monkeypatch):
    from qmdesk import adsbfit
    monkeypatch.setattr(adsbfit, "WINDOWS", True)
    monkeypatch.setattr(adsbfit, "wanted", lambda: True)
    monkeypatch.setattr(adsbfit, "usage", lambda *a: "--device-index <index> Select device\n--raw Output frames\n")
    binaries = {"dump1090": "dump1090.exe", "rtl_adsb": "rtl_adsb.exe"}
    assert adsbfit.find_rtl_adsb(binaries.get, _original=lambda which: which("rtl_adsb")) == "rtl_adsb.exe"
    with pytest.raises(OSError, match="does not document"):
        adsbfit.dump1090_command("dump1090.exe")


@pytest.mark.parametrize("option", ["--device-index", "--device"])
def test_documented_serial_decoder_gets_same_attachment_fence(monkeypatch, option):
    from qmdesk import adsbfit
    monkeypatch.setattr(adsbfit, "WINDOWS", True)
    monkeypatch.setattr(adsbfit, "usage", lambda *a: option + " <index or serial> Select receiver\n--raw Output frames\n")
    monkeypatch.setattr(winrtl, "inventory", lambda **kwargs: [row(selector="radio-a", selection_error="")])
    assert adsbfit.find_dump1090({"dump1090": "dump1090.exe"}.get) == "dump1090.exe"
    command = adsbfit.dump1090_command("dump1090.exe")
    assert isinstance(command, winrtl.SelectedCommand) and command[command.index(option) + 1] == "radio-a"
