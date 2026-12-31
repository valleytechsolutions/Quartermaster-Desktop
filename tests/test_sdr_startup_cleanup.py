"""Receiver identity and bounded check startup cleanup; no real radio is opened."""

import subprocess
import threading
from types import SimpleNamespace

import pytest

from qmdesk import sdrcheck, sdrtools


STICK = {"port": "usb-a", "serial": "receiver-a", "usb_id": "0bda:2838", "label": "NESDR", "ready": True}


def tools(name):
    return "rtl_test" if name == "rtl_test" else None


@pytest.mark.parametrize("replacement", [[], [dict(STICK, port="usb-b", serial="receiver-b")]])
def test_hotplug_between_claim_and_launch_never_checks_a_replacement(monkeypatch, replacement):
    inventory = iter(([dict(STICK)], replacement))
    ctl = SimpleNamespace(stick_job=None, demo=False, sensor_dongles=lambda: next(inventory))
    launched = []
    monkeypatch.setattr(sdrtools, "holders", lambda *args: [])
    why = sdrtools.start_job(ctl, launcher=lambda *a, **kw: launched.append(a), which=tools)
    assert "connections changed" in why
    assert not launched
    assert ctl.stick_job.state == "failed"
    assert ctl.stick_job.device == STICK


class Lines(sdrcheck._DemoLines):
    closed = False

    def close(self):
        self.closed = True


class Process(sdrcheck.DemoProcess):
    def __init__(self, args, **kwargs):
        super().__init__(args, **kwargs)
        self.stdout = Lines(self)
        self.ends = []

    def terminate(self):
        self.ends.append("terminate")
        super().terminate()

    def kill(self):
        self.ends.append("kill")
        super().kill()


@pytest.mark.parametrize("failed_worker", ["stick-check", "stick-check-end"])
def test_worker_start_failure_reaps_process_and_any_started_reader(monkeypatch, failed_worker):
    process = Process(["rtl_test"])
    original = threading.Thread.start

    def start(thread):
        if thread.name == failed_worker:
            raise RuntimeError("synthetic thread exhaustion")
        return original(thread)

    monkeypatch.setattr(threading.Thread, "start", start)
    job = sdrcheck.Job(0, launcher=lambda *a, **kw: process, which=tools)
    assert not job.start()
    assert job.state == "failed" and "workers" in job.error
    assert process.poll() is not None and process.ends == ["terminate"]
    assert process.stdout.closed and not job._threads
    job.stop()  # Cleanup remains safe with an unstarted Thread in the failure path.


def test_unreaped_failed_start_keeps_ownership_and_can_be_stopped_again(monkeypatch):
    class Stuck(Process):
        def terminate(self):
            self.ends.append("terminate")

        def kill(self):
            self.ends.append("kill")

        def wait(self, timeout=None):
            if self.returncode is None:
                raise subprocess.TimeoutExpired("synthetic rtl_test", timeout)
            return self.returncode

    process = Stuck(["rtl_test"])
    monkeypatch.setattr(threading.Thread, "start", lambda _: (_ for _ in ()).throw(RuntimeError("no worker")))
    job = sdrcheck.Job(0, launcher=lambda *a, **kw: process, which=tools)
    assert not job.start()
    assert job.state == "running" and "remains in use" in job.error
    assert job.status()["level"] == "warn"
    ctl = SimpleNamespace(stick_job=job)
    assert "still stopping" in sdrtools.start_job(ctl)

    holder = sdrtools.Holder(sdrtools.CHECK, 0, False, job.stop, "being checked")
    ctl.sensor_dongles = lambda: [STICK]
    monkeypatch.setattr(sdrtools, "holders", lambda *args: [holder] if job.state == "running" else [])
    index, why = sdrtools.claim(ctl, sdrtools.RADIO)
    assert index is None and "still stopping" in why
    process.returncode = 0
    job.stop()
    assert job.state == "failed" and not job._threads


def test_eof_reaps_the_process_before_releasing_its_receiver():
    process = Process(["rtl_test"], finite=True)
    job = sdrcheck.Job(0, launcher=lambda *a, **kw: process, which=tools)
    try:
        assert job.start()
        for thread in job._threads:
            if thread.name == "stick-check":
                thread.join(2)
        assert job.state == "done"
        assert process.poll() is not None and process.stdout.closed
    finally:
        job.stop()
