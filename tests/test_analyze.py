"""Analyze: reading WiGLE logs and the alert logs beside them, and the page that shows the report."""

import gzip
import json
import os
import time

import pytest
from PySide6.QtWidgets import QApplication

from quartermaster import config

from qmdesk import analysis, oui
from qmdesk.analysis import analyze, band_of, security_of

HEADER = ("WigleWifi-1.6,appRelease=Quartermaster Desktop 0.2.1,model=Test,release=1,device=Quartermaster Desktop,"
          "display=desktop,board=Test,brand=Valleytech Solutions,star=Sol,body=3,subBody=0\n"
          "MAC,SSID,AuthMode,FirstSeen,Channel,Frequency,RSSI,CurrentLatitude,CurrentLongitude,AltitudeMeters,"
          "AccuracyMeters,RCOIs,MfgrId,Type\n")
START = 1795900000            # 2026-11-28, UTC
LAT, LON = 39.9612, -82.9988
STEP = 0.0003                 # about 25 m east per step


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def stamp(t):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(t))


def drive_rows(steps=120):
    """Two minutes east along one street, then on. A tag rides along the whole way."""
    rows = []
    for i in range(steps):
        t, lon = START + i * 2, LON + i * STEP
        here = "%.7f,%.7f" % (LAT, lon)
        # A new home network every step, with the usual mix of security.
        auth = ("[ESS]", "[WEP][ESS]", "[WPA2-PSK-CCMP][WPS][ESS]", "[RSN-SAE-CCMP][ESS]", "[WPA2-EAP-CCMP][ESS]",
                "[WPA2-PSK-CCMP][RSN-SAE-CCMP][ESS]")[i % 6]
        rows.append("00:11:22:%02x:%02x:01,Home%d,%s,%s,%d,%d,%d,%s,200,5,,,WIFI" % (
            i // 256, i % 256, i, auth, stamp(t), (1, 6, 11, 36, 149, 37)[i % 6],
            (2412, 2437, 2462, 5180, 5745, 6135)[i % 6], -60 - i % 20, here))
        # The same chain on many access points.
        if i % 10 == 0:
            rows.append("00:aa:bb:00:00:%02x,CoffeeChain,[WPA2-PSK-CCMP][ESS],%s,6,2437,-70,%s,200,5,,,WIFI" % (
                i, stamp(t), here))
        # A tag that stays with the car.
        rows.append("d2:00:00:00:00:99,,Misc [LE],%s,0,,-55,%s,200,5,,76,BLE" % (stamp(t), here))
    # A Flock-named network the live alerts never saw.
    rows.append("aa:bb:cc:11:22:33,Flock-ABC123,[WPA2-PSK-CCMP][ESS],%s,6,2437,-75,%.7f,%.7f,200,5,,,WIFI" % (
        stamp(START + 30), LAT, LON + 15 * STEP))
    # Rows with no position are left out.
    rows.append("00:00:00:00:00:01,Nowhere,[ESS],%s,6,2437,-70,0.0,0.0,0,0,,,WIFI" % stamp(START))
    return rows


def write_log(path, rows=None, gz=False):
    text = HEADER + "\n".join(rows or drive_rows()) + "\n"
    if gz:
        path.write_bytes(gzip.compress(text.encode()))
    else:
        path.write_text(text)
    return path


def write_alerts(root, records):
    (root / "recon").mkdir(parents=True, exist_ok=True)
    path = root / "recon" / "drive_20261128-000000.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in records))
    return path


def test_security_names():
    assert security_of("[ESS]") == "Open"
    assert security_of("[WEP][ESS]") == "WEP"
    assert security_of("[WPA-PSK-TKIP][ESS]") == "WPA"
    assert security_of("[WPA2-PSK-CCMP][ESS]") == "WPA2"
    assert security_of("[RSN-PSK-CCMP][ESS]") == "WPA2"
    assert security_of("[RSN-SAE-CCMP][ESS]") == "WPA3"
    assert security_of("[WPA2-PSK-CCMP][RSN-SAE-CCMP][ESS]") == "WPA2/WPA3"
    assert security_of("[WPA2-EAP-CCMP][ESS]") == "Enterprise"
    assert security_of("[RSN-OWE-CCMP][ESS]") == "OWE"
    assert analysis.flags_of("[WPA2-PSK-CCMP][WPS][ESS]")["wps"]


