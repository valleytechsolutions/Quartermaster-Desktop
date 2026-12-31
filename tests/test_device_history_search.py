"""Derived alias migration, transactional maintenance and complete local search."""
from contextlib import closing
import gzip
import sqlite3

import pytest

from qmdesk import devicehistory as history
from test_device_history import MAC, OTHER, NOW, log, row


def aliases(store):
    with closing(sqlite3.connect(store.path)) as con:
        return con.execute("SELECT kind,address,name,observations FROM search_aliases ORDER BY 1,2,3").fetchall()


def old_index(store):
    """Remove only the new derived cache to model an existing version-2 index."""
    with closing(sqlite3.connect(store.path)) as con, con:
        con.execute("DROP TRIGGER search_alias_insert")
        con.execute("DROP TRIGGER search_alias_delete")
        con.execute("DROP TABLE search_aliases")
        con.execute("DELETE FROM metadata WHERE key='search_version'")


def evidence(store):
    with closing(sqlite3.connect(store.path)) as con:
        return con.execute("SELECT * FROM observations ORDER BY id").fetchall()


def test_old_index_prepares_aliases_without_reparsing_or_changing_evidence(tmp_path, monkeypatch):
    source = log(tmp_path, rows=[row(name="Old Model-X Pro"), row(name="Current name", when=NOW + 10)])
    original = source.read_bytes()
    store = history.DeviceHistory(tmp_path)
    store.sync()
    before = evidence(store)
    old_index(store)
    assert store.status()["search_status"] == "pending"
    assert store.devices({"text": "pro old"})["total"] == 1  # Correct fallback before migration.
    monkeypatch.setattr(history, "records", lambda *args: pytest.fail("Migration reparsed a source"))
    phases = []
    assert store.sync(paths=[], progress=lambda state: phases.append(state["phase"]))["status"] == "complete"
    assert "preparing_search" in phases
    assert store.status()["search_status"] == "ready"
    assert store.devices({"text": "pro old"})["total"] == 1
    assert len(aliases(store)) == 2 and evidence(store) == before and source.read_bytes() == original
    phases.clear()
    store.sync(paths=[], progress=lambda state: phases.append(state["phase"]))
    assert "preparing_search" not in phases


def test_cancel_during_alias_sql_rolls_back_cache_and_keeps_previous_history(tmp_path):
    log(tmp_path, rows=[row(name="Fixture %d" % (i % 30), when=NOW + i) for i in range(3000)])
    store = history.DeviceHistory(tmp_path)
    store.sync()
    before = evidence(store)
    old_index(store)
    preparing, checks = [], []

    def cancel():
        if preparing:
            checks.append(True)
        return len(checks) > 10

    result = store.sync(paths=[], cancel=cancel,
                        progress=lambda state: preparing.append(True) if state["phase"] == "preparing_search" else None)
    assert result["status"] == "canceled" and len(checks) > 10
    assert aliases(store) == [] and store.status()["search_status"] == "pending"
    assert evidence(store) == before and store.history("WIFI", MAC)["total"] == 3000
    assert store.sync(paths=[])["status"] == "complete" and len(aliases(store)) == 30


def test_cache_storage_failure_rolls_back_readiness_and_evidence(tmp_path, monkeypatch):
    log(tmp_path)
    store = history.DeviceHistory(tmp_path)
    store.sync()
    old_index(store)
    before = evidence(store)
    prepare = store._prepare_search

    def fail_after_build(*args):
        prepare(*args)
        raise OSError("Synthetic cache storage failure")

    monkeypatch.setattr(store, "_prepare_search", fail_after_build)
    with pytest.raises(OSError, match="cache storage"):
        store.sync(paths=[])
    assert aliases(store) == [] and store.status()["search_status"] == "pending"
    assert evidence(store) == before
    monkeypatch.setattr(store, "_prepare_search", prepare)
    store.sync(paths=[])
    assert aliases(store) == [("WIFI", MAC, "Library", 1)]


def test_alias_counts_follow_observations_not_copies_and_discard_only_unshared_evidence(tmp_path):
    source = log(tmp_path, rows=[row(name="Older name"), row(name="Older name", when=NOW + 1)])
    copy = source.with_suffix(".csv.gz")
    copy.write_bytes(gzip.compress(source.read_bytes()))
    current = log(tmp_path, "later.csv", [row(name="Current name", when=NOW + 2)])
    store = history.DeviceHistory(tmp_path)
    store.sync()
    assert aliases(store) == [("WIFI", MAC, "Current name", 1), ("WIFI", MAC, "Older name", 2)]
    store.forget([source])
    assert store.devices({"text": "older"})["total"] == 1
    assert aliases(store)[1][-1] == 2
    store.forget([copy])
    assert store.devices({"text": "older"})["total"] == 0
    assert aliases(store) == [("WIFI", MAC, "Current name", 1)]
    current.unlink()  # Ordinary deletion retains evidence and alias.
    store.sync()
    assert store.devices({"text": "current"})["total"] == 1


