"""Unrelated/empty sources must not reaggregate the entire observation archive."""
import gzip
import json

from qmdesk import devicehistory as history
from test_device_history import MAC, log, row


def test_discovery_excludes_plain_and_gzip_lora_journals(tmp_path, monkeypatch):
    source = log(tmp_path)
    store = history.DeviceHistory(tmp_path)
    store.sync()
    plain = source.with_name("quartermaster_20261230-120001.lora.jsonl")
    plain.write_text(json.dumps({"transport": "lora", "text": "received"}) + "\n", encoding="utf-8")
    compressed = source.with_name("quartermaster_20261230-120002.LORA.JSONL.GZ")
    compressed.write_bytes(gzip.compress(plain.read_bytes()))
    assert store.discover() == [str(source.absolute())]

    def unwanted_rebuild(*args):
        raise AssertionError("LoRa journals cannot change Wi-Fi/Bluetooth summaries")

    monkeypatch.setattr(store, "_rebuild", unwanted_rebuild)
    result = store.sync(verify=False)
    assert result["files"] == result["unchanged"] == 1 and result["indexed"] == 0
    assert result["observations"] == result["devices"] == 1


def test_new_changed_and_copied_zero_row_sources_skip_reaggregation(tmp_path, monkeypatch):
    source = log(tmp_path)
    store = history.DeviceHistory(tmp_path)
    store.sync()
    before = store.history("WIFI", MAC)
    empty = log(tmp_path, "empty.wigle.csv", rows=[])
    ignored = source.with_name("other.jsonl")
    ignored.write_text(json.dumps({"transport": "lora", "text": "first"}) + "\n", encoding="utf-8")

    def unwanted_rebuild(*args):
        raise AssertionError("Zero-row metadata changes cannot alter device summaries")

    monkeypatch.setattr(store, "_rebuild", unwanted_rebuild)
    result = store.sync(verify=False)
    assert result["indexed"] == 2 and not result["errors"]
    log(tmp_path, "empty.wigle.csv", rows=[row(kind="LTE")])
    ignored.write_text(json.dumps({"transport": "lora", "text": "changed"}) + "\n", encoding="utf-8")
    result = store.sync(verify=False)
    assert result["indexed"] == 2 and not result["errors"]
    copy = empty.with_name("empty-copy.wigle.csv.gz")
    copy.write_bytes(gzip.compress(empty.read_bytes()))
    result = store.sync(verify=False)
    assert result["indexed"] == 1 and not result["errors"]
    assert store.history("WIFI", MAC) == before
    assert len(store.sources()) == 4
    assert all(item["rows"] == 0 and item["status"] == "ready"
               for item in store.sources() if item["path"] != store._path(source))


def test_duplicate_source_and_removing_populated_source_still_rebuild(tmp_path, monkeypatch):
    source = log(tmp_path)
    store = history.DeviceHistory(tmp_path)
    store.sync()
    rebuild = store._rebuild
    calls = []

    def counted(connection):
        calls.append(True)
        return rebuild(connection)

    monkeypatch.setattr(store, "_rebuild", counted)
    copy = source.with_name("copy.wigle.csv.gz")
    copy.write_bytes(gzip.compress(source.read_bytes()))
    result = store.sync(verify=False)
    assert result["indexed"] == 1 and len(calls) == 1
    assert store.history("WIFI", MAC)["device"]["sources"] == 2
    log(tmp_path, rows=[])
    result = store.sync(verify=False)
    assert result["indexed"] == 1 and len(calls) == 2
    assert store.history("WIFI", MAC)["device"]["sources"] == 1
    copy.write_bytes(gzip.compress(source.read_bytes()))
    result = store.sync(verify=False)
    assert result["indexed"] == 1 and len(calls) == 3
    assert result["devices"] == result["observations"] == 0
