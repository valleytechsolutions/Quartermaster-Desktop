"""Independent regression probes for upload admission and resume correctness."""

import gzip
import json
import os
import time

import pytest

from quartermaster import adsb, uploads
from test_desktop_upload_recovery import uploader as desktop_uploader
from test_log_uploads import two_logs
from test_upload_engine import KEYS, make_aircraft
from test_upload_recovery import FIRST, make_uploader
from upload_fixtures import mesh_file


@pytest.mark.parametrize("kind,service,counts", [
    ("aircraft", "wardrift", {"accepted": 999, "parts": 999, "duplicates": 0}),
    ("aircraft", "wdgwars", {"new": 999, "seen": 0, "unconfirmed": 0, "pending": 0}),
    ("mesh", "wardrift", {"accepted": 999, "counted": 999, "receipt": "prior"}),
    ("mesh", "wdgwars", {"new": 999, "seen": 0, "merged": 0, "refused": 0, "skipped": 0}),
])
def test_resume_cursor_past_current_recording_cannot_claim_delivery(tmp_path, monkeypatch, kind, service, counts):
    path = make_aircraft(tmp_path, time.time(), count=2) if kind == "aircraft" else mesh_file(tmp_path)
    monkeypatch.setattr(uploads, "_request", lambda *a, **k: pytest.fail("invalid progress must not submit"))
    outcome = uploads.upload(service, path, KEYS, sent=999, counts=counts)
    assert outcome.state not in (uploads.DONE, uploads.DUPLICATE, uploads.NOTHING)


def test_stop_during_durable_admission_does_not_start_a_new_request(tmp_path, monkeypatch):
    calls = []
    up = make_uploader(tmp_path, sender=lambda *a, **k: calls.append(1) or uploads.Outcome(uploads.DONE),
                       cfg={"auto_upload": True}, names=(FIRST,))
    original = up.ledger.bind_source

    def stopped(*args, **kwargs):
        result = original(*args, **kwargs)
        up.stop()
        return result

    monkeypatch.setattr(up.ledger, "bind_source", stopped)
    up.run_pass()
    assert calls == []


def test_exit_after_remote_acceptance_holds_uncertain_post_on_restart(tmp_path):
    calls = []

    def accepted_then_exit(*args, **kwargs):
        calls.append("accepted")
        raise SystemExit("synthetic exit before receipt persistence")

    up = make_uploader(tmp_path, sender=accepted_then_exit, cfg={"auto_upload": True}, names=(FIRST,))
    with pytest.raises(SystemExit):
        up.run_pass()
    again = uploads.Uploader(tmp_path, {"auto_upload": True}, accounts_path=up.accounts_path,
                             sender=lambda *a, **k: calls.append("resent") or uploads.Outcome(uploads.DONE))
    again._has_rows = lambda path: True
    again.run_pass()
    assert calls == ["accepted"]
    assert again.ledger.entry(FIRST, "wdgwars").get("review") is True


@pytest.mark.parametrize("interruption", ["exit", "connection"])
def test_interrupted_later_aircraft_post_preserves_confirmed_prefix_on_explicit_retry(tmp_path, monkeypatch,
                                                                                  interruption):
    path = make_aircraft(tmp_path / "logs", time.time(), count=3)
    monkeypatch.setattr(adsb, "WARDRIFT_BATCH", 1)
    calls = []

    def request(method, url, headers, parts, **kwargs):
        plane = json.loads(gzip.decompress(parts[0]))["aircraft"][0]["hex"]
        calls.append(plane)
        if len(calls) == 2:
            if interruption == "exit":
                raise SystemExit("synthetic interruption after second part reached service")
            raise uploads._UncertainPost()
        return 200, b'{"accepted":true,"capture":{"aircraft_count":1},"adsb_count":1}'

    monkeypatch.setattr(uploads, "_request", request)
    up = desktop_uploader(tmp_path, uploads.upload, {"wardrift_key": KEYS["wardrift_key"]})
    up.send([path.name])
    if interruption == "exit":
        with pytest.raises(SystemExit):
            up.run_pass()
    else:
        up.run_pass()
    again = desktop_uploader(tmp_path, uploads.upload)
    held = again.ledger.entry(path.name, "wardrift")
    assert held["review"] and held["sent"] == 1 and held["counts"]["parts"] == 1
    again.run_pass()
    assert len(calls) == 2
    # Upload all cannot acknowledge an uncertain delivery; an individual retry can, after checking the service.
    again.send()
    again.run_pass()
    assert len(calls) == 2
    again.send([path.name])
    again.run_pass()
    assert len(calls) == 4 and calls.count(calls[0]) == 1 and calls[1] == calls[2]
    assert again.ledger.state(path.name, "wardrift") == uploads.DONE


