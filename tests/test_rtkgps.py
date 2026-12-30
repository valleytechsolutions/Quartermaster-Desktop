import os
import threading
import time
from types import SimpleNamespace

import pytest

from quartermaster import config, gnss, hardware
from qmdesk import devices, rtkgps, rtkconfig, settingspage


def gga(quality=1, age="", station=""):
    return rtkgps.command("GNGGA,123519.100,4807.038,N,01131.000,E,%s,20,0.9,545.4,M,46.9,M,%s,%s" %
                          (quality, age, station))


RMC = rtkgps.command("GNRMC,123519.125,A,4807.038,N,01131.000,E,2.4,84.4,230394,,,A")
REPLIES = ("PQTMVERNO,LG290P03AANR02A02S,2026/05/07,10:08:43", "PQTMCFGRCVRMODE,OK,1",
           "PQTMCFGPROT,OK,1,1,00000007,00000007")


@pytest.mark.parametrize("quality,name", [(1, "Standalone GNSS"), (2, "Differential GNSS"),
                                         (4, "RTK fixed"), (5, "RTK float")])
def test_quality_and_corrections_survive_rmc_but_expire_independently(quality, name):
    gps = gnss.GPS(power=False)
    gps.update(gnss.nmea_fix(gga(quality, "1.2", "0042")), now=100)
    gps.update(gnss.nmea_fix(RMC), now=101)
    fix = gps.snapshot(102)
    assert fix["valid"] and fix["fix_quality"] == name
    assert fix["correction_age"] == 1.2 and fix["station_id"] == "0042"
    assert fix["altMSL"] == 545.4 and fix["altHAE"] == pytest.approx(592.3)
    assert fix["utc"].endswith("19.125000+00:00") and fix["track"] == 84.4
    gps.update(gnss.nmea_fix(RMC), now=111)
    fix = gps.snapshot(111)
    assert fix["valid"] and fix["fix_quality"] == "GNSS fix"
    assert not {"quality", "station_id", "correction_age", "altMSL", "satellites"}.intersection(fix)
    assert not gps.snapshot(122)["valid"]


def test_standalone_clears_old_corrections_and_gst_never_renews_position():
    gps = gnss.GPS(power=False)
    gps.update(gnss.nmea_fix(gga(4, "1", "9")), now=100)
    gps.update(gnss.nmea_fix(gga()), now=101)
    assert gps.snapshot(101)["correction_age"] is None
    assert gps.snapshot(101)["station_id"] is None
    gst = rtkgps.command("GNGST,123519.100,0.1,0.2,0.3,0.4,0.5,0.6,0.7")
    gps.update(gnss.nmea_fix(gst), now=109)
    assert gps.snapshot(109)["epx"] == 0.6
    assert gps.snapshot(109)["epy"] == 0.5
    assert gps.snapshot(109)["epv"] == 0.7
    assert gps.snapshot(109)["age_seconds"] == 8
    assert not gps.snapshot(112)["valid"]
    assert "epx" not in gps.snapshot(112)
    gps.update({"class": "TPV", "mode": 2, "lat": 1, "lon": 2, "hdop": float("nan"),
                "altMSL": "oops", "quality": 99, "correction_age": -1, "station_id": [], "epx": True}, now=120)
    assert not {"hdop", "altMSL", "quality", "correction_age", "station_id", "epx"}.intersection(gps.snapshot(120))


@pytest.mark.parametrize("quality", [0, 6, 7, 8])
def test_invalid_or_estimated_fix_is_not_presented_as_live_gnss(quality):
    gps = gnss.GPS(power=False)
    gps.update(gnss.nmea_fix(gga(quality)), now=100)
    assert not gps.snapshot(100)["valid"]


def test_lg290p_selection_roundtrip_and_reserves_port(tmp_path):
    path = "COM7" if os.name == "nt" else "/dev/ttyACM7"
    source = "lg290p:" + path
    saved = tmp_path / "config.json"
    config.save(dict(config.load(saved), gps_source=source), saved)
    assert config.load(saved)["gps_source"] == source
    assert hardware.gps_device(source) == hardware.serial_key(path)
    watch = SimpleNamespace(serial_ports=[{"real": hardware.serial_key(path), "path": path,
                                          "native": True, "name": path}])
    assert devices.flash_targets(None, watch, source) == []
    assert source in dict(settingspage.choices_for("gps_source", [("auto", "Auto")], [], source))
    assert source in dict(settingspage.choices_for("gps_source", [], [{"path": path}], "auto"))
    for invalid in ("lg290p:", "lg290p:auto", "lg290p:/etc/passwd", "lg290p:/dev/../etc/passwd"):
        assert not config.gps_port(invalid)
    assert rtkgps.GPS(source, power=False)._ports()[0]["bauds"][0] == 460800


