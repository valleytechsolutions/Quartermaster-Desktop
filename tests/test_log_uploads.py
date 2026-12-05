"""Uploading from the Logs page: a log sent when its site's cell is tapped or with Upload, Upload all, the upload bar,
and the sender behind them (only the logs asked for, first, and a ticket that says when the ask is over)."""

import os

import pytest
from PySide6.QtWidgets import QApplication

from quartermaster import accounts, config, uploads

from qmdesk import sendlogs
from test_analyze import drive_rows, write_log
from test_logs import write_drive

KEYS = {"wigle_name": "AIDabc", "wigle_token": "t" * 32, "wdgwars_key": "k" * 64, "wardrift_key": "w" * 40}


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def keyfile(tmp_path, monkeypatch):
    path = tmp_path / "accounts.json"
    monkeypatch.setattr(accounts, "PATH", path)
    return path


class Sites:
    """Stands in for the three sites: answers what it is told to, per site, and remembers what came."""

    def __init__(self):
        self.sent = []
        self.answer = {}

    def __call__(self, service, path, accts, endpoints=None, **extra):
        self.sent.append((path.name, service))
        return self.answer.get(service, uploads.Outcome(uploads.DONE, "%s has it" % service))


def two_logs(root):
    logs = root / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    a = write_log(logs / "quartermaster_20261101-000000.wigle.csv", drive_rows())
    b = write_log(logs / "quartermaster_20261102-000000.wigle.csv", drive_rows())
    return a, b


def test_send_takes_only_the_logs_asked_for_when_automatic_upload_is_off(tmp_path, keyfile):
    accounts.save(KEYS, keyfile)
    a, b = two_logs(tmp_path)
    sites = Sites()
    up = sendlogs.Uploader(tmp_path, {"auto_upload": False}, accounts_path=keyfile, sender=sites)
    assert set(up.pending()) == {a.name, b.name}
    ticket = up.send([b.name])
    assert not up.served(ticket) and up.asked() == [b.name]
    assert up.cells(b.name)["wigle"][0] == sendlogs.QUEUED
    up.run_pass()
    assert up.served(ticket) and not up.asked()
    assert {name for name, _ in sites.sent} == {b.name}
    assert up.cells(b.name) == {s: (sendlogs.SENT, "%s has it" % s) for s in uploads.SERVICES}
    assert up.pending() == [a.name]
    words, look = sendlogs.outcome_words(up, [b.name])
    assert look == "ok" and words == "Uploaded to WiGLE, WDGWars and Wardrift"
    # Everything: the rest goes, and what is sent is not sent again.
    up.send()
    up.run_pass()
    assert [name for name, _ in sites.sent].count(a.name) == 3 and len(sites.sent) == 6
    assert up.pending() == []


def test_asked_logs_go_first_and_refused_ones_get_another_try(tmp_path, keyfile):
    accounts.save(KEYS, keyfile)
    a, b = two_logs(tmp_path)
    sites = Sites()
    sites.answer["wdgwars"] = uploads.Outcome(uploads.REJECTED, "WDGWars refused the file (422)")
    up = sendlogs.Uploader(tmp_path, {"auto_upload": True}, accounts_path=keyfile, sender=sites)
    up.send([b.name])
    up.run_pass()
    assert sites.sent[0][0] == b.name                       # first, though it is the newer one
    assert {name for name, _ in sites.sent} == {a.name, b.name}     # automatic upload on: the rest too
    assert up.cells(a.name)["wdgwars"] == (sendlogs.REFUSED, "WDGWars refused the file (422)")
    words, look = sendlogs.outcome_words(up, [a.name])
    assert look == "bad" and "422" in words
    # Asked again, the refused site is tried again; the others already have it.
    del sites.answer["wdgwars"]
    sites.sent.clear()
    up.send([a.name])
    up.run_pass()
    assert sites.sent == [(a.name, "wdgwars")]
    assert up.cells(a.name)["wdgwars"][0] == sendlogs.SENT


def test_cells_say_no_key_and_not_for_this_site(tmp_path, keyfile):
    accounts.save({"wdgwars_key": "k" * 64}, keyfile)
    root = tmp_path
    write_drive(root)
    up = sendlogs.Uploader(root, {}, accounts_path=keyfile, sender=Sites())
    names = {p.name for p in (root / "logs").iterdir()}
    wigle = next(n for n in names if n.endswith(".wigle.csv"))
    air = next(n for n in names if n.endswith(".aircraft.json.gz"))
    assert up.cells(wigle)["wigle"][0] == sendlogs.NO_KEY
    assert up.cells(wigle)["wdgwars"][0] == sendlogs.WAITING
    assert up.cells(air)["wigle"][0] == sendlogs.NOT_FOR
    assert not any(n.endswith(".lora.jsonl") for n in up.sendable())     # LoRa packet logs stay here


