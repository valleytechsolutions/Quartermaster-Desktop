"""Local history identity, evidence, atomic refresh and bounded query behavior."""
import csv
from datetime import datetime, timezone
import gzip
import json
import os
from pathlib import Path
import socket
import sqlite3
import threading
from types import SimpleNamespace

import pytest

from qmdesk import devicehistory as history

MAC = "02:11:22:33:44:55"
OTHER = "00:11:22:33:44:66"
STAMP = "2026-12-30 12:00:00"
NOW = datetime(2026, 12, 30, 12, tzinfo=timezone.utc).timestamp()
HEADER = ("MAC", "SSID", "AuthMode", "FirstSeen", "Channel", "Frequency", "RSSI",
          "CurrentLatitude", "CurrentLongitude", "Type")


def row(mac=MAC, name="Library", when=STAMP, lat="40.0", lon="-75.0", kind="WIFI", rssi=-60):
    return [mac, name, "[WPA2]", when, 6, 2437, rssi, lat, lon, kind]


def log(root, name="drive.wigle.csv", rows=None):
    path = Path(root) / "logs" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["WigleWifi-1.6", "appRelease=test"])
        writer.writerow(HEADER)
        writer.writerows(rows if rows is not None else [row()])
    return path


def test_constructor_and_empty_queries_do_not_create_an_index(tmp_path):
    index = history.DeviceHistory(tmp_path)
    assert not index.path.exists()
    assert index.devices()["rows"] == []
    assert index.history("WIFI", MAC)["device"] is None
    assert index.sources() == []
    assert not index.path.exists()


def test_all_protocols_names_and_prior_encounters_are_preserved(tmp_path):
    first = log(tmp_path, rows=[row(), row(kind="BLE"), row(kind="BT"), row(mac=OTHER)])
    later = log(tmp_path, "later.wigle.csv", [row(name="Renamed", when="2026-12-31T07:00:00-05:00", lat=41, lon=-74)])
    index = history.DeviceHistory(tmp_path)
    done = index.sync()
    assert done["indexed"] == 2 and done["devices"] == 4 and done["observations"] == 5
    assert index.devices({"kind": "bluetooth"})["total"] == 2
    assert index.devices({"text": "Library"})["total"] == 4
    data = index.history("WIFI", MAC)
    assert data["total"] == 2 and data["device"]["sources"] == 2
    assert data["device"]["first"] == NOW and data["device"]["last"] == NOW + 86400
    assert data["device"]["names"] == ["Library", "Renamed"]
    assert data["device"]["random"] == 1
    assert data["visits_total"] == data["device"]["visits"] == 2
    assert {r["source"] for r in data["rows"]} == {index._path(first), index._path(later)}
    assert all(r["line"] == 3 for r in data["rows"])
    assert len(data["points"]) == 2


@pytest.mark.parametrize("archived", [False, True])
def test_biscuit_imports_and_desktop_logs_share_local_device_history(tmp_path, monkeypatch, archived):
    import importfixture as fixture
    from qmdesk import importlogs

    def no_network(*args, **kwargs):
        pytest.fail("Import and Device History must not connect to a remote service")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    monkeypatch.setattr(socket.socket, "connect_ex", no_network)
    backup = tmp_path / "Biscuit.biscuitbackup"
    fixture.biscuit(backup, drives=2, per_drive=8, bluetooth=2, cells=0)
    with sqlite3.connect(backup) as con:
        # The same recorded address in two drives and two protocol namespaces.
        con.execute("UPDATE observations SET identity_key=?, original_identifier=? "
                    "WHERE sequence IN (1, 9)", (MAC, MAC))
    original = backup.read_bytes()
    source = backup
    if archived:
        source = tmp_path / "Biscuit-Backup.zip"
        fixture.zipped(source, {backup.name: original})

    root = tmp_path / "desktop-library"
    own = log(root, rows=[row(), row(kind="BLE")])
    imported = importlogs.import_paths([source], root)
    assert len(imported.logs) == 2
    index = history.DeviceHistory(root)
    assert not index.sync()["errors"]
    sources = {index._path(own), *(index._path(item["path"]) for item in imported.logs)}
    for kind in ("WIFI", "BLE"):
        data = index.history(kind, MAC)
        assert data["total"] == 3
        assert data["device"]["sources"] == data["visits_total"] == 3
        assert len(data["points"]) == 3
        assert {r["source"] for r in data["rows"]} == sources
        assert data["device"]["first"] < NOW == data["device"]["last"]
        assert index.devices({"source": imported.logs[0]["path"], "kind": kind, "text": MAC})["total"] == 1

    repeated = importlogs.import_paths([source], root)
    assert not repeated.logs and len(repeated.already) == 2
    assert not index.sync()["errors"]
    assert index.history("WIFI", MAC)["total"] == 3
    assert index.history("BLE", MAC)["total"] == 3
    assert backup.read_bytes() == original


