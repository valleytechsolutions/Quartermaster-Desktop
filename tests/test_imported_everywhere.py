"""Imported logs are part of the local library: the Alerts map, Sightings and Analyze read them like this computer's
own drives. They are never uploaded, and neither is a WiGLE log copied into the logs folder from another device."""

import calendar
import os
import random
import time

import pytest
from PySide6.QtWidgets import QApplication

from quartermaster import accounts, config, uploads

from qmdesk import analysis, importlogs as I, sendlogs, sightings
from test_analyze import HEADER, drive_rows, write_log
from test_log_uploads import KEYS, Sites

# The same drive as a phone app on another device would have written it.
FOREIGN = HEADER.replace("appRelease=Quartermaster Desktop 0.2.1", "appRelease=2.70").replace(
    "device=Quartermaster Desktop", "device=husky")


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def keyfile(tmp_path, monkeypatch):
    path = tmp_path / "accounts.json"
    monkeypatch.setattr(accounts, "PATH", path)
    return path


def foreign_log(path, rows=None):
    path.write_text(FOREIGN + "\n".join(rows or drive_rows()) + "\n")
    return path


def library(tmp_path):
    """This computer's own drive, a friend's drive imported, and one copied into the logs folder by hand."""
    root = tmp_path / "root"
    logs = root / "logs"
    logs.mkdir(parents=True)
    own = write_log(logs / "quartermaster_20261101-000000.wigle.csv", drive_rows())
    copied = foreign_log(logs / "quartermaster_20261102-000000.wigle.csv")
    friend = foreign_log(tmp_path / "friend.csv")
    got = I.import_paths([friend], root)
    assert len(got.logs) == 1
    return root, own, copied, got.logs[0]["path"]


def test_only_this_computers_own_logs_are_ever_uploaded(tmp_path, keyfile):
    accounts.save(KEYS, keyfile)
    root, own, copied, imported = library(tmp_path)
    sites = Sites()
    up = sendlogs.Uploader(root, {"auto_upload": True}, accounts_path=keyfile, sender=sites)
    assert up.sendable() == {own.name}
    assert up.pending() == [own.name]
    up.send()                                              # Upload all
    up.run_pass()
    assert {name for name, _ in sites.sent} == {own.name}
    assert len(sites.sent) == len(uploads.SERVICES)
    # Asking for the others by name sends nothing either.
    sites.sent.clear()
    up.send([copied.name, imported.name])
    up.run_pass()
    assert sites.sent == []
    assert up.cells(copied.name) == {s: (sendlogs.NOT_FOR, sendlogs.OTHER_DEVICE) for s in uploads.SERVICES}
    assert all(word == sendlogs.SENT for word, _ in up.cells(own.name).values())


def test_made_here_reads_the_first_line(tmp_path):
    own = write_log(tmp_path / "a.wigle.csv", drive_rows(3))
    gz = write_log(tmp_path / "b.wigle.csv.gz", drive_rows(3), gz=True)
    other = foreign_log(tmp_path / "c.wigle.csv", drive_rows(3))
    junk = tmp_path / "d.wigle.csv"
    junk.write_text("not a log\n")
    assert sendlogs.made_here(own) and sendlogs.made_here(gz)
    assert not sendlogs.made_here(other) and not sendlogs.made_here(junk)
    assert not sendlogs.made_here(tmp_path / "gone.wigle.csv")
    assert sendlogs.made_here(tmp_path / "aircraft_20261101.csv")     # not a WiGLE log: the engine decides


def test_imported_drives_are_on_the_alerts_map_and_in_sightings(tmp_path):
    root = tmp_path / "root"
    (root / "logs").mkdir(parents=True)
    friend = foreign_log(tmp_path / "friend.csv")
    I.import_paths([friend], root)
    atlas = sightings.build(root)
    flock = [s for s in atlas.spots if (s.category or "").lower() == "flock"]     # found in the log afterwards
    assert flock, [(s.category, s.alert) for s in atlas.spots[:5]]
    drives = [s for s in atlas.sessions if s.kind == "drive"]
    assert drives and any(f.parent.name == "imported" for s in drives for f in s.files)
    assert atlas.tracks                                    # the friend's route is drawn under the pins
    assert sightings.shared(root) is sightings.shared(root)


def test_analyze_lists_each_imported_drive_and_imports_opened_files(app, tmp_path):
    from qmdesk.core import Controller
    from qmdesk.window import MainWindow
    root, own, copied, imported = library(tmp_path)
    ctl = Controller(cfg=config.load(os.devnull), root=root, demo=True)
    w = MainWindow(ctl, splash=False)
    w.resize(960, 600)
    w.show()
    try:
        w.open_page("Analyze")
        an = w.pages["Analyze"]
        an._files_sig = None
        an._fill_picker()
        texts = [an.picker.itemText(i) for i in range(an.picker.count())]
        mine = [t for t in texts if "(imported, " in t]
        assert len(mine) == 1 and "husky" in mine[0], texts
        index = an.picker.findData(str(imported))
        assert index >= 0
        assert an.in_library(own) and an.in_library(imported) and not an.in_library(tmp_path / "friend.csv")
        # A WiGLE CSV from outside the library goes into it (once), then it is analyzed from there.
        other = foreign_log(tmp_path / "another.csv", drive_rows(40))
        assert not an.in_library(other)
        result = ctl.import_logs([other])
        assert len(result.logs) == 1 and an.in_library(result.logs[0]["path"])
    finally:
        w.close()
        ctl.close()
        app.setStyleSheet("")


def test_quick_time_reading_matches_strptime():
    rnd = random.Random(7)
    for _ in range(2000):
        t = rnd.randrange(946684800, 2524608000)
        text = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(t))
        assert analysis.epoch_of(text) == float(t)
        assert analysis.epoch_of(text.replace(" ", "T")) == float(t)
    assert analysis.epoch_of("2026-10-24 25:00:00") is None
    assert analysis.epoch_of("2026-02-30 10:00:00") is None
    assert analysis.epoch_of("1700000000") == 1700000000.0
    assert analysis.epoch_of("2026-10-24 10:00:05.5") == float(calendar.timegm((2026, 10, 24, 10, 0, 5)))


def test_a_device_heard_in_many_logs_is_classified_once(tmp_path, monkeypatch):
    a = write_log(tmp_path / "a.wigle.csv", drive_rows(20))
    b = write_log(tmp_path / "b.wigle.csv", drive_rows(20))
    analysis._CLASSIFIED.clear()
    calls = []
    real = analysis._classify
    monkeypatch.setattr(analysis, "_classify", lambda d: calls.append(d.mac) or real(d))
    one = analysis.analyze([a])
    first = len(calls)
    two = analysis.analyze([b])
    assert len(calls) == first                             # the second log's devices were known already
    flock_a = one.devices[("WIFI", "aa:bb:cc:11:22:33")].detection
    flock_b = two.devices[("WIFI", "aa:bb:cc:11:22:33")].detection
    assert flock_a == flock_b and flock_a is not flock_b   # each report gets its own copy
