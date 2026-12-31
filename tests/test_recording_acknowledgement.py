"""A rejected initial row remains available for a later checkpoint or retirement."""

import os
from types import SimpleNamespace

import pytest

from quartermaster import config, engine, wigle
from test_summary_visit_accounting import ADAPTERS, NOW, QuietFleet, networks, rows_of, summary_of


@pytest.fixture
def make_drive(tmp_path, monkeypatch):
    monkeypatch.setattr(engine.Wardrive, "_housekeeping", lambda self: None)
    drives = []

    def make(mode):
        cfg = config.load(os.devnull)
        cfg.update(log_rows=mode, ble=False, adsb=False, lora=False, drive_alerts=False,
                   deep_scan=False, direct_scan=False, power_guard=False)
        fix = {"valid": True, "latitude": 35.0, "longitude": -110.0, "accuracy": 5.0, "age_seconds": 0}
        drive = engine.Wardrive(cfg, SimpleNamespace(snapshot=lambda: dict(fix)),
                                root=tmp_path / str(len(drives)), adapters=ADAPTERS,
                                fleet=QuietFleet, clock=lambda: NOW)
        drive.start()
        drives.append(drive)
        return drive

    yield make
    for drive in drives:
        drive.stop()


def observe(drive, kind):
    if kind == "WIFI":
        drive._wifi_sink(networks(1), ADAPTERS[0])
    else:
        drive._ble_sink([{"address": networks(1)[0]["bssid"], "name": "Synthetic Bluetooth", "rssi": -60,
                          "classic": kind == "BT"}], {})
    return drive.tracker.find(kind, networks(1)[0]["bssid"])


@pytest.mark.parametrize("mode", ["track", "extremes"])
@pytest.mark.parametrize("kind", ["WIFI", "BLE", "BT"])
@pytest.mark.parametrize("recovery", ["checkpoint", "stop", "pressure"])
def test_failed_initial_row_retries_without_losing_or_duplicating_its_visit(
        make_drive, monkeypatch, mode, kind, recovery):
    drive = make_drive(mode)

    def reject(self, row):
        raise OSError(5, "Synthetic initial write failure")

    with monkeypatch.context() as failure:
        failure.setattr(wigle.WigleWriter, "write_row", reject)
        device = observe(drive, kind)
    assert drive.failed and device.logged_best is None and device.rows == 0
    assert drive.tracker.made == device.sightings == 1
    assert len(drive.tracker.pending_extremes([device])) == 1
    if recovery == "checkpoint":
        assert drive.checkpoint()
        assert not drive.tracker.pending_extremes([device])
        # The next unchanged sighting has valid movement/relog bookkeeping.
        assert observe(drive, kind) is device
    elif recovery == "pressure":
        monkeypatch.setattr(engine, "MAX_TRACKED", 0)
        drive._trim_tracked()
        assert not drive.tracker.devices and not drive._storage_paused
    drive.stop()
    rows = [row for path in drive.log_paths for row in rows_of(path)]
    assert len(rows) == 1 and rows[0]["Type"] == kind
    summary = summary_of(drive.log_path)
    assert len(summary) == 1 and summary[0]["LogRows"] == "1"
    assert drive.tracker.made == 1 and drive.failed  # Historical failure stays visible.


@pytest.mark.parametrize("mode", ["track", "extremes"])
def test_open_failure_can_recover_on_the_next_sighting(make_drive, monkeypatch, mode):
    drive = make_drive(mode)

    def reject(*args, **kwargs):
        raise OSError(5, "Synthetic open failure")

    with monkeypatch.context() as failure:
        failure.setattr(wigle.WigleWriter, "__init__", reject)
        device = observe(drive, "WIFI")
    assert device.logged_best is None
    assert observe(drive, "WIFI") is device
    assert not drive.tracker.pending_extremes([device])
    assert drive.writer.rows == 1
    drive.stop()
    assert sum(len(rows_of(path)) for path in drive.log_paths) == 1
    assert summary_of(drive.log_path)[0]["LogRows"] == "1"


@pytest.mark.parametrize("mode", ["track", "extremes"])
def test_writer_acknowledges_before_rotation_without_extra_rows(make_drive, monkeypatch, mode):
    drive = make_drive(mode)
    monkeypatch.setattr(engine, "ROTATE_BYTES", 1)
    emitted = []
    write = wigle.WigleWriter.write_row

    def record(writer, row):
        emitted.append(row)
        return write(writer, row)

    monkeypatch.setattr(wigle.WigleWriter, "write_row", record)
    drive._wifi_sink(networks(4), ADAPTERS[0])
    drive.stop()
    assert len(emitted) == 4
    assert sum(len(rows_of(path)) for path in drive.log_paths) == 4
    summary = summary_of(drive.log_path)
    assert len(summary) == 4 and all(row["LogRows"] == "1" for row in summary)
    assert drive.tracker.made == 4 and not drive.failed
