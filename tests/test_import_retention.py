"""Local import evidence retention and bounded work for multi-drive backups."""
import gzip
import io
import json
from pathlib import Path
import socket
import sqlite3
import tarfile
from types import SimpleNamespace

import pytest

import importfixture as F
from qmdesk import analysis, importlogs as I, logbook, sendlogs, tracks
from qmdesk.devicehistory import DeviceHistory


@pytest.fixture(autouse=True)
def local_only(monkeypatch):
    def refused(*args, **kwargs):
        pytest.fail("Local import and history must not connect to a remote service")
    monkeypatch.setattr(socket.socket, "connect", refused)
    monkeypatch.setattr(socket.socket, "connect_ex", refused)


@pytest.mark.parametrize("indexed", [True, False])
def test_biscuit_unknown_position_and_time_survive_into_history_and_logs(tmp_path, indexed):
    backup, root = tmp_path / "Biscuit.biscuitbackup", tmp_path / "library"
    ids = F.biscuit(backup, drives=3, per_drive=8, bluetooth=2, cells=1, index=indexed)
    with sqlite3.connect(backup) as con:
        con.execute("UPDATE observations SET timestamp=NULL WHERE sequence=1")
        con.execute("UPDATE observations SET latitude=NULL,longitude=NULL WHERE sequence=3")
        con.execute("UPDATE observations SET timestamp=NULL,latitude=NULL,longitude=NULL WHERE sequence=9")
    original = backup.read_bytes()
    result = I.import_paths([backup], root)
    assert len(result.logs) == 3 and not result.skipped
    assert [item["session"] for item in result.logs] == ids
    index = DeviceHistory(root)
    assert not index.sync()["errors"]

    for day, item in enumerate(result.logs):
        located_mac = "02:00:5E:%02X:00:00" % day
        nofix_mac = "02:00:5E:%02X:00:02" % day
        bluetooth_mac = "02:BB:41:%02X:00:00" % day
        unknown_time = index.history("WIFI", located_mac)
        assert unknown_time["unknown_time"] == 1
        assert len(unknown_time["points"]) == 1  # Recorded position remains, without a made-up timestamp.
        assert unknown_time["rows"][0]["epoch"] is None
        nofix = index.history("WIFI", nofix_mac)
        assert nofix["total"] == 1 and not nofix["points"]
        assert nofix["rows"][0]["lat"] is nofix["rows"][0]["lon"] is None
        missing_both = index.history("BLE", bluetooth_mac)
        assert missing_both["total"] == missing_both["unknown_time"] == 1
        assert not missing_both["points"] and not missing_both["visits"]
        assert index.devices({"text": bluetooth_mac, "start": 0})["total"] == 0
        assert index.devices({"text": nofix_mac, "center": (F.LAT, F.LON, 1e6)})["total"] == 0
        book = logbook.open_logs([item["path"]], root=root)
        wifi = {row["mac"].upper(): row for row in book.sections["wifi"].rows}
        bluetooth = {row["mac"].upper(): row for row in book.sections["bluetooth"].rows}
        assert wifi[nofix_mac]["count"] == 1 and wifi[nofix_mac]["lat"] is None
        assert bluetooth[bluetooth_mac]["first"] is bluetooth[bluetooth_mac]["last"] is None
        assert bluetooth[bluetooth_mac]["lat"] is None
        assert wifi[located_mac]["first"] is None
        assert item["cells"] == 1
        assert not sendlogs.made_here(item["path"])
    assert index.devices({"text": "02:00:5E:00:00:01"})["total"] == 0  # source privacy list
    assert index.devices({"text": "02:00:5E:00:00:04"})["total"] == 0  # source privacy facts
    assert backup.read_bytes() == original