def test_filters_combine_source_time_protocol_name_and_place(tmp_path):
    first = log(tmp_path, rows=[row(), row(mac=OTHER, name="Remote", lat=42, lon=-80)])
    log(tmp_path, "later.wigle.csv", [row(when="2026-12-30 14:00:00", lat=41, lon=-74)])
    index = history.DeviceHistory(tmp_path)
    index.sync()
    assert index.devices({"source": first, "center": (40, -75, 100)})["total"] == 1
    assert index.devices({"bounds": (39, -76, 40.5, -74.5)})["total"] == 1
    assert index.devices({"start": NOW + 3600, "end": NOW + 10800})["total"] == 1
    assert index.history("WIFI", MAC, {"source": first})["total"] == 1
    assert index.history("WIFI", MAC, {"end": NOW - 1})["total"] == 0
    assert index.devices({"text": "%"})["total"] == 0
    with pytest.raises(ValueError):
        index.devices({"start": NOW + 1, "end": NOW})
    with pytest.raises(ValueError):
        index.devices({"bounds": (0, -200, 90, 20)})


def test_compressed_copies_share_observations_not_source_references(tmp_path):
    original = log(tmp_path, rows=[row(), row(), row(mac=OTHER)])
    copy = original.with_name("copy.wigle.csv.gz")
    copy.write_bytes(gzip.compress(original.read_bytes()))
    index = history.DeviceHistory(tmp_path)
    index.sync()
    data = index.history("WIFI", MAC)
    assert data["total"] == 1 and data["visits_total"] == 1
    assert data["rows"][0]["source_count"] == 2
    assert len(data["rows"][0]["provenance"]) == 4
    selected = index.history("WIFI", MAC, {"source": copy})["rows"][0]
    assert selected["source"] == index._path(copy)
    assert selected["source_count"] == 2
    assert index.devices()["total"] == 2


def test_unknown_time_and_location_remain_visible_without_inventing_events(tmp_path):
    original = log(tmp_path, rows=[row(when="", lat="", lon=""), row(mac=OTHER, when="bad", lat=0, lon=0)])
    other = log(tmp_path, "other.wigle.csv", [row(when="", lat="", lon=""), row(mac=OTHER)])
    copy = original.with_name("copy.wigle.csv.gz")
    copy.write_bytes(gzip.compress(original.read_bytes()))
    index = history.DeviceHistory(tmp_path)
    index.sync()
    data = index.history("WIFI", MAC)
    assert data["total"] == 2
    assert data["unknown_time"] == 2 and data["visits_total"] == 0
    assert data["device"]["first"] is None and data["points"] == []
    assert index.history("WIFI", MAC, {"start": NOW - 1})["total"] == 0
    assert index.history("WIFI", MAC, {"source": other})["total"] == 1


def test_summary_range_does_not_invent_observations_or_continuity_and_sample_times_are_preserved(tmp_path):
    log(tmp_path, "quartermaster_20261230-120000.wigle.csv", [row(), row(when="2026-12-30 14:00:00")])
    path = tmp_path / "logs" / "quartermaster_20261230-120000.summary.csv"
    path.write_text("MAC,Type,Name,Security,FirstSeen,LastSeen,Sightings,StrongestRSSI,StrongestLatitude,StrongestLongitude,StrongestTime,WeakestRSSI,WeakestLatitude,WeakestLongitude,WeakestTime\n"
                    + MAC + ",WIFI,Library,WPA2,2026-12-30 12:00:00,2026-12-30 14:00:00,99,-50,40,-75,2026-12-30 13:59:00,-85,42,-73,2026-12-30 12:01:00\n", encoding="utf-8")
    index = history.DeviceHistory(tmp_path)
    index.sync()
    data = index.history("WIFI", MAC)
    assert data["device"]["observations"] == 2
    assert data["device"]["summaries"] == 1 and data["device"]["reported_sightings"] == 99
    assert data["visits_total"] == 2
    summary = next(r for r in data["rows"] if r["record_type"] == "summary")
    assert summary["end_epoch"] - summary["epoch"] == 7200 and summary["lat"] is None
    assert summary["reported_count"] == 99 and summary["auth"] == "WPA2"
    samples = {r["details"]["sample"]: r for r in data["rows"] if r["record_type"] == "summary_point"}
    assert samples["strongest"]["epoch"] == NOW + 7140
    assert samples["weakest"]["epoch"] == NOW + 60
    assert index.devices({"center": (42, -73, 100)})["total"] == 1


