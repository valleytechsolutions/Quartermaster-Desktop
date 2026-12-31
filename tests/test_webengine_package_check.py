"""The package renderer check uses isolated local content and no application startup."""

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


def test_cli_renderer_check_does_not_start_controller(monkeypatch, tmp_path):
    from qmdesk import __main__, webenginecheck
    called = []
    monkeypatch.setattr(webenginecheck, "run", lambda report: called.append(report) or 7)
    assert __main__.main(["--check-maplibre", "--out", str(tmp_path / "report.json")]) == 7
    assert called == [str(tmp_path / "report.json")]


@pytest.mark.skipif(importlib.util.find_spec("PySide6.QtWebEngineWidgets") is None,
                    reason="Optional QtWebEngine is not installed in this source environment")
def test_local_renderer_checks_real_pixels_and_keeps_config_isolated(tmp_path):
    # Separate process: WebEngine must initialize before any QApplication in the suite.
    # On Linux this check belongs under a working display server; Windows uses offscreen.
    if sys.platform != "win32" and not os.environ.get("DISPLAY"):
        pytest.skip("Renderer smoke runs in the Windows package job or with an X display")
    report = tmp_path / "renderer.json"
    sentinel = tmp_path / "config.json"
    sentinel.write_text('{"marker":"unchanged"}', encoding="utf-8")
    env = dict(os.environ, QUARTERMASTER_CONFIG=str(sentinel), QUARTERMASTER_ACCOUNTS=str(sentinel),
               APPDATA=str(tmp_path), LOCALAPPDATA=str(tmp_path))
    if sys.platform == "win32":
        # A headless runner can block WebGL in its default graphics policy.
        # The check must pick its own software device, not inherit this setting.
        env.update(QSG_RHI_BACKEND="opengl", QSG_RHI_PREFER_SOFTWARE_RENDERER="0",
                   QTWEBENGINE_CHROMIUM_FLAGS="--disable-webgl")
    result = subprocess.run([sys.executable, "-m", "qmdesk", "--check-maplibre", "--out", str(report)],
                            cwd=Path(__file__).resolve().parents[1], env=env, capture_output=True, text=True,
                            timeout=75)
    assert result.returncode == 0, result.stdout + result.stderr
    data = json.loads(report.read_text())
    assert data["passed"] and data["network"] == "blocked" and data["hardware"] == "unused"
    assert data["qt"] and data["chromium"]
    assert data["pixels"] == [24, 64, 47, 255]
    assert "WebGL" in data["version"]
    if sys.platform == "win32":
        assert "Microsoft Basic Render Driver" in data["renderer"], data
        assert "D3D11" in data["renderer"]
        assert env["QTWEBENGINE_CHROMIUM_FLAGS"] == "--disable-webgl"
    assert sentinel.read_text() == '{"marker":"unchanged"}'
