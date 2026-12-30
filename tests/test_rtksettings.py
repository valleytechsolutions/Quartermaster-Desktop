import json
import os
from types import SimpleNamespace

import pytest

from qmdesk import rtkconfig, rtksettings, theme


def test_local_settings_roundtrip_and_password_storage(tmp_path):
    path = tmp_path / "rtk.json"
    values = dict(rtkconfig.DEFAULTS, enabled=True, host="caster.example", mountpoint="RTCM", password="test-secret")
    rtkconfig.save(values, path)
    assert rtkconfig.load(path) == values
    if os.name == "nt":
        assert "test-secret" not in path.read_text()
        assert "password" not in json.loads(path.read_text())
    else:
        assert path.stat().st_mode & 0o777 == 0o600
    path.write_text('{"protected_password":"invalid"}')
    assert rtkconfig.load(path) == rtkconfig.DEFAULTS
    path.write_text("[]")
    assert rtkconfig.load(path) == rtkconfig.DEFAULTS


@pytest.mark.parametrize("change", [{"enabled": True}, {"host": "https://caster.example"},
    {"host": "caster\r\n"}, {"username": "user:other"}, {"port": 0}, {"port": True}, {"password": "x" * 257}])
def test_invalid_settings_are_rejected(change):
    with pytest.raises(ValueError):
        rtkconfig.validated(dict(rtkconfig.DEFAULTS, **change))


@pytest.mark.parametrize("host", ["[::1", "::1]", "[[::1]]", "localhost:2101", "[localhost]"])
def test_malformed_host_and_embedded_port_are_rejected(host):
    with pytest.raises(ValueError):
        rtkconfig.validated(dict(rtkconfig.DEFAULTS, host=host))


@pytest.mark.parametrize("host", ["::1", "[::1]", "2001:db8::1", "caster.example", "127.0.0.1"])
def test_valid_host_forms_are_preserved(host):
    assert rtkconfig.validated(dict(rtkconfig.DEFAULTS, host=host))["host"] == host


@pytest.mark.parametrize("values", [None, [], dict(rtkconfig.DEFAULTS, password="\ud800")])
def test_invalid_settings_shape_and_unencodable_password_fail_cleanly(values):
    with pytest.raises(ValueError):
        rtkconfig.validated(values)


def test_failed_save_preserves_old_file_and_removes_temporary_credentials(tmp_path, monkeypatch):
    path = tmp_path / "rtk.json"
    values = dict(rtkconfig.DEFAULTS, host="caster.example", password="saved-password")
    rtkconfig.save(values, path)
    original = path.read_bytes()

    def fail_replace(*args, **kwargs):
        raise PermissionError("settings file unavailable")

    monkeypatch.setattr(type(path), "replace", fail_replace)
    with pytest.raises(PermissionError):
        rtkconfig.save(dict(values, password="replacement-password"), path)
    assert path.read_bytes() == original
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize("size", [(480, 800), (800, 480), (580, 570)])
def test_dialog_fits_and_save_applies_without_persisting_demo(size):
    from PySide6.QtWidgets import QApplication, QScrollArea
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(theme.STYLE)
    applied = []
    ctl = SimpleNamespace(demo=True, gps=SimpleNamespace(configure_rtk=applied.append))
    dialog = rtksettings.Dialog(ctl)
    dialog.resize(*size)
    dialog.show()
    app.processEvents()
    assert dialog.width() <= size[0]
    scroll = dialog.findChild(QScrollArea)
    assert scroll.horizontalScrollBar().maximum() == 0
    dialog.enabled.setChecked(True)
    dialog.save()
    assert not applied and dialog.error.text()
    dialog.inputs["host"].setText("caster.example")
    dialog.inputs["mountpoint"].setText("/RTCM")
    dialog.save()
    assert applied[0]["mountpoint"] == "RTCM" and applied[0]["enabled"]
