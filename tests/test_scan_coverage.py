"""Wardrives keep everything they hear: devices heard while the GPS had no fix, adapters left down, edge channels."""

import csv
import math
import os
import threading

import pytest

from qmdesk import enginefit
from quartermaster import config, wifi
from quartermaster.engine import Wardrive

enginefit.apply()
LAT0, LON0, SPEED = 37.0, -122.0, 15.0
M_LON = 1 / (111320.0 * math.cos(math.radians(LAT0)))


class Clock:
    def __init__(self):
        self.t0 = self.t = 1.75e9

    def __call__(self):
        return self.t


class Gps:
    """1 Hz along a straight road at 15 m/s; no usable fix while lost."""

    def __init__(self, clock):
        self.clock, self.lost = clock, False

    def snapshot(self):
        lon = LON0 + (self.clock.t - self.clock.t0) * SPEED * M_LON
        fix = {"valid": not self.lost, "latitude": LAT0, "longitude": lon, "hdop": 0.9, "speed": SPEED,
               "age_seconds": 0.0, "altMSL": 10.0}
        return fix


class NullFleet:
    def __init__(self, *args, **kwargs):
        pass

    start = stop = lambda self: None
    refresh = lambda self, adapters: None
    status = lambda self: []


def _drive(tmp_path, **cfg):
    clock = Clock()
    gps = Gps(clock)
    base = dict(config.load(os.devnull), ble=False, power_guard=False, deep_scan=False, lora=False, adsb=False,
                auto_upload=False, drive_alerts=False, log_rows="track")
    drive = Wardrive(dict(base, **cfg), gps, root=tmp_path, adapters=[{"interface": "wlan0", "bands": ["2.4"],
                     "external": False, "phy": "phy0"}], fleet=NullFleet, deep=None, guard=None, alerts=None,
                     clock=clock, display_profile="desktop")
    drive.start()
    return drive, clock, gps


def _net(mac, rssi=-70):
    return {"bssid": mac, "ssid": "net", "rssi": rssi, "channel": 6, "frequency": 2437, "band": "2.4",
            "security": "WPA2", "capabilities": "[WPA2-PSK-CCMP][ESS]"}


def _rows(drive):
    with drive._lock:
        if drive.writer is not None:
            drive.writer.sync(force=True)
    rows = []
    for path in drive.log_paths:
        with open(path, newline="") as handle:
            rows += list(csv.reader(handle))[2:]
    return rows


def test_a_network_heard_only_during_a_gps_gap_is_logged_along_the_route(tmp_path):
    drive, clock, gps = _drive(tmp_path)
    try:
        drive._wifi_sink([_net("AA:00:00:00:00:01")], {})          # first fix: the drive starts
        gps.lost = True
        clock.t += 6
        drive._wifi_sink([_net("AA:00:00:00:00:02", -80), _net("AA:00:00:00:00:01")], {})
        clock.t += 1
        drive._wifi_sink([_net("AA:00:00:00:00:02", -60)], {})    # strongest while lost: this one is kept
        assert drive.skipped_no_fix == 3 and drive.gap_placed == 0
        clock.t += 7
        gps.lost = False
        drive._wifi_sink([], {})                                    # the fix is back
        assert drive.gap_placed == 1
        rows = {r[0].upper(): r for r in _rows(drive)}
        assert set(rows) == {"AA:00:00:00:00:01", "AA:00:00:00:00:02"}
        placed = rows["AA:00:00:00:00:02"]
        assert placed[6] == "-60"
        # Heard 7 s into a 14 s gap at 15 m/s: on the road 105 m along, good to 7 s of driving.
        assert float(placed[8]) == pytest.approx(LON0 + 105 * M_LON, abs=1e-6)
        assert 100 <= float(placed[10]) <= 110
        assert drive.tracker.find("WIFI", "AA:00:00:00:00:02").sightings == 2     # nothing counted twice
        drive._wifi_sink([], {})
        assert drive.gap_placed == 1                                # placed once only
    finally:
        drive.stop()


