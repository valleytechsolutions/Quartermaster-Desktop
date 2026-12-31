"""Bookmarked signals: the saved list, what the history index says of them, and the pages that show them."""
import json
import os
import time

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QApplication, QWidget

from quartermaster import config
from qmdesk import signalmarks, signalstrip
from qmdesk.core import Controller
from qmdesk.devicehistory import DeviceHistory
from qmdesk.devicehistorypage import hours, lasted, visit_rows
from qmdesk.historyindex import HistoryIndex, Lane
from qmdesk.signalmarks import SignalMarks, Watch

HEADER = "MAC,SSID,AuthMode,FirstSeen,Channel,Frequency,RSSI,CurrentLatitude,CurrentLongitude,Type\n"
MAC, OTHER = "C4:11:22:33:44:55", "C4:11:22:33:44:66"


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def until(app, check, seconds=8):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        if check():
            return True
        time.sleep(.005)
    return bool(check())


def write_logs(root):
    """MAC on three days, twice on the last; OTHER has the same name and one day of its own."""
    logs = root / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    for day, starts in ((1, (9,)), (2, (9,)), (3, (9, 17))):
        rows = ["%s,Same name,[BLE],2026-12-%02d %02d:%02d:00,0,2402,%d,%f,-83.0,BLE" % (
            MAC, day, hour, minute, -80 + minute, 40 + day * .01) for hour in starts for minute in range(0, 12, 2)]
        if day == 2:
            rows.append("%s,Same name,[BLE],2026-12-02 12:00:00,0,2402,-70,40.5,-83.0,BLE" % OTHER)
        (logs / ("quartermaster_202612%02d-090000.wigle.csv" % day)).write_text(HEADER + "\n".join(rows) + "\n")


@pytest.fixture
def window(app, tmp_path):
    from qmdesk.window import MainWindow
    write_logs(tmp_path)
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    w = MainWindow(ctl, splash=False)
    w.resize(1280, 800)
    w.show()
    app.processEvents()
    try:
        yield w
    finally:
        ctl.stop_wardrive()
        w.close()


# The saved list

def test_the_list_is_kept_by_protocol_and_address(tmp_path):
    path = tmp_path / "bookmarks.json"
    marks = SignalMarks(path)
    marks.add("BLE", "c4-11-22-33-44-55", "Same name", at=100, lat=40, lon=-83)
    marks.add("BLE", OTHER, "Same name")
    marks.add("BT", MAC, "Same name")
    assert list(marks.items) == [("BLE", MAC), ("BLE", OTHER), ("BT", MAC)]      # never merged by name or address alone
    first = marks.get("Bluetooth LE", MAC)
    assert marks.add("BLE", MAC, "Another name") is first and first["name"] == "Same name"
    marks.change("BLE", MAC, label="  Front   gate ", note="line one\nline two", tell=False, address="x")
    again = SignalMarks(path)
    assert again.items == marks.items
    kept = again.get("BLE", MAC)
    assert signalmarks.title(kept) == "Front gate" and kept["note"] == "line one\nline two"
    assert kept["at"] == 100 and (kept["lat"], kept["lon"]) == (40, -83) and kept["tell"] is False
    assert marks.remove("BLE", MAC) and not marks.remove("BLE", MAC)
    assert len(SignalMarks(path)) == 2
    for bad in ("", "C4:11", "hello", None):
        with pytest.raises(ValueError):
            marks.add("BLE", bad)
    with pytest.raises(ValueError):
        marks.add("LORA", MAC)


def test_a_list_that_cannot_be_read_is_never_written_over(tmp_path):
    path = tmp_path / "bookmarks.json"
    path.write_text('{"bookmarks": [{"kind"')
    marks = SignalMarks(path)
    assert not len(marks) and marks.error
    assert path.read_text().endswith('{"kind"')
    marks.add("BLE", MAC)
    kept = [p for p in tmp_path.iterdir() if "unreadable" in p.name]
    assert len(kept) == 1 and kept[0].read_text().endswith('{"kind"')
    assert len(SignalMarks(path)) == 1 and not marks.error
    # A row that makes no sense is left out, the others are kept.
    path.write_text(json.dumps({"bookmarks": [{"kind": "BLE", "address": MAC}, {"kind": "BLE"}, 7, None]}))
    assert list(SignalMarks(path).items) == [("BLE", MAC)]