def test_unlocated_rows_add_counts_and_times_without_overwriting_a_real_position(tmp_path):
    source, root = tmp_path / "mixed.csv", tmp_path / "library"
    source.write_text(F.WIGLE_HEADER +
        "02:00:00:00:00:01,Mixed,[ESS],2026-10-25 00:00:00,6,2437,-70,40,-100,,,,,WIFI\n"
        "02:00:00:00:00:01,Mixed,[ESS],2026-10-25 01:00:00,6,2437,-60,,,,,,,WIFI\n"
        "02:00:00:00:00:01,Mixed,[ESS],,6,2437,-65,40,-100,,,,,WIFI\n", encoding="utf-8")
    result = I.import_paths([source], root)
    assert len(result.logs) == 1 and not result.skipped
    log = result.logs[0]
    assert log["rows"] == 3 and log["unlocated"] == log["untimed"] == 1
    book = logbook.open_logs([log["path"]], root=root)
    row = book.sections["wifi"].rows[0]
    assert row["count"] == 3 and row["best"] == -60
    assert row["last"] - row["first"] == 3600
    assert row["lat"] == pytest.approx(40) and row["lon"] == pytest.approx(-100)
    index = DeviceHistory(root)
    index.sync()
    result = index.history("WIFI", "02:00:00:00:00:01")
    assert result["total"] == 3 and result["unknown_time"] == 1
    assert result["points_total"] == 1


def test_address_only_import_is_searchable_without_invented_time_or_position(tmp_path):
    source, root = tmp_path / "unlocated.csv", tmp_path / "library"
    source.write_text("BSSID,SSID,Type\n02:00:00:00:00:01,Offline,WIFI\n", encoding="utf-8")
    result = I.import_paths([source], root)
    assert not result.skipped and len(result.logs) == 1
    log = result.logs[0]
    assert log["start"] is log["end"] is log["bounds"] is None
    assert log["name"].startswith("import_undated")
    index = DeviceHistory(root)
    index.sync()
    history = index.history("WIFI", "02:00:00:00:00:01")
    assert history["total"] == 1 and history["unknown_time"] == 1
    assert not history["points"] and not history["visits"]
    book = logbook.open_logs([log["path"]], root=root)
    row = book.sections["wifi"].rows[0]
    assert row["count"] == 1 and row["lat"] is row["first"] is None


@pytest.mark.parametrize("extension,content", [
    ("gpx", F.GPX.replace("<time>2026-10-24T12:00:00Z</time>", "")),
    ("kml", F.KML.replace("<TimeStamp><when>2026-10-24T13:00:00Z</when></TimeStamp>", "")),
])
def test_waypoints_do_not_use_file_modification_time_as_an_encounter_time(tmp_path, extension, content):
    source, root = tmp_path / ("untimed." + extension), tmp_path / "library"
    source.write_text(content, encoding="utf-8")
    result = I.import_paths([source], root)
    assert len(result.logs) == 1 and not result.skipped
    log = result.logs[0]
    assert log["start"] is log["end"] is None
    assert log["untimed"] == 1 and log["unlocated"] == 0
    index = DeviceHistory(root)
    index.sync()
    assert index.devices({"start": 0})["total"] == 0
    assert index.devices()["total"] == 1


@pytest.mark.parametrize("indexed", [True, False])
def test_biscuit_finalizes_each_session_before_opening_the_next(tmp_path, monkeypatch, indexed):
    backup, root = tmp_path / "many.biscuitbackup", tmp_path / "library"
    F.biscuit(backup, drives=8, per_drive=50, bluetooth=2, cells=1, index=indexed)
    writers = []
    real = I.Writer

    class ObservedWriter(real):
        def __init__(self, *args, **kwargs):
            assert all(writer.out is None and not writer.macs and writer._identities is None for writer in writers)
            super().__init__(*args, **kwargs)
            writers.append(self)

    monkeypatch.setattr(I, "Writer", ObservedWriter)
    monkeypatch.setattr(I, "IDENTITY_CACHE", 8)
    result = I.import_paths([backup], root)
    assert len(result.logs) == 8 and not result.skipped
    assert [item["cells"] for item in result.logs] == [1] * 8
    assert all(writer.out is None and not writer.macs and writer._identities is None for writer in writers)
    assert not list(I.folder(root).glob(".*"))


