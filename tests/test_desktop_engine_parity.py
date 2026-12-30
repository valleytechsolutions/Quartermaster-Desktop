"""Desktop integration of the upstream recording and live-list lifetime fixes."""
import csv
import gc
import io
import queue
import threading
from types import SimpleNamespace
import weakref

import pytest

from quartermaster import engine, tracker, wigle


NOW = 1800000000
FIX = {"valid": True, "latitude": 35.0, "longitude": -110.0, "accuracy": 5.0}


def test_desktop_visible_budget_avoids_a_full_walk_with_rare_bluetooth_and_tied_wifi():
    from qmdesk.core import LIVE_LIMIT

    class NoWholeWalk(dict):
        def values(self):
            raise AssertionError("A Desktop live frame traversed the complete drive")

    subject = tracker.Tracker()
    rare, _, _ = subject.observe(tracker.BLE, "rare", -60, 1)
    for index in range(30_000):
        subject.observe(tracker.WIFI, str(index), -60, 2)
    subject.devices = NoWholeWalk(subject.devices)
    assert tracker.RECENT_CACHE_ROWS >= LIVE_LIMIT
    assert len(subject.recent(LIVE_LIMIT)) == LIVE_LIMIT
    for index in range(100):
        subject.observe(tracker.WIFI, str(29_999 - index), -50, 3 + index)
        assert subject.recent(LIVE_LIMIT, (tracker.BLE,)) == [rare]
        assert len(subject.recent(LIVE_LIMIT)) == LIVE_LIMIT
    assert len(subject._recent_members) <= 3 * tracker.RECENT_CACHE_ROWS


def journal_bytes(rows=()):
    text = io.StringIO(newline="")
    writer = csv.writer(text, lineterminator="\n")
    writer.writerow(wigle.pre_header())
    writer.writerow(wigle.COLUMNS)
    writer.writerows(rows)
    return text.getvalue().encode("utf-8")


@pytest.mark.parametrize("content", [b"", b"wrong header\n", journal_bytes() + b"damaged,observation\n"])
def test_invalid_journal_survives_direct_and_startup_recovery(tmp_path, content):
    path = tmp_path / "quartermaster_20270115-080000.wigle.csv"
    journal = wigle.journal_path(path)
    journal.write_bytes(content)
    with pytest.raises(OSError, match="original kept"):
        engine._compact(journal)
    assert journal.read_bytes() == content and not path.exists()
    assert engine.recover(tmp_path) == 0
    assert journal.read_bytes() == content and not path.exists()


def test_mixed_journal_salvages_valid_rows_and_header_only_is_empty(tmp_path):
    path = tmp_path / "quartermaster_20270115-080000.wigle.csv"
    journal = wigle.journal_path(path)
    row = ["02:00:00:00:00:01", 'A,"network"', "[ESS]", "2027-01-15 08:00:00", 1, 2412,
           -60, 35, -110, 5, 3, "", "", "WIFI"]
    journal.write_bytes(journal_bytes([row]) + b"damaged,observation\n")
    assert engine._compact(journal) == {("WIFI", row[0]): 1}
    assert not journal.exists() and wigle.data_rows(path) == 1
    empty = wigle.journal_path(tmp_path / "quartermaster_20270115-080001.wigle.csv")
    empty.write_bytes(journal_bytes())
    assert engine._compact(empty) == {} and not empty.exists()


@pytest.mark.parametrize("kind", ["aircraft", "mesh"])
@pytest.mark.parametrize("journal", [False, True])
def test_companion_only_recording_reserves_its_basename(tmp_path, kind, journal):
    path = wigle.new_log_path(tmp_path, NOW)
    name = path.name.replace(".wigle.csv", ".%s.json" % kind)
    name = "." + name + ".part" if journal else name + ".gz"
    previous = tmp_path / name
    previous.write_bytes(b"earlier recording")
    taken = wigle.companion_log_names(tmp_path)
    assert taken == {path.name}
    assert wigle.new_log_path(tmp_path, NOW, taken).name == path.name.replace(".wigle.csv", "-1.wigle.csv")
    assert previous.read_bytes() == b"earlier recording"


@pytest.mark.parametrize("fail", [False, True])
def test_bluetooth_snapshot_is_released_before_idle_or_retry_wait(fail):
    class Batch(list):
        pass

    references = []

    def scan():
        batch = Batch([{"address": "02:00:00:00:00:01", "rssi": -60}])
        references.append(weakref.ref(batch))
        return batch

    class Stop:
        stopped = False

        def is_set(self):
            return self.stopped

        def wait(self, seconds):
            gc.collect()
            assert references[-1]() is None
            self.stopped = True

    def sink(*args):
        if fail:
            raise RuntimeError("synthetic observer failure")

    subject = SimpleNamespace(cfg={}, _stop=Stop(), ble=SimpleNamespace(scan=scan), waiting=False,
                              _listening=lambda _: None, _ble_sink=sink)
    engine.Wardrive._ble_loop(subject)
    assert len(references) == 1


def test_idle_compaction_worker_releases_previous_address_counts():
    class Counts(dict):
        pass

    references = []
    parts = queue.Queue()
    parts.put(("synthetic-journal", 1))

    def compacted(_):
        counts = Counts({("WIFI", "synthetic-address"): 1})
        references.append(weakref.ref(counts))
        return counts, None

    subject = SimpleNamespace(_parts=parts, _lock=threading.Lock(), _finishing=1,
                              _compacted=compacted, _finished=lambda *args: None)
    worker = threading.Thread(target=engine.Wardrive._finish_parts, args=(subject,))
    worker.start()
    try:
        parts.join()
        gc.collect()
        assert worker.is_alive() and references[-1]() is None
    finally:
        parts.put(None)
        worker.join(3)
    assert not worker.is_alive()
