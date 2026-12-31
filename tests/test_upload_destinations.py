"""Destination selection admits only chosen work; all services are synthetic."""

import copy
import time

import pytest
from PySide6.QtWidgets import QApplication, QMenu

from quartermaster import accounts, uploads
from qmdesk import sendlogs
from test_desktop_upload_recovery import uploader
from test_log_uploads import KEYS, Sites, _window, two_logs
from test_upload_engine import make_aircraft
from test_upload_independent_review import replace_same_stamp


@pytest.mark.parametrize("service", uploads.SERVICES)
@pytest.mark.parametrize("all_files", [False, True])
def test_desktop_destination_admission_survives_restart_without_other_sites(tmp_path, service, all_files):
    first, second = two_logs(tmp_path)
    sender = Sites()
    sender.answer[service] = uploads.Outcome(uploads.RETRY, "Synthetic busy service")
    up = uploader(tmp_path, sender, KEYS)
    ticket = up.send(None if all_files else [first.name], service=service)
    assert up.asked_services(first.name) == {service}
    assert up.cells(first.name)[service][0] == sendlogs.QUEUED
    assert all(up.cells(first.name)[other][0] == sendlogs.WAITING for other in uploads.SERVICES if other != service)
    up.run_pass()
    assert up.served(ticket)
    assert sender.sent == [(first.name, service)]
    sender.answer.clear()
    again = uploader(tmp_path, sender)
    again.run_pass()
    expected = [(first.name, service)] * 2 + ([(second.name, service)] if all_files else [])
    assert sender.sent == expected
    assert not again.cfg["auto_upload"]
    assert all(again.ledger.entry(first.name, other) == {} for other in uploads.SERVICES if other != service)


def test_selected_destination_does_not_cancel_previously_admitted_service(tmp_path):
    first, second = two_logs(tmp_path)
    sender = Sites()
    up = uploader(tmp_path, sender, KEYS)
    up.send([first.name], service="wdgwars")
    up.send([second.name], service="wardrift")
    up.run_pass()
    assert set(sender.sent) == {(first.name, "wdgwars"), (second.name, "wardrift")}


def test_destination_choice_keeps_automatic_upload_preference_and_existing_behavior(tmp_path):
    first, _ = two_logs(tmp_path)
    sender = Sites()
    up = uploader(tmp_path, sender, KEYS)
    up.cfg["auto_upload"] = True
    up.send([first.name], service="wigle")
    up.run_pass()
    assert up.cfg["auto_upload"] is True
    assert {service for _name, service in sender.sent} == set(uploads.SERVICES)


def test_service_specific_retry_preserves_other_review_holds_and_receipts(tmp_path):
    first, second = two_logs(tmp_path)
    second.unlink()
    sender = Sites()
    up = uploader(tmp_path, sender, KEYS)
    source = up._file_source(first)
    for service in uploads.SERVICES:
        up.ledger.authorize([(first.name, service, source)], time.time())
        up.ledger.begin_submit(first.name, service, time.time())
    up.ledger = uploads.Ledger(up.ledger.path)
    before = up.ledger.entry(first.name, "wdgwars")
    up.send(service="wigle")  # global requests cannot release even the chosen review hold
    up.run_pass()
    assert sender.sent == []
    up.send([first.name], service="wigle")
    up.run_pass()
    assert sender.sent == [(first.name, "wigle")]
    assert up.ledger.entry(first.name, "wdgwars") == before
    assert up.ledger.entry(first.name, "wardrift")["review"]


def test_existing_queued_job_is_polled_when_a_different_destination_is_chosen(tmp_path):
    first, second = two_logs(tmp_path)
    calls = []

    def sender(service, path, *args, **kwargs):
        calls.append((path.name, service, kwargs.get("job")))
        if service == "wdgwars" and not kwargs.get("job"):
            return uploads.Outcome(uploads.RETRY, "Queued", job=17, pending=True)
        return uploads.Outcome(uploads.DONE, "Confirmed")

    up = uploader(tmp_path, sender, KEYS)
    up.send([first.name], service="wdgwars")
    up.run_pass()
    up.send([second.name], service="wardrift")
    up.run_pass()
    assert calls == [(first.name, "wdgwars", None), (first.name, "wdgwars", 17),
                     (second.name, "wardrift", None)]
    assert up.ledger.state(first.name, "wdgwars") == uploads.DONE


@pytest.mark.parametrize("service", uploads.SERVICES)
def test_engine_kick_and_retry_reopen_only_requested_destination(tmp_path, service):
    first, _ = two_logs(tmp_path)
    path = tmp_path / "accounts.json"
    accounts.save(KEYS, path)
    sender = Sites()
    up = uploads.Uploader(tmp_path, {"auto_upload": False}, accounts_path=path, sender=sender)
    for site in uploads.SERVICES:
        up.ledger.record(first.name, site, uploads.Outcome(uploads.REJECTED, "Synthetic refused"), time.time())
    assert up.send_again(first.name, service=service) == 1
    up.run_pass(pending_only=True)
    assert sender.sent == [(first.name, service)]
    assert all(up.ledger.state(first.name, other) == uploads.REJECTED for other in uploads.SERVICES if other != service)