def test_large_single_drive_spills_exact_identity_counts_and_cleans_temporary_files(tmp_path, monkeypatch):
    monkeypatch.setattr(I, "IDENTITY_CACHE", 8)
    writer = I.Writer(tmp_path, "test", {})
    for n in range(30):
        mac = "02:00:00:00:00:%02x" % n
        writer.add(I.wifi_row(mac, "", "", F.T0 + n, -70, F.LAT, F.LON))
        writer.add(I.bt_row(mac, "", F.T0 + n, -80, None, None, "BLE"))
        writer.add(I.bt_row(mac, "", F.T0 + n, -80, None, None, "BT"))
        assert len(writer.macs) <= 8
    assert writer._identities is not None
    path = writer.finish()
    facts = writer.facts()
    assert facts["wifi"] == facts["bluetooth"] == 30
    assert facts["rows"] == 90 and facts["unlocated"] == 60
    assert writer._identities is None and not writer.macs
    assert sorted(p.name for p in tmp_path.iterdir()) == [path.name]


def test_failed_biscuit_index_commit_leaves_no_orphan_imports(tmp_path, monkeypatch):
    backup, root = tmp_path / "two.biscuitbackup", tmp_path / "library"
    F.biscuit(backup, drives=2, per_drive=10)
    monkeypatch.setattr(I, "save_index", lambda *_: (_ for _ in ()).throw(OSError("Synthetic storage failure")))
    result = I.import_paths([backup], root)
    assert not result.logs and result.skipped
    assert not list(I.folder(root).iterdir())


def test_failed_plain_import_index_commit_leaves_no_orphan_imports(tmp_path, monkeypatch):
    source, root = tmp_path / "recording.csv", tmp_path / "library"
    F.wigle_csv(source)
    monkeypatch.setattr(I, "save_index", lambda *_: (_ for _ in ()).throw(OSError("Synthetic storage failure")))
    result = I.import_paths([source], root)
    assert not result.logs and result.skipped
    assert not list(I.folder(root).iterdir())


@pytest.mark.parametrize("compressed", [False, True])
def test_report_opener_streams_and_closes_on_success_and_parse_failure(tmp_path, monkeypatch, compressed):
    source = tmp_path / "recording.data"  # Sniff content instead of relying on the suffix.
    content = (F.WIGLE_HEADER + "02:00:00:00:00:01,Test,[ESS],2026-10-25 00:00:00,6,2437,-70,40,-100,,,,,WIFI\n").encode()
    source.write_bytes(gzip.compress(content) if compressed else content)
    original = analysis._open_text
    opened = []

    def tracked(path):
        stream = original(path)
        opened.append(stream)
        return stream

    def no_full_copy(*args, **kwargs):
        pytest.fail("The whole source must not be loaded into a bytes/string copy")

    monkeypatch.setattr(Path, "read_bytes", no_full_copy)
    monkeypatch.setattr(gzip, "decompress", no_full_copy)
    monkeypatch.setattr(analysis, "_open_text", tracked)
    report = analysis.analyze([source], classify=False)
    assert report.rows == 1
    assert tracks._fixes_of_wigle(source)
    assert opened and all(stream.closed for stream in opened)
    with original(source) as stream:
        assert not isinstance(stream, io.StringIO)
        assert stream.read(5) == "Wigle"
    bad = tmp_path / "bad.csv"
    bad.write_text("not,a,log\n", encoding="utf-8")
    with pytest.raises(ValueError):
        analysis.read_log(bad, analysis.Report(), [])
    with pytest.raises(ValueError):
        tracks._fixes_of_wigle(bad)
    assert all(stream.closed for stream in opened)


@pytest.mark.parametrize("suffix,encoding", [(".jsonl", "utf-8"), (".json", "utf-8"), (".jsonl", "utf-16")])
def test_json_lines_stream_before_eof_and_accept_later_column_shapes(tmp_path, monkeypatch, suffix, encoding):
    source = tmp_path / ("drive" + suffix)
    with source.open("w", encoding=encoding) as stream:
        for n in range(1200):
            item = {"mac" if n < 600 else "bssid": "02:00:00:00:00:01", "timestamp": F.T0 + n,
                    "latitude": F.LAT, "longitude": F.LON, "ssid": "Repeated", "type": "BLE"}
            stream.write(json.dumps(item) + "\n")
    real = I._text_lines
    opened, positions, emitted = [], [], []

    def tracked(path):
        stream = real(path)
        opened.append(stream)
        return stream

    def emit(record):
        if not emitted:
            positions.append(opened[-1].tell())
        emitted.append(record)

    monkeypatch.setattr(I, "_text_lines", tracked)
    monkeypatch.setattr(Path, "read_bytes", lambda *_: pytest.fail("JSONL must stream"))
    I.read_json(source, emit, {}, lambda: None)
    assert len(emitted) == 1200
    assert positions[0] < source.stat().st_size / 10
    assert all(stream.closed for stream in opened)


