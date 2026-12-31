"""Package checks retain real pixel validation, fresh evidence and bounded cleanup."""

import importlib.util
import json
from pathlib import Path
import subprocess

import pytest


@pytest.fixture
def runner():
    path = Path(__file__).resolve().parents[1] / "tools" / "check-maplibre-package.py"
    spec = importlib.util.spec_from_file_location("package_map_check", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_launcher_keeps_render_surface_and_requires_real_pixels(runner, monkeypatch, tmp_path):
    captured = {}
    report = tmp_path / "result.json"

    class Process:
        returncode = 0

        def wait(self, timeout):
            return self.returncode

    def start(command, **kwargs):
        captured.update(kwargs, command=command)
        report.write_text(json.dumps({"passed": True, "pixels": [24, 64, 47, 255]}))
        return Process()

    monkeypatch.setattr(runner, "WINDOWS", True)
    monkeypatch.setattr(runner.subprocess, "Popen", start)
    assert runner.run("synthetic.exe", report, tmp_path / "child.log") == 0
    assert captured["creationflags"] == 0x08000000  # CREATE_NO_WINDOW, not SW_HIDE
    assert "startupinfo" not in captured
    assert captured["env"]["QT_QPA_PLATFORM"] == "offscreen"
    assert captured["command"] == ["synthetic.exe", "--check-maplibre", "--out", str(report)]


@pytest.mark.parametrize(("payload", "exit_code"), [
    (None, 0), ({"passed": True}, 0), ({"passed": True, "pixels": [0, 0, 0, 0]}, 0),
    ({"passed": True, "pixels": [24, 64, 47, 255]}, 5),
])
def test_missing_or_wrong_pixels_cannot_reuse_previous_success(runner, monkeypatch, tmp_path, payload, exit_code):
    report = tmp_path / "result.json"
    report.write_text(json.dumps({"passed": True, "pixels": [24, 64, 47, 255]}))

    class Process:
        returncode = exit_code

        def wait(self, timeout):
            return 0

    def start(command, **kwargs):
        assert not report.exists()
        if payload is not None:
            report.write_text(json.dumps(payload))
        return Process()

    monkeypatch.setattr(runner.subprocess, "Popen", start)
    assert runner.run("synthetic.exe", report, tmp_path / "child.log") == 1
    assert json.loads(report.read_text())["passed"] is False


def test_timeout_stops_only_owned_process_tree_and_records_failure(runner, monkeypatch, tmp_path):
    killed = []

    class Process:
        pid = 12345
        returncode = None
        calls = 0

        def wait(self, timeout):
            self.calls += 1
            if self.calls == 1:
                raise subprocess.TimeoutExpired("synthetic.exe", timeout)
            self.returncode = 1
            return 1

        def poll(self):
            return self.returncode

        def kill(self):
            killed.append("parent")

    monkeypatch.setattr(runner, "WINDOWS", True)
    monkeypatch.setattr(runner.subprocess, "Popen", lambda *args, **kwargs: Process())
    monkeypatch.setattr(runner.subprocess, "run", lambda command, **kwargs: killed.append(command))
    report = tmp_path / "result.json"
    assert runner.run("synthetic.exe", report, tmp_path / "child.log", timeout=1) == 1
    assert killed == [["taskkill.exe", "/PID", "12345", "/T", "/F"], "parent"]
    assert json.loads(report.read_text())["process_timed_out"] is True