def test_bands():
    assert band_of(2437, 6) == "2.4"
    assert band_of(5180, 36) == "5"
    assert band_of(6135, 37) == "6"
    assert band_of("", 11) == "2.4" and band_of(None, 149) == "5"


def test_name_kinds():
    assert analysis.name_kind("NETGEAR52") == "Factory name"
    assert analysis.name_kind("Kal's iPhone") == "Phone hotspot"
    assert analysis.name_kind("xfinitywifi") == "Public or guest"
    assert analysis.name_kind("MyChevrolet 4G") == "Vehicle"
    assert analysis.name_kind("The Smiths") == ""


def test_vendor_lists_in_every_common_format(tmp_path):
    (tmp_path / "oui.csv").write_text("Registry,Assignment,Organization Name,Organization Address\n"
                                      "MA-L,00000C,\"Cisco Systems, Inc\",somewhere\n")
    (tmp_path / "oui.txt").write_text("00-00-0C   (hex)\t\tCisco Systems, Inc\n00000C     (base 16)\t\tCisco Systems, Inc\n")
    (tmp_path / "manuf").write_text("# comment\n00:00:0C\tCisco\tCisco Systems, Inc\n00:1B:C5:00:00/36\tX\tPartial\n")
    (tmp_path / "nmap-mac-prefixes").write_text("00000C Cisco Systems\n000001 Sony\n")
    for name in ("oui.csv", "oui.txt", "manuf", "nmap-mac-prefixes"):
        table = oui.parse(tmp_path / name)
        assert table["00000C"].startswith("Cisco"), name
        assert len(table) <= 2
    assert oui.parse(tmp_path / "nmap-mac-prefixes")["000001"] == "Sony"
    assert oui.is_random("d2:00:00:00:00:99") and not oui.is_random("00:11:22:33:44:55")
    v = oui.Vendors([tmp_path / "missing"])
    assert v.name("00:00:0c:01:02:03") == oui.UNKNOWN
    assert v.name("d2:00:00:00:00:99") == oui.RANDOM
    assert v.name("d2:00:00:00:00:99", 76) == "Apple"


def test_a_drive_becomes_a_report(tmp_path):
    log = write_log(tmp_path / "quartermaster_20261128-000000.wigle.csv")
    r = analyze([log], root=tmp_path)
    assert r.meta["appRelease"].startswith("Quartermaster Desktop")
    assert r.skipped == 1
    wifi = r.wifi
    assert len(wifi) == 120 + 12 + 1
    assert len(r.bluetooth) == 1
    # About 119 steps of 25 m.
    assert 2600 < r.distance_m < 3300
    assert r.duration == 238
    assert len(r.route) == 1 and len(r.route_heat) == len(r.route[0])
    sec = dict(r.security())
    assert sec["WEP"] == 20 and sec["Open"] == 20 and sec["WPA3"] == 20 and sec["WPA2/WPA3"] == 20
    assert dict(r.bands()) == {"2.4": 60 + 12 + 1, "5": 40, "6": 20}
    assert r.top_names(1)[0] == {"name": "CoffeeChain", "aps": 12, "seen": 12, "security": "WPA2", "best": -70}
    tag = r.devices[("BLE", "d2:00:00:00:00:99")]
    assert tag.travelled and tag.vendor == "Apple" and tag.random
    assert r.travelled()[0] is tag
    why = dict((d.name, w) for d, w in r.risky())
    assert why["Home1"] == "WEP" and why["Home0"] == "Open" and why["Home2"] == "WPS on"
    # The device is placed where its signal was strongest, not where it was first heard.
    home = r.devices[("WIFI", "00:11:22:00:05:01")]
    assert abs(home.where[1] - (LON + 5 * STEP)) < 1e-6
    # The Recon signatures find what the live alerts missed.
    flock = [a for a in r.alerts if a["category"] == "flock"]
    assert flock and flock[0]["source"] == "log" and not flock[0]["alert"]
    text = " ".join(f[1] for f in r.findings())
    assert "WEP" in text and "no password" in text and "WPS" in text
    assert sum(b[1] + b[2] for b in r.timeline) == len(r.devices)