def test_a_bookmark_that_could_not_be_saved_is_not_shown(tmp_path, monkeypatch):
    marks = SignalMarks(tmp_path / "bookmarks.json")
    marks.add("BLE", MAC)

    def refuse(*_):
        raise OSError("disk full")

    monkeypatch.setattr(signalmarks.os, "replace", refuse)
    with pytest.raises(OSError):
        marks.add("BLE", OTHER)
    with pytest.raises(OSError):
        marks.remove("BLE", MAC)
    assert list(marks.items) == [("BLE", MAC)]


def test_private_addresses(monkeypatch):
    assert signalmarks.rotating("BLE", "4C:00:00:00:00:01") and not signalmarks.rotating("BLE", "4C:00:00:00:00:01", True)
    assert not signalmarks.rotating("BLE", "C4:00:00:00:00:01")          # a static address stays
    assert signalmarks.rotating("WIFI", "02:00:00:00:00:01") and not signalmarks.rotating("BT", "4C:00:00:00:00:01")


def test_heard_again_is_told_once_per_drive():
    marks, watch = SignalMarks(), Watch()
    marks.add("BLE", MAC, at=50)
    marks.add("BLE", OTHER, at=500)
    heard = {("BLE", MAC): {"first": 100}, ("BLE", OTHER): {"first": 400}}
    told = watch.fresh(1, marks, heard)
    assert [mark["address"] for mark, _ in told] == [MAC]       # OTHER was bookmarked while it was being heard
    assert not watch.fresh(1, marks, heard)
    assert len(watch.fresh(2, marks, {k: {"first": 900} for k in heard})) == 2
    marks.change("BLE", MAC, tell=False)
    assert len(watch.fresh(3, marks, {k: {"first": 950} for k in heard})) == 1


# What the index says

def test_before_counts_only_what_came_before(tmp_path):
    write_logs(tmp_path)
    store = DeviceHistory(tmp_path)
    assert store.before("BLE", MAC)["last_sync"] is None and store.glances([("BLE", MAC)])["devices"] == {}
    store.sync()
    everything = store.before("BLE", MAC)
    assert everything["visits"] == 4 and everything["records"] == 24 and everything["last_sync"]
    third = signalmarks_epoch("2026-12-03 00:00:00")
    earlier = store.before("BLE", MAC, when=third)
    assert earlier["visits"] == 2 and earlier["last"] == signalmarks_epoch("2026-12-02 09:10:00")
    assert earlier["first"] == signalmarks_epoch("2026-12-01 09:00:00") and earlier["lat"] == pytest.approx(40.02)
    assert store.before("BLE", MAC, when=1000)["records"] == 0
    seen = store.glances([("BLE", MAC), ("BLE", OTHER), ("BT", MAC)])["devices"]
    assert set(seen) == {("BLE", MAC), ("BLE", OTHER)}          # the other protocol was never recorded
    assert seen["BLE", MAC]["visits"] == 4 and seen["BLE", MAC]["lat"] == pytest.approx(40.03)
    assert seen["BLE", OTHER]["visits"] == 1
    assert [v["rssi"] for v in store.history("BLE", MAC)["visits"]] == [-70] * 4


def signalmarks_epoch(text):
    from qmdesk.devicehistory import epoch
    return epoch(text)


def test_visits_say_when_and_for_how_long():
    start = time.mktime((2026, 12, 3, 23, 55, 0, 0, 0, -1))
    assert hours({"first": start, "last": start + 120}) == "23:55 – 23:57" and lasted({"first": start, "last": start + 120}) == "2 min"
    assert hours({"first": start, "last": None}) == "23:55" and lasted({"first": start, "last": None}) == "Under 1 min"
    assert "04 Dec" in hours({"first": start, "last": start + 600})
    assert lasted({"first": start, "last": start + 3900}) == "1 h 05 min"
    assert hours({"first": None}) == "Time not recorded"
    # A log with only a summary of a signal still says when.
    only = visit_rows({"visits": [], "rows": [{"record_type": "summary", "epoch": 5.0, "end_epoch": 9.0, "reported_count": 3},
                                              {"record_type": "summary", "epoch": None}]})
    assert [(r["first"], r["last"], r["observations"]) for r in only] == [(5.0, 9.0, 3)]


