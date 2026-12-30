"""An RTL-SDR that is plugged in wardrives aircraft by itself: at the start of a drive, when it is plugged in during one,
and again after it is pulled out and put back. What it logs goes to WDGWars and Wardrift, never to WiGLE.

Nothing here touches a real stick or the network: rtl_adsb is a pipe the test writes frames to, and the sites are a
list the requests are put on. Everything between them is the real engine."""

import base64
import functools
import gzip
import hashlib
import hmac
import json
import os
import time

import pytest

from quartermaster import accounts, adsb, config, uploads
from quartermaster import engine as wardrive_engine
from quartermaster.engine import Wardrive

from qmdesk import enginefit
from qmdesk.core import DEMO_ADAPTERS, DEMO_START, DemoBle, DemoGps, DemoWorld

from test_sky_fit import airborne

pytestmark = pytest.mark.skipif(os.name == "nt", reason="The live ADS-B decoder uses POSIX ownership and process groups")

enginefit.apply()

FIRST, SECOND = 0xA00001, 0xA00002
NO_SUCH_PID = 4194000       # never a real process: nothing a test starts may be signalled by its number


class Pipe:
    """One run of the stand-in rtl_adsb."""

    def __init__(self, pid, argv):
        self.pid, self.argv, self.ended = pid, list(argv), None
        read, self._write = os.pipe()
        self.stdout = os.fdopen(read, "rb", buffering=0)

    def say(self, *frames):
        os.write(self._write, b"".join(b"*" + frame.hex().encode("ascii") + b";\n" for frame in frames))

    def poll(self):
        return self.ended

    def wait(self, timeout=None):
        return self.ended

    def close(self):
        if self.ended is None:
            self.ended = 0
            os.close(self._write)

    terminate = kill = close


class Stick:
    """What the receiver starts instead of rtl_adsb, and what it asks which sticks are plugged in."""

    def __init__(self, plugged=True):
        self.plugged, self.runs = plugged, []

    def dongles(self):
        return [{"usb_id": "0bda:2838", "product": "RTL2838UHIDIR"}] if self.plugged else []

    def launch(self, argv, **_):
        self.runs.append(Pipe(NO_SUCH_PID + len(self.runs), argv))
        return self.runs[-1]

    def end(self, pid, _signal):
        self.runs[pid - NO_SUCH_PID].close()

    def pull(self):
        """Pulled out of the port: rtl_adsb ends by itself."""
        self.plugged = False
        self.runs[-1].close()

    def close(self):
        for run in self.runs:
            run.close()

    def receiver(self, out):
        return functools.partial(adsb.Receiver, launcher=self.launch,
                                 which=lambda name: "/usr/bin/" + name if name.startswith("rtl_") else None,
                                 dongles=self.dongles, feeds=(), out=out, kill=self.end, poll=0.05,
                                 cpus=lambda: 1, tools=lambda name: None)


@pytest.fixture
def stick():
    made = Stick()
    yield made
    made.close()


