"""Desktop manual uploads, cancellation and display state use synthetic files/services only."""

import json
import threading
import time

import pytest

from quartermaster import accounts, adsb, uploads
from qmdesk import sendlogs
from test_log_uploads import KEYS, Sites, two_logs
from test_upload_engine import make_aircraft


def uploader(root, sender, keys=None):
    key_path = root / "accounts.json"
    if keys is not None:
        accounts.save(keys, key_path)
    return sendlogs.Uploader(root, {"auto_upload": False}, accounts_path=key_path, sender=sender)


def test_manual_snapshot_retries_after_restart_without_admitting_new_files_or_keys(tmp_path):
    a, b = two_logs(tmp_path)
    sender = Sites()
    sender.answer["wigle"] = uploads.Outcome(uploads.RETRY, "Temporary service failure")
    up = uploader(tmp_path, sender, {k: KEYS[k] for k in ("wigle_name", "wigle_token")})
    ticket = up.send([b.name])
    accounts.save(KEYS, up.accounts_path)
    future = a.with_name("quartermaster_20261103-000000.wigle.csv")
    future.write_bytes(a.read_bytes())
    saved_keys = up.accounts_path.read_bytes()
    assert up.run_pass() and up.served(ticket)
    assert sender.sent == [(b.name, "wigle")]
    sender.answer.clear()
    again = uploader(tmp_path, sender)
    assert not again.run_pass()
    assert sender.sent == [(b.name, "wigle")] * 2
    assert again.ledger.state(b.name, "wigle") == uploads.DONE
    assert not again.run_pass() and len(sender.sent) == 2
    assert up.accounts_path.read_bytes() == saved_keys


def test_manual_snapshot_holds_a_file_changed_before_worker_admission(tmp_path):
    a, _b = two_logs(tmp_path)
    sender = Sites()
    up = uploader(tmp_path, sender, KEYS)
    up.send([a.name])
    with a.open("ab") as out:
        out.write(b"changed after the click\n")
    up.run_pass()
    assert not sender.sent
    assert all(up.ledger.entry(a.name, service).get("review") for service in uploads.SERVICES)


@pytest.mark.parametrize("remove", [False, True])
def test_receipt_survives_source_change_or_deletion_during_request(tmp_path, remove):
    a, _b = two_logs(tmp_path)
    calls = []

    def sender(service, path, saved, endpoints, **extra):
        calls.append(path.name)
        if remove:
            path.unlink()
        else:
            with path.open("ab") as out:
                out.write(b"changed during the request\n")
        return uploads.Outcome(uploads.DONE, "Confirmed receipt", "receipt-17")

    up = uploader(tmp_path, sender, {"wdgwars_key": KEYS["wdgwars_key"]})
    up.send([a.name])
    up.run_pass()
    entry = uploads.Ledger(up.ledger.path).entry(a.name, "wdgwars")
    assert entry["review"] and entry["job_result"] == uploads.DONE and entry["ref"] == "receipt-17"
    up.run_pass()
    assert calls == [a.name]


def test_manual_click_and_status_reads_do_not_wait_for_a_durable_receipt_write(tmp_path):
    a, _b = two_logs(tmp_path)
    up = uploader(tmp_path, Sites(), KEYS)
    up.ledger.record(a.name, "wigle", uploads.Outcome(uploads.DONE, "Saved receipt"), time.time())
    assert up.cells(a.name)["wigle"][0] == sendlogs.SENT
    finished = threading.Event()
    result = {}

    def read_and_click():
        result["cells"] = up.cells(a.name, KEYS)
        result["status"] = up.status()
        result["pending"] = up.pending(KEYS)
        result["ticket"] = up.send([a.name])
        finished.set()

    up.ledger.lock.acquire()
    thread = threading.Thread(target=read_and_click)
    try:
        thread.start()
        assert finished.wait(2), "UI path waited for the durable ledger lock"
        assert result["cells"]["wigle"] == (sendlogs.SENT, "Saved receipt")
        assert not up.served(result["ticket"])
    finally:
        up.ledger.lock.release()
        thread.join(3)
    up.run_pass()
    assert up.served(result["ticket"])


