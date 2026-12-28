import os
import struct
import threading
import time
from types import SimpleNamespace

import pytest

from quartermaster import ble, config, gnss, hardware
from qmdesk import devices, lora, meshtasticgps, settingspage


def fixed(n, value, signed=False):
    return lora._enc_varint(n << 3 | 5) + struct.pack("<i" if signed else "<I", value)


def position(stamp, source=2, lat=399612000):
    return fixed(1, lat, True) + fixed(2, -829988000, True) + fixed(4, stamp) + lora._ev(5, source)


def node(body, own=123):
    return lora.frame_meshtastic(lora._eb(4, lora._ev(1, own) + lora._eb(3, body)))


def mine():
    return lora.frame_meshtastic(lora._eb(3, lora._ev(1, 123)))


@pytest.mark.parametrize("age,source,lat", [(11, 2, 399612000), (-3, 2, 399612000),
                                          (0, 1, 399612000), (0, 0, 399612000), (0, 2, 910000000)])
def test_old_manual_missing_source_and_invalid_positions_are_rejected(age, source, lat):
    assert meshtasticgps.position(position(1700000000, source, lat), 1700000000 + age) is None


def test_only_own_fresh_position_updates_fix_and_repeats_do_not_renew_it():
    gps = meshtasticgps.GPS("meshtastic:COM7", power=False)
    gps.port = "COM7"
    writes = []
    session = meshtasticgps.Session(gps, SimpleNamespace(write=writes.append), gps.mode)
    body = position(1700000000)
    session.feed(node(body), 100, 1700000002)
    assert not gps.snapshot(100)["valid"]
    session.feed(mine() + node(body, 999), 100, 1700000002)
    assert not gps.snapshot(100)["valid"]
    session.feed(node(body), 100, 1700000002)
    fix = gps.snapshot(100)
    assert fix["valid"] and fix["latitude"] == 39.9612 and fix["age_seconds"] == 2
    assert "satellites" not in fix and "hdop" not in fix and "altMSL" not in fix
    session.feed(node(body), 107, 1700000009)
    assert not gps.snapshot(109)["valid"]
    session.feed(lora.frame_meshtastic(lora._eb(2, body)), 110, 1700000010)
    assert not gps.snapshot(110)["valid"]
    session.poll(110)
    session.poll(120)
    assert len(writes) == 1
    session.feed(lora.frame_meshtastic(lora._ev(7, session.nonce + 1)), 120, 1700000010)
    session.poll(121)
    assert len(writes) == 1
    session.feed(lora.frame_meshtastic(lora._ev(7, session.nonce)), 121, 1700000010)
    session.poll(122)
    assert len(writes) == 2
    with pytest.raises(OSError, match="timed out"):
        session.poll(153)


def test_gps_timestamp_takes_priority_and_optional_metadata_is_preserved():
    body = position(1700000005) + fixed(7, 1700000000) + lora._ev(3, 42) + lora._ev(12, 125) + lora._ev(15, 36)
    report, age, stamp = meshtasticgps.position(body, 1700000008)
    assert age == 8 and stamp == 1700000000
    assert report["mode"] == 3 and report["altMSL"] == 42 and report["hdop"] == 1.25 and report["speed"] == 10


def test_usb_idle_error_keeps_connection_and_source_change_releases_it(monkeypatch):
    import serial
    path = "COM7" if os.name == "nt" else "/dev/ttyACM7"
    gps = meshtasticgps.GPS("meshtastic:" + path, power=False)
    reads, opens, writes = [], [], []

    class Port:
        closed = False
        dtr = False

        def write(self, data):
            writes.append(data)

        def read(self, size):
            reads.append(size)
            if len(reads) == 1:
                raise serial.SerialException("device reports readiness to read but returned no data")
            if len(reads) == 2:
                return mine() + node(position(int(time.time())))
            assert gps.snapshot()["valid"]
            gps.select("off")
            return b""

        def close(self):
            self.closed = True

    port = Port()
    monkeypatch.setattr(serial, "Serial", lambda *a, **k: opens.append(a) or port)
    gps._search(threading.Event())
    assert len(opens) == 1 and port.dtr and port.closed
    assert hardware.port_holder(path) is None and hardware.port_mark(path) is None
    assert not gps.snapshot()["valid"]
    assert writes[0] == lora.WAKE and len(writes) == 2


def test_explicit_source_reserves_port_before_open_and_releases_existing_lora(tmp_path, monkeypatch):
    path = "COM7" if os.name == "nt" else "/dev/ttyACM7"
    real = hardware.serial_key(path)
    source = "meshtastic:" + path
    hub = lora.Hub(tmp_path / "logs", threads=False, gps_source=lambda: source)
    monkeypatch.setattr(hub, "candidates", lambda **kw: [(path, path, real, "303a:1001", "Node")])
    radio = lora.MeshtasticRadio(path, real, SimpleNamespace(close=lambda: None), hub)
    hub.radios[real] = radio
    hardware.hold_port(path, "lora")
    hardware.mark_port(path, "lora")
    hub.scan()
    assert not hub.radios and hardware.port_holder(path) is None
    assert hub.reports[real]["state"] == "gps"
    watch = SimpleNamespace(serial_ports=[{"real": real, "path": path, "native": True, "name": path}])
    assert devices.flash_targets(None, watch, source) == []
    assert hardware.gps_device(source) == real


def test_settings_roundtrip_and_disconnected_source(tmp_path, monkeypatch):
    path = "COM7" if os.name == "nt" else "/dev/ttyACM7"
    source = "meshtastic:" + path
    saved = tmp_path / "config.json"
    saved.write_text('{"gps_source":"%s"}' % source)
    assert config.load(saved)["gps_source"] == source
    for invalid in ("meshtastic:auto", "meshtastic:/etc/passwd", "meshtastic:/dev/../tmp/a", "meshtastic:"):
        assert not config.gps_port(invalid)
    assert source in dict(settingspage.choices_for("gps_source", [("auto", "Auto")], [], source))
    assert source in dict(settingspage.choices_for("gps_source", [], [{"path": path}], "auto"))


def test_arch_permissions_and_missing_bluetooth_service(monkeypatch):
    monkeypatch.setattr(hardware.platform, "freedesktop_os_release", lambda: {"ID": "omarchy", "ID_LIKE": "arch"})
    assert "uucp" in gnss.port_error(PermissionError(13, "Permission denied"))
    assert "reboot" in hardware.serial_permission()
    monkeypatch.setattr(hardware.platform, "freedesktop_os_release", lambda: {"ID": "debian"})
    assert "dialout" in hardware.serial_permission()
    for error in ("org.freedesktop.DBus.Error.ServiceUnknown", "org.freedesktop.DBus.Error.NameHasNoOwner"):
        assert "systemctl enable --now bluetooth" in ble.ble_refusal(error)