def wait(until, seconds=8.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if until():
            return True
        time.sleep(0.02)
    return bool(until())


def over(gps, north=0.05, east=0.05):
    lat, lon = gps.snapshot()["latitude"], gps.snapshot()["longitude"]
    return lat + north, lon + east


def test_a_stick_alone_wardrives_aircraft_and_they_go_to_wdgwars_and_wardrift(stick, tmp_path, monkeypatch):
    gps = DemoGps(DEMO_START)
    cfg = dict(config.load(os.devnull), ble=False, power_guard=False, deep_scan=False, lora=False, auto_upload=False)
    assert cfg["adsb"] == "auto"            # as installed: nothing to turn on
    drive = Wardrive(cfg, gps, root=tmp_path, adapters=[], deep=None, guard=None, display_profile="desktop",
                     receiver=stick.receiver(tmp_path / "run"), sdr=stick.dongles)
    drive.start()
    try:
        # No Wi-Fi adapter and Bluetooth off: the stick alone is a wardrive.
        assert drive.state == "running", drive.error
        assert wait(lambda: len(stick.runs) == 1)
        assert stick.runs[0].argv[-4:] == ["/usr/bin/rtl_adsb", "-d", "0", "-S"]
        lat, lon = over(gps)
        stick.runs[0].say(airborne(FIRST, lat, lon, 35000, 0), airborne(FIRST, lat, lon, 35000, 1))
        assert wait(lambda: drive.aircraft.count == 1)
        assert drive.status()["aircraft"] == 1 and drive.status()["adsb"]["state"] == adsb.RUNNING
    finally:
        drive.stop()
    path = drive.aircraft_path
    assert path is not None and adsb.is_aircraft(path) and path.parent == tmp_path / "logs"
    assert stick.runs[0].ended is not None                  # rtl_adsb never outlives the drive
    plane, = adsb.load(path)["aircraft"]
    assert plane["hex"] == "a00001" and abs(plane["lat"] - lat) < 0.01 and abs(plane["lon"] - lon) < 0.01

    keyfile = tmp_path / "accounts.json"
    accounts.save({"wigle_name": "AIDabc", "wigle_token": "t" * 32, "wdgwars_key": "k" * 64,
                   "wardrift_key": "w" * 40}, keyfile)
    sent = []

    def request(method, url, headers, parts=(), timeout=60, agent=uploads.USER_AGENT):
        sent.append((method, url, dict(headers), list(parts)))
        if url == "https://wdgwars.pl/api/upload":
            return 200, b'{"ok":true,"aircraft_imported":1,"aircraft_already_seen":0}'
        assert url == "https://wardrift.net/v1/ingest/signals"
        return 200, b'{"accepted":true,"capture":{"aircraft_count":1},"adsb_count":1}'
    monkeypatch.setattr(uploads, "_request", request)
    uploader = uploads.Uploader(tmp_path, cfg, accounts_path=keyfile)
    assert uploader.logs() == [path]
    assert uploader.run_pass() is False                     # nothing left to try again
    assert [url for _, url, _, _ in sent] == ["https://wdgwars.pl/api/upload",
                                             "https://wardrift.net/v1/ingest/signals"]
    _, _, headers, parts = sent[0]
    assert headers["X-API-Key"] == "k" * 64 and headers["Content-Type"] == "application/json"
    envelope = json.loads(parts[0])
    expected = hmac.new(b"k" * 64, (envelope["nonce"] + envelope["data"]).encode("ascii"), hashlib.sha256).hexdigest()
    assert hmac.compare_digest(envelope["sig"], expected)
    payload = json.loads(base64.b64decode(envelope["data"]))
    assert payload["networks"] == [] and payload["meshcore_nodes"] == []
    aircraft, = payload["aircraft"]
    assert aircraft["icao"] == "a00001" and abs(aircraft["lat"] - lat) < 0.01
    assert abs(aircraft["lon"] - lon) < 0.01 and aircraft["first_seen"]
    _, _, headers, parts = sent[1]
    assert headers["X-API-Key"] == "w" * 40 and headers["Content-Type"] == "application/gzip"
    assert headers["X-File-Name"] == path.name
    body = json.loads(gzip.decompress(parts[0]))
    assert [item["hex"] for item in body["aircraft"]] == ["a00001"]
    assert uploader.marks(path.name) == {"wigle": "none", "wdgwars": "done", "wardrift": "done"}
    # Sent once: a second pass asks no site again.
    assert uploader.run_pass() is False and len(sent) == 2
    # Asked for by hand, WiGLE still does not get it.
    assert uploads.upload("wigle", path, accounts.load(keyfile)).state == uploads.REJECTED and len(sent) == 2


def test_a_stick_plugged_in_during_a_drive_is_listened_to_and_again_after_it_is_pulled(stick, tmp_path, monkeypatch):
    monkeypatch.setattr(wardrive_engine, "UPKEEP_SECONDS", 0.1)
    monkeypatch.setattr(adsb, "RETRY_SECONDS", 0.2)
    stick.plugged = False
    gps = DemoGps(DEMO_START)
    world = DemoWorld(gps)
    cfg = dict(config.load(os.devnull), power_guard=False, deep_scan=False, lora=False, auto_upload=False)
    drive = Wardrive(cfg, gps, root=tmp_path, adapters=DEMO_ADAPTERS, ble=DemoBle(world), fleet=world.fleet,
                     deep=None, guard=None, display_profile="desktop", receiver=stick.receiver(tmp_path / "run"),
                     sdr=stick.dongles)
    drive.start()
    try:
        assert drive.state == "running", drive.error
        time.sleep(0.5)
        assert drive.aircraft is None and not stick.runs    # no stick: nothing started, nothing retried
        assert drive.status()["adsb"] is None
        stick.plugged = True
        assert wait(lambda: len(stick.runs) == 1), "the stick plugged in during the drive was not noticed"
        lat, lon = over(gps)
        stick.runs[0].say(airborne(FIRST, lat, lon, 35000, 0), airborne(FIRST, lat, lon, 35000, 1))
        assert wait(lambda: drive.aircraft.count == 1)
        stick.pull()
        assert wait(lambda: drive.aircraft.state == adsb.NO_DONGLE)
        assert drive.aircraft.count == 1                    # what was heard is kept
        stick.plugged = True
        assert wait(lambda: len(stick.runs) == 2), "the stick put back was not listened to again"
        assert wait(lambda: drive.aircraft.state == adsb.RUNNING)
        lat2, lon2 = over(gps, -0.05, 0.08)
        stick.runs[1].say(airborne(SECOND, lat2, lon2, 12000, 0), airborne(SECOND, lat2, lon2, 12000, 1))
        assert wait(lambda: drive.aircraft.count == 2)
    finally:
        drive.stop()
    # One file for the whole drive, beside its WiGLE log when it has one, with both aircraft.
    assert sorted(item["hex"] for item in adsb.load(drive.aircraft_path)["aircraft"]) == ["a00001", "a00002"]
    if drive.log_paths:
        assert drive.aircraft_path == adsb.file_for(drive.log_paths[0])
    assert uploads.sites(drive.aircraft_path.name) == ("wdgwars", "wardrift")


def test_aircraft_off_never_takes_the_stick_and_on_waits_for_one(stick, tmp_path):
    gps = DemoGps(DEMO_START)
    world = DemoWorld(gps)
    base = dict(config.load(os.devnull), power_guard=False, deep_scan=False, lora=False, auto_upload=False)

    def made(root, **changes):
        return Wardrive(dict(base, **changes), gps, root=root, adapters=DEMO_ADAPTERS, ble=DemoBle(world),
                        fleet=world.fleet, deep=None, guard=None, display_profile="desktop",
                        receiver=stick.receiver(tmp_path / "run"), sdr=stick.dongles)
    off = made(tmp_path / "off", adsb=False)
    off.start()
    try:
        time.sleep(0.4)
        off._follow_sky()
        assert off.aircraft is None and not stick.runs
    finally:
        off.stop()
    stick.plugged = False
    on = made(tmp_path / "on", adsb=True)
    on.start()
    try:
        assert wait(lambda: on.aircraft is not None and on.aircraft.state == adsb.NO_DONGLE)
        assert not stick.runs
        stick.plugged = True
        assert wait(lambda: len(stick.runs) == 1)
    finally:
        on.stop()
    assert on.aircraft_path is None         # no aircraft heard: no file, and nothing to upload
    assert not list((tmp_path / "on" / "logs").glob(adsb.FILE_GLOB))
