"""Unattended runs must retain progress and must not pass after a suspended interval."""
import importlib.util
import json
from pathlib import Path

import pytest


@pytest.fixture
def soak():
    path = Path(__file__).resolve().parents[2] / "tools" / "scan-soak.py"
    spec = importlib.util.spec_from_file_location("scan_soak_reporting", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_failure_keeps_checkpoint_and_diagnostic(soak, tmp_path, monkeypatch):
    path = tmp_path / "report.json"
    calls = []

    def recording():
        progress = json.loads(path.read_text())
        assert progress["result"] == "running"
        calls.append(progress["recordings"])
        if len(calls) == 2:
            assert progress["recordings"] == 1
            assert progress["samples"][0]["rss_bytes"] == 32 * 1024 * 1024
            raise RuntimeError("injected scan failure")

    monkeypatch.setattr(soak, "recording", recording)
    monkeypatch.setattr(soak, "rss", lambda: 32 * 1024 * 1024)
    with pytest.raises(RuntimeError, match="injected scan failure"):
        soak.main(["--minutes", "480", "--report", str(path)])
    report = json.loads(path.read_text())
    assert report["result"] == "failed" and report["recordings"] == 1
    assert report["failure"] == "RuntimeError: injected scan failure"
    assert report["physical_radios_tested"] is False
    assert not path.with_suffix(".json.tmp").exists()


def test_suspend_gap_cannot_pass_as_continuous_test(soak, tmp_path, monkeypatch):
    path = tmp_path / "report.json"
    clock = iter([1000, 1121])
    monkeypatch.setattr(soak.time, "time", lambda: next(clock))
    monkeypatch.setattr(soak, "recording", lambda: None)
    with pytest.raises(AssertionError, match="continuous coverage was interrupted"):
        soak.main(["--minutes", "480", "--report", str(path)])
    report = json.loads(path.read_text())
    assert report["result"] == "failed" and report["recordings"] == 0


def test_short_completed_run_records_memory_and_cpu(soak, tmp_path, monkeypatch):
    path = tmp_path / "report.json"
    monkeypatch.setattr(soak, "recording", lambda: None)
    monkeypatch.setattr(soak, "rss", lambda: 32 * 1024 * 1024)
    soak.main(["--minutes", "0.001", "--report", str(path)])
    report = json.loads(path.read_text())
    assert report["result"] == "passed" and report["recordings"] >= 1
    assert report["failure"] is None and report["cpu_seconds"] >= 0
    assert report["samples"][0]["rss_bytes"] > 0
