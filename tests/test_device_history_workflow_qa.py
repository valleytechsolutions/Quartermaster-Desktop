"""Independent synthetic acceptance checks for log-trail discovery and full history."""
import csv
import threading

import pytest

from qmdesk import devicehistory as history


MAC = "02:11:22:33:44:55"
OTHER = "02:11:22:33:44:66"
NOW = 1798632000
HEADER = ("MAC", "SSID", "AuthMode", "FirstSeen", "Channel", "Frequency", "RSSI",
          "CurrentLatitude", "CurrentLongitude", "Type")


def observation(mac=MAC, kind="BLE", when=NOW, lat=40, lon=-75, name="Same name"):
    return [mac, name, "", when, "", "", -65, lat, lon, kind]


def write_log(root, name, rows):
    path = root / "logs" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["WigleWifi-1.6", "appRelease=synthetic-qa"])
        writer.writerow(HEADER)
        writer.writerows(rows)
    return path


def anchor(index, path, when=NOW):
    trail = index.trail(path)
    return trail, next(point for point in trail["points"] if point["epoch"] == when)


def test_selected_log_discovery_keeps_full_exact_identity_history(tmp_path):
    selected = write_log(tmp_path, "selected.wigle.csv", [
        observation(), observation(kind="BT"), observation(kind="WIFI"),
        observation(mac=OTHER), observation(when=NOW - 600),
    ])
    imported = write_log(tmp_path, "imported/biscuit/earlier.wigle.csv", [
        observation(mac=MAC.lower().replace(":", "-"), when=NOW - 86400, lat=41, lon=-76),
        observation(kind="BT", when=NOW - 86400, lat=42, lon=-77),
        observation(kind="WIFI", when=NOW - 86400, lat=43, lon=-78),
        observation(mac=OTHER, when=NOW - 86400),
        observation(when=NOW - 100, lat="", lon=""),
        observation(when="", lat="", lon=""),
    ])
    later = write_log(tmp_path, "later.wigle.csv", [observation(when=NOW + 86400, lat=44, lon=-79)])
    index = history.DeviceHistory(tmp_path)
    assert not index.sync()["errors"]
    trail, point = anchor(index, selected)
    found = index.near_event(selected, point["id"], source_sha=trail["source_sha"],
                             window_seconds=0, radius_m=0)
    identities = {(item["kind"], item["address"]): item for item in found["rows"]}
    assert set(identities) == {("BLE", MAC), ("BT", MAC), ("BLE", OTHER)}
    current = identities["BLE", MAC]
    assert current["context_observations"] == 1
    assert current["earlier_observations"] == 3
    assert current["earlier_records"] == 3
    assert current["earlier_sources"] == 2 and current["earlier_other_sources"] == 1
    assert identities["BT", MAC]["earlier_records"] == 1
    assert identities["BLE", OTHER]["earlier_records"] == 1
    assert index.near_event(selected, point["id"], kind="WIFI", window_seconds=0)["total"] == 1

    # Choosing a contextual device must leave every source and unknown field available.
    full = index.history("BLE", MAC)
    assert full["total"] == 6 and full["unknown_time"] == 1
    assert {item["source"] for item in full["rows"]} == {
        index._path(selected), index._path(imported), index._path(later)}
    assert {(item["lat"], item["lon"]) for item in full["rows"]} == {
        (40, -75), (41, -76), (44, -79), (None, None)}
    assert all(item["kind"] == "BLE" and item["address"] == MAC for item in full["rows"])
    previous = index.record("BLE", MAC, record_id=current["earlier_record_id"])
    assert previous["row"]["epoch"] == NOW - 100
    assert previous["row"]["lat"] is None


