"""Dense synthetic scans retain exact visits with bounded live records and safe failure admission."""
import os
import time
from types import SimpleNamespace

import pytest
from quartermaster import config, engine
from test_summary_visit_accounting import ADAPTERS, NOW, QuietFleet, networks, rows_of, summary_of

@pytest.fixture
def make_drive(tmp_path, monkeypatch):
    monkeypatch.setattr(engine.Wardrive, "_housekeeping", lambda self: None)
    monkeypatch.setattr(engine, "MEMORY_BATCH", 8)
    drives = []
    def make(mode="extremes", local="off", positioned=True):
        cfg = config.load(os.devnull)
        cfg.update(log_rows=mode, log_without_fix=local, ble=False, adsb=False, lora=False,
                   drive_alerts=False, deep_scan=False, direct_scan=False, power_guard=False)
        fix = {"valid": True, "latitude": 35.0, "longitude": -110.0, "accuracy": 5.0, "age_seconds": 0}
        gps = SimpleNamespace(snapshot=lambda: dict(fix) if positioned else {"valid": False})
        drive = engine.Wardrive(cfg, gps, root=tmp_path / str(len(drives)), adapters=ADAPTERS,
                                fleet=QuietFleet, clock=lambda: NOW)
        drive.start()
        drives.append(drive)
        return drive
    yield make
    for drive in drives:
        drive.stop()

@pytest.mark.parametrize("mode", ["track", "extremes"])
def test_dense_recent_batch_retires_before_idle_and_bounds_peak(make_drive, monkeypatch, mode):
    drive = make_drive(mode)
    monkeypatch.setattr(engine, "MAX_TRACKED", 24)
    original, peak = drive.tracker.observe, [0]
    def observe(*args, **kwargs):
        result = original(*args, **kwargs)
        peak[0] = max(peak[0], len(drive.tracker.devices))
        return result
    monkeypatch.setattr(drive.tracker, "observe", observe)
    drive._wifi_sink(networks(160), ADAPTERS[0])
    assert len(drive.tracker.devices) <= 24 and peak[0] <= 24 + engine.MEMORY_BATCH
    assert drive.tracker.made == 160 and not drive._storage_paused
    drive.stop()
    saved = summary_of(drive.log_path)
    assert len(saved) == 160 and sum(int(row["LogRows"]) for row in saved) == 160
    assert sum(len(rows_of(path)) for path in drive.log_paths) == 160 and not drive.failed

@pytest.mark.parametrize("local", ["summary", "rows"])
def test_unlocated_retirement_keeps_local_counts_without_creating_gps(make_drive, monkeypatch, local):
    drive = make_drive(local=local, positioned=False)
    monkeypatch.setattr(engine, "MAX_TRACKED", 24)
    drive._wifi_sink(networks(80), ADAPTERS[0])
    assert len(drive.tracker.devices) <= 24 and not drive.log_paths
    drive.stop()
    saved = summary_of(drive._local_log)
    assert len(saved) == 80 and sum(int(row["UnlocatedSightings"]) for row in saved) == 80
    assert all(row["StrongestLatitude"] == row["StrongestLongitude"] == "" for row in saved)
    assert all(row["LogRows"] == "0" for row in saved)
    assert drive.local_rows == (80 if local == "rows" else 0)

@pytest.mark.parametrize("mode", ["track", "extremes"])
def test_failed_pending_endpoint_is_not_marked_saved_or_retired(make_drive, monkeypatch, mode):
    drive = make_drive(mode)
    heard = networks(40)
    drive._wifi_sink(heard, ADAPTERS[0])
    drive._wifi_sink([dict(row, rssi=-59) for row in heard], ADAPTERS[0])
    chosen = drive.tracker.oldest(1)[0]
    pending = drive.tracker.pending_extremes([chosen])
    assert pending
    monkeypatch.setattr(engine, "MAX_TRACKED", 24)
    original = drive._log
    def fail(*args, **kwargs):
        drive._write_failed(OSError("synthetic endpoint failure"))
        return False
    with monkeypatch.context() as failed:
        failed.setattr(drive, "_log", fail)
        drive._trim_tracked()
    assert drive._storage_paused and len(drive.tracker.devices) == 40
    assert drive.tracker.pending_extremes([chosen]) == pending
    assert drive.storage_pressure_status()["pauses"] == 1
    drive._storage_retry_at = 0
    drive._trim_tracked()
    assert not drive._storage_paused and len(drive.tracker.devices) <= 24
    assert drive.storage_pressure_status()["resumes"] == 1
    assert drive._log == original
    drive.stop()
    saved = summary_of(drive.log_path)
    assert len(saved) == 40 and sum(int(row["LogRows"]) for row in saved) == len(rows_of(drive.log_path))
    assert all(int(row["StrongestRSSI"]) == -59 for row in saved)


