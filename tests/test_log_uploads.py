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


def test_logs_patch_only_changed_rows_and_keep_the_same_file_selected(app, tmp_path, keyfile, monkeypatch):
    ctl, w, page = _window(tmp_path)
    try:
        w.timer.stop()
        page.refresh()
        page.table.selectRow(1)
        chosen = page._selected()[0]["path"]
        writes = []
        page.rows.dataChanged.connect(lambda first, last, *_: writes.append(
            (first.row(), first.column(), last.row(), last.column())))
        page.refresh()
        assert not writes
        path = page._paths[0]["path"]
        old_time = page.rows.index(0, 3).data()
        stamp = path.stat().st_mtime + 3600
        os.utime(path, (stamp, stamp))
        page.refresh()
        assert page.rows.index(0, 3).data() != old_time
        assert writes == [(0, 0, 0, page.rows.columnCount() - 1)]
        assert [f["path"] for f in page._selected()] == [chosen]
        # A new file at the top must not leave its predecessor's row selected too.
        extra = write_log(ctl.logs_dir / "quartermaster_20261201-000000.wigle.csv")
        page.refresh()
        assert page._paths[0]["path"] == extra
        assert [f["path"] for f in page._selected()] == [chosen]
        chosen.unlink()
        page.refresh()
        assert not page._selected() and not page.b_delete.isEnabled()
    finally:
        w.close()


def test_logs_use_the_header_status_and_pause_the_hidden_table(app, tmp_path, keyfile, monkeypatch):
    accounts.save(KEYS, keyfile)
    ctl, w, page = _window(tmp_path)
    try:
        w.timer.stop()
        asked = []
        real = ctl.uploader.status_for
        monkeypatch.setattr(ctl.uploader, "status_for", lambda *a: (asked.append(1), real(*a))[1])
        w.refresh()
        assert len(asked) == 1 and page.bar.b_all.isEnabled()
        keyfile.unlink()
        w.refresh()
        assert len(asked) == 1 and page.bar.b_keys.isVisible()
        page.stack.setCurrentIndex(1)
        extra = write_log(ctl.logs_dir / "quartermaster_20261201-000000.wigle.csv")
        with monkeypatch.context() as m:
            m.setattr(ctl, "log_files", lambda: pytest.fail("hidden list read files"))
            m.setattr(ctl.uploader, "sendable", lambda: pytest.fail("hidden list checked upload eligibility"))
            w.refresh()
        # An explicit upload in the viewer gets a fresh eligibility check.
        accounts.save(KEYS, keyfile)
        sites = Sites()
        ctl.uploader.sender = sites
        page.upload(names=[extra.name])
        ctl.uploader.run_pass()
        w.refresh()
        assert {name for name, _ in sites.sent} == {extra.name}
        assert not page._asks
        page.show_list()
        assert page._paths[0]["path"] == extra
        assert page.rows.index(0, 4).data() == "✓ sent"
    finally:
        w.close()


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
        assert page.rows.index(row, 4).data() == "waiting"
        lora = next(i for i, f in enumerate(page._paths) if f["kind"] == "LoRa packets")
        assert page.rows.index(lora, 5).data() == "—"

        # Tap the WiGLE cell of the Wi-Fi log: that log, and only it, goes.
        page._clicked(row, 4)
        name = page._paths[row]["name"]
        assert page.rows.index(row, 4).data() == "queued"
        ctl.uploader.run_pass()
        page.refresh()
        assert {n for n, _ in sites.sent} == {name}
        assert page.rows.index(row, 4).data() == "✓ sent"
        assert not page._asks
        assert sites.sent == [(name, "wigle")]
        assert any("Uploaded to WiGLE" in lab.property("plain") for lab, _ in w.toasts)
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