def test_context_time_window_is_inclusive_and_unknown_fields_do_not_match(tmp_path):
    rows = [observation(mac=MAC, kind="WIFI")]
    expected = set()
    for i, delta in enumerate((-30.001, -30, 0, 30, 30.001)):
        mac = "02:AA:00:00:00:%02X" % i
        rows.append(observation(mac=mac, when=NOW + delta))
        if -30 <= delta <= 30:
            expected.add(mac)
    rows.extend([observation(mac=OTHER, when=""), observation(mac=OTHER, lat="", lon="")])
    selected = write_log(tmp_path, "selected.wigle.csv", rows)
    # An otherwise identical signal in another log cannot enter contextual discovery.
    write_log(tmp_path, "other.wigle.csv", [observation(mac="02:BB:00:00:00:01")])
    index = history.DeviceHistory(tmp_path)
    index.sync()
    _, point = anchor(index, selected)
    result = index.near_event(selected, point["id"], window_seconds=30, radius_m=0)
    assert {item["address"] for item in result["rows"]} == expected


def test_radius_includes_exact_edge_and_crosses_date_line(tmp_path):
    selected = write_log(tmp_path, "edge.wigle.csv", [
        observation(kind="WIFI", lat=1, lon=179.999),
        observation(lat=1, lon=-179.999),
        observation(mac=OTHER, lat=1, lon=-179.998),
    ])
    index = history.DeviceHistory(tmp_path)
    index.sync()
    trail = index.trail(selected)
    point = next(item for item in trail["points"] if item["lon"] == 179.999)
    radius = history.distance_m(1, -179.999, 1, 179.999)
    result = index.near_event(selected, point["id"], radius_m=radius, window_seconds=0)
    assert [item["address"] for item in result["rows"]] == [MAC]
    result = index.near_event(selected, point["id"], radius_m=radius - .001, window_seconds=0)
    assert result["total"] == 0


def test_sampled_trail_keeps_real_endpoints_and_fences_replaced_source(tmp_path):
    selected = write_log(tmp_path, "many.wigle.csv", [
        observation(when=NOW + i, lat=40 + i / 100000) for i in range(2001)
    ] + [observation(mac=OTHER, when=NOW + 100, lat=40.001)])
    index = history.DeviceHistory(tmp_path)
    index.sync()
    trail = index.trail(selected, limit=17)
    assert trail["sampled"] and trail["total"] == 2001 and len(trail["points"]) <= 17
    assert (trail["points"][0]["epoch"], trail["points"][-1]["epoch"]) == (NOW, NOW + 2000)
    assert len({item["id"] for item in trail["points"]}) == len(trail["points"])
    for point in trail["points"]:
        exact = index.record(point["kind"], point["address"], record_id=point["id"])["row"]
        assert (exact["epoch"], exact["lat"], exact["lon"]) == (point["epoch"], point["lat"], point["lon"])
        assert exact["source"] == index._path(selected)
        assert index.near_event(selected, point["id"], source_sha=point["source_sha"])["status"] == "ready"
    old_point = trail["points"][0]
    write_log(tmp_path, "many.wigle.csv", [observation(when=NOW + 9999)])
    index.sync()
    stale = index.near_event(selected, old_point["id"], source_sha=trail["source_sha"])
    assert stale["status"] == "stale" and stale["rows"] == [] and stale["anchor"] is None


def test_summary_evidence_is_counted_separately_and_overlap_is_not_earlier(tmp_path):
    selected = write_log(tmp_path, "selected.wigle.csv", [observation()])
    summary = selected.with_name("earlier.summary.csv")
    summary.write_text(
        "MAC,Type,Name,FirstSeen,LastSeen,Sightings,StrongestRSSI,StrongestLatitude,StrongestLongitude,StrongestTime\n"
        + f"{MAC},BLE,Old,{NOW - 1000},{NOW - 100},99,-50,41,-76,{NOW - 200}\n"
        + f"{MAC},BLE,Overlap,{NOW - 500},{NOW + 500},88,-50,42,-77,{NOW - 300}\n",
        encoding="utf-8")
    index = history.DeviceHistory(tmp_path)
    index.sync()
    _, point = anchor(index, selected)
    current = index.near_event(selected, point["id"], window_seconds=0)["rows"][0]
    assert current["earlier_records"] == 3
    assert current["earlier_observations"] == 0 and current["earlier_summaries"] == 1
    assert current["earlier_summary_samples"] == 2
    assert current["earlier_last"] == NOW - 100
    previous = index.record("BLE", MAC, record_id=current["earlier_record_id"])["row"]
    assert previous["record_type"] == "summary" and previous["end_epoch"] == NOW - 100
    assert previous["reported_count"] == 99