def test_a_gap_too_long_to_place_honestly_is_not_logged(tmp_path):
    drive, clock, gps = _drive(tmp_path)
    try:
        drive._wifi_sink([_net("AA:00:00:00:00:01")], {})
        gps.lost = True
        clock.t += 5
        drive._wifi_sink([_net("AA:00:00:00:00:03")], {})          # 5 s after the last fix: kept
        clock.t += 40
        drive._wifi_sink([_net("AA:00:00:00:00:04")], {})          # 45 s in the middle of a 90 s gap: too vague
        clock.t += 45
        gps.lost = False
        drive._wifi_sink([], {})
        logged = {r[0].upper() for r in _rows(drive)}
        assert "AA:00:00:00:00:03" in logged and "AA:00:00:00:00:04" not in logged
        assert drive.gap_placed == 1 and drive.gap_dropped == 1
        assert drive.status()["gap_placed"] == 1
    finally:
        drive.stop()


def test_bluetooth_heard_during_a_gap_is_placed_too(tmp_path):
    drive, clock, gps = _drive(tmp_path)
    try:
        drive._wifi_sink([], {})
        gps.lost = True
        clock.t += 3
        drive._ble_sink([{"address": "C0:FF:EE:00:00:01", "rssi": -66, "address_type": 1, "name": "tag"}], {})
        clock.t += 3
        gps.lost = False
        drive._ble_sink([], {})
        rows = _rows(drive)
        assert [r[0].upper() for r in rows] == ["C0:FF:EE:00:00:01"] and rows[0][-1] == "BLE"
    finally:
        drive.stop()


def test_nothing_is_kept_aside_before_the_first_fix(tmp_path):
    drive, clock, gps = _drive(tmp_path)
    gps.lost = True
    try:
        drive._wifi_sink([_net("AA:00:00:00:00:05")], {})
        clock.t += 2
        gps.lost = False
        drive._wifi_sink([], {})
        assert drive.waiting is False and drive.gap_placed == 0 and not drive._gap
    finally:
        drive.stop()


def test_edge_channels():
    assert wifi.channel_of(5935) == 2 and wifi.band_of(5935) == "6"
    assert wifi.channel_of(4920) == 184 and wifi.channel_of(5955) == 1 and wifi.channel_of(5180) == 36


def test_an_adapter_left_down_says_so_instead_of_finding_nothing(monkeypatch):
    class Result:
        def __init__(self, code, err=""):
            self.returncode, self.stdout, self.stderr = code, "", err

    ran = []

    def runner(args, **kwargs):
        ran.append(args)
        return Result(240, "command failed: Network is down (-100)")

    monkeypatch.setattr(wifi.shutil, "which", lambda name: "/usr/sbin/" + name)
    scanner = wifi.AdapterScanner({"interface": "wlan1"}, runner=runner)
    scanner.sleep = lambda seconds: None
    with pytest.raises(wifi.ScanUnavailable, match="switched off"):
        scanner.scan()
    assert all("nmcli" not in args for args in ran)


def test_the_helper_brings_a_down_usb_adapter_up_and_sweeps_again():
    pytest.importorskip("fcntl")
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location(
        "radiod", Path(__file__).resolve().parent.parent / "engine" / "packaging" / "radiod.py")
    radiod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(radiod)

    class System:
        def __init__(self):
            self.up, self.ran = False, []

        def run(self, tool, *words, timeout=10):
            self.ran.append((tool,) + words)
            if tool == "ip":
                self.up = True
                return 0, "", ""
            return (0, "BSS 00:11:22:33:44:55(on wlan1)\n", "") if self.up else \
                (240, "", "command failed: Network is down (-100)")

    session = radiod.Session.__new__(radiod.Session)
    session.system, session.scanning = System(), set()
    session.helper = type("Helper", (), {"lock": threading.Lock()})()
    session._external = lambda iface: iface
    assert "BSS" in session.do_scan("wlan1")["text"]
    assert ("ip", "link", "set", "wlan1", "up") in session.system.ran and not session.scanning