@pytest.mark.parametrize("size", [(960, 600), (600, 960), (720, 720), (480, 800), (800, 480)])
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
        # More holds secondary tools on short/portrait screens, and on a wide one when the whole row is wider
        # than the page (Windows' wider fonts can tip 960 px over).
        full = [page.b_open, page.b_upload, page.b_report, page.b_export, page.b_delete, page.show_pick,
                page.b_import, page.b_folder]
        need = sum(b.sizeHint().width() for b in full) + 8 * (len(full) - 1) + 56
        assert page.b_more.isVisible() == (page.shape in ("narrow", "short") or need > page.width())
        assert page.show_pick.isVisible() == (not page.b_more.isVisible())
        assert page.b_history.isVisible() and page.log_search.isVisible()
    finally:
        w.close()
        ctl.close()


@pytest.mark.parametrize("size", [(800, 480), (480, 800)])
def test_compact_logs_keep_secondary_actions_in_more(app, tmp_path, keyfile, monkeypatch, size):
    from PySide6.QtWidgets import QMenu
    from qmdesk import pages

    accounts.save(KEYS, keyfile)
    ctl, window, page = _window(tmp_path, size)
    actions = []

    class InspectMenu(QMenu):
        def exec(self, *_args):
            actions.extend(action.text() for action in self.actions())

    monkeypatch.setattr(pages, "QMenu", InspectMenu)
    try:
        page.refresh()
        for _ in range(3):
            app.processEvents()
        assert page.b_more.isVisible()
        assert page.b_report.isHidden() and page.b_export.isHidden()
        page._more()
        assert {"Device history", "Drive report", "Export…", "Open the logs folder"} <= set(actions)
        if page.b_import.isHidden():
            assert {"Import log files or archives…", "Import a whole folder…"} <= set(actions)
        else:
            assert page.b_import.isVisible()
    finally:
        window.close()
        ctl.close()


def test_merged_viewer_and_multiple_selection_cannot_start_a_drive_report(app, tmp_path, keyfile):
    ctl, w, page = _window(tmp_path)
    try:
        paths = two_logs(ctl.root)
        page.refresh()
        page.table.selectAll()
        assert not page.b_report.isEnabled()
        page.analyze()
        page.analyzer.open(paths, wait=True)
        assert not page.analyzer.b_report.isEnabled()
        page.analyzer._report()
        assert w.pages.loaded("Analyze") is None
        page.analyzer.open(paths[:1], wait=True)
        assert page.analyzer.b_report.isEnabled()
    finally:
        w.close()


def test_log_display_reuses_only_unchanged_files_and_reclaims_hidden_rows(app, tmp_path, keyfile, monkeypatch):
    from qmdesk import tilecache
    accounts.save(KEYS, keyfile)
    ctl, w, page = _window(tmp_path)
    try:
        w.timer.stop()
        a, b = two_logs(ctl.root)
        for i in range(30):
            write_log(ctl.logs_dir / ("quartermaster_20261103-%06d.wigle.csv" % i), drive_rows(1))
        page.refresh()
        page.table.selectRow(next(i for i, f in enumerate(page._paths) if f["path"] == a))
        calls = []
        real = sendlogs.made_here
        monkeypatch.setattr(sendlogs, "made_here", lambda p: (calls.append(p), real(p))[1])
        monkeypatch.setattr(ctl.uploader, "logs", lambda: pytest.fail("display scanned twice"))
        w.refresh()
        assert not calls and a.name in page._sendable
        a.write_bytes(a.read_bytes().replace(b"Quartermaster Desktop", b"Other software       "))
        stamp = a.stat().st_mtime + 10
        os.utime(a, (stamp, stamp))
        b.unlink()
        w.refresh()
        assert calls == [a] and a.name not in page._sendable and b.name not in page._file_cache
        app.processEvents()
        bar = page.table.verticalScrollBar()
        scroll = bar.maximum() // 2
        assert scroll > 0
        bar.setValue(scroll)
        monkeypatch.setattr(tilecache, "IDLE_MS", 0)
        w.open_page("About")
        app.processEvents()
        assert not page._file_cache and not page._paths and not page.rows.rowCount()
        w.open_page("Logs")
        app.processEvents()
        assert [f["path"] for f in page._selected()] == [a]
        assert page.rows.rowCount() == len(ctl.log_files()) and bar.value() == scroll
    finally:
        w.close()


