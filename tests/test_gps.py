"""The GPS finds its receiver and says why when it cannot read one (Kal, 2026-12-01: "it detects, it's just not
connecting"). The Hardware page shows the reason for each receiver, and the LoRa search keeps off a port that names
itself a GPS until the GPS has looked at it."""

import os
import threading
import time
from functools import reduce
from operator import xor

import pytest

from quartermaster import gnss, hardware

from qmdesk import lora
from qmdesk.hwpages import gps_ports_words


def sentence(body):
    return ("$%s*%02X\r\n" % (body, reduce(xor, body.encode(), 0))).encode()


GGA = sentence("GPGGA,123519,4807.038,N,01131.000,E,1,08,0.9,545.4,M,46.9,M,,")
RMC = sentence("GPRMC,123519,A,4807.038,N,01131.000,E,022.4,084.4,230394,003.1,W")
GSV = sentence("GPGSV,3,1,11,01,40,083,46,02,17,308,41,12,07,344,39,14,22,228,45")


class FakeSerial:
    """pyserial's module, with Serial() raising what a real port would."""

    def __init__(self, error):
        self.error = error
        self.opened = []

    def Serial(self, path, baud, **kwargs):
        self.opened.append((path, baud))
        raise self.error


def gps_on(paths):
    return gnss.GPS("auto", candidates=lambda: [{"path": p, "label": "u-blox GPS"} for p in paths], power=False)


def test_a_real_serial_receiver_gets_a_fix_and_says_reading():
    pty = pytest.importorskip("pty")
    tty = pytest.importorskip("tty")
    master, slave = pty.openpty()
    tty.setraw(slave)
    name = os.ttyname(slave)
    stop = threading.Event()

    def feed():
        while not stop.is_set():
            os.write(master, GSV + GGA[:20])     # a line split across two reads, between satellite lists
            time.sleep(0.05)
            os.write(master, GGA[20:] + RMC)
            time.sleep(0.2)
    threading.Thread(target=feed, daemon=True).start()
    gps = gnss.GPS(name, power=False)
    worker = threading.Thread(target=gps.run, args=(stop,), daemon=True)
    worker.start()
    try:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not gps.snapshot()["valid"]:
            time.sleep(0.05)
        fix = gps.snapshot()
        assert fix["valid"] and abs(fix["latitude"] - 48.1173) < 1e-3 and name in fix["source"]
        assert gps.why[name] == "reading"
    finally:
        stop.set()
        worker.join(3)
        hardware.mark_port(name, None)
        os.close(master)
        os.close(slave)


def test_a_port_it_cannot_open_says_why():
    gps = gps_on(["/dev/ttyUSB9"])
    fake = FakeSerial(PermissionError(13, "Permission denied"))
    assert gps._try(fake, {"path": "/dev/ttyUSB9"}, "auto", threading.Event()) is False
    assert gps.why["/dev/ttyUSB9"] == hardware.serial_permission("/dev/ttyUSB9")

    import serial
    locked = serial.SerialException("Could not exclusively lock port /dev/ttyUSB9: [Errno 11] Resource "
                                    "temporarily unavailable")
    gps._try(FakeSerial(locked), {"path": "/dev/ttyUSB9"}, "auto", threading.Event())
    assert "another program" in gps.why["/dev/ttyUSB9"]
    busy = serial.SerialException(16, "could not open port /dev/ttyUSB9: [Errno 16] Device or resource busy")
    gps._try(FakeSerial(busy), {"path": "/dev/ttyUSB9"}, "auto", threading.Event())
    assert "gpsd" in gps.why["/dev/ttyUSB9"]


def test_a_port_another_part_of_the_app_holds_says_who(tmp_path):
    path = str(tmp_path / "ttyUSB3")
    open(path, "w").close()
    gps = gps_on([path])
    assert hardware.hold_port(path, "lora")
    try:
        gps._serial(threading.Event())
        assert gps.why[path] == "busy: the LoRa radio search is using it"
    finally:
        hardware.let_go_port(path, "lora")
    hardware.mark_port(path, "node")
    try:
        gps._serial(threading.Event())
        assert "Quartermaster node" in gps.why[path]
    finally:
        hardware.mark_port(path, None)


def test_gpsd_says_when_it_is_not_running(monkeypatch):
    gps = gps_on([])

    def refused(*a, **k):
        raise ConnectionRefusedError(111, "Connection refused")
    monkeypatch.setattr(gnss.socket, "create_connection", refused)
    assert gps._gpsd(threading.Event()) is False
    assert gps.gpsd_state == "not running"


def test_hardware_page_words():
    class Gps:
        why = {"/dev/ttyACM0": "held by another program (gpsd, ModemManager or a serial terminal)"}
        gpsd_state = "running, with no receiver"
    likely = [{"label": "u-blox GPS", "path": "/dev/ttyACM0"}]
    words = gps_ports_words(likely, Gps())
    assert "u-blox GPS on /dev/ttyACM0: held by another program" in words
    assert "gpsd: running, with no receiver." in words
    assert ("gpsd.socket" in words) == (os.name != "nt")
    # With a fix, only the receivers are named.
    assert gps_ports_words(likely, Gps(), valid=True) == "Receivers: u-blox GPS on /dev/ttyACM0"
    assert gps_ports_words([], None) == "No USB GPS seen. gpsd is used if it runs."


def test_lora_search_leaves_a_port_named_gps_to_the_gps(tmp_path, monkeypatch):
    sys_tty, dev = tmp_path / "tty", tmp_path / "dev"
    usb = sys_tty / "ttyUSB0" / "device"
    usb.mkdir(parents=True)
    (usb / "idVendor").write_text("1a86\n")
    (usb / "idProduct").write_text("7523\n")
    (usb / "product").write_text("USB GPS Receiver\n")
    dev.mkdir()
    (dev / "ttyUSB0").write_text("")
    hub = lora.Hub(tmp_path / "logs", gps=lambda: {}, threads=False, sys_usb=tmp_path / "no-usb",
                   sys_tty=sys_tty, dev=dev, by_id=tmp_path / "none")
    hub.tcp_factory = lambda *a, **k: (_ for _ in ()).throw(OSError("refused"))
    asked = []
    monkeypatch.setattr(hub, "probe", lambda path, real, product="": asked.append(real) or False)
    hub.factory = object
    real = os.path.realpath(dev / "ttyUSB0")
    hub.scan()
    hub._seen[real] -= lora.SETTLE_SECONDS + 1
    hub.scan()
    assert asked == []                                       # however long the GPS takes
    assert "left to the GPS" in hub.reports[real]["words"]
    hardware.mark_port(real, "checked")                      # the GPS heard nothing there
    try:
        hub.scan()
        assert asked == [real]
    finally:
        hardware.mark_port(real, None)
    # With the GPS on gpsd, the GPS never looks at serial ports: the search does not wait for it.
    hub._tries.clear()
    hub.gps_source = lambda: "gpsd"
    hub.scan()
    assert asked == [real, real]