def test_missing_key_wrong_file_type_and_unknown_destination_admit_nothing(tmp_path):
    path = make_aircraft(tmp_path / "logs", time.time())
    sender = Sites()
    up = uploader(tmp_path, sender, {"wigle_name": KEYS["wigle_name"], "wigle_token": KEYS["wigle_token"]})
    up.send([path.name], service="wigle")
    up.send([path.name], service="wardrift")
    before = copy.deepcopy(up.ledger.data)
    with pytest.raises(ValueError):
        up.send([path.name], service="unknown")
    with pytest.raises(ValueError):
        up.ledger.reopen(path.name, service="unknown")
    with pytest.raises(ValueError):
        up.kick(manual=True, service="unknown")
    up.run_pass()
    assert not sender.sent and up.ledger.data == before


def test_chosen_source_snapshot_still_rejects_atomic_file_replacement(tmp_path):
    first, _ = two_logs(tmp_path)
    sender = Sites()
    up = uploader(tmp_path, sender, KEYS)
    up.send([first.name], service="wardrift")
    replace_same_stamp(first)
    up.run_pass()
    assert not sender.sent and up.ledger.entry(first.name, "wardrift")["review"]
    assert up.ledger.entry(first.name, "wigle") == {}


def test_unsaved_destination_admission_keeps_exact_pending_choice(tmp_path, monkeypatch):
    first, _ = two_logs(tmp_path)
    sender = Sites()
    up = uploader(tmp_path, sender, KEYS)
    original = up.ledger.save
    monkeypatch.setattr(up.ledger, "save", lambda: False)
    up.send([first.name], service="wardrift")
    assert up.run_pass() and not sender.sent
    assert up.asked_services(first.name) == {"wardrift"}
    assert up.cells(first.name)["wigle"][0] == sendlogs.WAITING
    monkeypatch.setattr(up.ledger, "save", original)
    up.run_pass()
    assert sender.sent == [(first.name, "wardrift")]


def test_service_specific_outcome_does_not_report_unrequested_failures(tmp_path):
    first, second = two_logs(tmp_path)
    up = uploader(tmp_path, Sites(), KEYS)
    for path in (first, second):
        up.ledger.record(path.name, "wigle", uploads.Outcome(uploads.REJECTED, "Unrequested refusal"), time.time())
        up.ledger.record(path.name, "wardrift", uploads.Outcome(uploads.DONE, "Confirmed"), time.time())
    words, color = sendlogs.outcome_words(up, [first.name, second.name], service="wardrift")
    assert words == "2 uploaded" and color == "ok"
    assert sendlogs.outcome_words(up, [first.name, second.name])[1] == "bad"


def test_destination_menu_is_type_aware_and_clicks_only_that_site(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    key_path = tmp_path / "accounts.json"
    monkeypatch.setattr(accounts, "PATH", key_path)
    accounts.save(KEYS, key_path)
    ctl, window, page = _window(tmp_path)
    sender = Sites()
    ctl.uploader.sender = sender
    try:
        window.timer.stop()
        page.refresh()
        aircraft = next(row for row in page._paths if row["kind"] == "Aircraft")
        menu = QMenu(page)
        page._fill_upload_menu(menu, [aircraft])
        actions = {action.data(): action for action in menu.actions() if action.data()}
        assert set(actions) == {"wdgwars", "wardrift"}
        actions["wardrift"].trigger()
        ctl.uploader.run_pass()
        page.refresh()
        assert sender.sent == [(aircraft["name"], "wardrift")]
        assert any("Uploaded to Wardrift" in lab.property("plain") for lab, _ in window.toasts)
        assert not page._asks
        page._fill_upload_menu(menu)
        all_sites = {action.data(): action for action in menu.actions() if action.data()}
        assert set(all_sites) == set(uploads.SERVICES)
        assert not ctl.cfg["auto_upload"]
        assert "Automatic uploads" in menu.actions()[-1].text()
        menu.actions()[0].trigger()
        ctl.uploader.run_pass()
        page.refresh()
        assert len(sender.sent) == 7 and len(set(sender.sent)) == 7
        accounts.save({"wigle_name": KEYS["wigle_name"], "wigle_token": KEYS["wigle_token"]}, key_path)
        page._fill_upload_menu(menu, [aircraft])
        assert all(not action.isEnabled() for action in menu.actions() if action.data())
        menu.deleteLater()
        app.processEvents()
    finally:
        window.close()
        ctl.close()
