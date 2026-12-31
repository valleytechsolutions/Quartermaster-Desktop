"""Failed LoRa thread creation cannot strand a registered companion or port."""

import threading
from types import SimpleNamespace

import pytest

from qmdesk import lora


def fail_worker(monkeypatch, stage):
    def fail(*args, **kwargs):
        raise RuntimeError("synthetic worker startup failure")

    if stage == "construct":
        monkeypatch.setattr(threading, "Thread", fail)
    else:
        monkeypatch.setattr(threading.Thread, "start", fail)


@pytest.mark.parametrize("kind", [lora.MeshtasticRadio, lora.MeshCoreRadio])
@pytest.mark.parametrize("networked", [False, True])
@pytest.mark.parametrize("stage", ["construct", "start"])
def test_radio_start_failure_closes_and_unregisters_its_port(tmp_path, monkeypatch, kind, networked, stage):
    events, closed, released = [], [], []
    hub = lora.Hub(tmp_path / "logs", on_change=lambda *args: events.append(args))
    monkeypatch.setattr(lora.hardware, "mark_port", lambda *args: None)
    monkeypatch.setattr(lora.hardware, "let_go_port", lambda *args: released.append(args))
    real = "tcp:synthetic:4403" if networked else "synthetic-serial"
    radio = kind(real, real, SimpleNamespace(close=lambda: closed.append(True)), hub)
    fail_worker(monkeypatch, stage)
    assert not hub._add(radio)
    assert not hub.radios and radio.port is None and closed == [True]
    assert radio.state == lora.FAILED and radio._stop.is_set()
    assert events == [("error", radio.error)]
    assert released == ([] if networked else [(real, "lora")])
    radio.stop()  # No attempt to join an unstarted worker.
    hub.stop()


@pytest.mark.parametrize("stage", ["construct", "start"])
def test_discovery_start_failure_stays_stopped_and_is_safe_to_close(tmp_path, monkeypatch, stage):
    hub = lora.Hub(tmp_path / "logs")
    fail_worker(monkeypatch, stage)
    assert hub.start() is False
    assert hub._stop.is_set() and hub._thread is None
    assert "discovery" in hub.error
    hub.stop()


def test_stop_retains_the_discovery_worker_until_it_has_exited(tmp_path):
    hub = lora.Hub(tmp_path / "logs")
    alive, joined = [True], []
    worker = SimpleNamespace(ident=1, join=lambda delay: joined.append(delay), is_alive=lambda: alive[0])
    hub._thread = worker
    hub.stop()
    assert hub._thread is worker and hub._stop.is_set()
    hub.start()
    assert hub._thread is worker and hub._stop.is_set()
    alive[0] = False
    hub.stop()
    assert hub._thread is None and joined == [5, 5]