@pytest.mark.parametrize("service", ["wdgwars", "wardrift"])
def test_cancellation_saves_confirmed_aircraft_batch_and_resumes_only_remaining_parts(tmp_path, monkeypatch, service):
    path = make_aircraft(tmp_path / "logs", time.time(), count=3)
    key = service + "_key"
    up = uploader(tmp_path, uploads.upload, {key: KEYS[key]})
    monkeypatch.setattr(uploads, "WDGWARS_AIRCRAFT_BATCH", 1)
    monkeypatch.setattr(adsb, "WARDRIFT_BATCH", 1)
    calls = []

    def request(method, url, headers, parts, **extra):
        calls.append(url)
        if len(calls) == 1:
            up._stop.set()
        return 200, (b'{"ok":true,"aircraft_imported":1}' if service == "wdgwars" else
                     b'{"accepted":true,"capture":{"aircraft_count":1},"adsb_count":1}')

    monkeypatch.setattr(uploads, "_request", request)
    up.send([path.name])
    assert up.run_pass() and len(calls) == 1
    entry = uploads.Ledger(up.ledger.path).entry(path.name, service)
    assert entry["sent"] == 1 and entry["counts"]["new" if service == "wdgwars" else "parts"] == 1
    assert "paused" in entry["detail"]
    again = uploader(tmp_path, uploads.upload)
    assert not again.run_pass() and len(calls) == 3
    assert again.ledger.state(path.name, service) == uploads.DONE
    assert not again.run_pass() and len(calls) == 3


def test_queued_job_is_polled_after_restart_without_resubmitting_file(tmp_path, monkeypatch):
    a, _b = two_logs(tmp_path)
    up = uploader(tmp_path, uploads.upload, {"wdgwars_key": KEYS["wdgwars_key"]})
    requests, actions = [], []

    def request(method, url, headers, parts=(), **extra):
        requests.append((method, url))
        actions.append(up.current_action)
        if method == "POST":
            return 202, b'{"ok":true,"job_id":17}'
        status = "processing" if len(requests) == 2 else "done"
        return 200, json.dumps({"ok": True, "job_id": 17, "status": status, "result": {"imported": 2}}).encode()

    monkeypatch.setattr(uploads, "_request", request)
    up.send([a.name])
    assert up.run_pass()
    assert up.cells(a.name)["wdgwars"][0] == sendlogs.WAITING
    up = uploader(tmp_path, uploads.upload)
    assert up.run_pass()
    assert not up.run_pass()
    assert [method for method, _url in requests] == ["POST", "GET", "GET"]
    assert actions == ["submit", "poll", "poll"]
    assert up.cells(a.name)["wdgwars"][0] == sendlogs.SENT
    assert not up.run_pass() and len(requests) == 3


@pytest.mark.parametrize("transactions", [True, 7, "unexpected", {}, [None, {"transId": {"wrong": "type"}}]])
def test_wigle_confirmed_receipt_survives_malformed_optional_reference(tmp_path, monkeypatch, transactions):
    a, _b = two_logs(tmp_path)
    response = {"success": True, "results": {"transids": transactions}}
    monkeypatch.setattr(uploads, "_request", lambda *a, **k: (200, json.dumps(response).encode()))
    up = uploader(tmp_path, uploads.upload, {k: KEYS[k] for k in ("wigle_name", "wigle_token")})
    up.send([a.name])
    assert not up.run_pass()
    assert uploads.Ledger(up.ledger.path).state(a.name, "wigle") == uploads.DONE
    monkeypatch.setattr(uploads, "_request", lambda *a, **k: pytest.fail("Confirmed upload was repeated"))
    assert not uploader(tmp_path, uploads.upload).run_pass()
