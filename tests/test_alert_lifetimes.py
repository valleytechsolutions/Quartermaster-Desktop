"""Alert storage and address rotation must not retain data or block display state."""

import gc
import threading
import time
import weakref

import pytest

from quartermaster import drive_watch, recon


class Player:
    failed = False

    def __init__(self):
        self.stops = 0

    def play(self, *args, **kwargs):
        return True

    def available(self):
        return True

    def stop(self):
        self.stops += 1


class GPS:
    def snapshot(self):
        return {"valid": False}


def watcher(tmp_path, **options):
    return drive_watch.DriveWatch({"drive_alert_types": ["glasses"], "drive_alert_min": "low"},
                                 GPS(), tmp_path, player=Player(), **options)


def test_classifier_cache_keeps_hot_entries_across_all_input_kinds(tmp_path, monkeypatch):
    watch = watcher(tmp_path, threads=False)
    monkeypatch.setattr(drive_watch, "CLASSIFICATION_CACHE_LIMIT", 3)
    calls = []

    def classify(value):
        calls.append(value)
        return {"category": None, "value": value}

    for key in (("wifi", "one"), ("ble", "two"), ("frame", "three")):
        watch._classify_cached(key, classify, key)
    watch._classify_cached(("wifi", "one"), classify, "not-called")
    watch._classify_cached(("frame", "four"), classify, "four")
    assert len(watch._cache) == 3
    assert ("wifi", "one") in watch._cache
    assert ("ble", "two") not in watch._cache
    assert "not-called" not in calls


def test_rotating_addresses_do_not_retain_evicted_handoff_records(tmp_path, monkeypatch):
    watch = watcher(tmp_path, threads=False)
    now = [1000.0]
    watch.monotonic = lambda: now[0]
    monkeypatch.setattr(drive_watch, "MAX_DEVICES", 4)
    result = {"category": "glasses", "confidence": recon.STRONG, "evidence": "fixture"}
    references = []
    for value in range(30):
        now[0] += 1
        address = "C2:00:00:00:00:%02X" % value
        watch._consider("ble", 1, address, "same fixture", -40, result, {"name": "same fixture"})
        references.append(weakref.ref(watch.devices[("ble", 1, address)]))
    gc.collect()
    assert len(watch.devices) == 4
    assert all(reference() is None for reference in references[:-4])
    assert all(reference() is not None for reference in references[-4:])


def test_slow_storage_does_not_hold_live_status_lock(tmp_path, monkeypatch):
    watch = watcher(tmp_path, threads=False)
    watch.start(time.time())
    entered, release = threading.Event(), threading.Event()

    def sync(fd):
        entered.set()
        assert release.wait(5)

    monkeypatch.setattr(drive_watch.wigle, "fsync", sync)
    writer = threading.Thread(target=watch._write, args=({"category": "glasses"},))
    writer.start()
    try:
        assert entered.wait(3)
        assert watch._lock.acquire(timeout=.2), "disk sync held the display-state lock"
        watch._lock.release()
        assert watch.status()["alerts"] == 0
    finally:
        release.set()
        writer.join(3)
        watch.stop()
    assert not writer.is_alive()


def test_timed_out_stop_leaves_file_owned_by_finishing_worker(tmp_path, monkeypatch):
    watch = watcher(tmp_path)
    entered, release = threading.Event(), threading.Event()
    original_write = watch._write_record

    def delayed(record):
        entered.set()
        assert release.wait(5)
        original_write(record)

    monkeypatch.setattr(watch, "_write_record", delayed)
    monkeypatch.setattr(watch, "_process", lambda item: watch._write({"record": item[1]}))
    watch.start(time.time())
    worker = watch._thread
    watch._put(("fixture", "accepted"), "?")
    try:
        assert entered.wait(3)
        monkeypatch.setattr(worker, "join", lambda timeout=None: None)
        watch.stop()
        assert watch._thread is worker
        with pytest.raises(RuntimeError, match="still finishing"):
            watch.start(time.time())
        watch._put(("fixture", "after-stop"), "?")
        assert not watch.rest and not watch.urgent
    finally:
        release.set()
        threading.Thread.join(worker, 3)
    assert watch._thread is None
    assert watch._log is None
    assert '"accepted"' in watch.log_path.read_text()
    assert '"after-stop"' not in watch.log_path.read_text()
    assert watch.player.stops == 0  # Shared app sounds survive the end of one drive.


def test_discard_fences_delayed_writes_and_preserves_earlier_records(tmp_path):
    watch = watcher(tmp_path, threads=False)
    watch.start(time.time())
    watch.log_path.parent.mkdir(parents=True)
    watch.log_path.write_text('earlier recording\n', encoding='utf-8')
    watch._write({"record": "this drive"})
    assert watch.discard()
    watch._write({"record": "late completion"})
    watch._put(("fixture", "late arrival"), "?")
    assert watch.log_path.read_text() == 'earlier recording\n'
    assert not watch.rest and not watch.urgent


def test_batched_alerts_are_processed_before_slow_writes(tmp_path, monkeypatch):
    watch = watcher(tmp_path, threads=False)
    actions = []

    def process(item):
        actions.append(("grade", item[1]))
        watch._write({"number": item[1]})

    monkeypatch.setattr(watch, "_process", process)
    monkeypatch.setattr(watch, "_write_record", lambda record: actions.append(("write", record["number"])))
    watch._put_many([(("fixture", value), "?") for value in range(4)])
    watch.drain()
    assert actions == [("grade", value) for value in range(4)] + [("write", value) for value in range(4)]
    assert not hasattr(watch._log_batches, "records")


def test_frame_cache_includes_evidence_beyond_the_first_64_bytes(tmp_path, monkeypatch):
    from qmdesk.core import Recon
    calls = []

    def classify(address, *args, **kwargs):
        calls.append(kwargs["frame"])
        return {"category": None, "confidence": recon.NONE}

    monkeypatch.setattr(recon, "classify_wifi", classify)
    watch = watcher(tmp_path, threads=False)
    scan = Recon({}, GPS(), root=tmp_path, adapters=[])
    for suffix in (b"first", b"second", b"first"):
        frame = b"a" * 64 + suffix
        watch._frame({"address": "02:00:00:00:00:01", "frame": frame})
        scan.classify("wifi", {"bssid": "02:00:00:00:00:01", "frame": frame})
    assert len(calls) == 4  # Each owner grades both distinct frames once.


def test_concurrent_recon_cache_remains_bounded_without_flushing_hot_results(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from qmdesk.core import Recon
    scan = Recon({}, GPS(), root=tmp_path, adapters=[])
    scan.CACHE_LIMIT = 5
    monkeypatch.setattr(recon, "classify_wifi", lambda address, name: {"category": None, "name": name})

    def classify(value):
        return scan.classify("wifi", {"bssid": "02:00:00:00:00:01", "ssid": str(value)})

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert [row["name"] for row in pool.map(classify, range(100))] == [str(value) for value in range(100)]
    assert len(scan._cache) == 5
    hot = classify("hot")
    classify("new")
    assert classify("hot") is hot
