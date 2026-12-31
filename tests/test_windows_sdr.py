"""Windows USB inventory, exact receiver selection and native child shutdown."""
import subprocess
import threading
from types import SimpleNamespace

import pytest

from quartermaster import adsb, winsdr
from qmdesk import adsbfit, enginefit, listen, sdrcheck, sdrset, winrtl


def row(serial="RADIO-A", port="one", **extra):
    return dict(port=port, serial=serial, driver="WinUSB", problem=0, ready=True, **extra)


def test_missing_driver_is_visible_and_ethernet_has_its_own_usb_identity():
    result = winsdr.normalize([
        dict(instance=r"USB\VID_0BDA&PID_2838\RADIO", label="NESDR", problem=28),
        dict(instance=r"USB\VID_0BDA&PID_8153\ETHERNET", label="Realtek Ethernet", driver="rtu", problem=0),
    ])
    assert len(result) == 2
    sdr = next(r for r in result if r["usb_id"] == "0bda:2838")
    assert not sdr["ready"] and sdr["serial"] == "RADIO"
    assert "WinUSB" in winsdr.problem_words(sdr)


def test_composite_receiver_is_one_device_and_hid_is_not_a_second_radio():
    parent = r"USB\VID_0BDA&PID_2838\SERIAL"
    result = winsdr.normalize([
        dict(instance=parent, driver="usbccgp", problem=0),
        dict(instance=r"USB\VID_0BDA&PID_2838&MI_00\6&123&0&0000", parent=parent,
             driver="WinUSB", problem=0, label="Bulk-In Interface"),
        dict(instance=r"USB\VID_0BDA&PID_2838&MI_01\6&123&0&0001", parent=parent,
             driver="HidUsb", problem=0),
    ])
    assert len(result) == 1 and result[0]["serial"] == "SERIAL" and result[0]["ready"]


def test_usb_inventory_cache_returns_independent_rows_and_can_refresh(monkeypatch):
    calls = []
    monkeypatch.setattr(winsdr, "_at", 0)
    monkeypatch.setattr(winsdr, "_native", lambda: calls.append(1) or [
        dict(instance=r"USB\VID_0BDA&PID_2838\SERIAL", driver="WinUSB", problem=0)])
    result = winsdr.usb_devices()
    result[0]["driver"] = "changed"
    assert winsdr.usb_devices()[0]["driver"] == "WinUSB"
    assert len(calls) == 1
    winsdr.usb_devices(refresh=True)
    assert len(calls) == 2


def test_selectors_match_exact_library_spelling_independent_of_pnp_order():
    rows = [row("RADIO-A", "a"), row("RADIO-B", "b")]
    listed = winrtl.parse_devices("Found 2 device(s):\n  0: Maker, B, SN: radio-b\n  1: Maker, A, SN: radio-a\n")
    assert winrtl.selections(rows, listed) == {"a": "radio-a", "b": "radio-b"}


@pytest.mark.parametrize("serials,listed", [
    (["DUP", "DUP"], [(0, "dup"), (1, "dup")]),
    (["0", "1"], [(0, "1"), (1, "0")]),
    (["", ""], [(0, ""), (1, "")]),
])
def test_ambiguous_or_numeric_index_aliases_never_select_another_radio(serials, listed):
    assert winrtl.selections([row(s, str(i)) for i, s in enumerate(serials)], listed) == {}


def test_launch_uses_checked_serial_and_hides_console(monkeypatch):
    rows = [row(selector="radio-a", selection_error="")]
    calls = []
    monkeypatch.setattr(winrtl, "inventory", lambda **kw: rows)
    monkeypatch.setattr(winrtl.subprocess, "Popen", lambda args, **kw: calls.append((args, kw)))
    launch = winrtl.launcher(rows)
    launch(["rtl_fm.exe", "-d", "0", "-f", "162.55M"])
    assert calls[0][0][2] == "radio-a"
    launch(["rtl_433.exe", "-d", "0"])
    assert calls[1][0][2] == ":radio-a"
    assert "creationflags" in calls[0][1]