def test_no_fix_and_recon_rows_extend_the_local_index(tmp_path):
    folder = tmp_path / "logs"
    folder.mkdir()
    (folder / "quartermaster_20261230-120000.nofix.csv").write_text(
        "MAC,SSID,AuthMode,FirstSeen,Channel,Frequency,RSSI,Type\n" +
        MAC + ",Radio,,2026-12-30 12:00:00,0,,-70,BLE\n", encoding="utf-8")
    recon = tmp_path / "recon"
    recon.mkdir()
    (recon / "drive_20261230.jsonl").write_text(json.dumps({"time": NOW + 100, "transport": "ble", "address": MAC,
        "name": "Radio", "address_type": 1, "rssi_dbm": -60, "receiver": {"latitude": 40, "longitude": -75}}) + "\n", encoding="utf-8")
    index = history.DeviceHistory(tmp_path)
    index.sync()
    data = index.history("BLE", MAC)
    assert data["total"] == 2 and data["device"]["random"] == 1
    assert len(data["points"]) == 1
    assert data["rows"][-1]["lat"] is None


@pytest.mark.parametrize("value,expected", [("1700000000", 1700000000), ("1700000000000", 1700000000),
    ("1700000000.125", 1700000000.125), (1700000000000, 1700000000), (True, None), ("NaN", None),
    ("2026-12-30T07:00:00-05:00", NOW), (STAMP, NOW)])
def test_source_timestamp_formats_are_normalized_without_local_timezone_assumptions(value, expected):
    assert history.epoch(value) == expected