def test_networks_heard_between_two_sweeps_are_kept_and_placed_when_heard(monkeypatch):
    """A pause between sweeps (Power guard spacing, a failed sweep): what the radio heard in it is not thrown away."""
    now = [100.0]

    class Result:
        def __init__(self, out):
            self.returncode, self.stdout, self.stderr = 0, out, ""

    def block(mac, ago):
        return "BSS %s(on wlan1)\n\tfreq: 2437\n\tsignal: -70.00 dBm\n\tlast seen: %d ms ago\n\tSSID: n\n" % (mac, ago)

    sweeps = iter([block("00:00:00:00:00:01", 500),
                   # read 6 s later, after a 4 s pause: one heard during the pause, one in this sweep, one stale
                   block("00:00:00:00:00:02", 3000) + block("00:00:00:00:00:03", 800)
                   + block("00:00:00:00:00:04", 40000)])

    def runner(args, **kwargs):
        now[0] += 2.0                       # every sweep takes 2 s
        return Result(next(sweeps))

    monkeypatch.setattr(wifi.shutil, "which", lambda name: "/usr/sbin/" + name)
    scanner = wifi.AdapterScanner({"interface": "wlan1"}, runner=runner, clock=lambda: now[0])
    assert [n["bssid"] for n in scanner.scan()] == ["00:00:00:00:00:01"]
    now[0] += 4.0
    found = {n["bssid"]: n for n in scanner.scan()}
    assert set(found) == {"00:00:00:00:00:02", "00:00:00:00:00:03"}
    assert found["00:00:00:00:00:02"]["lag"] == 3.0


def _radiod():
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location(
        "radiod", Path(__file__).resolve().parent.parent / "engine" / "packaging" / "radiod.py")
    radiod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(radiod)
    return radiod


def test_every_dongle_gets_its_own_sweep_at_the_same_time():
    """The helper used to run 4 sweeps at once: a fifth dongle and every one after it was turned away each time."""
    pytest.importorskip("fcntl")
    radiod = _radiod()
    inside, most, lock, release = [0], [0], threading.Lock(), threading.Event()

    class System:
        def run(self, tool, *words, timeout=10):
            with lock:
                inside[0] += 1
                most[0] = max(most[0], inside[0])
            release.wait(2)
            with lock:
                inside[0] -= 1
            return 0, "", ""

    session = radiod.Session.__new__(radiod.Session)
    session.system, session.scanning = System(), set()
    session.helper = type("Helper", (), {"lock": threading.Lock()})()
    session._external = lambda iface: iface
    refused = []

    def sweep(name):
        try:
            session.do_scan(name)
        except radiod.Refused as exc:
            refused.append(str(exc))

    threads = [threading.Thread(target=sweep, args=("wlan%d" % n,)) for n in range(8)]
    for thread in threads:
        thread.start()
    deadline = threading.Event()
    while most[0] < 8 and not refused and not deadline.wait(0.01):
        pass
    release.set()
    for thread in threads:
        thread.join()
    assert refused == [] and most[0] == 8


def test_a_read_parses_only_what_was_heard_recently():
    """A crowded dump lists hundreds of networks heard long ago: they are skipped before parsing, and nothing heard
    in the sweep is lost."""
    def block(n, ago):
        return ("BSS 00:00:00:00:%02x:%02x(on wlan1)\n\tlast seen: %d ms ago\n\tfreq: 5180\n\tsignal: -60.00 dBm\n"
                "\tSSID: n%d\n\tHT capabilities:\n\t\tRX LDPC\n\tRSN:\t * Version: 1\n\t\t * Pairwise ciphers: CCMP\n"
                "\t\t * Authentication suites: SAE\n" % (n >> 8, n & 255, ago, n))
    text = "".join(block(n, 400 if n % 5 == 0 else 20000) for n in range(500))
    kept = wifi.recent(text, 5000)
    assert kept.count("\nBSS ") + kept.startswith("BSS ") == 100
    every = [n for n in wifi.parse_iw_scan(text) if n["last_seen_ms"] <= 5000]
    assert wifi.parse_iw_scan(kept) == every and every[0]["security"] == "WPA3"