def test_replacement_updates_cache_and_failed_replacement_restores_it(tmp_path):
    source = log(tmp_path, rows=[row(name="Old"), row(name="Old", when=NOW + 1)])
    store = history.DeviceHistory(tmp_path)
    store.sync()
    log(tmp_path, rows=[row(name="Old"), row(name="New", when=NOW + 2)])
    store.sync()
    assert aliases(store) == [("WIFI", MAC, "New", 1), ("WIFI", MAC, "Old", 1)]
    before = evidence(store)
    log(tmp_path, rows=[row(name="Never committed")])
    with source.open("a") as stream:
        stream.write(MAC + ',"broken')
    assert store.sync()["errors"]
    assert aliases(store) == [("WIFI", MAC, "New", 1), ("WIFI", MAC, "Old", 1)]
    assert evidence(store) == before and store.devices({"text": "Never committed"})["total"] == 0


@pytest.mark.parametrize("query", ["021122", "02-11-22", "0211.22", "02 11 22", "02:11:2"])
def test_partial_addresses_normalize_common_separators(tmp_path, query):
    log(tmp_path, rows=[row()])
    store = history.DeviceHistory(tmp_path)
    store.sync()
    assert [item["address"] for item in store.devices({"text": query})["rows"]] == [MAC]


@pytest.mark.parametrize("query", [MAC, MAC.lower().replace(":", "-"), MAC.replace(":", ""), "0211.2233.4455"])
def test_exact_address_ranks_first_but_original_text_still_matches_raw_alias(tmp_path, query):
    log(tmp_path, rows=[row(), row(mac=OTHER, name="Named " + query, when=NOW + 100)])
    store = history.DeviceHistory(tmp_path)
    store.sync()
    for filters in ({"text": query}, {"text": query, "source_id": 1}, {"text": query, "start": NOW - 1}):
        result = store.devices(filters, limit=1)
        assert result["total"] == 2 and result["rows"][0]["address"] == MAC
        assert store.devices(filters, limit=1, offset=1)["rows"][0]["address"] == OTHER
        assert store.devices(filters, limit=1, offset=2)["rows"] == []


def test_keywords_stay_within_one_alias_and_protocol_and_keep_wildcards_literal(tmp_path):
    log(tmp_path, rows=[row(name="Old Model-X Pro"), row(name="Current name", when=NOW + 1),
                       row(mac=OTHER, name="Old Model", when=NOW), row(mac=OTHER, name="Pro", when=NOW + 1),
                       row(mac=OTHER, name="Old Model-X Pro", kind="BLE", when=NOW + 2),
                       row(name=r"Literal 100% under_score \path", when=NOW + 3)])
    store = history.DeviceHistory(tmp_path)
    store.sync()
    result = store.devices({"text": "pro   model old", "kind": "WIFI"})
    assert result["total"] == 1 and result["rows"][0]["address"] == MAC
    assert store.devices({"text": "model x", "kind": "bluetooth"})["total"] == 1
    for text in ("100%", "under_score", r"\path", "%", "_"):
        assert store.devices({"text": text})["total"] == 1
    assert store.devices({"text": "underXscore"})["total"] == 0
    with pytest.raises(ValueError, match="16 words"):
        store.devices({"text": " ".join("word%d" % n for n in range(17))})


def test_context_filters_use_actual_time_place_and_archive_aliases_but_history_is_complete(tmp_path):
    first = log(tmp_path, rows=[row(name="Old Model-X Pro", kind="BLE")])
    log(tmp_path, "later.csv", [row(name="Current name", kind="BLE", when=NOW + 3600, lat=41, lon=-74)])
    store = history.DeviceHistory(tmp_path)
    store.sync()
    filters = {"source": first, "text": "pro old", "center": (40, -75, 50), "start": NOW - 1, "end": NOW + 1}
    assert store.devices(filters)["total"] == 1
    assert store.devices(dict(filters, start=NOW + 10, end=NOW + 20))["total"] == 0
    assert store.devices(dict(filters, center=(41, -74, 50)))["total"] == 0
    assert store.devices(dict(filters, text="current"))["total"] == 1
    complete = store.history("BLE", MAC)
    assert complete["total"] == 2 and len(complete["points"]) == 2
    assert set(complete["device"]["names"]) == {"Old Model-X Pro", "Current name"}


