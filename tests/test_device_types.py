"""Conservative local Bluetooth type discovery, derived migration, and full history."""

import sqlite3
import threading

import pytest

from qmdesk import devicehistory, devicetypes
from test_device_history import MAC, OTHER, NOW, log, row


@pytest.mark.parametrize("name,expected", [
    ("Taylor's iPhone 15 Pro", "phone"), ("iPhone15Pro", "phone"), ("Pixel 9 Pro", "phone"),
    ("My phone", "phone"), ("Phone", "phone"), ("phonebook", "unknown"), ("heartbeat", "unknown"),
    ("Galaxy S24 Ultra", "phone"), ("Galaxy Buds3 Pro", "headphones"), ("Pixel Buds Pro", "headphones"),
    ("AirPods Max", "airpods"), ("AirPodsPro2", "airpods"), ("Beats Studio3", "beats"),
    ("Powerbeats Pro", "beats"), ("Beats Pill speaker", "beats_speaker"), ("Bose SoundLink", "speaker"),
    ("WH-1000XM5", "headphones"), ("Galaxy Watch 6", "watch"), ("Apple Watch", "watch"),
    ("iPad", "tablet"), ("Galaxy Tab S9", "tablet"), ("MacBookPro", "computer"),
    ("AirTag", "tracker"), ("Tile Mate", "tracker"), ("Galaxy SmartTag2", "tracker"),
    ("Apple", "unknown"), ("Samsung", "unknown"), ("Bose", "unknown"), ("Beats", "unknown"),
    ("Galaxy", "unknown"), ("Pixel", "unknown"), ("Android TV", "unknown"), ("", "unknown"),
    ("pineapplepods", "unknown"), ("iPhone and AirPods", "conflicting"),
])
def test_recorded_names_supply_conservative_hints(name, expected):
    evidence = devicetypes.Evidence()
    evidence.add(name)
    actual, reason = evidence.result()
    assert actual == expected
    assert reason and len(reason) <= 700
    if actual not in ("unknown", "conflicting"):
        assert "Name-based estimate" in reason


def test_alias_evidence_is_bounded_and_specific_audio_names_refine_generic_ones():
    evidence = devicetypes.Evidence()
    for name in ("Headphones", "AirPods Pro", "", "A different generic name"):
        evidence.add(name)
    assert evidence.result()[0] == "airpods"
    for i in range(10000):
        evidence.add("AirPods " + "x" * 100 + str(i))
    assert len(evidence.clues) == 2 and len(evidence.result()[1]) < 400
    evidence.add("Beats Solo 4")
    assert evidence.result()[0] == "conflicting"


def sample_archive(root):
    first = log(root, "first.wigle.csv", [row(kind="BLE", name="iPhone"),
        row(kind="BT", name="AirPods Max", mac=OTHER), row(name="iPhone hotspot"),
        row(kind="BLE", name="Beats Pill", mac="02:11:22:33:44:77"),
        row(kind="BLE", name="Apple", mac="02:11:22:33:44:88")])
    later = log(root, "later.wigle.csv", [row(kind="BLE", name="Renamed", when="2026-12-31 12:00:00"),
        row(kind="BT", name="Headphones", mac=OTHER, when="2026-12-31 12:00:00")])
    store = devicehistory.DeviceHistory(root)
    assert store.sync()["status"] == "complete"
    return store, first, later


def test_types_filter_selected_logs_and_the_archive_without_filtering_identity_history(tmp_path):
    store, first, later = sample_archive(tmp_path)
    phones = store.devices({"device_type": "phone", "kind": "bluetooth"})
    assert phones["classification_status"] == "ready" and phones["total"] == 1
    assert phones["rows"][0]["device_type"] == "phone" and "iPhone" in phones["rows"][0]["device_type_evidence"]
    assert phones["rows"][0]["name"] == "Renamed"
    assert store.devices({"source": later, "device_type": "phone"})["total"] == 1
    assert store.devices({"source": first, "device_type": "headphones"})["total"] == 1
    assert store.devices({"device_type": "beats"})["rows"][0]["device_type"] == "beats_speaker"
    assert store.devices({"device_type": "speaker"})["total"] == 1
    assert store.devices({"device_type": "unknown"})["total"] == 1
    assert store.devices({"device_type": "not_applicable"})["rows"][0]["kind"] == "WIFI"
    assert store.devices({"device_type": "phone", "kind": "WIFI"})["total"] == 0
    assert store.devices({"device_type": "phone", "text": MAC.replace(":", "")})["total"] == 1
    assert store.devices({"device_type": "phone", "text": "iPhone"})["total"] == 1
    assert store.devices({"device_type": "phone"}, limit=1, offset=10)["total"] == 1
    history = store.history("BLE", MAC, {"device_type": "speaker"})
    assert history["total"] == 2 and len(history["device"]["names"]) == 2
    assert history["device"]["device_type"] == "phone" and history["device"]["sources"] == 2
    assert {r["source"] for r in history["rows"]} == {store._path(first), store._path(later)}


def test_near_event_types_scope_only_discovery_and_preserve_prior_drive_evidence(tmp_path):
    store, _first, later = sample_archive(tmp_path)
    trail = store.trail(later)
    point = trail["points"][0]
    result = store.near_event(later, point["id"], source_sha=trail["source_sha"], device_type="phone")
    assert result["classification_status"] == "ready" and result["total"] == 1
    assert result["rows"][0]["earlier_other_sources"] == 1
    assert result["rows"][0]["device_type"] == "phone"
    assert store.history("BLE", MAC)["total"] == 2
    assert store.near_event(later, point["id"], device_type="speaker")["total"] == 0


