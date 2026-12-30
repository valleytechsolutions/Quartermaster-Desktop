"""Local recording never borrows GPS positions or enters an upload queue."""
import csv
import errno
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from quartermaster import config, engine, unlocated, uploads
from qmdesk import logbook
from qmdesk.core import Controller, device_row


NOW = 1800000000
FIX = {"valid": True, "latitude": 35.0, "longitude": -110.0, "accuracy": 5.0, "age_seconds": 0}
NET = {"bssid": "02:00:00:00:00:01", "ssid": "Synthetic Wi-Fi", "rssi": -60, "security": "WPA2",
       "capabilities": "[WPA2][ESS]", "channel": 1, "frequency": 2412, "band": "2.4"}


class Fleet:
    def __init__(self, adapters, sink, interval):
        pass

    def start(self):
        pass

    def stop(self):
        pass

    def status(self):
        return []


@pytest.fixture
def drive_factory(tmp_path, monkeypatch):
    drives = []
    monkeypatch.setattr(engine.Wardrive, "_housekeeping", lambda self: None)

    def make(mode="rows", **options):
        clock = [float(NOW), 100.0]
        gps = SimpleNamespace(fix={"valid": False})
        gps.snapshot = lambda: dict(gps.fix)
        cfg = config.load(os.devnull)
        cfg.update(log_without_fix=mode, ble=False, adsb=False, lora=False, drive_alerts=False,
                   deep_scan=False, direct_scan=False, power_guard=False)
        cfg.update(options)
        subject = engine.Wardrive(cfg, gps, root=tmp_path, fleet=Fleet,
                                  adapters=[{"interface": "synthetic", "external": True, "bands": ["2.4"]}],
                                  clock=lambda: clock[0])
        subject.node_clock = lambda: clock[1]
        subject.start()
        drives.append(subject)
        return subject, gps, clock

    yield make
    for subject in drives:
        subject.stop()