def test_exit_during_job_poll_resumes_get_without_holding_or_posting_again(tmp_path, monkeypatch):
    path, _ = two_logs(tmp_path)
    methods = []

    def request(method, url, headers, parts=(), **kwargs):
        methods.append(method)
        if method == "POST":
            return 202, b'{"ok":true,"job_id":17}'
        if len(methods) == 2:
            raise SystemExit("synthetic interrupted status check")
        return 200, b'{"ok":true,"job_id":17,"status":"done","result":{"imported":1}}'

    monkeypatch.setattr(uploads, "_request", request)
    up = desktop_uploader(tmp_path, uploads.upload, {"wdgwars_key": KEYS["wdgwars_key"]})
    up.send([path.name])
    up.run_pass()
    with pytest.raises(SystemExit):
        up.run_pass()
    again = desktop_uploader(tmp_path, uploads.upload)
    assert not again.ledger.entry(path.name, "wdgwars").get("review")
    again.run_pass()
    assert methods == ["POST", "GET", "GET"]
    assert again.ledger.state(path.name, "wdgwars") == uploads.DONE


def test_stop_while_post_marker_is_synced_removes_only_undispatched_marker(tmp_path, monkeypatch):
    calls = []
    up = make_uploader(tmp_path, sender=lambda *a, **k: calls.append(1) or uploads.Outcome(uploads.DONE),
                       cfg={"auto_upload": True}, names=(FIRST,))
    original = up.ledger._save

    def stop_after_save():
        original()
        if up.ledger.data.get(FIRST, {}).get("wdgwars", {}).get("inflight"):
            up.stop()

    monkeypatch.setattr(up.ledger, "_save", stop_after_save)
    up.run_pass()
    assert calls == []
    saved = uploads.Ledger(up.ledger.path).entry(FIRST, "wdgwars")
    assert "inflight" not in saved and not saved.get("review")


def replace_same_stamp(path, data=None):
    before = path.stat()
    replacement = path.with_name(".replacement")
    replacement.write_bytes(path.read_bytes() if data is None else data)
    os.utime(replacement, ns=(before.st_atime_ns, before.st_mtime_ns))
    os.replace(replacement, path)
    assert path.stat().st_size == before.st_size and path.stat().st_mtime_ns == before.st_mtime_ns


def test_atomic_same_size_timestamp_replacement_cannot_inherit_manual_admission(tmp_path):
    path, _ = two_logs(tmp_path)
    calls = []
    up = desktop_uploader(tmp_path, lambda *a, **k: calls.append(1) or uploads.Outcome(uploads.DONE),
                          {"wdgwars_key": KEYS["wdgwars_key"]})
    up.send([path.name])
    replace_same_stamp(path)
    up.run_pass()
    assert calls == [] and up.ledger.entry(path.name, "wdgwars").get("review")


def test_atomic_same_stamp_replacement_invalidates_desktop_ownership_cache(tmp_path):
    path, _ = two_logs(tmp_path)
    up = desktop_uploader(tmp_path, lambda *a, **k: uploads.Outcome(uploads.DONE), {})
    assert up.own([path]) == [path]
    foreign = path.read_bytes().replace(b"Quartermaster Desktop", b"Quartermaster Another")
    replace_same_stamp(path, foreign)
    assert up.own([path]) == [] and up.from_elsewhere(path.name)


def test_replaced_file_does_not_inherit_completed_receipt(tmp_path):
    calls = []
    up = make_uploader(tmp_path, sender=lambda *a, **k: calls.append(1) or uploads.Outcome(uploads.DONE),
                       cfg={"auto_upload": True}, names=(FIRST,))
    up.run_pass()
    replace_same_stamp(up.logs_dir / FIRST)
    up.run_pass()
    assert calls == [1] and up.ledger.entry(FIRST, "wdgwars").get("review")


def test_legacy_metadata_binding_strengthens_without_replaying_a_completed_file(tmp_path):
    up = make_uploader(tmp_path, cfg={"auto_upload": True}, names=(FIRST,))
    up.run_pass()
    saved = json.loads(up.ledger.path.read_text())
    saved[FIRST]["wdgwars"]["source"] = {key: saved[FIRST]["wdgwars"]["source"][key]
                                          for key in ("size", "mtime_ns")}
    up.ledger.path.write_text(json.dumps(saved))
    up.ledger = uploads.Ledger(up.ledger.path)
    up.sender = lambda *a, **k: pytest.fail("legacy completed receipt was replayed")
    up.run_pass()
    entry = up.ledger.entry(FIRST, "wdgwars")
    assert entry["state"] == uploads.DONE and entry["source"] == up._file_source(up.logs_dir / FIRST)