def test_grade_curve_and_summary(tmp_path):
    report = analyze([write_log(tmp_path / "a.wigle.csv")], classify=False)
    g = report.grade()
    assert g["letter"] in "ABCDF" and 0 <= g["score"] <= 100 and g["networks"] == len(report.wifi)
    # All open is an F, all WPA3 an A.
    rows = ["00:11:22:00:00:%02x,Open%d,[ESS],%s,6,2437,-60,%.7f,%.7f,200,5,,,WIFI" % (i, i, stamp(START + i), LAT,
                                                                                    LON + i * STEP)
            for i in range(10)]
    assert analyze([write_log(tmp_path / "open.csv", rows)], classify=False).grade()["letter"] == "F"
    rows = [r.replace("[ESS]", "[RSN-SAE-CCMP][ESS]") for r in rows]
    assert analyze([write_log(tmp_path / "wpa3.csv", rows)], classify=False).grade()["letter"] == "A"
    curve = report.discovery()
    assert curve[-1][1] == len(report.wifi) and curve[-1][2] == len(report.bluetooth)
    assert all(a[1] <= b[1] and a[2] <= b[2] for a, b in zip(curve, curve[1:]))     # only ever goes up
    spread = report.signal_spread()
    assert sum(n for _, n, _ in spread) == len(report.wifi)
    sm = report.summary()
    assert sm["wifi"] == len(report.wifi) and sm["at_risk"] == sm["open"] + sm["weak"]
    assert sm["per_km"] and sm["avg_kmh"] > 0
    assert analysis.clock(40) == "40 s" and analysis.clock(3900) == "1 h 05 min"


def test_report_without_a_picture_draws_the_route(app, tmp_path):
    from qmdesk import report as rep
    report = analyze([write_log(tmp_path / "a.wigle.csv")], classify=False)
    html = rep.build(report)
    assert "<svg class=\"map\"" in html and "Grade" in html
    assert rep.build(analysis.Report())                 # an empty report still builds


def test_alert_logs_are_matched_by_time(tmp_path):
    log = write_log(tmp_path / "quartermaster_20261128-000000.wigle.csv")
    here = {"latitude": LAT, "longitude": LON + 40 * STEP}
    write_alerts(tmp_path, [
        {"time": START + 80, "transport": "ble", "address": "AA:00:00:00:00:01", "rssi_dbm": -70, "name": "Axon Body 3",
         "category": "axon", "label": "Axon body camera", "confidence": "medium", "evidence": "name", "alert": True,
         "receiver": here},
        {"time": START + 90, "transport": "ble", "address": "AA:00:00:00:00:01", "rssi_dbm": -60, "name": "Axon Body 3",
         "category": "axon", "label": "Axon body camera", "confidence": "medium", "evidence": "name", "alert": True,
         "receiver": {"latitude": LAT, "longitude": LON + 45 * STEP}},
        {"time": START + 100000, "category": "flock", "address": "BB:00:00:00:00:02", "alert": True},
        "not a record",
    ])
    (tmp_path / "recon" / "drive_20261128-000000.jsonl").open("a").write("{broken\n")
    r = analyze([log], root=tmp_path)
    axon = [a for a in r.alerts if a["category"] == "axon"]
    assert len(axon) == 1
    a = axon[0]
    assert a["alert"] and a["count"] == 2 and a["source"] == "live" and a["best"] == -60
    assert abs(a["lon"] - (LON + 45 * STEP)) < 1e-9 and len(a["sightings"]) == 2
    assert not [a for a in r.alerts if a["address"] == "BB:00:00:00:00:02"]
    assert r.alerts[0] is a                         # real alerts first
    assert "1 alert on this drive" in r.findings()[0][1]