def test_corrections_require_identified_rover_and_use_only_owned_port(monkeypatch):
    clients, writes = [], []

    class Client:
        def __init__(self, settings, getter):
            self.stopped, self.started, self.getter = False, False, getter
            clients.append(self)

        def start(self):
            self.started = True

        def take(self):
            return [b"verified-correction-frame"]

        def cancel(self):
            self.stopped = True

        def is_alive(self):
            return not self.stopped

    monkeypatch.setattr(rtkgps.ntrip, "Client", Client)
    gps = rtkgps.GPS("lg290p:COM7", power=False,
                    corrections=dict(rtkconfig.DEFAULTS, enabled=True, host="localhost", mountpoint="RTCM"))
    port = SimpleNamespace(write=lambda data: writes.append(data) or len(data))
    candidate = {"path": "COM7"}
    gps.serial_received(port, candidate, 460800, gga(), gnss.nmea_fix(gga()))
    assert len(writes) == 3 and all(b",W" not in line for line in writes)
    assert clients == []
    for body in REPLIES[:2]:
        gps.serial_received(port, candidate, 460800, rtkgps.command(body), None)
    assert clients == []
    gps.serial_received(port, candidate, 460800, rtkgps.command(REPLIES[2]), None)
    assert len(clients) == 1 and clients[0].started
    assert writes[-1] == b"verified-correction-frame"
    assert clients[0].getter() == gga()
    gps.configure_rtk(dict(rtkconfig.DEFAULTS))
    count = len(writes)
    gps.serial_received(port, candidate, 460800, b"", None)
    assert clients[0].stopped and gps.client is None and len(writes) == count
    gps.serial_closed()
    assert not gps.snapshot()["valid"] and gps.current_gga() is None
    assert gps.snapshot()["receiver"] == {}


def test_base_mode_or_disabled_rtcm_never_connects(monkeypatch):
    monkeypatch.setattr(rtkgps.ntrip, "Client", lambda *a: pytest.fail("Must not connect"))
    gps = rtkgps.GPS("lg290p:COM7", power=False,
                    corrections=dict(rtkconfig.DEFAULTS, enabled=True, host="localhost", mountpoint="RTCM"))
    port = SimpleNamespace(write=lambda data: len(data))
    for mode, protocol in (("2", "00000007"), ("1", "00000003")):
        for body in (REPLIES[0], "PQTMCFGRCVRMODE,OK," + mode, "PQTMCFGPROT,OK,1,1," + protocol):
            gps.serial_received(port, {"path": "COM7"}, 460800, rtkgps.command(body), None)
        assert gps.snapshot()["corrections"]["state"] == "waiting"
        gps.serial_closed()


def test_repeated_serial_sessions_release_port_and_invalidate_fix(monkeypatch):
    import serial
    path = "COM7" if os.name == "nt" else "/dev/ttyACM7"
    gps = rtkgps.GPS("lg290p:" + path, power=False)
    observed = []
    port = None

    class Port:
        in_waiting = 4096

        def __init__(self, name, baud, **kw):
            assert name == path and baud == 460800
            self.reads, self.closed, self.writes = 0, False, []

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.closed = True

        def write(self, data):
            self.writes.append(data)
            return len(data)

        def read(self, size):
            self.reads += 1
            if self.reads == 1:
                return gga() + b"".join(rtkgps.command(body) for body in REPLIES) + RMC
            fix = gps.snapshot()
            observed.append(fix)
            assert fix["valid"] and fix["receiver"]["model"] == "LG290P"
            assert fix["quality"] == 1 and fix["altMSL"] == 545.4
            assert hardware.port_holder(path) == "gps"
            gps.select("off")
            return b""

    def factory(*args, **kwargs):
        nonlocal port
        port = Port(*args, **kwargs)
        return port

    monkeypatch.setattr(serial, "Serial", factory)
    try:
        for _ in range(100):
            gps.select("lg290p:" + path)
            gps._serial(threading.Event())
            assert port.closed and len(port.writes) == 3
            assert hardware.port_holder(path) is None
            fix = gps.snapshot()
            assert not fix["valid"] and fix["source"] == "none" and fix["receiver"] == {}
        assert len(observed) == 100
    finally:
        hardware.mark_port(path, None)