def test_context_pagination_has_no_missing_or_repeated_identity_and_uncapped_earlier_counts(tmp_path):
    identities = {"02:AA:00:00:%02X:%02X" % (i >> 8, i & 255) for i in range(550)}
    selected = write_log(tmp_path, "selected.wigle.csv", [observation(mac=mac) for mac in identities])
    write_log(tmp_path, "imported/earlier.wigle.csv", [
        observation(mac=mac, when=NOW - delta) for mac in identities for delta in (100, 200)
    ])
    index = history.DeviceHistory(tmp_path)
    index.sync()
    _, point = anchor(index, selected)
    rows = []
    for offset in (0, 200, 400):
        page = index.near_event(selected, point["id"], window_seconds=0, limit=200, offset=offset)
        assert page["total"] == 550 and page["offset"] == offset
        assert len(page["rows"]) == min(200, 550 - offset)
        rows.extend(page["rows"])
    assert len(rows) == len({item["address"] for item in rows}) == 550
    assert {item["address"] for item in rows} == identities
    assert all(item["earlier_records"] == 2 and item["context_records"] == 1 for item in rows)


@pytest.mark.parametrize("has_previous_drive", [False, True])
def test_previous_drive_excludes_same_drive_records_and_copied_references(tmp_path, has_previous_drive):
    selected = write_log(tmp_path, "selected.wigle.csv", [observation(), observation(when=NOW - 10)])
    copied = selected.with_name("selected-copy.wigle.csv")
    copied.write_bytes(selected.read_bytes())
    if has_previous_drive:
        previous = write_log(tmp_path, "imported/previous.wigle.csv", [observation(when=NOW - 100, lat=41)])
    index = history.DeviceHistory(tmp_path)
    index.sync()
    _, point = anchor(index, selected)
    current = index.near_event(selected, point["id"], window_seconds=0)["rows"][0]
    assert current["earlier_records"] == (2 if has_previous_drive else 1)
    assert current["earlier_last"] == NOW - 10
    assert current["earlier_other_sources"] == int(has_previous_drive)
    assert current["earlier_other_records"] == int(has_previous_drive)
    assert current["earlier_other_observations"] == int(has_previous_drive)
    assert current["earlier_other_summaries"] == current["earlier_other_summary_samples"] == 0
    if has_previous_drive:
        chosen = index.record("BLE", MAC, record_id=current["earlier_other_record_id"])["row"]
        assert chosen["epoch"] == NOW - 100 and chosen["source"] == index._path(previous)
        assert current["earlier_other_last"] == NOW - 100
    else:
        assert current["earlier_other_record_id"] is None and current["earlier_other_last"] is None


@pytest.mark.parametrize("pasted", ["021122334455", "02-11-22-33-44-55", "0211.2233.4455", MAC.lower()])
def test_full_address_search_normalizes_identifier_without_losing_original_name_matches(tmp_path, pasted):
    selected = write_log(tmp_path, "selected.wigle.csv", [
        observation(name="Recorded BLE"), observation(kind="WIFI", name="Recorded Wi-Fi"),
        observation(mac=OTHER, name=pasted),
    ])
    # Historical names must still match after a device was renamed in another log.
    write_log(tmp_path, "later.wigle.csv", [observation(mac=OTHER, name="Renamed", when=NOW + 100)])
    index = history.DeviceHistory(tmp_path)
    index.sync()
    for scope in ({}, {"source": selected}):
        result = index.devices(dict(scope, text=pasted, kind="bluetooth"))
        assert {(item["kind"], item["address"]) for item in result["rows"]} == {("BLE", MAC), ("BLE", OTHER)}
        result = index.devices(dict(scope, text=pasted, kind="WIFI"))
        assert [(item["kind"], item["address"]) for item in result["rows"]] == [("WIFI", MAC)]
    _, point = anchor(index, selected)
    nearby = index.near_event(selected, point["id"], text=pasted, window_seconds=0)
    assert {item["address"] for item in nearby["rows"]} == {MAC, OTHER}