def test_unchanged_rows_reused_and_same_size_same_mtime_edits_verified(tmp_path, monkeypatch):
    source = log(tmp_path)
    index = history.DeviceHistory(tmp_path)
    index.sync()
    original_records = history.records
    monkeypatch.setattr(history, "records", lambda *a, **k: (_ for _ in ()).throw(AssertionError("Parsed unchanged file")))
    assert index.sync()["unchanged"] == 1
    monkeypatch.setattr(history, "records", original_records)
    stamp = source.stat()
    source.write_bytes(source.read_bytes().replace(b"Library", b"Renamed"))
    os.utime(source, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    assert index.sync()["indexed"] == 1
    assert index.history("WIFI", MAC)["device"]["name"] == "Renamed"


def test_invalid_replacement_retains_last_good_data_with_error(tmp_path):
    source = log(tmp_path)
    index = history.DeviceHistory(tmp_path)
    index.sync()
    source.write_text("not,a,wardrive\n", encoding="utf-8")
    done = index.sync()
    assert done["errors"] and done["indexed"] == 0
    assert index.history("WIFI", MAC)["total"] == 1
    assert index.sources()[0]["status"] == "error"
    assert index.history("WIFI", MAC)["rows"][0]["source_status"] == "error"


def test_cancel_rolls_back_pending_files_and_previous_history_stays_usable(tmp_path):
    original = log(tmp_path)
    index = history.DeviceHistory(tmp_path)
    index.sync()
    original.write_text("invalid\n", encoding="utf-8")
    log(tmp_path, "z-new.wigle.csv", [row(mac=OTHER)] * 2048)
    cancel = threading.Event()

    def progress(state):
        if state["phase"] == "indexing":
            cancel.set()

    done = index.sync(cancel=cancel, progress=progress)
    assert done["status"] == "canceled"
    assert index.status()["devices"] == 1 and index.sources()[0]["status"] == "ready"
    assert index.devices()["rows"][0]["address"] == MAC
    with pytest.raises(history.Cancelled):
        index.devices(cancel=cancel)


def test_missing_source_retained_but_discard_removes_companions_and_blocks_rediscovery(tmp_path):
    base = log(tmp_path, "quartermaster_20261230-120000.wigle.csv")
    companion = log(tmp_path, "quartermaster_20261230-120000.nofix.csv", [row(mac=OTHER)])
    index = history.DeviceHistory(tmp_path)
    index.sync()
    base.unlink()
    companion.unlink()
    assert index.sync()["missing"] == 2
    assert index.status()["devices"] == 2
    assert not index.history("WIFI", MAC)["rows"][0]["source_present"]
    index.forget([base])
    assert index.status()["devices"] == 0
    log(tmp_path, base.name)
    log(tmp_path, "quartermaster_20261230-120000.nofix-2.csv", [row(mac=OTHER)])
    index.sync()
    assert index.devices()["total"] == 0


def test_scoped_sync_and_external_sources_do_not_hide_existing_library(tmp_path):
    local = log(tmp_path)
    outside = log(tmp_path / "outside", rows=[row(mac=OTHER)])
    index = history.DeviceHistory(tmp_path)
    index.sync(extra_paths=[outside])
    index.sync(paths=[outside])
    assert index.devices()["total"] == 2
    assert all(r["present"] for r in index.sources())
    assert index.history("WIFI", MAC, {"source": local})["total"] == 1
    outside.unlink()
    index.sync()
    assert next(r for r in index.sources() if r["path"] == index._path(outside))["present"] is False


def test_queries_page_rows_and_restrict_map_and_visit_output(tmp_path, monkeypatch):
    values = [row(when=datetime.fromtimestamp(NOW + i * 1200, timezone.utc).isoformat(), lat=40 + i * .001) for i in range(25)]
    log(tmp_path, rows=values)
    monkeypatch.setattr(history, "MAP_LIMIT", 7)
    monkeypatch.setattr(history, "VISIT_LIMIT", 6)
    index = history.DeviceHistory(tmp_path)
    index.sync()
    first = index.history("WIFI", MAC, limit=10)
    second = index.history("WIFI", MAC, limit=10, offset=10)
    assert first["total"] == 25
    assert len(first["rows"]) == len(second["rows"]) == 10
    assert not ({r["id"] for r in first["rows"]} & {r["id"] for r in second["rows"]})
    assert first["points_total"] == 25 and len(first["points"]) == 7
    assert first["visits_total"] == 25 and len(first["visits"]) == 6


def test_dateline_bounds_and_invalid_coordinates(tmp_path):
    log(tmp_path, rows=[row(lon=179.9), row(mac=OTHER, lon=-179.9), row(mac="00:11:22:33:44:77", lat="NaN")])
    index = history.DeviceHistory(tmp_path)
    index.sync()
    assert index.devices({"bounds": (39, 179, 41, -179)})["total"] == 2
    assert index.devices({"center": (40, 180, 20000)})["total"] == 2
    assert index.history("WIFI", "00:11:22:33:44:77")["points"] == []


def test_file_change_during_import_leaves_previous_snapshot(tmp_path, monkeypatch):
    source = log(tmp_path)
    index = history.DeviceHistory(tmp_path)
    index.sync()
    log(tmp_path, rows=[row(mac=OTHER)])
    original_records = history.records

    def changing(path, cancel=None):
        yield from original_records(path, cancel)
        with Path(path).open("a", encoding="utf-8") as stream:
            stream.write("\n")

    monkeypatch.setattr(history, "records", changing)
    done = index.sync()
    assert done["errors"]
    assert index.devices()["rows"][0]["address"] == MAC
    assert index.sources()[0]["path"] == index._path(source)


def test_wal_reader_sees_committed_snapshot_while_background_index_waits(tmp_path):
    source = log(tmp_path)
    index = history.DeviceHistory(tmp_path)
    index.sync()
    log(tmp_path, rows=[row(mac=OTHER)] * 2048)
    entered, release = threading.Event(), threading.Event()
    result = []

    def progress(state):
        if state["phase"] == "indexing":
            entered.set()
            assert release.wait(15)

    worker = threading.Thread(target=lambda: result.append(index.sync(progress=progress)))
    worker.start()
    try:
        assert entered.wait(3)
        assert index.devices()["rows"][0]["address"] == MAC
        assert index.history("WIFI", MAC)["rows"][0]["source"] == index._path(source)
    finally:
        release.set()
        worker.join(4)
    assert not worker.is_alive()
    assert result[0]["status"] == "complete"
    assert index.devices()["rows"][0]["address"] == OTHER


def test_replacing_one_copy_retains_shared_observations_owned_by_other_sources(tmp_path):
    original = log(tmp_path)
    duplicate = log(tmp_path, "copy.wigle.csv")
    index = history.DeviceHistory(tmp_path)
    index.sync()
    log(tmp_path, rows=[row(mac=OTHER)])
    index.sync()
    assert index.devices()["total"] == 2
    data = index.history("WIFI", MAC)
    assert data["total"] == 1 and data["rows"][0]["source"] == index._path(duplicate)
    index.forget([duplicate])
    assert index.devices()["total"] == 1
    assert index.history("WIFI", OTHER)["rows"][0]["source"] == index._path(original)


def test_off_page_map_and_visit_resolve_to_original_source_and_correct_table_page(tmp_path):
    source = log(tmp_path, rows=[row(when=NOW + i * 1200, lat=40 + i * .001) for i in range(250)])
    index = history.DeviceHistory(tmp_path)
    index.sync()
    oldest = index.history("WIFI", MAC, offset=240, limit=10)["rows"][-1]
    got = index.record("WIFI", MAC, record_id=oldest["id"])
    assert got["index"] == 249 and got["offset"] == 200
    assert got["row"]["source"] == index._path(source) and got["row"]["line"] == 3
    visit = index.record("WIFI", MAC, start=NOW, end=NOW + 1200)
    assert visit["row"]["epoch"] == NOW + 1200 and visit["index"] == 248
    assert index.record("BLE", MAC, record_id=oldest["id"])["row"] is None


def test_source_open_requires_matching_content_not_just_metadata(tmp_path):
    source = log(tmp_path)
    index = history.DeviceHistory(tmp_path)
    index.sync()
    assert index.verify_source(source) == {"ready": True, "error": ""}
    stamp = source.stat()
    source.write_bytes(source.read_bytes().replace(b"Library", b"Renamed"))
    os.utime(source, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    assert not index.verify_source(source)["ready"]
    index.sync()
    assert index.verify_source(source)["ready"]
    source.unlink()
    assert not index.verify_source(source)["ready"]


def test_unknown_sample_time_is_not_borrowed_from_summary_start(tmp_path):
    folder = tmp_path / "logs"
    folder.mkdir()
    (folder / "quartermaster_20261230-120000.summary.csv").write_text(
        "MAC,Type,Name,FirstSeen,LastSeen,Sightings,StrongestLatitude,StrongestLongitude\n" +
        MAC + ",WIFI,Library,2026-12-30 12:00:00,2026-12-30 13:00:00,7,40,-75\n", encoding="utf-8")
    index = history.DeviceHistory(tmp_path)
    index.sync()
    data = index.history("WIFI", MAC)
    assert len(data["points"]) == 1 and data["points"][0]["epoch"] is None
    assert data["device"]["observations"] == 0 and data["device"]["summaries"] == 1
    assert data["visits_total"] == 0


def test_excessive_or_malformed_source_does_not_replace_good_records(tmp_path, monkeypatch):
    source = log(tmp_path)
    index = history.DeviceHistory(tmp_path)
    index.sync()
    monkeypatch.setattr(history, "MAX_LINE", 100)
    source.write_text("x" * 101, encoding="utf-8")
    assert index.sync()["errors"]
    assert index.history("WIFI", MAC)["total"] == 1
    compressed = source.with_name("broken.wigle.csv.gz")
    compressed.write_bytes(b"\x1f\x8btruncated")
    assert len(index.sync()["errors"]) == 2


def test_new_gzip_copy_reuses_validated_parsed_rows_without_reparsing(tmp_path, monkeypatch):
    original = log(tmp_path)
    index = history.DeviceHistory(tmp_path)
    index.sync()
    copy = original.with_name("copy.wigle.csv.gz")
    copy.write_bytes(gzip.compress(original.read_bytes()))
    monkeypatch.setattr(history, "records", lambda *a, **k: (_ for _ in ()).throw(AssertionError("Reparsed duplicate")))
    done = index.sync()
    assert done["indexed"] == 1 and done["unchanged"] == 1
    data = index.history("WIFI", MAC)
    assert data["total"] == 1 and data["rows"][0]["source_count"] == 2


def test_one_history_query_keeps_a_coherent_snapshot_across_concurrent_commit(tmp_path, monkeypatch):
    log(tmp_path)
    index = history.DeviceHistory(tmp_path)
    index.sync()
    original = index._provenance
    refreshed = []

    def refresh_between_query_parts(con, rows, filters=None):
        if not refreshed:
            refreshed.append(True)
            log(tmp_path, rows=[row(mac=OTHER)])
            index.sync()
        return original(con, rows, filters)

    monkeypatch.setattr(index, "_provenance", refresh_between_query_parts)
    before = index.history("WIFI", MAC)
    assert before["total"] == 1 and len(before["rows"]) == len(before["points"]) == before["visits_total"] == 1
    assert before["rows"][0]["source_present"]
    assert index.history("WIFI", MAC)["device"] is None
    assert index.devices()["rows"][0]["address"] == OTHER


def test_storage_failure_rolls_back_replacement_and_does_not_modify_logs(tmp_path, monkeypatch):
    source = log(tmp_path)
    index = history.DeviceHistory(tmp_path)
    index.sync()
    log(tmp_path, rows=[row(mac=OTHER)])
    source_bytes = source.read_bytes()

    def disk_full(con):
        raise OSError("No space left for index")

    monkeypatch.setattr(index, "_rebuild", disk_full)
    with pytest.raises(OSError, match="No space"):
        index.sync()
    assert index.devices()["rows"][0]["address"] == MAC
    assert source.read_bytes() == source_bytes


@pytest.mark.parametrize("bad_tail", [MAC + ',"unterminated', MAC + ',truncated'])
def test_incomplete_csv_tail_is_reported_without_fabricating_a_protocol(tmp_path, bad_tail):
    source = log(tmp_path)
    index = history.DeviceHistory(tmp_path)
    index.sync()
    with source.open("a", encoding="utf-8") as stream:
        stream.write(bad_tail)
    assert index.sync()["errors"]
    assert index.history("WIFI", MAC)["total"] == 1


def test_index_read_handle_does_not_prevent_recording_discard(tmp_path):
    source = log(tmp_path)
    with history._binary(source) as reading:
        assert reading.read(8) == b"WigleWif"
        source.unlink()
        assert reading.read()
    assert not source.exists()


def test_pending_discard_intent_replays_after_restart_before_serving_history(tmp_path):
    source = log(tmp_path, "quartermaster_20261230-120000.wigle.csv")
    store = history.DeviceHistory(tmp_path)
    store.sync()
    intent = store.path.parent / "discard-pending" / "interrupted.json"
    history._write_discard(intent, [str(source)])
    source.unlink()
    restarted = history.DeviceHistory(tmp_path)
    assert restarted.devices()["total"] == 0
    assert not intent.exists()
    log(tmp_path, source.name)
    restarted.sync()
    assert restarted.devices()["total"] == 0


def test_async_discard_cancels_inflight_index_and_journals_before_waiting_for_database(tmp_path):
    source = log(tmp_path, "quartermaster_20261230-120000.wigle.csv")
    store = history.DeviceHistory(tmp_path)
    store.sync()
    log(tmp_path, source.name, [row(mac=OTHER)] * 2048)
    entered, release = threading.Event(), threading.Event()
    result = []

    def progress(state):
        if state["phase"] == "indexing":
            entered.set()
            assert release.wait(15)

    worker = threading.Thread(target=lambda: result.append(store.sync(progress=progress)))
    worker.start()
    job = None
    try:
        assert entered.wait(10)
        job = history.queue_forget(tmp_path, [source])
        assert job.saved.wait(10) and job.intent.exists(), job.error
        assert not job.done.is_set()
        source.unlink()
    finally:
        release.set()
        worker.join(10)
        if job is not None:
            assert job.done.wait(10), job.error
    assert result[0]["status"] == "canceled"
    assert not job.error and not job.intent.exists()
    assert store.devices()["total"] == 0


def _discard_controller(root, source, stop, sky_close=lambda: None):
    from qmdesk.core import Controller
    drive = SimpleNamespace(state="running", _made=[source], stop=stop)
    return SimpleNamespace(root=root, drive=drive, sky_by_drive=True, sensor_by_drive=False,
                           sky_close=sky_close, _drive_files=Controller._drive_files,
                           _resume_sky=lambda: None, keep_progress=lambda **kwargs: None)


def test_discard_intent_is_flushed_before_source_deletion_without_database_on_caller(tmp_path, monkeypatch):
    from qmdesk.core import Controller
    from qmdesk import sightings
    source = log(tmp_path)
    store = history.DeviceHistory(tmp_path)
    store.sync()
    release = threading.Event()
    events = []
    caller = threading.get_ident()
    fsync, forget = os.fsync, history.DeviceHistory.forget

    def flushed(descriptor):
        fsync(descriptor)
        events.append(("flushed", threading.get_ident()))

    def deferred_forget(self, paths, **kwargs):
        assert threading.get_ident() != caller
        assert release.wait(15)
        return forget(self, paths, **kwargs)

    def stop(**kwargs):
        assert events == [("flushed", caller)]
        intents = list((store.path.parent / "discard-pending").glob("*.json"))
        assert len(intents) == 1
        assert json.loads(intents[0].read_text())["paths"] == [store._path(source)]
        events.append(("deleted", caller))
        source.unlink()

    monkeypatch.setattr(history.os, "fsync", flushed)
    monkeypatch.setattr(history.DeviceHistory, "forget", deferred_forget)
    monkeypatch.setattr(sightings, "forget", lambda *args: None)
    ctl = _discard_controller(tmp_path, source, stop)
    try:
        Controller.stop_wardrive(ctl, save=False)
    finally:
        release.set()
        for job in getattr(ctl, "_history_discards", ()):
            assert job.done.wait(10), job.error
    assert [event[0] for event in events] == ["flushed", "deleted"]
    assert not source.exists()
    assert store.devices()["total"] == 0


def test_discard_journal_failure_prevents_recording_or_receiver_stop(tmp_path, monkeypatch):
    from qmdesk.core import Controller
    source = log(tmp_path)
    actions, diagnostics = [], []
    ctl = _discard_controller(tmp_path, source, lambda **kw: actions.append("stopped"),
                              lambda: actions.append("receiver closed"))

    def full_disk(*args):
        raise OSError("No space left on device")

    monkeypatch.setattr(history, "_write_discard", full_disk)
    monkeypatch.setattr(history, "_discard_fault", diagnostics.append)
    with pytest.raises(history.DiscardError, match="recording is still running"):
        Controller.stop_wardrive(ctl, save=False)
    assert actions == [] and source.exists() and ctl.drive.state == "running"
    assert diagnostics and not getattr(ctl, "_history_discards", ())
    assert not history._discard_jobs.get(history.DeviceHistory(tmp_path).key)


def test_discard_worker_failure_is_diagnosed_and_replayed_before_history(tmp_path, monkeypatch):
    source = log(tmp_path)
    store = history.DeviceHistory(tmp_path)
    store.sync()
    original = history.DeviceHistory.forget
    diagnostics = []

    def failed_cleanup(*args, **kwargs):
        raise OSError("Database temporarily unavailable")

    monkeypatch.setattr(history.DeviceHistory, "forget", failed_cleanup)
    monkeypatch.setattr(history, "_discard_fault", lambda: diagnostics.append(True))
    job = history.queue_forget(tmp_path, [source])
    assert job.done.wait(10)
    assert job.error and job.saved.is_set() and job.intent.exists() and diagnostics
    source.unlink()
    monkeypatch.setattr(history.DeviceHistory, "forget", original)
    assert store.devices()["total"] == 0
    assert not job.error and not job.intent.exists()


def test_discard_write_failure_is_reported_without_success_toast():
    from qmdesk.wardrive import WardrivePage
    messages, refreshed = [], []

    def failed_stop(**kwargs):
        raise history.DiscardError("The recording is still running.")

    page = SimpleNamespace(ctl=SimpleNamespace(wardriving=True, stop_wardrive=failed_stop),
                           window=lambda: SimpleNamespace(toast=lambda text, *args: messages.append(text)),
                           refresh=lambda: refreshed.append(True))
    WardrivePage.discard(page, ask=False)
    assert messages == ["The recording is still running."] and refreshed == [True]
