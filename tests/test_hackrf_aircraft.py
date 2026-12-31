"""Generated AVR frames exercise the native receiver; no USB device is opened."""

import json
import os
import sys
import time
from types import SimpleNamespace

import pytest

from qmdesk import hackrf, hackrf_aircraft as native

adsb = native.adsb
SERIAL = "0123456789abcdef0123456789abcdef"
DEVICE = dict(kind="hackrf", serial=SERIAL, port="1-2", label="HackRF")
NOW = 1_800_000_000.0
FRAME = b"*8d4840d6202cc371c32ce0576098;\n"
LINUX = pytest.mark.skipif(sys.platform != "linux", reason="Linux receiver pipes")


class Pipe:
    made = []

    def __init__(self, tools, serial, **kwargs):
        self.serial, self.options = serial, kwargs
        self.error, self.said, self.returncode = "", "", None
        read, write = os.pipe()
        self.stdout = os.fdopen(read, "rb", buffering=0)
        self.writer = os.fdopen(write, "wb", buffering=0)
        self.made.append(self)

    def poll(self):
        return self.returncode

    def stop(self):
        self.writer.close()
        self.returncode = 0 if self.returncode is None else self.returncode

    def close(self):
        self.stop()
        self.stdout.close()

    def stderr_tail(self):
        return {"HackRF": self.said, "Decoder": ""}


def wait_for(condition):
    until = time.monotonic() + 3
    while time.monotonic() < until:
        if condition():
            return
        time.sleep(.01)
    assert condition()


@pytest.fixture
def radio(tmp_path, monkeypatch):
    monkeypatch.setattr(hackrf, "Transport", Pipe)
    monkeypatch.setattr(Pipe, "made", [])
    monkeypatch.setattr(native, "_help", {})
    probes, made, found = [], [], [dict(DEVICE)]

    def probe(transfer, decoder, **kwargs):
        probes.append((transfer, decoder))
        return hackrf.Tools(transfer, decoder)

    monkeypatch.setattr(hackrf, "probe", probe)

    def forbidden():
        raise AssertionError("Native reception must not inspect RTL-SDR availability")

    def make(kind="receiver", **kwargs):
        root = tmp_path / str(len(made))
        root.mkdir()
        gps = SimpleNamespace(snapshot=lambda: {"valid": True, "latitude": 52.0, "longitude": 4.0,
                                               "age_seconds": 0.0, "hdop": 1.0})
        options = dict(serial=SERIAL, hackrfs=lambda: list(found), dongles=forbidden, feeds=(),
                       which=lambda name: "/fake/" + name if name in ("hackrf_transfer", "dump1090-fa") else None,
                       tools=lambda name: "/usr/bin/" + name, clock=lambda: NOW)
        options.update(kwargs)
        if kind == "viewer":
            instance = native.Viewer(root, gps, threads=False, **options)
        else:
            instance = native.Receiver(root, gps, **options)
            instance.prepare(NOW)
        made.append(instance)
        return instance

    yield SimpleNamespace(make=make, found=found, probes=probes)
    for instance in made:
        instance.stop()
    for proc in Pipe.made:
        proc.close()


def tick(instance):
    (instance.step if isinstance(instance, native.Viewer) else instance._tick)()


@LINUX
@pytest.mark.parametrize("kind", ["receiver", "viewer"])
def test_selected_usb_identity_reconnects_without_rtl_or_system_feed(radio, tmp_path, kind):
    feed = tmp_path / "aircraft.json"
    feed.write_text(json.dumps({"now": NOW, "aircraft": [{"hex": "abcdef", "seen": 0, "messages": 10}]}))
    instance = radio.make(kind, serial="", feeds=(feed,))
    tick(instance)
    first = instance.proc
    assert first.serial == SERIAL and instance.feed is None
    assert "taskset" not in " ".join(first.options["prefix"])
    radio.found[:] = [dict(DEVICE, serial="f" * 32)]
    tick(instance)
    tick(instance)
    assert first.stdout.closed and instance.proc is None and instance.state == adsb.NO_DONGLE
    radio.found[:] = [dict(DEVICE)]
    tick(instance)
    assert instance.proc is not first and instance.proc.serial == SERIAL
    assert len(radio.probes) == 1


