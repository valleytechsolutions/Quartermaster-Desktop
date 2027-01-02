"""Time and place: every device recorded at a moment and a spot, the log each came from, and the way back to it."""
from datetime import datetime, timezone
import os
import sqlite3
import time
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication, QDateTime, QEvent
from PySide6.QtWidgets import QApplication

from qmdesk import moments
from qmdesk.devicehistory import Cancelled, DeviceHistory
from qmdesk.devicehistorypage import DeviceHistoryPage

HEADER = "MAC,SSID,AuthMode,FirstSeen,Channel,Frequency,RSSI,CurrentLatitude,CurrentLongitude,Type\n"
HOME = 40.0, -83.0
PODS, PHONE, CAR, NET = "40:11:22:33:44:01", "40:11:22:33:44:02", "40:11:22:33:44:03", "20:11:22:33:55:01"


def at(text):
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc).timestamp()


def line(mac, name, when, rssi, lat, lon, kind="BLE"):
    return "%s,%s,[X],%s,0,2402,%s,%s,%s,%s\n" % (mac, name, when, rssi, lat, lon, kind)


@pytest.fixture
def store(tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "quartermaster_20261201-120000.wigle.csv").write_text(
        HEADER + line(PODS, "AirPods Pro", "2026-12-01 12:00:00", -60, 40.0, -83.0) +
        line(PODS, "AirPods Pro", "2026-12-01 12:03:00", -50, 40.0002, -83.0) +
        line(NET, "Cafe", "2026-12-01 12:03:00", -70, 40.0002, -83.0, "WIFI") +
        line(CAR, "Car", "2026-12-01 12:03:00", -70, 40.01, -83.0))             # 1.1 km away at the same minute
    (logs / "quartermaster_20261205-180000.wigle.csv").write_text(
        HEADER + line(PODS, "", "2026-12-05 18:00:00", -80, 40.0001, -83.0) +
        line(PHONE, "Pixel 9", "2026-12-05 18:01:00", -65, 40.0001, -83.0) +
        line(PHONE, "Pixel 9", "2026-12-05 18:02:00", -66, 0, 0))                # no GPS fix
    store = DeviceHistory(tmp_path)
    assert store.sync()["status"] == "complete"
    return store


def names(answer):
    return [row["address"] for row in answer["rows"]]


def test_a_time_and_place_lists_only_what_was_heard_then_and_there(store):
    got = moments.around(store, at("2026-12-01T12:00"), at("2026-12-01T12:05"), (*HOME, 100))
    assert names(got) == [PODS, NET]                            # strongest first; not the car, nor the other day
    pods = got["rows"][0]
    assert pods["here_records"] == 2 and pods["here_rssi"] == -50 and pods["here_lat"] == 40.0002
    assert (pods["here_first"], pods["here_last"]) == (at("2026-12-01T12:00"), at("2026-12-01T12:03"))
    assert [log["name"] for log in pods["here_logs"]] == ["20261201-120000"]
    assert pods["sources"] == 2                                 # its whole history still counts every log
    assert (got["wifi"], got["bluetooth"], got["total"]) == (1, 1, 2)


def test_edges_are_inclusive_and_either_half_may_be_left_out(store):
    noon = at("2026-12-01T12:00")
    assert names(moments.around(store, noon, noon)) == [PODS]
    assert set(names(moments.around(store, noon, noon + 300))) == {PODS, NET, CAR}
    anytime = moments.around(store, center=(*HOME, 100))
    assert set(names(anytime)) == {PODS, NET, PHONE} and len(anytime["logs"]) == 2
    # Without a place, a record with no GPS position still counts.
    assert moments.around(store, at("2026-12-05T18:02"), at("2026-12-05T18:02"))["records"] == 1
    with pytest.raises(ValueError):
        moments.around(store)
    with pytest.raises(ValueError):
        moments.around(store, 10, 5)


def test_filters_narrow_the_list_but_not_the_counts(store):
    here = {"center": (*HOME, 100)}
    wifi = moments.around(store, kind="WIFI", **here)
    assert names(wifi) == [NET] and wifi["total"] == 1 and wifi["bluetooth"] == 2
    # The name comes from another log of the same address; it is still this place that decides.
    day = at("2026-12-05T00:00"), at("2026-12-05T23:59")
    assert names(moments.around(store, *day, text="airpods", **here)) == [PODS]
    assert names(moments.around(store, *day, text="cafe", **here)) == []
    first = next(log for log in moments.around(store, **here)["logs"] if log["name"] == "20261201-120000")
    assert set(names(moments.around(store, source_id=first["id"], **here))) == {PODS, NET}
    page = moments.around(store, limit=1, offset=1, **here)
    assert len(page["rows"]) == 1 and page["total"] == 3


