"""Native aircraft lifetime tests use in-memory streams and inert fake processes."""
import io
import os
import threading
from types import SimpleNamespace

import pytest
from quartermaster import adsb, skyview


class Process:
    def __init__(self, terminate_error=False, kill_error=False):
        self.stdout = io.BytesIO()
        self.alive = True
        self.calls = []
        self.terminate_error, self.kill_error = terminate_error, kill_error
    def poll(self): return None if self.alive else 0
    def terminate(self):
        self.calls.append("terminate")
        if self.terminate_error: raise OSError("synthetic termination error")
        self.alive = False
    def kill(self):
        self.calls.append("kill")
        if self.kill_error: raise OSError("synthetic kill error")
        self.alive = False
    def wait(self, timeout=None):
        self.calls.append("wait")
        assert not self.alive
        return 0


@pytest.fixture(autouse=True)
def native_children(monkeypatch):
    monkeypatch.setattr(adsb, "os", SimpleNamespace(**dict(vars(os), name="nt")))
    monkeypatch.setattr(adsb, "_children", set())
    monkeypatch.setattr(adsb, "rtl_command", lambda binary, prefix=(): [binary, "-d", "synthetic"])
    yield
    assert not adsb._children


def test_termination_failure_escalates_and_reaps_the_same_child():
    process = Process(terminate_error=True)
    adsb._children.add(process)
    assert adsb.end(process) is True
    assert process.calls == ["terminate", "kill", "wait"] and not adsb._children


def test_unconfirmed_stop_keeps_child_owned_until_a_later_retry():
    process = Process(terminate_error=True, kill_error=True)
    adsb._children.add(process)
    assert adsb.end(process) is False and process in adsb._children
    process.kill_error = False
    assert adsb.end(process) is True and not adsb._children


def subject(tmp_path, kind, process):
    gps = SimpleNamespace(snapshot=lambda: {"valid": False})
    cls = adsb.Receiver if kind == "receiver" else skyview.Viewer
    return cls(tmp_path, gps, launcher=lambda *a, **kw: process, out=tmp_path / "runtime", tools=lambda _: None,
               cpus=lambda: 1)


@pytest.mark.parametrize("kind", ["receiver", "viewer"])
@pytest.mark.parametrize("stage", ["construct", "start"])
def test_reader_start_failure_reaps_child_without_joining_unstarted_thread(tmp_path, monkeypatch, kind, stage):
    process = Process()
    session = subject(tmp_path, kind, process)
    def fail(*args, **kwargs): raise RuntimeError("synthetic reader startup failure")
    if stage == "construct":
        monkeypatch.setattr(threading, "Thread", fail)
    else:
        monkeypatch.setattr(threading.Thread, "start", fail)
    with pytest.raises(OSError, match="reader could not start"):
        session._listen("synthetic.exe")
    assert not process.alive and process.stdout.closed
    assert session.proc is None and session._listener is None


@pytest.mark.parametrize("kind", ["receiver", "viewer"])
def test_late_native_launch_is_reaped_after_stop_and_cannot_start_replacement(tmp_path, monkeypatch, kind):
    process = Process()
    session = subject(tmp_path, kind, process)
    entered, release = threading.Event(), threading.Event()
    errors = []
    def launch(*args, **kwargs):
        entered.set()
        assert release.wait(3)
        return process
    session.launcher = launch
    def listen():
        try: session._listen("synthetic.exe")
        except BaseException as exc: errors.append(exc)
    worker = threading.Thread(target=listen)
    session._thread = worker
    worker.start()
    real_join = worker.join
    try:
        assert entered.wait(2)
        monkeypatch.setattr(worker, "join", lambda *a, **kw: None)
        session.stop()
        assert session._thread is worker
        with pytest.raises(RuntimeError, match="still stopping"):
            session.start(1800000000) if kind == "receiver" else session.start()
    finally:
        release.set()
        real_join(3)
    assert not worker.is_alive() and not errors
    assert session.proc is None and not process.alive and process.stdout.closed


@pytest.mark.parametrize("kind", ["receiver", "viewer"])
def test_stop_during_command_preparation_does_not_launch(tmp_path, monkeypatch, kind):
    process = Process()
    session = subject(tmp_path, kind, process)
    def command(*args):
        session._stop.set()
        return ["synthetic.exe"]
    monkeypatch.setattr(adsb, "rtl_command", command)
    session.launcher = lambda *a, **kw: pytest.fail("launched after cancellation")
    session._listen("synthetic.exe")
    assert session.proc is None


@pytest.mark.parametrize("kind", ["receiver", "viewer"])
def test_session_retains_process_when_native_stop_cannot_confirm_exit(tmp_path, kind):
    process = Process(terminate_error=True, kill_error=True)
    session = subject(tmp_path, kind, process)
    session.proc = process
    adsb._children.add(process)
    assert session._end() is False and session.proc is process
    process.kill_error = False
    assert session._end() is True and session.proc is None