def test_slow_log_listing_does_not_block_or_replace_a_newer_refresh(app, tmp_path, keyfile, monkeypatch):
    import threading
    import time
    ctl, w, page = _window(tmp_path)
    entered, release = threading.Event(), threading.Event()
    reads = []
    original = ctl.log_display

    def delayed(previous):
        result = original(previous)
        reads.append(threading.get_ident())
        entered.set()
        release.wait(5)
        return result

    try:
        w.timer.stop()
        monkeypatch.setattr(ctl, "log_display", delayed)
        w.refresh(periodic=True)
        assert entered.wait(2)
        for _ in range(3):
            w.refresh(periodic=True)
        assert not release.is_set() and len(reads) == 1 and reads[0] != threading.get_ident()
        monkeypatch.setattr(ctl, "log_display", original)
        extra = write_log(ctl.logs_dir / "quartermaster_20261210-000000.wigle.csv")
        page.refresh()
        release.set()
        limit = time.monotonic() + 3
        while page._listing.busy and time.monotonic() < limit:
            app.processEvents()
            time.sleep(.005)
        assert not page._listing.busy and extra.name in page._sendable
    finally:
        release.set()
        w.close()


def test_log_rows_virtualize_the_table_and_render_far_rows_on_demand(app, tmp_path, keyfile, monkeypatch):
    from PySide6.QtWidgets import QTableView, QTableWidget
    ctl, w, page = _window(tmp_path)
    try:
        w.timer.stop()
        files = [dict(name="import-%06d" % i, path=tmp_path / str(i), imported={"format": "WiGLE CSV"},
                      kind="Wi-Fi + BT", size=100, active=False, mtime=i) for i in range(10000)]
        seen = []
        original = page.rows.data
        monkeypatch.setattr(page.rows, "data", lambda index, role: (seen.append(index.row()), original(index, role))[1])
        page._display((files, {}, {f["name"]: {} for f in files}, set(), page.indicator, []))
        assert isinstance(page.table, QTableView) and not isinstance(page.table, QTableWidget)
        app.processEvents()
        assert len(set(seen)) < 500 and page.rows.rowCount() == 10000
        assert page.rows.index(9999, 0).data() == "import-000000"
    finally:
        w.close()


def test_large_library_opens_and_restores_without_waiting_for_headers(app, tmp_path, keyfile, monkeypatch):
    import threading
    import time
    from qmdesk.core import Controller
    from qmdesk.window import MainWindow
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    w = MainWindow(ctl, splash=False)
    w.timer.stop()
    w.show()
    entered, release = threading.Event(), threading.Event()
    main = threading.get_ident()
    threads = []
    real = ctl.log_display

    def delayed(*args):
        threads.append(threading.get_ident())
        entered.set()
        release.wait(5)
        return real(*args)

    def ready():
        end = time.monotonic() + 8
        while page._listing.busy and time.monotonic() < end:
            app.processEvents()
            time.sleep(.005)
        assert not page._listing.busy and page.rows.rowCount() == 260

    try:
        for i in range(260):
            write_log(ctl.logs_dir / ("quartermaster_20261120-%06d.wigle.csv" % i), drive_rows(1))
        monkeypatch.setattr(ctl, "log_display", delayed)
        w.open_page("Logs")
        page = w.pages["Logs"]
        assert entered.wait(2) and threads[0] != main and page._listing.busy
        release.set()
        ready()
        page._next_check = time.monotonic() + 5
        w.open_page("About")
        w.open_page("Logs")
        assert not page._listing.busy and len(threads) == 1
        page.table.selectRow(22)
        selected = page._selected()[0]["path"]
        w.open_page("About")
        page._release_hidden()
        w.open_page("Logs")
        ready()
        assert [f["path"] for f in page._selected()] == [selected]
        assert len(threads) == 2 and main not in threads
    finally:
        release.set()
        w.close()