def test_an_empty_time_points_to_the_closest_record_at_that_place(store):
    got = moments.around(store, at("2026-12-04T10:00"), at("2026-12-04T11:00"), (*HOME, 100))
    assert got["rows"] == [] and got["nearest"] == at("2026-12-05T18:00")
    got = moments.around(store, at("2026-12-04T10:00"), at("2026-12-04T11:00"), (40.01, -83.0, 50))
    assert got["nearest"] == at("2026-12-01T12:03")             # the only time anyone was there
    assert moments.around(store, center=(10, 10, 50))["nearest"] is None


def test_the_times_you_were_at_a_place(store):
    got = moments.occasions(store, (*HOME, 100))
    assert got["total"] == 2
    assert [(r["first"], r["last"], r["devices"]) for r in got["rows"]] == [
        (at("2026-12-05T18:00"), at("2026-12-05T18:01"), 2), (at("2026-12-01T12:00"), at("2026-12-01T12:03"), 2)]
    assert got["rows"][0]["log"].lower().endswith("quartermaster_20261205-180000.wigle.csv")


def test_the_date_line_and_the_poles(tmp_path):
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "a.wigle.csv").write_text(
        HEADER + line(PODS, "", "2026-12-01 12:00:00", -60, 0.5, 179.9999) + line(PHONE, "", "2026-12-01 12:00:00", -60, 89.9999, 10))
    store = DeviceHistory(tmp_path)
    store.sync()
    assert names(moments.around(store, center=(0.5, -179.9999, 100))) == [PODS]
    assert names(moments.around(store, center=(89.9999, -170, 100))) == [PHONE]


def test_nothing_indexed_and_a_canceled_question(tmp_path, store):
    empty = DeviceHistory(tmp_path / "other")
    assert moments.around(empty, 1, 2)["rows"] == [] and moments.occasions(empty, (*HOME, 9))["rows"] == []
    assert moments.latest(empty) is None
    with pytest.raises(Cancelled):
        moments.around(store, center=(*HOME, 100), cancel=lambda: True)


def test_places_as_people_paste_them():
    assert moments.read_place("40.0102, -83.0058") == (40.0102, -83.0058)
    assert moments.read_place(" 40.0102 -83.0058 ") == (40.0102, -83.0058)
    assert moments.read_place("40.0102° N, 83.0058° W") == (40.0102, -83.0058)
    for bad in ("", "Main Street", "95, 10", "40", "40, 181"):
        assert moments.read_place(bad) is None


def test_a_log_keeps_the_part_of_its_name_that_tells_it_apart():
    assert moments.log_name("/x/quartermaster_20261201-120000.wigle.csv.gz") == "20261201-120000"
    assert moments.log_name("/x/biscuit drive.csv") == "biscuit drive"
    assert moments.log_name(None) == ""


def test_visits_name_their_log(store):
    visits = store.history("BLE", PODS)["visits"]
    assert [os.path.basename(v["source"]) for v in visits] == [
        "quartermaster_20261205-180000.wigle.csv", "quartermaster_20261201-120000.wigle.csv"]


# The page
@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def until(app, check, seconds=6):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        if check():
            return True
        time.sleep(.005)
    return bool(check())


@pytest.fixture
def page(app, store):
    page = DeviceHistoryPage(SimpleNamespace(root=store.root), store=store)
    page.resize(1060, 740)
    page.show()
    page.shown()
    assert until(app, lambda: page._started and not page._syncing)
    page.show_moment_tab(True)
    assert until(app, lambda: page.moment._newest)
    yield page
    page.shutdown()
    page.deleteLater()
    QCoreApplication.sendPostedEvents(page, QEvent.Type.DeferredDelete)