def test_gzip_and_foreign_logs(tmp_path):
    rows = drive_rows(10)
    log = write_log(tmp_path / "phone-export.csv.gz", rows, gz=True)
    r = analyze([log])
    assert len(r.wifi) == 10 + 1 + 1
    plain = tmp_path / "plain.csv"
    plain.write_text(HEADER.split("\n", 1)[1] + "\n".join(rows) + "\n")   # no pre-header line
    assert len(analyze([plain]).wifi) == 12
    bad = tmp_path / "bad.csv"
    bad.write_text("hello,world\n1,2\n")
    with pytest.raises(ValueError):
        analyze([bad])


def test_the_analyze_page_shows_and_exports_a_drive(app, tmp_path):
    from qmdesk.core import Controller
    from qmdesk.window import MainWindow
    root = tmp_path / "data"
    (root / "logs").mkdir(parents=True)
    write_log(root / "logs" / "quartermaster_20261128-000000.wigle.csv")
    ctl = Controller(cfg=config.load(os.devnull), root=root, demo=True)
    window = MainWindow(ctl, splash=False)
    window.resize(1280, 800)
    page = window.pages["Analyze"]
    page._fill_picker()
    page.load_now()
    assert page.stack.currentIndex() == 1
    assert page.s_wifi.value.text() == "133"
    assert page.picker.count() == 2                 # latest drive and the log itself
    assert page.findings.count() >= 4
    assert not page.model.rowCount() and not page.map.points
    page.open_tab("Devices")
    assert page.model.rowCount() == len(page.report.devices)
    from PySide6.QtCore import Qt
    page.table.selectRow(0)
    selected = page.table.currentIndex().siblingAtColumn(2).data()
    for col in (1, 8):
        page.table.sortByColumn(col, Qt.SortOrder.AscendingOrder)
        keys = [page.proxy.index(i, col).data(Qt.ItemDataRole.UserRole) for i in range(page.proxy.rowCount())]
        assert keys == sorted(keys)
        assert page.table.currentIndex().siblingAtColumn(2).data() == selected
    page._kind_filter("Bluetooth", ("BLE", "BT"))
    assert page.proxy.rowCount() == 1
    page._kind_filter("Flagged", "flagged")
    assert 0 < page.proxy.rowCount() < page.model.rowCount()
    page._goto_devices("CoffeeChain")
    assert page.tabs.currentIndex() == 6 and page.proxy.rowCount() == 12
    page.open_tab("Most seen")
    page._name_picked(0)
    assert page.tabs.currentIndex() == 1 and page.map.selection is not None
    flock = [a for a in page.report.alerts if a["category"] == "flock"][0]
    page._show_alert(flock)
    assert page.detail_title.text() == "Flock-ABC123"
    page._time_picked(START + 60)
    assert "You were here" in page.detail_title.text()
    page.map.resize(900, 500)
    page.fit_map()
    page.map._pick(LAT, LON + 15 * STEP)            # a click on the map picks what is there
    picture = page.map.grab()
    assert not picture.isNull()
    page.export(open_after=False)
    html = page.last_export.read_text(encoding="utf-8")
    assert "Wardrive report" in html and "CoffeeChain" in html and "Flock" in html and "WEP" in html
    assert "data:image/png;base64," in html
    # The report reads like a survey: a grade, every section, the inventory with its search, and the method.
    for part in ('id="summary"', 'id="security"', 'id="spectrum"', 'id="inventory"', 'id="method"',
                 "Security grade", 'id="q"', "qmFilter", "@media print"):
        assert part in html
    assert html.count('data-k="wifi"') == len(page.report.wifi)
    assert "Whole drive" not in html                # the map picture has no buttons on it
    # On a short screen the counters stay on the Overview only, to give the map its room.
    window.resize(960, 600)
    page.tabs.setCurrentIndex(1)
    assert page.stats_row.isHidden()
    page.tabs.setCurrentIndex(0)
    assert not page.stats_row.isHidden()
    assert page.ov_grade.grade is not None and len(page.ov_curve.points) > 1
    # The Logs page opens a log straight into Analyze.
    logs = window.pages["Logs"]
    logs.refresh()
    logs.table.selectRow(0)
    logs.analyze()
    assert window.stack.currentWidget() is page
    ctl.close()