def test_gga_for_virtual_base_expires(monkeypatch):
    gps = rtkgps.GPS("auto", power=False)
    monkeypatch.setattr(rtkgps.time, "monotonic", lambda: 100)
    gps.serial_received(None, {}, 460800, gga(), gnss.nmea_fix(gga()))
    assert gps.current_gga() == gga()
    monkeypatch.setattr(rtkgps.time, "monotonic", lambda: 111)
    assert gps.current_gga() is None


def test_rtk_description_does_not_claim_accuracy():
    gps = rtkgps.GPS(power=False)
    gps.update(gnss.nmea_fix(gga(4, "1", "42")))
    words = rtkgps.description(gps.snapshot())
    assert "RTK fixed" in words and "1.0 s" in words and "42" in words
    assert "centimet" not in words
    gps.serial_closed()
    assert "RTK fixed" not in rtkgps.description(gps.snapshot())


def test_disconnected_selected_receiver_explains_missing_usb_port():
    from qmdesk.hwpages import gps_ports_words
    path = "COM7" if os.name == "nt" else "/dev/ttyACM7"
    gps = rtkgps.GPS("lg290p:" + path, power=False)
    gps.why[path] = "gone: unplugged"
    assert "Selected LG290P port: " + path in gps_ports_words([], gps)
    assert "unplugged" in gps_ports_words([], gps)
    gps.receiver = {"model": "LG290P", "firmware": "LG290PTEST", "rover": False}
    gps.configure_rtk(dict(rtkconfig.DEFAULTS, enabled=True, host="localhost", mountpoint="RTCM"))
    assert "not in rover mode" in rtkgps.description(gps.snapshot())


def test_repeated_settings_changes_keep_one_stalled_worker_and_gps_responsive(monkeypatch):
    entered = [threading.Event(), threading.Event()]
    release = [threading.Event(), threading.Event()]
    clients, calls, writes, sockets = [], [], [], []
    original = rtkgps.ntrip.Client

    class Socket:
        closed = False

        def close(self):
            self.closed = True

    def factory(settings, getter):
        index = len(clients)
        assert index < 2  # repeated replacement requests must not create resolver threads

        def connector(address, timeout):
            calls.append(address)
            entered[index].set()
            assert release[index].wait(5)
            sock = Socket()
            sockets.append(sock)
            return sock

        client = original(settings, getter, connector=connector)
        clients.append(client)
        return client

    monkeypatch.setattr(rtkgps.ntrip, "Client", factory)
    options = dict(rtkconfig.DEFAULTS, enabled=True, host="caster.example", mountpoint="RTCM", tls=False)
    gps = rtkgps.GPS("lg290p:COM7", power=False, corrections=options)
    gps.receiver = {"model": "LG290P", "rover": True, "rtcm_input": True}
    gps.queried = True
    port = SimpleNamespace(write=lambda data: writes.append(data) or len(data))
    try:
        gps.serial_received(port, {"path": "COM7"}, 460800, b"", None)
        assert entered[0].wait(1)
        began = time.monotonic()
        for index in range(100):
            gps.configure_rtk(dict(options, host=f"caster{index}.example"))
            gps.serial_received(port, {"path": "COM7"}, 460800, gga(), gnss.nmea_fix(gga()))
            gps.update(gnss.nmea_fix(gga()))
            assert gps.snapshot()["valid"]
        assert time.monotonic() - began < 1
        assert len(clients) == len(calls) == 1 and not writes
        assert gps.client is None and gps.retiring_client is clients[0]
        assert clients[0].gga() is None  # an obsolete worker cannot fetch a newer generation's position
        assert "Closing previous" in gps.snapshot()["corrections"]["message"]
        release[0].set()
        clients[0].worker.join(1)
        assert not clients[0].is_alive()
        gps.serial_received(port, {"path": "COM7"}, 460800, b"", None)
        assert entered[1].wait(1)
        assert len(clients) == 2 and clients[1].settings["host"] == "caster99.example"
        began = time.monotonic()
        gps.select("off")
        gps.serial_closed()
        assert time.monotonic() - began < 0.5
        assert gps.retiring_client is clients[1] and not gps.snapshot()["valid"]
    finally:
        for event in release:
            event.set()
        for client in clients:
            client.stop(timeout=1)
    assert all(not client.is_alive() for client in clients)
    assert all(sock.closed for sock in sockets)