def test_tap_a_place_pick_a_visit_and_open_the_history(app, page):
    pane = page.moment
    assert "Pick a date and time" in pane.hint.text() and not page.find_panel.isVisible()
    pane.map.clicked.emit(*HOME)
    assert until(app, lambda: pane._answer and pane.stay_model.rows)
    assert pane.title.text() == "3 devices" and pane.where.text() == "40.00000, -83.00000"
    pane.choose_occasion(1)                                     # the older of the two
    assert until(app, lambda: pane._answer)
    assert [r["address"] for r in pane.model.rows] == [PODS, NET]
    pane.devices.selectRow(0)
    assert pane.b_full.isEnabled() and pane.b_log.isEnabled() and pane.map.markers
    pane.b_full.click()
    assert page.find_panel.isVisible() and not pane.isVisible()
    assert until(app, lambda: page._record_total == 3 and page.visit_model.rows)
    # And back: who else was around on one of its visits.
    page.visits.selectRow(0)
    assert until(app, lambda: page._record is not None)
    page.b_others.click()
    assert pane.isVisible() and until(app, lambda: pane._answer)
    assert {r["address"] for r in pane.model.rows} == {PODS, PHONE}


def test_choosing_a_time_counts_and_an_empty_one_offers_the_closest(app, page):
    pane = page.moment
    assert pane.span() == (None, None)
    pane.at.setDateTime(QDateTime.fromSecsSinceEpoch(int(at("2026-12-04T10:00"))))
    assert pane.window_box.currentData() == 900                 # no longer "Any time"
    assert until(app, lambda: pane._answer)
    assert pane.b_nearest.isVisible() and "closest record" in pane.hint.text()
    pane.b_nearest.click()
    assert until(app, lambda: pane._answer and pane.model.rows)
    assert {r["address"] for r in pane.model.rows} == {PODS, PHONE}
    pane.b_reset.click()
    assert pane.span() == (None, None) and pane.place is None and not pane.model.rows


def test_a_long_visit_is_shown_whole_also_past_midnight(app, page):
    pane = page.moment
    pane.choose_place(*HOME)
    assert until(app, lambda: pane._answer and pane.stay_model.rows)
    first, last = at("2026-12-01T12:00"), at("2026-12-05T18:01")
    windows = pane.window_box.count()
    pane.stay_model.replace([{"first": first, "last": last, "devices": 3, "records": 5, "log": ""}])
    pane.choose_occasion(0)
    assert pane.span() == (first, last) and pane.window_box.currentText() == "That whole visit"
    assert until(app, lambda: pane._answer)
    assert {r["address"] for r in pane.model.rows} == {PODS, PHONE, NET}
    assert " to " in pane.detail.text()
    # Another time is another question, and then there is no such visit to offer.
    pane.at.setDateTime(QDateTime.fromSecsSinceEpoch(int(at("2026-12-05T18:00"))))
    assert pane.window_box.currentData() == 900 and pane.window_box.count() == windows
    assert until(app, lambda: {r["address"] for r in pane.model.rows} == {PODS, PHONE})


def test_a_failed_search_does_not_keep_the_count_of_the_one_before(app, page, monkeypatch):
    pane = page.moment
    pane.choose_place(*HOME)
    assert until(app, lambda: pane._answer)
    assert pane.title.text() == "3 devices"

    def broken(*_args, **_options):
        raise sqlite3.OperationalError("disk I/O error")
    monkeypatch.setattr(moments, "around", broken)
    pane.ask()
    assert until(app, lambda: "disk I/O error" in pane.hint.text())
    assert pane.title.text() == "Who was here?" and not pane.detail.text() and not pane.count.text()


def test_a_typed_place_and_a_wrong_one(app, page):
    pane, said = page.moment, []
    pane.message.connect(said.append)
    pane.where.setText("Main Street")
    pane.where.editingFinished.emit()
    assert said and pane.place is None
    pane.where.setText("40.0, -83.0")
    pane.where.editingFinished.emit()
    assert pane.place == HOME and until(app, lambda: pane._answer)
    pane.kind.setCurrentIndex(1)
    assert until(app, lambda: pane._answer and pane._answer["total"] == 2)
    assert pane.kind.currentText() == "Bluetooth (2)"


def test_open_log_hands_over_a_checked_record(app, page):
    pane, opened = page.moment, []
    pane.open_record.connect(opened.append)
    pane.show_moment(at("2026-12-01T12:00"), *HOME)
    assert until(app, lambda: pane._answer and pane.model.rows)
    pane.devices.selectRow(0)
    pane.b_log.click()
    assert until(app, lambda: opened)
    assert opened[0]["address"] == PODS and opened[0]["line"] and opened[0]["source"].lower().endswith("120000.wigle.csv")