@LINUX
@pytest.mark.parametrize("waiting", ["decoded", "pipe"])
@pytest.mark.parametrize("counting", [True, False])
def test_final_accepted_frames_are_saved_and_counting_gate_is_preserved(radio, monkeypatch, waiting, counting):
    instance = radio.make(gate=lambda: counting)
    tick(instance)
    proc = instance.proc
    if waiting == "decoded":
        proc.writer.write(FRAME * 2)
        wait_for(lambda: instance.decoder.frames == 2)
    else:
        stop = proc.stop

        def final_batch():
            if not proc.writer.closed:
                proc.writer.write(FRAME * 2)
            stop()

        monkeypatch.setattr(proc, "stop", final_batch)
    assert instance.count == 0
    instance.stop()
    saved = instance.finish()
    assert instance.decoder is None and proc.stdout.closed
    if counting:
        assert adsb.load(saved)["aircraft"][0]["hex"] == "4840d6"
        assert adsb.summary_path(saved).exists()
    else:
        assert saved is None and instance.count == 0


@LINUX
def test_viewer_shares_frames_and_closes_without_stopping_the_drive(radio):
    receiver = radio.make()
    tick(receiver)
    viewer = radio.make("viewer", drive=lambda: SimpleNamespace(aircraft=receiver))
    viewer.step()
    receiver.proc.writer.write(FRAME * 2)
    wait_for(lambda: receiver.decoder.frames == 2)
    tick(receiver)
    viewer.step()
    assert viewer.shared and viewer.proc is None and len(Pipe.made) == 1
    assert receiver.count == 1 and len(viewer.seen) == 1
    assert "HackRF" in viewer.status()["detail"]
    viewer.stop()
    assert receiver.proc.poll() is None and receiver.tap is None


@LINUX
@pytest.mark.parametrize("kind", ["receiver", "viewer"])
@pytest.mark.parametrize("problem", ["missing", "multiple", "tools", "capability"])
def test_unavailable_sources_explain_the_failure_without_starting(radio, monkeypatch, kind, problem):
    options = {}
    if problem == "missing":
        radio.found.clear()
    elif problem == "multiple":
        radio.found.append(dict(DEVICE, serial="f" * 32))
        options["serial"] = ""
    elif problem == "tools":
        options["which"] = lambda _: None
    else:
        def fail(*_, **kwargs):
            raise hackrf.Unavailable("The decoder is incompatible")
        monkeypatch.setattr(hackrf, "probe", fail)
    instance = radio.make(kind, **options)
    tick(instance)
    tick(instance)
    assert not Pipe.made
    assert {"missing": "usb mode", "multiple": "unique", "tools": "dump1090-fa", "capability": "incompatible"}[
        problem] in instance.status()["detail"].lower()


@LINUX
@pytest.mark.parametrize("kind", ["receiver", "viewer"])
def test_permission_failure_and_stop_during_probe_are_bounded(radio, monkeypatch, kind):
    instance = radio.make(kind)
    tick(instance)
    proc = instance.proc
    proc.said, proc.returncode = "LIBUSB_ERROR_ACCESS permission denied", 7
    proc.writer.close()
    tick(instance)
    assert instance.state == adsb.DENIED and proc.stdout.closed
    assert not hasattr(proc, "pid")
    other = radio.make(kind)

    def cancelled(transfer, decoder, **kwargs):
        other._stop.set()
        return hackrf.Tools(transfer, decoder)

    monkeypatch.setattr(hackrf, "probe", cancelled)
    tick(other)
    assert other.proc is None and len(Pipe.made) == 1


def test_defaults_and_unsupported_platform_never_enable_native_usb(monkeypatch):
    monkeypatch.setattr(native, "WINDOWS", False)  # A platform without either native receiver backend.
    assert native.source({}) == "auto" and native.drive_options({}) == {}
    monkeypatch.setattr(native, "LINUX", False)
    assert not native.enabled({"adsb_source": "hackrf"})
    assert native.drive_options({"adsb_source": "hackrf", "adsb_hackrf_serial": SERIAL}) == {}