@pytest.mark.parametrize("pending_cache", [False, True])
def test_unnamed_context_matches_archive_alias_without_borrowing_other_identity_or_context(tmp_path, pending_cache):
    previous = log(tmp_path, "prior.csv", [
        row(name="Galaxy Buds Pro", kind="BLE", when=NOW - 100, lat=42, lon=-77),
        row(name="Renamed audio", kind="BLE", when=NOW - 50, lat=42, lon=-77),
        row(mac=OTHER, name="Galaxy Buds Pro", kind="BLE", when=NOW - 100),
        row(name="Independent Wi-Fi", kind="WIFI", when=NOW - 100)])
    current = log(tmp_path, "current.csv", [row(name="", kind="BLE", when=NOW + n) for n in range(3)] +
                  [row(name="", kind="WIFI", when=NOW)])
    store = history.DeviceHistory(tmp_path)
    store.sync()
    if pending_cache:
        old_index(store)
    filters = {"source": current, "kind": "bluetooth", "device_type": "headphones", "text": "pro galaxy"}
    result = store.devices(filters)
    assert result["total"] == 1 and result["rows"][0]["address"] == MAC
    assert result["search_status"] == ("pending" if pending_cache else "ready")
    source_id = next(item["id"] for item in store.sources() if item["path"] == store._path(current))
    assert store.devices(dict(filters, source_id=source_id, source=None))["total"] == 1
    assert store.devices(dict(filters, text="renamed audio"))["total"] == 1
    assert store.devices(dict(filters, text="galaxy audio"))["total"] == 0  # Not across two aliases.
    assert store.devices(dict(filters, kind="WIFI", device_type="all"))["total"] == 0
    assert store.devices(dict(filters, text=OTHER))["total"] == 0
    assert store.devices(dict(filters, start=NOW + 10, end=NOW + 20))["total"] == 0
    assert store.devices(dict(filters, center=(42, -77, 10)))["total"] == 0
    assert store.devices(dict(filters, source=None, start=NOW, end=NOW + 2,
                              center=(40, -75, 10)))["total"] == 1

    point = store.trail(current)["points"][0]
    scoped = store.near_event(current, point["id"], text="pro galaxy", device_type="headphones",
                              radius_m=10, window_seconds=5)
    assert scoped["total"] == 1
    selected = scoped["rows"][0]
    assert (selected["kind"], selected["address"]) == ("BLE", MAC)
    assert selected["context_records"] == selected["context_observations"] == 3
    assert selected["context_first"] == NOW and selected["context_last"] == NOW + 2
    assert selected["earlier_records"] == selected["earlier_other_records"] == 2
    assert selected["earlier_other_sources"] == 1
    assert store.near_event(current, point["id"], text="galaxy audio")["total"] == 0
    assert store.near_event(current, point["id"], kind="WIFI", text="pro galaxy")["total"] == 0
    complete = store.history("BLE", MAC)
    assert complete["total"] == 5
    assert {row["source"] for row in complete["rows"]} == {store._path(current), store._path(previous)}


def test_search_selection_keeps_every_distinct_record_reachable_by_page(tmp_path):
    log(tmp_path, rows=[row(name="Old Model-X Pro" if n == 0 else "Renamed", kind="BLE", when=NOW + n)
                       for n in range(501)])
    store = history.DeviceHistory(tmp_path)
    store.sync()
    selected = store.devices({"text": "pro old"})["rows"][0]
    ids = []
    for offset in (0, 200, 400):
        result = store.history(selected["kind"], selected["address"], offset=offset)
        ids.extend(item["id"] for item in result["rows"])
    assert result["total"] == len(set(ids)) == 501


def test_multiple_matching_aliases_return_one_device_per_protocol_across_pages(tmp_path):
    log(tmp_path, rows=[row(name="Buds old", kind="BLE"), row(name="Buds new", kind="BLE", when=NOW + 1),
                       row(name="Buds other protocol", kind="WIFI", when=NOW + 2)])
    store = history.DeviceHistory(tmp_path)
    store.sync()
    result = store.devices({"text": "buds"})
    assert result["total"] == len(result["rows"]) == 2
    assert {item["kind"] for item in result["rows"]} == {"BLE", "WIFI"}
    assert store.devices({"text": "buds", "kind": "bluetooth"})["total"] == 1
    pages = [store.devices({"text": "buds"}, limit=1, offset=offset) for offset in range(3)]
    assert all(page["total"] == 2 for page in pages)
    assert len({(page["rows"][0]["kind"], page["rows"][0]["address"]) for page in pages[:2]}) == 2
    assert pages[2]["rows"] == []