def test_hotplug_between_selection_and_start_never_launches(monkeypatch):
    launch = winrtl.launcher([row(selector="radio-a")])
    monkeypatch.setattr(winrtl, "inventory", lambda **kw: [row("OTHER", "two", selector="other")])
    monkeypatch.setattr(winrtl.subprocess, "Popen", lambda *a, **kw: pytest.fail("opened replacement radio"))
    with pytest.raises(OSError, match="connections changed"):
        launch(["rtl_test.exe", "-d", "0"])


def test_slow_probe_does_not_block_inventory_or_publish_an_obsolete_attachment(monkeypatch, tmp_path):
    started, release, finished = threading.Event(), threading.Event(), threading.Event()
    monkeypatch.setattr(winrtl, "_key", None)
    monkeypatch.setattr(winrtl, "_working", False)
    binary, library = tmp_path / "rtl_test.exe", tmp_path / "rtlsdr.dll"
    binary.touch()
    library.touch()
    monkeypatch.setattr(winrtl.shutil, "which", lambda _: str(binary))

    def run(*a, **kw):
        assert "--sdr-list" in a[0] and kw["timeout"] == 3
        started.set()
        release.wait(2)
        finished.set()
        from pathlib import Path
        Path(a[0][-1]).write_text('{"version":1,"count":1,"devices":[{"index":0,"serial":"radio-a","readable":true}]}')
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(winrtl.subprocess, "run", run)
    try:
        initial = winrtl.inventory([row()])
        assert started.wait(1) and "Checking" in initial[0]["selection_error"]
        replacement = winrtl.inventory([row("RADIO-B", "two")])
        assert replacement[0]["selector"] is None
    finally:
        release.set()
        assert finished.wait(2)
        for thread in threading.enumerate():
            if thread.name == "rtl-device-list":
                thread.join(2)
    assert winrtl._mapping == {}


def test_native_aircraft_command_uses_verified_serial(monkeypatch):
    monkeypatch.setattr(enginefit, "WINDOWS", True)
    monkeypatch.setattr(winrtl, "inventory", lambda **kw: [row(selector="radio-a", selection_error="")])
    sdrset.load({})
    assert enginefit.rtl_command("rtl_adsb.exe")[:4] == ["rtl_adsb.exe", "-d", "radio-a", "-S"]
    monkeypatch.setattr(adsbfit, "WINDOWS", True)
    assert adsbfit.calm(0, lambda _: "C:/posix/setpriv.exe") == []


def test_windows_shutdown_escalates_then_reaps_exact_process(monkeypatch):
    events = []
    monkeypatch.setattr(adsb, "os", SimpleNamespace(name="nt"))

    def wait(timeout):
        events.append("wait")
        if events.count("wait") == 1:
            raise subprocess.TimeoutExpired("rtl_adsb", timeout)

    process = SimpleNamespace(poll=lambda: None, terminate=lambda: events.append("terminate"),
                              kill=lambda: events.append("kill"), wait=wait)
    monkeypatch.setattr(adsb, "_children", SimpleNamespace(discard=lambda p: None))
    adsb.end(process)
    assert events == ["terminate", "wait", "kill", "wait"]


def test_v4_lite_requires_its_own_driver_confirmation():
    result = sdrcheck.parse_test("Found R828D tuner\nReading samples\nRTL-SDR Blog V4 Detected")
    assert sdrcheck.verdict(result, v4=True)[0] == "ok"
    assert sdrcheck.verdict(result, v4l=True)[0] == "bad"
    result = sdrcheck.parse_test("Found R828S tuner\nReading samples\nRTL-SDR Blog V4 Lite Detected")
    assert sdrcheck.verdict(result, v4l=True)[0] == "ok"


def test_windows_audio_player_uses_raw_pcm_without_a_video_window():
    command = listen.find_player({"ffplay": "ffplay.exe"}.get)(24000)
    assert command == ["ffplay.exe", "-nodisp", "-autoexit", "-loglevel", "error", "-f", "s16le",
                       "-ar", "24000", "-ch_layout", "mono", "-i", "pipe:0"]