def _window(tmp_path, size=(960, 600)):
    from qmdesk import theme
    from qmdesk.core import Controller
    from qmdesk.window import MainWindow
    QApplication.instance().setStyleSheet(theme.STYLE)
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path / "data", demo=True)
    write_drive(ctl.root)
    w = MainWindow(ctl, splash=False)
    w.resize(*size)
    w.show()
    w.open_page("Logs")
    return ctl, w, w.pages["Logs"]


def test_logs_page_tap_upload_and_upload_all(app, tmp_path, keyfile):
    ctl, w, page = _window(tmp_path)
    sites = Sites()
    ctl.uploader.sender = sites
    try:
        page.refresh()
        app.processEvents()
        # No keys: the bar says so and offers Add keys, and Upload takes you there.
        assert page.bar.b_keys.isVisible() and not page.bar.b_all.isVisible()
        assert "No upload keys" in page.bar.head.text()
        row = next(i for i, f in enumerate(page._paths) if f["kind"] == "Wi-Fi + BT")
        page._clicked(row, 4)
        assert w.stack.currentWidget() is w.pages["Settings"]
        w.open_page("Logs")

        accounts.save(KEYS, keyfile)
        page.refresh()
        app.processEvents()
        assert page.bar.b_all.isVisible() and page.bar.b_all.isEnabled()
        assert "not uploaded everywhere" in page.bar.head.text()
        assert page.table.item(row, 4).text() == "waiting"
        lora = next(i for i, f in enumerate(page._paths) if f["kind"] == "LoRa packets")
        assert page.table.item(lora, 5).text() == "—"

        # Tap the WiGLE cell of the Wi-Fi log: that log, and only it, goes.
        page._clicked(row, 4)
        name = page._paths[row]["name"]
        assert page.table.item(row, 4).text() == "queued"
        ctl.uploader.run_pass()
        page.refresh()
        assert {n for n, _ in sites.sent} == {name}
        assert page.table.item(row, 4).text() == "✓ sent"
        assert not page._asks
        assert any("Uploaded to WiGLE, WDGWars and Wardrift" in lab.property("plain") for lab, _ in w.toasts)
        # Tapping a site that has it sends nothing more.
        page._clicked(row, 4)
        assert not ctl.uploader.asked()

        # Upload all: the aircraft and mesh logs, to WDGWars and Wardrift.
        page.upload_all()
        ctl.uploader.run_pass()
        page.refresh()
        assert len(sites.sent) == 3 + 4
        assert page.bar.head.text() == "Every log is uploaded" and not page.bar.b_all.isEnabled()

        # Upload from inside an opened log.
        page.table.selectRow(row)
        page.open_logs()
        page.analyzer.open(page.analyzer.paths, wait=True)
        sites.sent.clear()
        page.analyzer.b_upload.click()
        ctl.uploader.run_pass()
        assert sites.sent == []                               # everything there already
    finally:
        w.close()
        ctl.close()


@pytest.mark.parametrize("size", [(960, 600), (600, 960), (720, 720), (480, 800)])
def test_logs_page_tools_fit(app, tmp_path, keyfile, size):
    accounts.save(KEYS, keyfile)
    ctl, w, page = _window(tmp_path, size)
    try:
        page.refresh()
        for _ in range(3):
            app.processEvents()
        assert page.minimumSizeHint().width() <= page.width()
        assert page.b_upload.isVisible() and page.bar.b_all.isVisible()
        for b in (page.b_open, page.b_upload, page.b_delete, page.bar.b_all):
            assert b.fontMetrics().horizontalAdvance(b.text()) <= b.width()
        # More holds the tools that do not fit: always some on a narrow screen, and on a wide one only when the
        # whole row is wider than the page (Windows' wider fonts can tip 960 px over).
        full = [page.b_open, page.b_upload, page.b_report, page.b_export, page.b_delete, page.show_pick,
                page.b_import, page.b_folder]
        need = sum(b.sizeHint().width() for b in full) + 8 * (len(full) - 1) + 56
        assert page.b_more.isVisible() == (page.shape == "narrow" or need > page.width())
        assert page.show_pick.isVisible() == (not page.b_more.isVisible())
    finally:
        w.close()
        ctl.close()
