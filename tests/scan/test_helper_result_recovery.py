"""Retry only completed scans' read-only results, within the original budget."""
import errno
import subprocess
import threading
from types import SimpleNamespace

import pytest

from quartermaster.radio import managed_scan
from tests.scan.radiod_fixture import radiod


@pytest.fixture
def session():
    identity = {"phy": "phy1", "mac": "02:00:00:00:00:01", "ifindex": 1}
    entry = {"identity": identity, "settled": False,
             "events": SimpleNamespace(discard=lambda: None, wait=lambda *_: True)}
    subject = radiod.Session.__new__(radiod.Session)
    subject.closed, subject.stopping = False, threading.Event()
    subject.exclusives = {"wlan1": entry}
    subject.helper = SimpleNamespace(lock=threading.Lock(), exclusive={"phy1": entry})
    calls = []

    def run(tool, *words, **kwargs):
        calls.append((words, kwargs["timeout"]))
        return 0, "synthetic scan result", ""

    subject.system = SimpleNamespace(scan_identity=lambda _: dict(identity), run=run)
    return subject, entry, calls


@pytest.mark.parametrize("terminal", [True, False, OSError(errno.ETIMEDOUT, "synthetic timeout")])
def test_timed_out_trigger_requires_real_completion_and_is_never_repeated(session, terminal):
    subject, entry, calls = session
    original = subject.system.run

    def run(tool, *words, **kwargs):
        if "trigger" in words:
            calls.append((words, kwargs["timeout"]))
            raise subprocess.TimeoutExpired("synthetic trigger", 3)
        return original(tool, *words, **kwargs)

    def wait(*_):
        if isinstance(terminal, Exception):
            raise terminal
        return terminal

    subject.system.run, entry["events"].wait = run, wait
    if terminal is True:
        assert subject._exclusive_scan_result("wlan1", ["dev", "wlan1", "scan"], entry)[0] == 0
    else:
        with pytest.raises(radiod.Refused, match="aborted" if terminal is False else "trigger timed out"):
            subject._exclusive_scan_result("wlan1", ["dev", "wlan1", "scan"], entry)
    assert sum("trigger" in words for words, _ in calls) == 1
    assert sum("dump" in words for words, _ in calls) == int(terminal is True)


@pytest.mark.parametrize("failures", [1, 2])
def test_read_only_result_retry_is_bounded_and_does_not_retrigger(session, failures):
    subject, entry, calls = session
    original, dumps = subject.system.run, []

    def run(tool, *words, **kwargs):
        if "dump" in words:
            dumps.append(kwargs["timeout"])
            if len(dumps) <= failures:
                raise subprocess.TimeoutExpired("synthetic dump", kwargs["timeout"])
        return original(tool, *words, **kwargs)

    subject.system.run = run
    if failures == 1:
        assert subject._exclusive_scan_result("wlan1", ["dev", "wlan1", "scan"], entry)[0] == 0
    else:
        with pytest.raises(radiod.Refused, match="results timed out"):
            subject._exclusive_scan_result("wlan1", ["dev", "wlan1", "scan"], entry)
    assert len(dumps) == 2 and sum("trigger" in words for words, _ in calls) == 1
    assert entry["settled"]


def test_result_retry_cannot_extend_transaction_deadline(session, monkeypatch):
    subject, entry, _ = session
    now, dumps = [0.0], []
    monkeypatch.setattr(radiod.time, "monotonic", lambda: now[0])

    def wait(*_):
        now[0] = 19.0
        return True

    def run(tool, *words, **kwargs):
        if "dump" in words:
            dumps.append(kwargs["timeout"])
            now[0] += kwargs["timeout"]
            raise subprocess.TimeoutExpired("synthetic dump", kwargs["timeout"])
        return 0, "", ""

    subject.system.run, entry["events"].wait = run, wait
    with pytest.raises(radiod.Refused, match="results timed out"):
        subject._exclusive_scan_result("wlan1", ["dev", "wlan1", "scan"], entry)
    assert dumps == [3.0, 1.0] and now[0] == radiod.SCAN_TIMEOUT + 3


@pytest.mark.parametrize("change", ["stopping", "identity"])
def test_completed_result_is_fenced_against_stop_and_interface_reuse(session, change):
    subject, entry, calls = session

    def wait(*_):
        if change == "stopping":
            subject.stopping.set()
        else:
            subject.system.scan_identity = lambda _: dict(entry["identity"], ifindex=99)
        return True

    entry["events"].wait = wait
    with pytest.raises(radiod.Refused):
        subject._exclusive_scan_result("wlan1", ["dev", "wlan1", "scan"], entry)
    assert not any("dump" in words for words, _ in calls)


@pytest.mark.parametrize("stage", ["trigger", "completion", "results"])
def test_helper_timeout_phase_survives_whitelisted_diagnostic_protocol(stage):
    failure = managed_scan.failure_record(TimeoutError("exclusive scan %s timed out" % stage), "scan")
    assert failure == {"phase": "scan-" + stage, "category": "timeout"}
    assert managed_scan.checked_failure(failure) == failure
