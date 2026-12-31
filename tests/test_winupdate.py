"""The Windows in-app update: it installs only what GitHub vouches for, and a failure leaves everything as it was."""

import hashlib
import io
import json
import os
import threading
import time
import zipfile

import pytest

from quartermaster import config
from qmdesk import winupdate
from qmdesk.core import Controller


def package(extra=(), exe=True):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        if exe:
            z.writestr("Quartermaster-Desktop/Quartermaster-Desktop.exe", b"new")
        z.writestr("Quartermaster-Desktop/_internal/lib.dll", b"x" * 1000)
        for name in extra:
            z.writestr(name, b"bad")
    return data.getvalue()


def release(data, **changes):
    asset = {"name": winupdate.ASSET, "size": len(data), "digest": "sha256:" + hashlib.sha256(data).hexdigest(),
             "browser_download_url": winupdate.DOWNLOADS + "v0.3.0/" + winupdate.ASSET, **changes}
    return lambda url, current: json.dumps({"assets": [asset]}).encode()


@pytest.fixture
def pc(tmp_path):
    root = tmp_path / "programs"
    current = root / "0.2.71" / winupdate.EXE
    current.parent.mkdir(parents=True)
    current.write_bytes(b"old")
    moved = []

    def go(data=None, opener=None, **more):
        data = package() if data is None else data
        options = dict(root=root, current=current, opener=opener or release(data), reader=lambda url: io.BytesIO(data),
                       check=lambda exe: True, shortcuts=lambda old, new: moved.append((old, new)) or True)
        options.update(more)
        return winupdate.install("0.3.0", **options)

    go.root, go.current, go.moved = root, current, moved
    return go


def names(root):
    return sorted(f.name for f in root.iterdir())


def test_a_new_version_lands_beside_the_old_one(pc):
    (pc.current.parent / "tools" / "rtl-sdr").mkdir(parents=True)
    (pc.current.parent / "tools" / "rtl-sdr" / "rtl_test.exe").write_bytes(b"tool")
    seen = []
    exe, moved = pc(progress=lambda step, part: seen.append((step, part)))
    assert exe == pc.root / "0.3.0" / winupdate.EXE and exe.read_bytes() == b"new" and moved
    assert (exe.parent / "tools" / "rtl-sdr" / "rtl_test.exe").read_bytes() == b"tool"
    assert pc.moved == [(pc.current.resolve(), exe)]
    assert pc.current.read_bytes() == b"old" and names(pc.root) == ["0.2.71", "0.3.0"]
    assert ("download", 1.0) in seen and ("install", 1.0) in seen and seen[-1][0] == "check"


@pytest.mark.parametrize("changes, words", [
    ({"digest": "sha256:" + "0" * 64}, "intact"), ({"digest": None}, "no checksum"), ({"size": 5}, "intact"),
    ({"browser_download_url": "https://example.com/" + winupdate.ASSET}, "not where"),
    ({"name": "other.zip"}, "no Windows download")])
def test_only_what_github_vouches_for_is_installed(pc, changes, words):
    with pytest.raises(winupdate.UpdateError, match=words):
        pc(opener=release(package(), **changes))
    assert names(pc.root) == ["0.2.71"] and not pc.moved


@pytest.mark.parametrize("name", ["Quartermaster-Desktop/../../evil.txt", "elsewhere/evil.txt",
                                  "Quartermaster-Desktop/C:/evil.txt"])
def test_a_zip_cannot_write_outside_its_folder(pc, tmp_path, name):
    with pytest.raises(winupdate.UpdateError, match="unexpected"):
        pc(package([name]))
    assert names(pc.root) == ["0.2.71"] and not list(tmp_path.rglob("evil.txt"))


def test_a_version_that_does_not_start_changes_nothing(pc):
    with pytest.raises(winupdate.UpdateError, match="did not start"):
        pc(check=lambda exe: False)
    assert names(pc.root) == ["0.2.71"] and not pc.moved


