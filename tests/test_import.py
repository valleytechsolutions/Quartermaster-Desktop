"""Import: wardrive logs from other devices and other wardrivers (every format WiGLE takes, zipped or not, and
Biscuit Manager backups) into this computer's log library, then the Logs page, Analyze and Sightings reading them."""

import gzip
import io
import os
import re
import tarfile
import threading

import pytest
from PySide6.QtWidgets import QApplication

from quartermaster import config

import importfixture as F
from qmdesk import analysis, importlogs as I, sightings


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def rows_of(path):
    lines = gzip.decompress(path.read_bytes()).decode().splitlines()
    assert lines[0].startswith("WigleWifi-1.6") and lines[1].startswith("MAC,SSID,AuthMode,FirstSeen")
    return [l.split(",") for l in lines[2:]]


def one(result, fmt):
    got = [l for l in result.logs if l["format"] == fmt]
    assert len(got) == 1, (fmt, [l["format"] for l in result.logs], result.skipped)
    return got[0], rows_of(got[0]["path"])


# Values
@pytest.mark.parametrize("text, want", [
    ("[WPA2_PSK]", "[WPA2-PSK-CCMP][ESS]"), ("[OPEN]", "[ESS]"), ("[WPA_WPA2_PSK]", "[WPA-PSK-TKIP][WPA2-PSK-CCMP][ESS]"),
    ("[WPA3_SAE]", "[RSN-SAE-CCMP][ESS]"), ("[WPA3_PSK]", "[RSN-SAE-CCMP][ESS]"), ("[WEP]", "[WEP][ESS]"),
    ("[WPA2_ENTERPRISE]", "[WPA2-EAP-CCMP][ESS]"), ("[WPA2_WPA3_PSK]", "[WPA2-PSK-CCMP][RSN-SAE-CCMP][ESS]"),
    ("[WPA3_ENTERPRISE]", "[WPA3-EAP-CCMP][ESS]"), ("[OWE]", "[OWE][ESS]"), ("[ESS]", "[ESS]"), ("[IBSS]", "[IBSS]"),
    ("[WPA2]", "[WPA2][ESS]"), ("[RSN-SAE_EXT_KEY-GCMP-256][ESS]", "[RSN-SAE-CCMP][ESS]"),
    ("WPA+PSK WPA+AES-CCM", "[WPA2-PSK-CCMP][ESS]"), ("WPA2-PSK AES-CCMP", "[WPA2-PSK-CCMP][ESS]"),
    ("None", "[ESS]"), ("[WPA2-PSK-CCMP][WPS][ESS]", "[WPA2-PSK-CCMP][WPS][ESS]"), ("WPA2/WPA3", None)])
def test_security_words_become_wigle_auth_modes(text, want):
    got = I.auth_of(text)
    if want is not None:
        assert got == want
    else:
        assert analysis.security_of(got) == "WPA2/WPA3"


def test_values():
    assert I.mac_of("AA-BB-CC-DD-EE-FF") == "aa:bb:cc:dd:ee:ff"
    assert I.mac_of("0:1a:2b:3c:4d:5e") == "00:1a:2b:3c:4d:5e"
    assert I.mac_of("aabbccddeeff") == "aa:bb:cc:dd:ee:ff"
    assert I.mac_of("GP:SD:TR:AC:KL:OG") is None and I.mac_of("hello") is None
    assert I.epoch_of("2026-10-24T14:00:00Z") == I.epoch_of("2026-10-24 14:00:00") == 1792850400.0
    assert I.epoch_of("2026-10-24T16:00:00+02:00") == 1792850400.0
    assert I.epoch_of(1792850400123) == 1792850400.123
    assert I.epoch_of("0") is None and I.epoch_of("") is None
    assert I.coord("W 100.34", "lon") == -100.34 and I.coord("38.5 S", "lat") == -38.5
    assert I.freq_mhz(2437000) == 2437 and I.freq_mhz(5.18) == 5180 and I.channel_freq(44) == 5220