def test_busy_checkpoint_does_not_wait_and_pause_keeps_alerts_running(make_drive, monkeypatch):
    drive = make_drive()
    drive._wifi_sink(networks(40), ADAPTERS[0])
    monkeypatch.setattr(engine, "MAX_TRACKED", 24)
    with drive._saving:
        began = time.perf_counter()
        drive._trim_tracked()
        assert time.perf_counter() - began < .2 and len(drive.tracker.devices) == 40
    batches, singles = [], []
    drive.watch = SimpleNamespace(offer_wifi=lambda seen: batches.append(len(seen)), offer_ble=singles.append,
                                 status=lambda: {}, stop=lambda: None)
    drive._pause_storage()
    before = drive.tracker.sightings
    drive._wifi_sink(networks(5), ADAPTERS[0])
    drive._ble_sink([{"address": "02:00:00:FF:FF:FF", "rssi": -50, "name": "Synthetic"}], {})
    status = drive.storage_pressure_status()
    assert batches == [5] and len(singles) == 1 and drive.tracker.sightings == before
    assert status["skipped_wifi"] == 5 and status["skipped_ble"] == 1 and status["skipped"] == 6
    assert len(drive.tracker.devices) == 40  # Retry cooldown admits no new records.
    drive._storage_retry_at = 0
    drive._trim_tracked()
    assert not drive._storage_paused and drive.storage_pressure_status()["skipped"] == 6


def test_selected_retirement_cannot_remove_a_replacement_visit():
    from quartermaster.tracker import Tracker, WIFI
    tracker = Tracker()
    old, _, _ = tracker.observe(WIFI, "fixture", -60, NOW)
    assert tracker.forget_selected([old]) == [old]
    new, _, _ = tracker.observe(WIFI, "fixture", -60, NOW)
    assert new is not old and tracker.forget_selected([old]) == []
    assert tracker.devices[(WIFI, "fixture")] is new



def test_idle_extrema_query_uses_fresh_index_without_walking_full_history():
    from quartermaster.tracker import Tracker, WIFI
    tracker = Tracker(extremes=True)
    fix = {"valid": True, "latitude": 35.0, "longitude": -110.0}
    for index in range(100):
        tracker.observe(WIFI, str(index), -60, NOW, fix)
    tracker.pending_extremes()  # Clear endpoints already accepted by observe.
    class NoHistoryWalk(dict):
        def values(self):
            raise AssertionError("Idle upkeep walked the full device history")
    tracker.devices = NoHistoryWalk(tracker.devices)
    assert tracker.pending_extremes(idle_before=NOW + 600) == []

def test_no_single_sweep_saves_a_large_share_of_the_records(make_drive, monkeypatch):
    drive = make_drive()
    monkeypatch.setattr(engine, "MAX_TRACKED", 200)
    retired, real = [], drive._set_aside

    def set_aside(devices):
        retired[-1] += len(devices)
        return real(devices)

    monkeypatch.setattr(drive, "_set_aside", set_aside)
    every = networks(1000)
    for start in range(0, 1000, 10):
        retired.append(0)
        drive._wifi_sink(every[start:start + 10], ADAPTERS[0])
        assert len(drive.tracker.devices) <= 200
    assert max(retired) <= engine.MEMORY_BATCH + 10 and sum(retired) >= 800
    drive.stop()
    assert len(summary_of(drive.log_path)) == 1000 and not drive.failed