def test_words_about_earlier_drives():
    now = time.mktime((2026, 12, 31, 12, 0, 0, 0, 0, -1))
    assert signalstrip.day_time(now - 3600, now) == "today 11:00"
    assert signalstrip.day_time(now - 86400, now) == "yesterday 12:00"
    assert signalstrip.day_time(None) == "at an unknown time"
    found = {"records": 9, "visits": 2, "last": 1000.0, "lat": 40.0, "lon": -83.0, "last_sync": 2000.0}
    words = signalstrip.earlier_words(found, here=(40.0, -83.1))
    assert words.startswith("Heard twice before, last ") and words.endswith("8.5 km from here")
    assert "logs up to" in signalstrip.earlier_words(found, current=False)
    assert signalstrip.earlier_words(dict(found, visits=0, records=0)) == "Not heard before"
    assert "9 earlier records" in signalstrip.earlier_words(dict(found, visits=0))
    assert "not indexed" in signalstrip.earlier_words(dict(found, last_sync=None))


def test_only_the_newest_question_is_answered(app):
    lane, seen, canceled = Lane(), [], []
    lane.ready.connect(lambda result, error: seen.append((result, error)))

    def slow(value, cancel):
        for _ in range(200):
            if cancel.is_set():
                canceled.append(value)
                break
            time.sleep(.005)
        return value

    lane.ask(slow, 1)
    app.processEvents()
    lane.ask(slow, 2)
    lane.ask(lambda cancel: 3)
    assert until(app, lambda: seen) and seen == [(3, "")]
    assert 2 not in canceled
    lane.ask(lambda cancel: 1 / 0)
    assert until(app, lambda: len(seen) == 2) and seen[1] == (None, "division by zero")
    lane.close()


def test_the_index_waits_for_the_drive_to_end(app, tmp_path):
    from types import SimpleNamespace
    write_logs(tmp_path)
    ctl = SimpleNamespace(root=tmp_path, wardriving=True, recording_revision=0)
    index = HistoryIndex(ctl)
    assert not index.ensure() and not index.busy and not index.current
    ctl.wardriving, ctl.recording_revision = False, 1
    index.tick()
    assert index._later.isActive()              # a little after the drive, by itself
    assert index.ensure() and index.busy
    assert until(app, lambda: not index.busy) and index.current
    assert index.store.before("BLE", MAC)["visits"] == 4
    ctl.import_revision = 1
    assert not index.current
    index.close()


# The pages

def test_bookmark_from_a_running_wardrive(app, window):
    w, ctl = window, window.ctl
    w.history_index.ensure()
    assert until(app, lambda: w.history_index.current)
    ctl.start_wardrive()
    page = w.pages["Wardrive"]
    page._set_filter("Bluetooth")
    assert until(app, lambda: page.refresh() or page.model.rows)
    assert page.strip.isHidden()
    index = page.proxy.index(0, 0)
    row = page._row(index)
    page._picked(index)
    assert page.strip.isVisible()
    assert until(app, lambda: page.strip.found is not None)
    assert page.strip.words.text().startswith("Not heard before")
    # It has been heard on this drive only: the drive's own observations are not "before".
    page.strip.b_mark.click()
    kept = ctl.marks.get(row["kind"], row["mac"])
    assert kept["name"] == row["name"] and kept["lat"] is not None and time.time() - kept["at"] < 60
    at = next(i for i, r in enumerate(page.model.rows) if r["mac"] == row["mac"])
    assert page.model._text(page.model.rows[at], 1).startswith("★ ")
    heard = ctl.heard_marks()
    seen = heard[row["kind"], row["mac"]]
    assert abs(time.time() - seen["last"]) < 30 and seen["sightings"] >= 1
    w._tell_marks()
    assert not any("Heard again" in lab.property("plain") for lab, _ in w.toasts)
    w.open_page("Bookmarks")
    marks = w.pages["Bookmarks"]
    assert marks._selected == (row["kind"], row["mac"]) and marks.live.isVisible()
    page.strip.b_mark.click()
    assert not len(ctl.marks) and marks.empty.isVisible() and not marks.body.isVisible()
    page.strip.clear()
    assert page.strip.isHidden()


