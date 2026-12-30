"""Recovery preserves evidence and never replaces a completed recording with a temporary one."""

import csv
import io
import json
import os
from pathlib import Path
import tracemalloc

import pytest

from quartermaster import adsb, engine, mesh, recovery, summary_rows, wigle

NOW = 1800000000


@pytest.fixture(params=["aircraft", "mesh"])
def companion(request, tmp_path):
    kind = request.param
    if kind == "aircraft":
        module, store, key = adsb, adsb.Sky(), "aircraft"
        store.planes["a1b2c3"] = adsb.Plane("a1b2c3", NOW)
    else:
        module, store, key = mesh, mesh.Mesh(), "nodes"
        store.nodes[("meshtastic", "1234abcd")] = mesh.Node("meshtastic", "1234abcd", NOW)
    target = tmp_path / ("quartermaster_20270115-080000.%s.json.gz" % kind)
    journal = module.journal_path(target)
    data = store.dump(target.name, NOW)
    return module, key, target, journal, data


def write_json(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")
    return path.read_bytes()


def preserved(folder):
    return [path.read_bytes() for path in (folder / ".recovery").glob("*")]


def test_complete_temporary_companion_is_recovered_when_committed_journal_is_missing(companion):
    module, key, target, journal, data = companion
    temporary = journal.with_name(journal.name + ".tmp")
    write_json(temporary, data)
    assert module.recover(target.parent) == [target]
    assert len(module.load(target)[key]) == 1
    assert not temporary.exists() and not journal.exists()


def test_damaged_committed_companion_uses_valid_temporary_and_keeps_original(companion):
    module, key, target, journal, data = companion
    journal.write_bytes(b'{"incomplete":')
    write_json(journal.with_name(journal.name + ".tmp"), data)
    assert module.recover(target.parent) == [target]
    assert len(module.load(target)[key]) == 1
    assert b'{"incomplete":' in preserved(target.parent)


def test_committed_companion_wins_and_temporary_evidence_is_not_deleted(companion):
    module, _key, target, journal, data = companion
    write_json(journal, data)
    temporary = journal.with_name(journal.name + ".tmp")
    other = write_json(temporary, dict(data, now=NOW + 10))
    assert module.recover(target.parent) == [target]
    assert module.load(target)["now"] == NOW
    assert other in preserved(target.parent)


def test_existing_companion_is_not_overwritten_and_keeps_pending_journal(companion):
    module, _key, target, journal, data = companion
    target.write_bytes(b"existing recording")
    original = write_json(journal, data)
    assert module.recover(target.parent) == []
    assert target.read_bytes() == b"existing recording"
    assert original in preserved(target.parent)


@pytest.mark.parametrize("bad", [None, [], {"now": True}, {"now": float("nan")}, {"now": float("inf")}])
def test_invalid_companion_shapes_and_times_are_preserved(companion, bad):
    module, _key, target, journal, data = companion
    original = write_json(journal, dict(data, **bad) if isinstance(bad, dict) else bad)
    assert module.recover(target.parent) == []
    assert not target.exists() and original in preserved(target.parent)


def test_partial_companion_salvages_valid_records_without_discarding_bad_record(companion):
    module, key, target, journal, data = companion
    data[key].append(["invalid record"])
    original = write_json(journal, data)
    assert module.recover(target.parent) == [target]
    assert len(module.load(target)[key]) == 1
    assert original in preserved(target.parent)


@pytest.mark.parametrize("failure", ["space", "readonly", "sync"])
def test_companion_storage_failure_retains_journal_for_retry(companion, monkeypatch, failure):
    module, _key, target, journal, data = companion
    original = write_json(journal, data)

    def refused(*args, **kwargs):
        raise OSError(28 if failure == "space" else 30 if failure == "readonly" else 5, "synthetic storage failure")

    if failure == "sync":
        monkeypatch.setattr(adsb, "settle", refused)
    else:
        monkeypatch.setattr(module, "write", refused)
    assert module.recover(target.parent) == []
    assert journal.read_bytes() == original
    monkeypatch.undo()
    # A completed-but-unconfirmed rename is retained as-is; the pending source is preserved privately.
    module.recover(target.parent)
    assert target.exists() and not journal.exists()


def test_oversized_companion_is_preserved_without_unbounded_json_decode(companion, monkeypatch):
    module, _key, target, journal, data = companion
    original = write_json(journal, data)
    monkeypatch.setattr(recovery, "MAX_JOURNAL_BYTES", 32)
    assert module.recover(target.parent) == []
    assert not target.exists() and original in preserved(target.parent)


def test_preservation_failure_keeps_damaged_companion_at_its_original_path(companion, monkeypatch):
    module, _key, target, journal, _data = companion
    journal.write_bytes(b"broken")

    def refused(*args, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(recovery.tempfile, "mkstemp", refused)
    assert module.recover(target.parent) == []
    assert journal.read_bytes() == b"broken" and not target.exists()


def test_private_recovery_names_never_overwrite_previous_evidence(tmp_path):
    path = tmp_path / ".journal.part"
    path.write_bytes(b"first")
    first = recovery.preserve(path, "damaged")
    path.write_bytes(b"second")
    second = recovery.preserve(path, "damaged")
    assert first != second and first.read_bytes() == b"first" and second.read_bytes() == b"second"
    if os.name != "nt":
        assert first.parent.stat().st_mode & 0o077 == 0


def journal_bytes():
    text = io.StringIO(newline="")
    writer = csv.writer(text, lineterminator="\n")
    writer.writerow(wigle.pre_header())
    writer.writerow(wigle.COLUMNS)
    writer.writerow(["02:00:00:00:00:01", "Synthetic", "[ESS]", "2027-01-15 08:00:00", 1, 2412,
                     -60, 35, -110, 5, 3, "", "", "WIFI"])
    return text.getvalue().encode("utf-8")


def test_mixed_wifi_recovery_keeps_original_evidence_and_exact_valid_rows(tmp_path):
    target = tmp_path / "quartermaster_20270115-080000.wigle.csv"
    journal = wigle.journal_path(target)
    original = journal_bytes() + b"corrupt row\n"
    journal.write_bytes(original)
    assert engine.recover(tmp_path) == 1
    assert wigle.data_rows(target) == 1 and original in preserved(tmp_path)


def test_existing_wifi_output_preserves_journal_and_crash_accounting_together(tmp_path):
    target = tmp_path / "quartermaster_20270115-080000.wigle.csv"
    target.write_bytes(journal_bytes())
    journal = wigle.journal_path(target)
    journal.write_bytes(journal_bytes() + b"interrupted")
    owners = summary_rows.owners_path(journal)
    owners.write_bytes(b"ownership evidence")
    index = Path(str(journal) + ".summary-rows.sqlite")
    index.write_bytes(b"count evidence")
    original = journal.read_bytes()
    assert engine.recover(tmp_path) == 0
    assert wigle.data_rows(target) == 1
    kept = preserved(tmp_path)
    assert original in kept and b"ownership evidence" in kept and b"count evidence" in kept


def test_unrecoverable_wifi_journal_keeps_its_accounting_for_a_later_retry(tmp_path):
    journal = wigle.journal_path(tmp_path / "quartermaster_20270115-080000.wigle.csv")
    journal.write_bytes(b"broken header")
    owners = summary_rows.owners_path(journal)
    owners.write_bytes(b"ownership evidence")
    assert engine.recover(tmp_path) == 0
    assert journal.exists() and owners.read_bytes() == b"ownership evidence"


def test_ownership_spool_memory_does_not_grow_with_observation_count(tmp_path):
    history = summary_rows.RowOwners()
    journal = tmp_path / ".quartermaster_20270115-080000.wigle.csv.part"
    history.append(journal, 100, 0)
    tracemalloc.start()
    try:
        for visit in range(1, 50000):
            history.append(journal, 100 + 150 * visit, visit)
        current, peak = tracemalloc.get_traced_memory()
        assert current < 128 * 1024 and peak < 256 * 1024
    finally:
        tracemalloc.stop()
        history.close()
    assert history.error is None
    assert summary_rows.owners_path(journal).stat().st_size == 50000 * summary_rows.PAIR.size
    history.cleanup()