def test_lost_connection_bad_zip_and_full_disk_are_said_in_words(pc, monkeypatch):
    def lost(url):
        raise OSError("reset")
    with pytest.raises(winupdate.UpdateError, match="interrupted"):
        pc(reader=lost)
    with pytest.raises(winupdate.UpdateError, match="Could not reach"):
        pc(opener=lambda url, current: lost(url))
    with pytest.raises(winupdate.UpdateError, match="unpacked"):
        pc(b"not a zip")
    with pytest.raises(winupdate.UpdateError, match="no app"):
        pc(package(exe=False))
    monkeypatch.setattr(winupdate.shutil, "disk_usage", lambda path: type("U", (), {"free": 10})())
    with pytest.raises(winupdate.UpdateError, match="disk space"):
        pc()
    assert names(pc.root) == ["0.2.71"] and not pc.moved


def test_closing_the_app_stops_the_download(pc):
    stopped = threading.Event()
    stopped.set()
    with pytest.raises(winupdate.Cancelled):
        pc(stopped=stopped)
    assert names(pc.root) == ["0.2.71"]


def test_only_folders_an_update_made_are_removed(pc):
    for name, ours in (("0.2.60", False), ("0.2.69", True), (".update-99", False)):
        (pc.root / name).mkdir()
        if ours:
            (pc.root / name / winupdate.MARK).write_text("x")
    (pc.current.parent / winupdate.MARK).write_text("x")         # the running copy came from an update too
    pc()
    assert names(pc.root) == ["0.2.60", "0.2.71", "0.3.0"]


def test_a_folder_already_there_is_left_alone(pc):
    (pc.root / "0.3.0").mkdir()
    (pc.root / "0.3.0" / "mine.txt").write_text("keep")
    exe, _ = pc()
    assert exe.parent.name == "0.3.0-2" and (pc.root / "0.3.0" / "mine.txt").read_text() == "keep"


@pytest.fixture(scope="module")
def app():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(app, tmp_path, monkeypatch):
    from qmdesk import window as module
    monkeypatch.setattr(module, "WINDOWS", True)
    monkeypatch.setattr(winupdate, "supported", lambda: True)
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    w = module.MainWindow(ctl, splash=False)
    w.resize(1280, 800)
    w.show()
    yield w
    if not w._closed:
        w.close()


def until(app, true, seconds=10):
    end = time.monotonic() + seconds
    while not true() and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)
    assert true()


def test_one_press_downloads_then_reopens_in_the_new_version(app, window, tmp_path, monkeypatch):
    from qmdesk import popups
    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(popups, "answer", lambda box: QMessageBox.StandardButton.Yes)
    go, exe = threading.Event(), tmp_path / "0.3.0" / winupdate.EXE

    def work(version, progress, stopped):
        assert version == "0.3.0"
        progress("download", 0.43)
        go.wait(10)
        return exe, True

    start = window.installer.start
    monkeypatch.setattr(window.installer, "start", lambda v, p, d: start(v, p, d, work=work))
    window.updates.state, window.updates.version = "available", "0.3.0"
    window.update_app()
    until(app, lambda: window.b_update.text().endswith("Getting 43%"))
    assert window.b_update.short("Getting 43%") == "43%"
    window._update_found("0.3.0")                       # the regular check does not hide the progress
    window.update_app()                                 # nor does a second press start it twice
    assert window.b_update.text().endswith("Getting 43%") and not window._closed
    go.set()
    until(app, lambda: window._closed)
    assert window.reopen_exe == exe and "--page" in window.reopen_args


def test_a_failed_update_keeps_the_app_open_and_says_why(window, monkeypatch):
    from qmdesk import popups
    told = []
    monkeypatch.setattr(popups, "tell", lambda parent, title, text, *a: told.append(text))
    window._installed("0.3.0", None, False, "The download was interrupted.")
    assert "interrupted" in told[0] and not window._closed and window.reopen_exe is None
    assert window.b_update.text().endswith("Update to 0.3.0")


def test_reopening_waits_for_an_open_card(app, window, tmp_path, monkeypatch):
    from qmdesk import popups
    cards = [object()]
    monkeypatch.setattr(popups, "_modal", cards)
    window._installed("0.3.0", tmp_path / winupdate.EXE, True, None)
    assert not window._closed
    cards.clear()
    until(app, lambda: window._closed)


def test_an_app_run_from_source_opens_the_releases_page(window, monkeypatch):
    from qmdesk import updater, window as module
    opened = []
    monkeypatch.setattr(winupdate, "supported", lambda: False)
    monkeypatch.setattr(module.QDesktopServices, "openUrl", lambda url: opened.append(url.toString()))
    window._offer_update("0.3.0")
    assert opened == [updater.RELEASES] and not window.installer.running and not window._closed