def test_named_manual_click_does_not_read_unrelated_log_rows(tmp_path, monkeypatch):
    first, second = two_logs(tmp_path)
    up = desktop_uploader(tmp_path, lambda *a, **k: uploads.Outcome(uploads.DONE), {})
    checked = []
    original = up._has_rows

    def check(path):
        checked.append(path.name)
        return original(path)

    monkeypatch.setattr(up, "_has_rows", check)
    up.send([first.name])
    assert checked == [first.name] and second.name not in checked


def test_row_presence_cache_is_bounded_and_rechecks_replacement(tmp_path, monkeypatch):
    path, _ = two_logs(tmp_path)
    up = desktop_uploader(tmp_path, lambda *a, **k: uploads.Outcome(uploads.DONE), {})
    assert up._has_rows(path)
    monkeypatch.setattr(uploads, "FILE_CACHE_LIMIT", 2)
    for index in range(4):
        other = path.with_name("quartermaster_20261101-00000%d.wigle.csv" % index)
        other.write_bytes(path.read_bytes())
        assert up._has_rows(other)
    assert len(up._with_rows) <= 2
    path.write_bytes(b"\n".join(path.read_bytes().splitlines()[:2]) + b"\n")
    assert not up._has_rows(path)


def test_connection_drop_after_post_body_holds_delivery_for_review(tmp_path, monkeypatch):
    import http.client

    path, _ = two_logs(tmp_path)
    calls = []

    class Connection:
        def __init__(self, *args, **kwargs):
            pass

        def putrequest(self, method, *args, **kwargs):
            calls.append(method)

        def putheader(self, *args):
            pass

        def endheaders(self):
            pass

        def send(self, part):
            pass

        def getresponse(self):
            raise ConnectionResetError("synthetic loss after body was sent")

        def close(self):
            pass

    monkeypatch.setattr(http.client, "HTTPSConnection", Connection)
    up = desktop_uploader(tmp_path, uploads.upload, {"wdgwars_key": KEYS["wdgwars_key"]})
    up.send([path.name])
    up.run_pass()
    up.run_pass()
    assert calls == ["POST"]
    entry = up.ledger.entry(path.name, "wdgwars")
    assert entry["review"] and entry["inflight"]


@pytest.mark.parametrize("method", ["POST", "GET"])
@pytest.mark.parametrize("stage", ["dns", "connect", "send", "reply", "read"])
def test_transport_holds_only_possible_post_delivery(monkeypatch, method, stage):
    import http.client
    import socket

    class Connection:
        def __init__(self, *args, **kwargs):
            pass

        def putrequest(self, *args, **kwargs):
            pass

        def putheader(self, *args):
            pass

        def endheaders(self):
            if stage == "dns":
                raise socket.gaierror("synthetic DNS failure")
            if stage == "connect":
                raise TimeoutError("synthetic connect timeout")

        def send(self, part):
            if stage == "send":
                raise ConnectionResetError("synthetic partial send")

        def getresponse(self):
            if stage == "reply" or method == "GET" and stage == "send":
                raise ConnectionResetError("synthetic response failure")
            return self

        status = 200

        def read(self, size):
            raise http.client.IncompleteRead(b"synthetic partial response")

        def close(self):
            pass

    monkeypatch.setattr(http.client, "HTTPSConnection", Connection)
    outcome = uploads._guarded(lambda: uploads._request(method, "https://test.invalid/upload", {},
                                                        [b"synthetic body"] if method == "POST" else []))
    uncertain = method == "POST" and stage not in ("dns", "connect")
    assert outcome.state == (uploads.REJECTED if uncertain else uploads.RETRY)
    assert outcome.review is uncertain and outcome.uncertain is uncertain


def test_unhandled_sender_failure_cannot_repeat_in_same_process(tmp_path):
    calls = []

    def broken(*args, **kwargs):
        calls.append(1)
        raise RuntimeError("synthetic exception after request submission")

    up = make_uploader(tmp_path, sender=broken, cfg={"auto_upload": True}, names=(FIRST,))
    with pytest.raises(RuntimeError):
        up.run_pass()
    up.run_pass()
    assert calls == [1] and up.ledger.entry(FIRST, "wdgwars").get("review")