def test_the_strip_counts_earlier_drives(app, window):
    w = window
    w.history_index.ensure()
    assert until(app, lambda: w.history_index.current)
    strip = w.pages["Wardrive"].strip
    strip.pick({"kind": "BLE", "mac": MAC, "name": "Same name", "rssi": -60}, w.history_index)
    assert until(app, lambda: strip.found is not None)
    assert strip.words.text().startswith("Heard 4 times before, last ")
    strip.b_history.click()
    history = w.pages["Device History"]
    assert w.stack.currentWidget() is history and history._selected == ("BLE", MAC)
    assert until(app, lambda: history._record_total == 24 and not history._syncing and not any(history._busy.values()))
    assert history.visits.isVisible() and history.visit_model.rowCount() == 4 and not history.records.isVisible()
    # A visit shows its own record, then all of them.
    history.visits.setCurrentIndex(history.visit_model.index(3, 0))
    oldest = history.visit_model.rows[3]
    assert until(app, lambda: history._record and oldest["first"] <= history._record["epoch"] <= oldest["last"])
    assert history.visits.isVisible() and history.b_source.isEnabled()
    history.b_records.click()
    assert history.records.isVisible() and not history.visits.isVisible() and history.record_model.rowCount() == 24
    history.b_mark.click()
    assert ("BLE", MAC) in w.ctl.marks and "Bookmarked" in history.b_mark.text()


def test_bookmarks_page_shows_every_time_it_was_heard(app, window, monkeypatch):
    w, marks = window, window.ctl.marks
    marks.add("BLE", MAC, "Same name", at=1000)
    marks.add("BLE", OTHER, "Same name", at=2000)
    marks.add("BLE", "C4:11:22:33:44:77", "", at=3000)
    w.open_page("Bookmarks")
    page = w.pages["Bookmarks"]
    assert until(app, lambda: w.history_index.current and len(page._glances) == 2 and not page.detail.busy)
    assert [r["address"][-2:] for r in page.model.rows] == ["55", "66", "77"]        # the last heard first
    page.select("BLE", MAC)
    assert until(app, lambda: page.visit_model.rowCount() == 4)
    assert "Heard 4 times, in 3 logs" in page.words.text()
    assert len(page.map.records) == 3 and len(page.timeline.visits) == 4
    page.visits.setCurrentIndex(page.visit_model.index(2, 0))
    assert page.map.markers and page.map.center == pytest.approx((40.02, -83.0))
    page._point_picked(next(p for p in page.map.records if p["lat"] == pytest.approx(40.01)))
    assert page.visits.currentIndex().row() == 3
    page.select("BLE", OTHER)
    assert until(app, lambda: page.visit_model.rowCount() == 1)        # the same name, and only its own history
    page.select("BLE", "C4:11:22:33:44:77")
    assert until(app, lambda: page._result is not None) and "Not in your saved logs" in page.words.text()
    page.search.setText("33:44:66")
    assert [r["address"] for r in page.model.rows] == [OTHER]
    page.search.clear()
    page.sort.setCurrentIndex(page.sort.findData("at"))
    assert [r["address"][-2:] for r in page.model.rows] == ["77", "66", "55"]
    # Its own name and note, from the form.
    from qmdesk import bookmarkspage

    def fill(dialog):
        dialog.name.setText("Front gate")
        dialog.note.setPlainText("Every morning")
        return True

    monkeypatch.setattr(bookmarkspage.popups, "run_ok", fill)
    page.select("BLE", MAC)
    page.edit()
    assert page.name.text().endswith("Front gate") and "Every morning" in page.note.text()

    def typed(dialog):
        assert not dialog.b_save.isEnabled()
        dialog.kind.setCurrentIndex(dialog.kind.findData("WIFI"))
        dialog.address.setText("20-11-22-33-44-55")
        assert dialog.b_save.isEnabled()
        return True

    monkeypatch.setattr(bookmarkspage.popups, "run_ok", typed)
    page.add()
    assert ("WIFI", "20:11:22:33:44:55") in marks and page._selected == ("WIFI", "20:11:22:33:44:55")
    page.b_remove.click()
    assert ("WIFI", "20:11:22:33:44:55") in marks          # asked first
    page.b_remove.click()
    assert ("WIFI", "20:11:22:33:44:55") not in marks
    page.select("BLE", MAC)
    page.history()
    assert w.stack.currentWidget() is w.pages["Device History"]