def test_json_input_limits_reject_without_partial_imports(tmp_path, monkeypatch):
    source, root = tmp_path / "oversized.jsonl", tmp_path / "library"
    source.write_text(json.dumps({"mac": "02:00:00:00:00:01"}) + "\n" +
                      json.dumps({"mac": "02:00:00:00:00:02", "ssid": "x" * 200}), encoding="utf-8")
    monkeypatch.setattr(I, "MAX_JSON_LINE", 128)
    result = I.import_paths([source], root)
    assert not result.logs and "JSONL record" in result.skipped[0][1]
    assert not list(I.folder(root).iterdir())
    document = tmp_path / "oversized.json"
    document.write_text(json.dumps([{"mac": "02:00:00:00:00:01", "ssid": "x" * 200}]), encoding="utf-8")
    monkeypatch.setattr(I, "MAX_JSON_DOCUMENT", 128)
    result = I.import_paths([document], root)
    assert not result.logs and "JSON documents" in result.skipped[0][1]
    assert not list(I.folder(root).iterdir())


def test_import_revision_and_metadata_cache_refresh_after_success_and_cancel(tmp_path, monkeypatch):
    from qmdesk.core import Controller
    controller = SimpleNamespace(root=tmp_path, _import_index=("old", {"old": True}))
    expected = I.Result()
    monkeypatch.setattr(I, "import_paths", lambda *args, **kwargs: expected)
    assert Controller.import_logs(controller, []) is expected
    assert controller.import_revision == 1 and controller._import_index == (None, None)

    def canceled(*args, **kwargs):
        raise I.Cancelled()

    monkeypatch.setattr(I, "import_paths", canceled)
    with pytest.raises(I.Cancelled):
        Controller.import_logs(controller, [])
    assert controller.import_revision == 2


def test_compressed_import_stops_before_exhausting_free_space_and_cleans_scratch(tmp_path, monkeypatch):
    source, root = tmp_path / "large.csv.gz", tmp_path / "library"
    with gzip.open(source, "wb") as stream:
        stream.write(F.WIGLE_HEADER.encode())
        for _ in range(100):
            stream.write(b"x" * 65536 + b"\n")
    original = source.read_bytes()
    monkeypatch.setattr(I, "UNPACK_SPACE_INTERVAL", 1024 * 1024)
    checks = []

    def free_space(path):
        checks.append(path)
        return SimpleNamespace(free=1024 ** 3 if len(checks) <= 2 else I.MIN_UNPACK_FREE)

    monkeypatch.setattr(I.shutil, "disk_usage", free_space)
    result = I.import_paths([source], root)
    assert not result.logs and "free disk space" in result.skipped[0][1]
    assert len(checks) == 3 and source.read_bytes() == original
    assert not list(root.rglob("*.part")) and not I.log_paths(root)


def test_tar_member_limit_is_checked_during_enumeration(tmp_path, monkeypatch):
    source, root = tmp_path / "many.tar", tmp_path / "library"
    with tarfile.open(source, "w") as archive:
        for number in range(8):
            info = tarfile.TarInfo("folder%d" % number)
            info.type = tarfile.DIRTYPE
            archive.addfile(info)
    original = source.read_bytes()
    monkeypatch.setattr(I, "MAX_MEMBERS", 3)
    monkeypatch.setattr(tarfile.TarFile, "getmembers", lambda *_: pytest.fail("Must not enumerate an entire tar first"))
    result = I.import_paths([source], root)
    assert not result.logs and "too many entries" in result.skipped[0][1]
    assert source.read_bytes() == original and not I.log_paths(root)