def test_text_search_deduplicates_address_and_historical_name_matches_and_counts_out_of_range_pages(tmp_path):
    write_log(tmp_path, "first.wigle.csv", [observation(name=MAC), observation(mac=OTHER, name=MAC)])
    write_log(tmp_path, "second.wigle.csv", [
        observation(name=MAC, when=NOW + 10), observation(mac=OTHER, name=MAC, when=NOW + 10),
        observation(mac=OTHER, name="Renamed", when=NOW + 20),
    ])
    index = history.DeviceHistory(tmp_path)
    index.sync()
    pages = [index.devices({"kind": "bluetooth", "text": MAC}, limit=1, offset=offset) for offset in (0, 1, 2, 200)]
    assert all(page["total"] == 2 for page in pages)
    assert {page["rows"][0]["address"] for page in pages[:2]} == {MAC, OTHER}
    assert pages[2]["rows"] == pages[3]["rows"] == []
    empty = index.devices({"text": "no recorded name matches this"}, offset=200)
    assert empty["total"] == 0 and empty["rows"] == []


def test_historical_name_search_survives_later_blank_and_changed_names(tmp_path):
    write_log(tmp_path, "old.wigle.csv", [observation(name="Old matching alias"),
                                        observation(mac=OTHER, name="Old matching alias")])
    write_log(tmp_path, "new.wigle.csv", [observation(name="", when=NOW + 10),
                                        observation(mac=OTHER, name="New name", when=NOW + 10)])
    index = history.DeviceHistory(tmp_path)
    index.sync()
    result = index.devices({"kind": "bluetooth", "text": "matching alias"})
    assert result["total"] == 2
    assert {item["address"] for item in result["rows"]} == {MAC, OTHER}
    assert index.history("BLE", MAC)["rows"][0]["name"] == ""


@pytest.mark.parametrize("needle,wanted", [("%", MAC), ("_", OTHER)])
def test_text_search_treats_sql_pattern_characters_as_literal_names(tmp_path, needle, wanted):
    write_log(tmp_path, "names.wigle.csv", [
        observation(name="100% coverage"), observation(mac=OTHER, name="under_score"),
        observation(mac="02:00:00:00:00:01", name="100X coverage"),
        observation(mac="02:00:00:00:00:02", name="underXscore"),
    ])
    index = history.DeviceHistory(tmp_path)
    index.sync()
    result = index.devices({"text": needle, "kind": "bluetooth"})
    assert result["total"] == 1 and [item["address"] for item in result["rows"]] == [wanted]
    canceled = threading.Event()
    canceled.set()
    with pytest.raises(history.Cancelled):
        index.devices({"text": needle, "kind": "bluetooth"}, cancel=canceled)
    assert index.devices({"text": needle})["total"] == 1


@pytest.mark.parametrize("operation", ["trail", "near_event"])
def test_trail_queries_cancel_without_retaining_a_connection(tmp_path, operation):
    selected = write_log(tmp_path, "selected.wigle.csv", [observation()])
    index = history.DeviceHistory(tmp_path)
    index.sync()
    _, point = anchor(index, selected)
    canceled = threading.Event()
    canceled.set()
    with pytest.raises(history.Cancelled):
        if operation == "trail":
            index.trail(selected, cancel=canceled)
        else:
            index.near_event(selected, point["id"], cancel=canceled)
    # A cancelled reader must not leave SQLite holding a transaction or lock.
    index.forget([selected])
    assert index.devices()["total"] == 0


@pytest.mark.parametrize("kwargs", [
    {"window_seconds": -1}, {"window_seconds": 86401}, {"window_seconds": float("nan")},
    {"radius_m": -1}, {"radius_m": float("inf")}, {"kind": "LORA"},
])
def test_invalid_event_scope_is_rejected(tmp_path, kwargs):
    selected = write_log(tmp_path, "selected.wigle.csv", [observation()])
    index = history.DeviceHistory(tmp_path)
    index.sync()
    _, point = anchor(index, selected)
    with pytest.raises(ValueError):
        index.near_event(selected, point["id"], **kwargs)