def test_an_empty_folder_shows_how_to_start(app, tmp_path):
    from qmdesk.analyzepage import AnalyzePage
    from qmdesk.core import Controller
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    page = AnalyzePage(ctl)
    page.actions()
    page.shown()
    assert page.stack.currentIndex() == 0 and not page.b_export.isEnabled()
    ctl.close()


def test_drive_reports_only_run_one_log_and_skip_obsolete_choices(app, tmp_path, monkeypatch):
    import threading
    from qmdesk.analyzepage import AnalyzePage
    from qmdesk.core import Controller
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    paths = [write_log(ctl.logs_dir / ("quartermaster_2026110%d-000000.wigle.csv" % i)) for i in (1, 2, 3)]
    page = AnalyzePage(ctl)
    page.actions()
    started, release = threading.Event(), threading.Event()
    reads, shown = [], []
    original = analysis.analyze

    def read(files, **kwargs):
        reads.append(list(files))
        started.set()
        release.wait(5)
        return original(files, **kwargs)

    monkeypatch.setattr(analysis, "analyze", read)
    monkeypatch.setattr(page, "_show", lambda: shown.append(list(page.report.files)))
    try:
        page.open_paths(paths)       # an archive with several drives
        assert started.wait(2)
        assert page.picker.count() == 4 and page.picker.currentData() == str(paths[0])
        for path in paths[1:]:
            page._picked_log(page.picker.findData(str(path)))
        assert reads == [[paths[0]]] and not page.b_export.isEnabled()
        release.set()
        limit = time.monotonic() + 3
        while page._loading and time.monotonic() < limit:
            app.processEvents()
            time.sleep(.005)
        assert reads == [[paths[0]], [paths[-1]]]
        assert shown == [[paths[-1]]]
    finally:
        release.set()
        page.close()
        ctl.close()


def test_returning_to_a_report_keeps_picker_responsive(app, tmp_path, monkeypatch):
    import threading
    from qmdesk.analyzepage import AnalyzePage
    from qmdesk.core import Controller
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    write_log(ctl.logs_dir / "quartermaster_20261101-000000.wigle.csv")
    page = AnalyzePage(ctl)
    page.actions()
    page.load_now()
    original = ctl.log_files
    started, release = threading.Event(), threading.Event()
    calls = []

    def delayed():
        files = original()
        calls.append(threading.get_ident())
        started.set()
        release.wait(5)
        return files

    try:
        monkeypatch.setattr(ctl, "log_files", delayed)
        page.shown()
        assert started.wait(2) and len(calls) == 1 and calls[0] != threading.get_ident()
        monkeypatch.setattr(ctl, "log_files", original)
        extra = write_log(ctl.logs_dir / "quartermaster_20261001-000000.wigle.csv")
        page.refresh()
        release.set()
        until = time.monotonic() + 3
        while page._listing.busy and time.monotonic() < until:
            app.processEvents()
            time.sleep(.005)
        assert not page._listing.busy and page.picker.findData(str(extra)) >= 0
        page._next_check = time.monotonic() + 5
        page.shown()
        assert not page._listing.busy
    finally:
        release.set()
        page.close()
        ctl.close()


def test_route_preview_does_not_rescan_bounds_for_each_point(app, monkeypatch):
    from qmdesk import charts
    sketch = charts.RouteSketch()
    scans = []

    def measure(fn):
        def counted(*args):
            if len(args) == 1 and isinstance(args[0], list):
                scans.append(len(args[0]))
            return fn(*args)
        return counted

    monkeypatch.setattr(charts, "min", measure(min), raising=False)
    monkeypatch.setattr(charts, "max", measure(max), raising=False)
    route = [[(40., -105. + i / 100000) for i in range(2000)]]
    sketch.set(route)
    assert len(scans) <= 4
    scans.clear()
    for width in (420, 260):
        sketch.resize(width, 160)
        assert not sketch.grab().isNull()
    assert not scans
    sketch.set([])
    assert sketch.bounds is None