def legacy(store):
    with sqlite3.connect(store.path) as con:
        con.execute("DROP INDEX devices_type_latest")
        con.execute("ALTER TABLE devices DROP COLUMN device_type_evidence")
        con.execute("ALTER TABLE devices DROP COLUMN device_type")
        con.execute("DELETE FROM metadata WHERE key='device_type_version'")
        con.execute("PRAGMA user_version=1")


def snapshot(store):
    with sqlite3.connect(store.path) as con:
        return tuple(tuple(con.execute("SELECT * FROM " + table + " ORDER BY 1,2"))
                     for table in ("observations", "refs", "sources"))


def test_old_index_stays_readable_and_migrates_only_on_explicit_worker_sync(tmp_path, monkeypatch):
    store, _first, _later = sample_archive(tmp_path)
    legacy(store)
    before = snapshot(store)
    assert store.devices({"kind": "bluetooth"})["total"] == 4
    assert store.devices()["classification_status"] == "pending"
    pending = store.devices({"device_type": "phone"})
    assert pending["classification_status"] == "pending" and pending["error"]
    assert store.history("BLE", MAC)["total"] == 2
    with sqlite3.connect(store.path) as con:
        assert con.execute("PRAGMA user_version").fetchone()[0] == 1
        assert "device_type" not in {r[1] for r in con.execute("PRAGMA table_info(devices)")}
    monkeypatch.setattr(devicehistory, "_hash", lambda *args: pytest.fail("migration must not reread sources"))
    progress = []
    assert store.sync(paths=(), verify=False, progress=progress.append)["status"] == "complete"
    assert snapshot(store) == before
    assert any(p["phase"] == "classifying" for p in progress)
    assert store.devices({"device_type": "phone"})["total"] == 1
    with sqlite3.connect(store.path) as con:
        assert con.execute("PRAGMA user_version").fetchone()[0] == 2
        plan = str(con.execute("EXPLAIN QUERY PLAN SELECT * FROM devices WHERE device_type='phone' "
                               "ORDER BY last DESC,kind,address LIMIT 20").fetchall())
        assert "devices_type_latest" in plan


def test_canceled_backfill_remains_pending_preserves_sources_and_can_resume(tmp_path, monkeypatch):
    store, _first, _later = sample_archive(tmp_path)
    legacy(store)
    before = snapshot(store)
    cancel = threading.Event()
    add = devicetypes.Evidence.add

    def stop(evidence, name):
        add(evidence, name)
        cancel.set()

    with monkeypatch.context() as patch:
        patch.setattr(devicetypes.Evidence, "add", stop)
        assert store.sync(paths=(), cancel=cancel)["status"] == "canceled"
    assert snapshot(store) == before
    assert store.devices()["classification_status"] == "pending"
    assert store.sync(paths=())["status"] == "complete"
    assert store.devices({"device_type": "phone"})["total"] == 1


def test_conflicting_aliases_and_discard_recalculate_without_merging_addresses(tmp_path):
    first = log(tmp_path, "phone.wigle.csv", [row(kind="BLE", name="iPhone")])
    second = log(tmp_path, "earbuds.wigle.csv", [row(kind="BLE", name="AirPods"),
        row(kind="BLE", name="AirPods", mac=OTHER)])
    store = devicehistory.DeviceHistory(tmp_path)
    store.sync()
    assert store.devices({"device_type": "conflicting"})["total"] == 1
    assert store.devices({"device_type": "airpods"})["rows"][0]["address"] == OTHER
    assert store.history("BLE", MAC)["device"]["device_type_confidence"] == "conflicting"
    store.forget([first])
    assert store.devices({"device_type": "conflicting"})["total"] == 0
    assert store.devices({"device_type": "airpods"})["total"] == 2
    second.unlink()
    store.sync()
    assert store.devices({"device_type": "airpods"})["total"] == 2  # missing source is retained history


def test_empty_metadata_and_random_addresses_do_not_establish_physical_types(tmp_path):
    import json
    path = tmp_path / "logs" / "records.jsonl"
    path.parent.mkdir()
    path.write_text("\n".join(json.dumps({"transport": "ble", "address": mac, "name": "",
        "vendor": "Apple", "address_type": "random", "time": NOW}) for mac in (MAC, OTHER)))
    store = devicehistory.DeviceHistory(tmp_path)
    store.sync()
    result = store.devices({"device_type": "unknown"})
    assert result["total"] == 2 and all(r["random"] for r in result["rows"])
    assert store.devices({"device_type": "phone"})["total"] == 0
    with pytest.raises(ValueError, match="Unknown device type"):
        store.devices({"device_type": "invented"})


def test_unchanged_refresh_reuses_types_and_canceled_queries_remain_readable(tmp_path, monkeypatch):
    store, _first, _later = sample_archive(tmp_path)
    monkeypatch.setattr(store, "_classify", lambda *args: pytest.fail("unchanged archive must reuse type hints"))
    assert store.sync(verify=False)["unchanged"] == 2
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(devicehistory.Cancelled):
        store.devices({"device_type": "phone"}, cancel=cancel)
    assert store.devices({"device_type": "phone"})["total"] == 1