# Every format
@pytest.fixture
def library(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    root = tmp_path / "root"
    return src, root


def test_every_format_comes_in(library):
    src, root = library
    F.wigle_csv(src / "phone.csv")
    F.kismet_db(src / "Kismet-20261025.kismet")
    (src / "run.netxml").write_text(F.NETXML)
    (src / "run.gpsxml").write_text(F.GPSXML)
    (src / "old.nettxt").write_text(F.NETTXT)
    (src / "legacy.csv").write_text(F.KISMET_CSV)
    (src / "scan.txt").write_text(F.WISCAN.replace("\n", "\r\n"))
    (src / "inssider.gpx").write_text(F.GPX)
    (src / "fofum.kml").write_text(F.KML)
    F.ns1(src / "stumble.ns1")
    F.apple(src / "consolidated.db")
    F.generic_csv(src / "marauder.csv")
    F.jsonl(src / "esp.jsonl")
    r = I.import_paths([src], root)
    assert not r.skipped, r.skipped
    assert {l["format"] for l in r.logs} == {I.WIGLE, I.KISMET_DB, I.NETXML, I.NETTXT, I.KISMET_CSV, I.WISCAN, I.GPX,
                                             I.KML, I.NS1, I.APPLE, I.CSV_LOG, I.JSON_LOG}

    log, rows = one(r, I.WIGLE)
    assert log["wifi"] == 20 and log["bluetooth"] == 1 and log["model"] == "Pixel 8"
    assert rows[-1][13] == "BLE" and rows[-1][12] == "76"

    log, rows = one(r, I.KISMET_DB)
    macs = {row[0] for row in rows}
    assert "00:11:22:33:44:01" in macs and "c0:ff:ee:00:00:01" in macs
    assert "aa:00:00:00:00:09" not in macs                    # a client, not an access point
    by = {row[0]: row for row in rows}
    assert by["00:11:22:33:44:01"][1] == "KisNet" and by["00:11:22:33:44:01"][2] == "[WPA2-PSK-CCMP][ESS]"
    assert by["00:11:22:33:44:01"][5] == "2437"
    assert by["00:11:22:33:44:03"][2] == "[WEP][ESS]"         # no packets with a place: Kismet's own average

    _, rows = one(r, I.NETXML)
    assert [row[0] for row in rows] == ["00:aa:bb:cc:dd:01", "00:aa:bb:cc:dd:01", "00:aa:bb:cc:dd:02"]
    assert rows[0][6] == "-60" and rows[1][6] == "-50"         # from the .gpsxml beside it
    assert rows[2][1] == "FreeNet" and rows[2][2] == "[ESS]"

    _, rows = one(r, I.NETTXT)
    assert rows == [rows[0]] and rows[0][1] == "TxtNet" and rows[0][7] == "40.1210000"

    _, rows = one(r, I.KISMET_CSV)
    assert rows[0][1] == "LegacyNet" and rows[0][2] == "[WEP][ESS]" and rows[0][6] == "-61"

    _, rows = one(r, I.WISCAN)
    assert rows[0][2] == "[WEP][ESS]" and rows[0][6] == "-70" and rows[0][4] == "6"
    assert rows[1][3] == "2026-10-25 00:00:05"                 # past midnight, the next day
    assert rows[1][8] == "-100.3410000"

    _, rows = one(r, I.NS1)
    assert {row[1] for row in rows} == {"NsWpa2", "NsWep"}
    assert {row[2] for row in rows} == {"[WPA2-PSK-CCMP][ESS]", "[WEP][ESS]"}

    _, rows = one(r, I.GPX)
    assert rows == [["00:ee:00:ee:00:01", "GpxNet", "[WPA2-PSK-CCMP][ESS]", "2026-10-24 12:00:00", "36", "5180",
                     "-66", "40.1230000", "-100.3430000", "", "", "", "", "WIFI"]]
    _, rows = one(r, I.KML)
    assert rows[0][:7] == ["00:ff:00:ff:00:01", "KmlNet", "[WEP][ESS]", "2026-10-24 13:00:00", "11", "2462", "-71"]
    _, rows = one(r, I.APPLE)
    assert rows[0][0] == "00:1a:2b:3c:4d:5e" and rows[0][10] == "30.0"
    _, rows = one(r, I.CSV_LOG)
    assert len(rows) == 2 and rows[0][:3] == ["00:12:34:56:78:9a", "Marauder", "[WPA2-PSK-CCMP][ESS]"]
    assert rows[1][7:9] == ["", ""]                       # unlocated evidence stays local, without invented GPS
    _, rows = one(r, I.JSON_LOG)
    assert rows[0][1] == "JsonNet" and rows[0][7] == "40.1270000"

    # Every one reads in Analyze as it is.
    report = analysis.analyze([l["path"] for l in r.logs])
    assert not report.unreadable and len(report.wifi) > 30


def test_archives_nested_and_never_the_passwords(library, tmp_path):
    src, root = library
    inner = F.zipped(tmp_path / "inner.zip", {"deep/wardrive.csv": F.WIGLE_HEADER +
                     "ab:cd:ef:00:00:01,Deep,[ESS],2026-10-24 10:00:00,1,2412,-50,40.12,-100.34,0,0,,,WIFI\n"})
    F.zipped(src / "sdcard.zip", {"logs/run.netxml": F.NETXML, "logs/run.gpsxml": F.GPSXML,
                                  "creds.csv": "ssid,password\nhome,hunter2\n", "nested.zip": inner.read_bytes(),
                                  "__MACOSX/._run.netxml": "x"})
    F.wigle_csv(src / "a.wigle.csv.gz", gz=True, start=7)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        data = (F.NETTXT).encode()
        info = tarfile.TarInfo("kismet/old.nettxt")
        info.size = len(data)
        t.addfile(info, io.BytesIO(data))
    (src / "backup.tar.gz").write_bytes(buf.getvalue())
    r = I.import_paths([src / "sdcard.zip", src / "a.wigle.csv.gz", src / "backup.tar.gz"], root)
    assert sorted(l["format"] for l in r.logs) == [I.NETTXT, I.NETXML, I.WIGLE, I.WIGLE]
    assert not r.skipped, r.skipped                          # creds.csv is passed over without a word
    names = [l["from"] for l in r.logs]
    assert "wardrive.csv" in names and "run.netxml" in names
    for l in r.logs:
        assert b"hunter2" not in gzip.decompress(l["path"].read_bytes())
    # Nothing unpacked is left behind.
    assert not [p for p in I.folder(root).iterdir() if p.name.startswith(".unpack")]


def test_the_same_file_twice_is_imported_once_and_again_after_delete(library):
    src, root = library
    F.wigle_csv(src / "phone.csv")
    first = I.import_paths([src / "phone.csv"], root)
    assert len(first.logs) == 1
    again = I.import_paths([src / "phone.csv"], root)
    assert not again.logs and again.already == ["phone.csv"]
    assert again.already_paths == [first.logs[0]["path"]]
    assert again.words() == "Already imported: phone.csv"
    first.logs[0]["path"].unlink()
    I.forget(root, [first.logs[0]["name"]])
    assert len(I.import_paths([src / "phone.csv"], root).logs) == 1


def test_windows_line_endings_read_the_same(library):
    """Kismet text logs made or copied on Windows end every line with \\r\\n."""
    src, root = library
    (src / "unix.nettxt").write_bytes(F.NETTXT.encode())
    r = I.import_paths([src / "unix.nettxt"], root)
    _, unix = one(r, I.NETTXT)
    (src / "dos.nettxt").write_bytes(F.NETTXT.replace("\n", "\r\n").encode())
    r = I.import_paths([src / "dos.nettxt"], root.parent / "root2")
    assert not r.skipped, r.skipped
    _, dos = one(r, I.NETTXT)
    assert dos == unix


def test_files_that_are_not_logs_are_named_not_fatal(library):
    src, root = library
    (src / "notes.txt").write_text("just some words\n")
    (src / "picture.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
    (src / "nopos.csv").write_text("BSSID,SSID\naa:bb:cc:dd:ee:ff,x\n")
    F.wigle_csv(src / "good.csv")
    r = I.import_paths([src], root)
    assert len(r.logs) == 2
    assert {re.split(r"[\\/]", n)[-1] for n, _ in r.skipped} == {"notes.txt", "picture.png"}
    assert "2 logs" in r.words() and "2 left out" in r.words()


def test_stopping_leaves_nothing_half_written(library):
    src, root = library
    F.biscuit(src / "b.biscuitbackup", drives=2, per_drive=50)
    stop = threading.Event()
    seen = []

    def progress(text, f):
        seen.append(text)
        if text.startswith("Biscuit drive 2"):
            stop.set()

    with pytest.raises(I.Cancelled):
        I.import_paths([src / "b.biscuitbackup"], root, progress=progress, cancel=stop)
    left = [p.name for p in I.folder(root).iterdir() if p.name != I.INDEX]
    assert left == []
    assert I.load_index(root)["biscuit"] == {}


# Biscuit backups
def test_biscuit_backup_becomes_one_log_a_drive(library):
    src, root = library
    ids = F.biscuit(src / "Biscuit-Backup.biscuitbackup", drives=3, per_drive=40, bluetooth=10, cells=3, hidden=True)
    r = I.import_paths([src / "Biscuit-Backup.biscuitbackup"], root)
    assert len(r.logs) == 3 and not r.skipped                 # the hidden (removed) drive is left out
    assert [l["drive"] for l in r.logs] == ["All Oct 25, 17:59", "All Oct 26, 17:59", "All Oct 27, 17:59"]
    first = r.logs[0]
    assert first["device"] == "TestBiscuit" and first["format"] == I.BISCUIT and first["session"] == ids[0]
    assert first["name"].startswith("biscuit_") and first["name"].endswith(".wigle.csv.gz")
    assert (first["wifi"], first["bluetooth"], first["cells"]) == (39, 10, 3)   # privacy exclusions kept; no-fix retained
    rows = rows_of(first["path"])
    macs = {row[0] for row in rows}
    assert "02:00:5e:00:00:01" not in macs                    # the drive's own privacy list
    assert "02:00:5e:00:00:04" not in macs                    # and the backup's privacy facts
    assert r.logs[1]["wifi"] == 40
    assert next(row for row in rows if row[0] == "02:00:5e:99:99:99")[7:9] == ["", ""]
    assert first["unlocated"] == 1
    wifi = next(row for row in rows if row[0] == "02:00:5e:00:00:00")
    assert wifi[1:9] == ["Net-0-0", "[WPA2-PSK-CCMP][ESS]", wifi[3], "1", "2412", "-60", "40.1200000",
                         "-100.3400000"]
    assert wifi[9:11] == ["48.5", "4.6"]
    ch44 = next(row for row in rows if row[1] == "Net-0-3")
    assert ch44[4] == "44" and ch44[5] == "5220"              # frequency worked out from the channel
    ble = next(row for row in rows if row[1] == "Lamp_01")
    assert ble[13] == "BLE" and ble[12] == str(0x004C) and ble[2] == "Misc [LE]"
    cell = next(row for row in rows if row[13] == "LTE")
    assert cell[0] == "00101_1234_1000000" and cell[1] == "TestNet"
    # The saved passwords and keys in the backup are never read.
    for l in r.logs:
        blob = gzip.decompress(l["path"].read_bytes())
        assert b"SECRET-TOKEN" not in blob and b"hunter2" not in blob
    assert b"SECRET-TOKEN" not in (I.folder(root) / I.INDEX).read_bytes()

    report = analysis.analyze([l["path"] for l in r.logs])
    assert len(report.of("CELL")) == 3 and len(report.bluetooth) == 30
    sec = dict(report.security())
    assert sec["WEP"] and sec["Open"] and sec["WPA3"]


def test_a_newer_backup_brings_only_the_new_drives(library, tmp_path):
    src, root = library
    F.biscuit(src / "old.biscuitbackup", drives=2, per_drive=20)
    assert len(I.import_paths([src / "old.biscuitbackup"], root).logs) == 2
    F.biscuit(src / "new.biscuitbackup", drives=4, per_drive=20)
    r = I.import_paths([src / "new.biscuitbackup"], root)
    assert len(r.logs) == 2 and len(r.already) == 2
    assert len(I.log_paths(root)) == 4
    # A zipped backup, as the phone app shares it, the same.
    F.zipped(src / "Biscuit-Backup.zip", {"Biscuit-Backup.biscuitbackup": (src / "new.biscuitbackup").read_bytes()})
    r = I.import_paths([src / "Biscuit-Backup.zip"], root)
    assert not r.logs and len(r.already) == 4 and len(r.already_paths) == 4


def test_biscuit_backup_without_a_session_index(library):
    src, root = library
    F.biscuit(src / "b.biscuitbackup", drives=3, per_drive=30, index=False)
    r = I.import_paths([src / "b.biscuitbackup"], root)
    assert [l["wifi"] for l in r.logs] == [29, 30, 30]
    assert I.biscuit_drives(src / "b.biscuitbackup")[0]["name"] == "All Oct 25, 17:59"


# Analyze: every log ever, over weeks
def test_every_log_ever_reads_as_one_report(library):
    src, root = library
    F.biscuit(src / "b.biscuitbackup", drives=3, per_drive=40)
    paths = [l["path"] for l in I.import_paths([src / "b.biscuitbackup"], root).logs]
    report = analysis.analyze(paths)
    assert report.days() == 3
    assert len(report.timeline) <= analysis.MAX_BARS
    assert analysis.span_name(604800) == "one week" and analysis.span_name(172800) == "2 days"
    d = next(iter(report.devices.values()))
    assert d.logs and d.names                                 # one log and one name, kept small
    two = analysis.analyze(paths + paths[:1])
    assert len(two.devices) == len(report.devices)


def _controller(root):
    from qmdesk.core import Controller
    return Controller(cfg=config.load(os.devnull), root=root, demo=True)


def test_logs_page_imports_lists_and_deletes(app, library):
    from qmdesk import theme
    from qmdesk.window import MainWindow
    src, root = library
    F.biscuit(src / "b.biscuitbackup", drives=2, per_drive=20)
    F.wigle_csv(src / "friend.csv")
    app.setStyleSheet(theme.STYLE)
    ctl = _controller(root)
    w = MainWindow(ctl, splash=False)
    w.resize(960, 600)
    w.show()
    try:
        w.open_page("Logs")
        page = w.pages["Logs"]
        page.refresh()
        state = page.import_paths([src / "b.biscuitbackup", src / "friend.csv"], wait=True)
        assert state["error"] is None and len(state["result"].logs) == 3
        assert not page.import_bar.isVisible() and page.b_import.isEnabled()
        page.refresh()
        imported = [f for f in page._paths if f.get("imported") is not None]
        assert len(imported) == 3
        row = page._paths.index(imported[0])
        from PySide6.QtCore import Qt
        assert page.rows.index(row, 1).data() == "Imported"
        assert "Drive: All Oct" in page.rows.index(row, 1).data(Qt.ItemDataRole.ToolTipRole) or "WiGLE CSV" in page.rows.index(row, 1).data(Qt.ItemDataRole.ToolTipRole)
        assert all(page.rows.index(row, c).data() == "—" for c in (4, 5, 6))
        assert imported[0]["name"] not in page._sendable          # never uploaded as this computer's own
        page.show_pick.setCurrentIndex(page.show_pick.findData("own"))
        assert not [f for f in page._paths if f.get("imported") is not None]
        page.show_pick.setCurrentIndex(page.show_pick.findData("imported"))
        assert len(page._paths) == 3
        # Delete one: gone from the index, so the same drive can be imported again.
        gone = next(f for f in page._paths if f["name"].startswith("biscuit_"))
        page.delete([gone], confirm=False)
        assert len(page._paths) == 2
        assert gone["name"] not in I.about(root)
        again = page.import_paths([src / "b.biscuitbackup"], wait=True)
        assert len(again["result"].logs) == 1 and len(again["result"].already) == 1

        # Reports are per drive, including drives from a multi-log archive.
        an = w.pages["Analyze"]
        an._fill_picker()
        paths = [f["path"] for f in ctl.imported_files()]
        assert an.picker.count() == len(paths) + 1 == 4
        assert not hasattr(an, "b_ever")
        assert {an.picker.itemData(i) for i in range(1, an.picker.count())} == set(map(str, paths))
        for path in paths:
            an.load_now([path])
            assert list(an.report.files) == [path]
            assert path.name in an.state.text()
    finally:
        w.close()
        ctl.close()
        app.setStyleSheet("")        # the app's look must not follow into later test files


def test_sightings_read_imported_logs(library):
    src, root = library
    F.wigle_csv(src / "friend.csv")
    I.import_paths([src / "friend.csv"], root)
    assert I.log_paths(root)[0] in sightings.wigle_logs(root)