def records(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


@pytest.mark.parametrize("mode", ["summary", "rows"])
def test_no_fix_records_locally_and_can_be_opened_without_map_positions(drive_factory, mode):
    subject, _, _ = drive_factory(mode)
    subject._wifi_sink([NET], {})
    subject._ble_sink([{"address": "02:00:00:00:00:02", "name": "Synthetic Bluetooth", "rssi": -70}], {})
    assert subject.waiting and subject.elapsed() >= 0
    assert subject.tracker.summary()["wifi"] == subject.tracker.summary()["ble"] == 1
    assert subject.log_path is None and subject.rows == 0
    assert subject.checkpoint()
    status = subject.status()
    assert status["log_without_fix"] == mode and status["local_log"]
    assert status["local_rows"] == (2 if mode == "rows" else 0)
    path = Path(status["local_log"])
    assert subject.active_log() == path and subject.active_local(path)
    assert all(row["StrongestLatitude"] == row["StrongestLongitude"] == "" for row in records(path))
    book = logbook.open_logs([path])
    assert book.total == 2 and all(section.mapped == 0 for section in book.order)
    assert not book.route and book.section("wifi").rows[0]["count"] == 1
    device = subject.tracker.find("BLE", "02:00:00:00:00:02")
    assert device_row(device, NOW)["best"] == -70 and device_row(device, NOW)["lat"] is None
    subject.stop()
    assert path.exists() and not subject.active_local(path)


def test_default_off_still_waits_for_fix_and_writes_no_local_files(drive_factory):
    subject, _, _ = drive_factory("off")
    subject._wifi_sink([NET], {})
    assert subject.waiting and subject.tracker.summary()["total"] == 0
    assert not subject.checkpoint() and not unlocated.local_logs(subject.logs)
    assert config.DEFAULTS["log_without_fix"] == "off"


def test_local_wifi_bluetooth_mode_keeps_other_feeds_first_fix_gate(drive_factory):
    subject, gps, _ = drive_factory()
    subject._wifi_sink([NET], {})
    assert subject.local_rows == 1 and not subject._counting()
    gps.fix = FIX
    assert subject._counting()


@pytest.mark.parametrize("mode", ["summary", "rows"])
def test_first_real_fix_keeps_local_records_and_earns_only_real_positioned_rows(drive_factory, mode):
    subject, gps, clock = drive_factory(mode)
    subject._wifi_sink([NET], {})
    local_base = subject._local_log
    gps.fix = FIX
    clock[0] += 10
    clock[1] += 10
    subject._wifi_sink([dict(NET, rssi=-65)], {})
    subject.stop()
    assert subject.log_path == local_base and not subject.waiting
    with subject.log_path.open(encoding="utf-8", newline="") as stream:
        next(stream)
        positioned = list(csv.DictReader(stream))
    assert len(positioned) == 1 and positioned[0]["RSSI"] == "-65"
    assert positioned[0]["CurrentLatitude"] == "35.0000000"
    summary = records(unlocated.summary_path(local_base))
    assert len(summary) == 1 and summary[0]["Sightings"] == "2"
    assert unlocated.local_logs(subject.logs) == []
    assert set(uploads.sites(subject.log_path.name)) == set(uploads.SERVICES)


def test_stale_receiver_clock_and_delayed_gap_report_stay_local(drive_factory):
    subject, gps, clock = drive_factory()
    gps.fix = FIX
    subject._wifi_sink([NET], {})
    clock[0] += 10
    clock[1] += 10
    gps.fix = {"valid": False, "utc": "2027-01-15T08:00:00Z", "age_seconds": 100}
    subject._wifi_sink([dict(NET, bssid="02:00:00:00:00:02")], {})
    assert subject.tracker.find("WIFI", "02:00:00:00:00:02").last_seen == clock[0]
    clock[0] += 10
    clock[1] += 10
    gps.fix = FIX
    subject._wifi_sink([dict(NET, bssid="02:00:00:00:00:03", lag=5)], {})
    assert subject.tracker.find("WIFI", "02:00:00:00:00:03").best is None
    subject.stop()
    assert subject.rows == 1 and subject.local_rows == 2


def test_ignore_rssi_and_hidden_filters_apply_to_local_recordings(drive_factory):
    subject, _, _ = drive_factory(ignore=[NET["bssid"]], log_hidden=False, min_rssi=-80)
    subject._wifi_sink([NET, dict(NET, bssid="02:00:00:00:00:02", ssid=""),
                        dict(NET, bssid="02:00:00:00:00:03", rssi=-90)], {})
    assert subject._local_log is None and not subject.local_paths


def test_relog_budget_rotation_and_discard_keep_prior_recording(drive_factory, monkeypatch):
    subject, _, clock = drive_factory()
    previous = subject.logs / "quartermaster_20200101-000000.nofix.csv"
    previous.write_text("earlier recording")
    subject._wifi_sink([NET], {})
    subject._wifi_sink([NET], {})
    assert subject.local_rows == 1
    monkeypatch.setattr(engine, "ROTATE_BYTES", 1)
    clock[0] += 40
    clock[1] += 40
    subject._wifi_sink([NET], {})
    assert subject.local_rows == 2 and len(subject.local_paths) == 2
    subject.discard()
    assert previous.read_text() == "earlier recording"
    assert list(subject.logs.glob("*.csv")) == [previous]


@pytest.mark.parametrize("suffix", [".summary.csv", ".nofix.csv", ".nofix-1.csv"])
def test_local_files_have_no_upload_destination_even_when_explicitly_requested(tmp_path, monkeypatch, suffix):
    path = tmp_path / ("quartermaster_20270115-080000" + suffix)
    path.write_text("synthetic")
    monkeypatch.setattr(uploads, "_request", lambda *a, **k: pytest.fail("Local recording reached a network request"))
    assert uploads.sites(path.name) == ()
    for service in uploads.SERVICES:
        assert uploads.upload(service, path, {}).state == uploads.REJECTED


def test_library_marks_local_recording_active_and_deletion_protects_companions(drive_factory):
    subject, _, _ = drive_factory()
    subject._wifi_sink([NET], {})
    controller = SimpleNamespace(drive=subject, logs_dir=subject.logs, active_log=subject.active_log,
                                 _log_entries=Controller._log_entries)
    listing = Controller.log_files(controller, imported=False)
    assert len(listing) == 1 and listing[0]["kind"] == "Local Wi-Fi + BT" and listing[0]["active"]
    assert logbook.delete_logs([subject.local_paths[0]], subject.active_log())[0] == []
    subject.stop()
    deleted, failed = logbook.delete_logs([listing[0]["path"]])
    assert not failed and len(deleted) == 2


def test_failed_summary_replace_preserves_spilled_devices(drive_factory, monkeypatch):
    subject, _, _ = drive_factory("summary")
    subject._wifi_sink([NET], {})
    subject._set_aside(subject.tracker.forget(0, NOW + 1))
    spill = subject._aside
    saved = spill.read_bytes()
    original = engine.os.replace

    def denied(src, dst):
        if str(dst).endswith(".summary.csv"):
            raise PermissionError(errno.EACCES, "synthetic storage refusal")
        return original(src, dst)

    monkeypatch.setattr(engine.os, "replace", denied)
    subject.stop()
    assert subject.failed and spill.read_bytes() == saved


def test_ordinary_positioned_summary_does_not_mislabel_local_data(drive_factory):
    subject, gps, _ = drive_factory("off")
    gps.fix = FIX
    subject._wifi_sink([NET], {})
    subject.stop()
    book = logbook.open_logs([subject.log_path])
    assert "Local observations" not in book.section("wifi").rows[0]["flags"]


def test_corrupt_numeric_local_fields_never_create_coordinates_or_invalid_counts(tmp_path):
    path = tmp_path / "quartermaster_20270115-080000.summary.csv"
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=engine.SUMMARY_COLUMNS)
        writer.writeheader()
        writer.writerow(dict(MAC=NET["bssid"], Type="WIFI", Name="Synthetic", Sightings="inf",
                             FirstSeen="nan", LastSeen="inf", StrongestLatitude="nan", StrongestLongitude="inf"))
    rows = logbook.read_local(path)
    assert rows[0]["count"] == 0 and rows[0]["first"] is rows[0]["last"] is None
    assert rows[0]["lat"] is rows[0]["lon"] is None
