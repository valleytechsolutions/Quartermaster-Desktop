"""HackRF reader startup/stop failures with inert transports, on every platform."""

import io
import threading
from types import SimpleNamespace

import pytest

from qmdesk import hackrf_aircraft as native


SERIAL = "0123456789abcdef0123456789abcdef"


class Transport:
    def __init__(self, stoppable=True):
        self.stdout = io.BytesIO()
        self.stoppable, self.closed = stoppable, False
        self.returncode = None
        self.error = ""
        self.stops = 0

    def stop(self):
        self.stops += 1
        if self.stoppable:
            self.returncode = 0

    def poll(self):
        return self.returncode

    def close(self):
        assert self.returncode is not None
        self.closed = True
        self.stdout.close()


def subject(tmp_path, monkeypatch, kind, process):
    made = []
    monkeypatch.setattr(native, "LINUX", True)
    monkeypatch.setattr(native, "tools", lambda *args, **kwargs: object())
    monkeypatch.setattr(native.hackrf, "Transport", lambda *args, **kwargs: made.append(process) or process)
    gps = SimpleNamespace(snapshot=lambda: {"valid": False})
    cls = native.Receiver if kind == "receiver" else native.Viewer
    session = cls(tmp_path, gps, serial=SERIAL,
                  hackrfs=lambda: [{"kind": "hackrf", "serial": SERIAL}], tools=lambda _: None)
    return session, made


@pytest.mark.parametrize("kind", ["receiver", "viewer"])
@pytest.mark.parametrize("stage", ["construct", "start"])
def test_failed_reader_start_closes_transport_without_joining_unstarted_thread(tmp_path, monkeypatch, kind, stage):
    process = Transport()
    session, made = subject(tmp_path, monkeypatch, kind, process)

    def fail(*args, **kwargs):
        raise RuntimeError("synthetic reader startup failure")

    if stage == "construct":
        monkeypatch.setattr(threading, "Thread", fail)
    else:
        monkeypatch.setattr(threading.Thread, "start", fail)
    session._connect()
    assert len(made) == 1 and process.closed
    assert session.proc is None and session._listener is None
    assert session.state == native.adsb.FAILED and "reader" in session.status()["detail"]
    assert session._failed_at is not None and not session._ending
    assert session._open_native() is None  # Ordinary retry delay still applies.


@pytest.mark.parametrize("kind", ["receiver", "viewer"])
def test_failed_reader_start_retains_an_unstopped_transport_until_retry(tmp_path, monkeypatch, kind):
    process = Transport(stoppable=False)
    session, made = subject(tmp_path, monkeypatch, kind, process)

    def fail(*args, **kwargs):
        raise RuntimeError("synthetic reader startup failure")

    monkeypatch.setattr(threading.Thread, "start", fail)
    session._connect()
    assert session.proc is process and session._ending and not process.closed
    assert "still stopping" in session.status()["detail"]
    assert session._open_native() is None
    retry = session._watch if kind == "receiver" else session._connect
    retry()
    assert session.proc is process and len(made) == 1
    process.stoppable = True
    retry()
    assert process.closed and session.proc is None and not session._ending
    assert len(made) == 1


@pytest.mark.parametrize("kind", ["receiver", "viewer"])
def test_cleanup_retains_a_reader_until_it_releases_the_transport_stream(tmp_path, monkeypatch, kind):
    process = Transport()
    session, _ = subject(tmp_path, monkeypatch, kind, process)
    alive = [True]
    reader = SimpleNamespace(ident=1, join=lambda _: None, is_alive=lambda: alive[0])
    session.proc, session._listener = process, reader
    session._end()
    assert session.proc is process and session._listener is reader and not process.closed
    alive[0] = False
    session._end()
    assert session.proc is None and session._listener is None and process.closed