def test_a_note_is_not_thrown_away_by_the_star(app, window, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from qmdesk import popups
    marks = window.ctl.marks
    marks.add("BLE", MAC, note="mine")
    monkeypatch.setattr(popups, "ask", lambda *a, **k: QMessageBox.StandardButton.No)
    assert not window.toggle_mark("BLE", MAC) and ("BLE", MAC) in marks
    monkeypatch.setattr(popups, "ask", lambda *a, **k: QMessageBox.StandardButton.Yes)
    assert window.toggle_mark("BLE", MAC) and ("BLE", MAC) not in marks


def test_marks_of_a_recon_session(app, window):
    ctl = window.ctl
    ctl.start_recon()
    try:
        assert until(app, lambda: any(k[0] == "ble" for k in list(ctl.recon.devices)))
        mac = next(k[1] for k in list(ctl.recon.devices) if k[0] == "ble")
        ctl.marks.add("BLE", mac, at=1)
        seen = ctl.heard_marks()["BLE", mac.upper()]
        assert abs(time.time() - seen["last"]) < 30
        window._tell_marks()
        assert any("Heard again" in lab.property("plain") for lab, _ in window.toasts)
    finally:
        ctl.stop_recon()
    assert ctl.heard_marks() == {} and ctl.listening_session() is None


@pytest.mark.linux_fonts
@pytest.mark.parametrize("size", [(1280, 800), (960, 600), (800, 480), (720, 720), (600, 960), (480, 800)])
def test_everything_fits(app, window, size):
    from qmdesk import theme
    w = window
    app.setStyleSheet(theme.STYLE)
    try:
        w.ctl.marks.add("BLE", MAC, "A recorded name that is far too long for any narrow screen", at=1000, lat=40, lon=-83)
        w.ctl.marks.change("BLE", MAC, note="A long note. " * 12)
        w.resize(*size)
        w.open_page("Bookmarks")
        page = w.pages["Bookmarks"]
        page.select("BLE", MAC)
        assert until(app, lambda: page.visit_model.rowCount() == 4)

        def check(page, parts):
            app.processEvents()
            assert page.minimumSizeHint().width() <= page.width()
            for part in parts:
                spot = part.mapTo(page, QPoint(0, 0))
                assert part.isVisible() and spot.x() >= 0 and spot.y() >= 0, part
                assert spot.x() + part.width() <= page.width() + 1 and spot.y() + part.height() <= page.height() + 1, part

        check(page, (page.name, page.b_edit, page.b_remove, page.words, page.map, page.visits, page.b_history,
                     page.b_hunt, page.b_copy))
        page.back()
        check(page, (page.search, page.sort, page.list))
        w.open_page("Wardrive")
        drive = w.pages["Wardrive"]
        drive.strip.pick({"kind": "BLE", "mac": MAC, "name": "", "rssi": -60}, w.history_index)
        check(drive, (drive.table, drive.strip, drive.strip.b_mark, drive.strip.b_history, drive.strip.b_close))
        for b in drive.strip.findChildren(QWidget):
            assert b.geometry().right() <= drive.strip.width()
        for b in w.navs.values():
            if b.isVisible():
                words = QFontMetrics(b.fonts(b.mode)[1]).elidedText(b.shown_name(), Qt.TextElideMode.ElideRight,
                                                                    int(b.name_rect().width()))
                assert words == b.shown_name()          # no page name is cut, with the list's scroll bar beside it
    finally:
        app.setStyleSheet("")
