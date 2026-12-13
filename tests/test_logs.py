"""The log analyzer on the Logs page: every kind of log read into its own section, merging, filters, the layout on
small and portrait screens, exporting, and deleting logs."""

import json
import os

import pytest
from PySide6.QtWidgets import QApplication

from quartermaster import adsb, config, mesh

from qmdesk import logbook
from test_analyze import LAT, LON, START, STEP, drive_rows, write_alerts, write_log

STEM = "quartermaster_20261128-000000"


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def write_aircraft(folder, stem=STEM, start=START):
    sky = adsb.Sky()
    here = (LAT, LON)
    sky.update({"aircraft": [
        {"hex": "a1b2c3", "flight": "UAL123  ", "lat": LAT + 0.05, "lon": LON + 0.02, "alt_baro": 12000, "gs": 320,
         "track": 270, "squawk": "4521", "category": "A3", "rssi": -18.5, "seen": 0},
        {"hex": "ae1234", "flight": "RCH401", "lat": LAT + 0.01, "lon": LON - 0.01, "alt_baro": 2500, "gs": 210,
         "track": 90, "squawk": "7700", "category": "A5", "rssi": -12.0, "seen": 0},
        {"hex": "a0aaaa", "flight": "", "lat": LAT + 0.002, "lon": LON + 0.001, "alt_baro": 900, "gs": 90,
         "track": 10, "category": "A7", "rssi": -9.0, "seen": 0},
        {"hex": "400abc", "flight": "BAW9", "category": "A5", "rssi": -30.0, "seen": 0},
    ]}, start + 60, here)
    path = folder / ("%s.aircraft.json.gz" % stem)
    assert adsb.write(path, sky, start + 120)
    return path


def write_mesh(folder, stem=STEM, start=START):
    m = mesh.Mesh()
    m.hear({"network": "meshtastic", "node": "a1b2c3d4", "name": "Hilltop Router", "short_name": "HILL",
            "role": "ROUTER", "hops": 0, "position": (LAT + 0.01, LON + 0.01)}, -95.0, 6.5, start + 10, (LAT, LON, 5))
    m.hear({"network": "meshtastic", "node": "0badcafe", "name": "Kal's T-Echo", "hops": 2}, -110.0, -4.0,
           start + 40, (LAT, LON + 20 * STEP, 5))
    path = folder / ("%s.mesh.json.gz" % stem)
    assert mesh.write(path, m, start + 120)
    return path


def write_lora(folder, stem=STEM, start=START):
    lines = [{"rec": "header", "format": "quartermaster-lora-1", "app": "Quartermaster Desktop", "started": start,
              "radios": [{"kind": "meshtastic", "name": "Heltec V3", "port": "/dev/ttyUSB0"}]}]
    for i in range(6):
        lines.append({"rec": "packet", "t": start + 10 + i * 5, "network": "meshtastic", "node": "a1b2c3d4",
                      "name": "Hilltop Router", "short": "HILL", "role": "ROUTER",
                      "kind": ("position", "telemetry", "nodeinfo")[i % 3], "to": "broadcast", "channel": 0,
                      "rssi": -90.0 - i, "snr": 7.0, "hops": 0, "lat": LAT, "lon": LON + i * STEP, "acc": 5,
                      "node_lat": LAT + 0.01 if i % 3 == 0 else None, "node_lon": LON + 0.01 if i % 3 == 0 else None,
                      "battery": 15, "voltage": 3.6})
    lines.append({"rec": "packet", "t": start + 70, "network": "meshcore", "node": "00112233aabbccdd",
                  "name": "Downtown Repeater", "role": "REPEATER", "kind": "advert", "to": "broadcast",
                  "channel": None, "rssi": -101.0, "snr": 2.25, "hops": 1, "lat": LAT, "lon": LON + 30 * STEP,
                  "acc": 6, "node_lat": LAT - 0.004, "node_lon": LON + 0.012, "battery": None, "voltage": None})
    lines.append({"rec": "future-thing", "x": 1})
    lines.append({"rec": "packet", "t": start + 80, "network": "meshcore", "node": "", "kind": "group_text",
                  "rssi": -100.0, "snr": 1.0})
    path = folder / ("%s.lora.jsonl" % stem)
    path.write_text("\n".join(json.dumps(x) for x in lines) + "\n{broken\n")
    return path


def write_drive(root, stem=STEM, start=START):
    """A whole drive in the app's logs folder: WiGLE log, aircraft, mesh, LoRa packets and Drive Alerts."""
    logs = root / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    log = write_log(logs / ("%s.wigle.csv" % stem), drive_rows())
    write_aircraft(logs, stem, start)
    write_mesh(logs, stem, start)
    write_lora(logs, stem, start)
    here = {"latitude": LAT, "longitude": LON + 40 * STEP}
    write_alerts(root, [
        {"time": start + 80, "transport": "ble", "address": "AA:00:00:00:00:01", "rssi_dbm": -70,
         "name": "Axon Body 3", "category": "axon", "label": "Axon body camera", "confidence": "medium",
         "evidence": "name", "alert": True, "receiver": here},
        {"time": start + 95, "transport": "wifi", "address": "CC:00:00:00:00:03", "rssi_dbm": -66, "name": "Ring-1a2b",
         "category": "ring", "label": "Ring camera", "confidence": "high", "evidence": "OUI", "alert": True,
         "receiver": {"latitude": LAT, "longitude": LON + 60 * STEP}},
        {"time": start + 100, "transport": "lora", "address": "260B1234", "rssi_dbm": -104, "name": "The Things Network",
         "category": "lorawan", "label": "LoRaWAN network", "confidence": "high", "evidence": "NetID 000013",
         "alert": True, "receiver": {"latitude": LAT, "longitude": LON + 70 * STEP}},
    ])
    return log


def test_every_kind_of_log_gets_its_own_section(tmp_path):
    log = write_drive(tmp_path)
    book = logbook.open_logs([log], root=tmp_path)
    keys = [s.key for s in book.order]
    assert keys == ["alerted", "wifi", "bluetooth", "cell", "lora", "aircraft"]
    names = {p.name for p in book.files}
    assert {"%s.wigle.csv" % STEM, "%s.aircraft.json.gz" % STEM, "%s.mesh.json.gz" % STEM,
            "%s.lora.jsonl" % STEM} <= names
    assert not book.missing

    wifi = book.section("wifi")
    assert len(wifi) == 133
    home0 = next(r for r in wifi.rows if r["name"] == "Home0")
    assert home0["security"] == "Open" and "Open" in home0["flags"] and home0["band"] == "2.4 GHz"
    assert home0["freq"] == 2412 and home0["lat"] is not None
    assert dict(wifi.facet_values("security"))["WEP"] == 20

    bt = book.section("bluetooth")
    tag = bt.rows[0]
    assert tag["type"] == "Bluetooth LE" and "Travelled with you" in tag["flags"]

    alerted = book.section("alerted")
    labels = {r["label"] for r in alerted.rows}
    assert {"Axon body camera", "Ring camera"} <= labels
    assert "LoRaWAN network" not in labels                 # that one lives under LoRa
    ring = next(r for r in alerted.rows if r["label"] == "Ring camera")
    assert "Alert" in ring["flags"] and ring["heard_by"] == "Wi-Fi" and ring["lat"] == LAT

    air = book.section("aircraft")
    by = {r["mac"]: r for r in air.rows}
    assert by["A1B2C3"]["callsign"] == "UAL123" and by["A1B2C3"]["country"] == "United States"
    assert by["A1B2C3"]["type"] == "Large aircraft" and by["A1B2C3"]["alt"] == 12000
    assert by["AE1234"]["squawk_name"] == "Emergency" and "Likely military" in by["AE1234"]["flags"]
    assert by["AE1234"]["level"] == "bad"
    assert by["A0AAAA"]["type"] == "Helicopter" and "Low" in by["A0AAAA"]["flags"]
    assert by["400ABC"]["country"] == "United Kingdom" and by["400ABC"]["lat"] is None
    assert any("7700" in h for _, h in air.highlights)

    lora = book.section("lora")
    by = {(r["network"], r["mac"]): r for r in lora.rows}
    hill = by[("Meshtastic", "a1b2c3d4")]
    # The mesh summary and the packet log are the same node of the same drive: one row.
    assert sum(1 for r in lora.rows if r["mac"] == "a1b2c3d4") == 1
    assert hill["lat"] == pytest.approx(LAT + 0.01)
    assert "Shares position" in hill["flags"] and "Low battery" in hill["flags"]
    assert "Position" in hill["kinds"] and hill["battery_text"].startswith("15%")
    assert by[("MeshCore", "00112233aabbccdd")]["role"] == "Repeater"
    assert by[("Meshtastic", "0badcafe")]["lat"] is not None    # where it was heard, as it sent no position
    assert by[("LoRaWAN", "260B1234")]["name"] == "The Things Network"
    hl = logbook.highlights(book)
    assert hl[0][0] == "bad"


def test_opening_one_part_of_a_drive_brings_the_rest(tmp_path):
    write_drive(tmp_path)
    air = tmp_path / "logs" / ("%s.aircraft.json.gz" % STEM)
    book = logbook.open_logs([air], root=tmp_path)
    assert len(book.section("wifi")) == 133 and len(book.section("aircraft")) == 4
    only = logbook.open_logs([air], root=tmp_path, with_companions=False)
    assert only.section("wifi") is None and len(only.section("aircraft")) == 4
    # Without a WiGLE log, alerts still come from the drive's time.
    assert any(r["label"] == "Ring camera" for r in only.section("alerted").rows)


def test_two_drives_merge(tmp_path):
    write_drive(tmp_path)
    second = write_drive(tmp_path, "quartermaster_20261129-000000", START + 86400)
    first = tmp_path / "logs" / ("%s.wigle.csv" % STEM)
    book = logbook.open_logs([first, second], root=tmp_path)
    air = book.section("aircraft")
    assert len(air) == 4                                   # the same planes, once each
    ual = next(r for r in air.rows if r["mac"] == "A1B2C3")
    assert "20261129" in ual["logs"] and "20261128" in ual["logs"]
    hill = next(r for r in book.section("lora").rows if r["mac"] == "a1b2c3d4")
    assert hill["count"] >= 12                             # packets of both drives


def test_broken_files_are_listed_not_fatal(tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    bad = logs / "quartermaster_20261128-000000.aircraft.json.gz"
    bad.write_bytes(b"not gzip")
    foreign = logs / "notes.wigle.csv"
    foreign.write_text("hello,world\n1,2\n")
    good = write_log(logs / "quartermaster_20261127-000000.wigle.csv")
    book = logbook.open_logs([bad, foreign, good], root=tmp_path)
    assert {p.name for p, _ in book.missing} == {bad.name, foreign.name}
    assert len(book.section("wifi")) == 133


def test_csv_export_has_every_field(tmp_path):
    log = write_drive(tmp_path)
    book = logbook.open_logs([log], root=tmp_path)
    s = book.section("aircraft")
    text = logbook.to_csv(s, s.rows)
    head = text.splitlines()[0]
    for title in ("Callsign", "ICAO", "Squawk means", "Latitude", "Registered"):
        assert title in head
    assert "Emergency" in text


def test_delete_logs_takes_the_summaries_and_spares_the_recording(tmp_path):
    write_drive(tmp_path)
    logs = tmp_path / "logs"
    air = logs / ("%s.aircraft.json.gz" % STEM)
    csv = logs / ("%s.aircraft.csv" % STEM)
    wigle = logs / ("%s.wigle.csv" % STEM)
    assert csv.exists()
    deleted, failed = logbook.delete_logs([air, wigle], active=wigle)
    assert not air.exists() and not csv.exists() and wigle.exists()
    assert failed and failed[0][0] == wigle
    # A LoRa packet log takes its capture of the same frames with it.
    packets, pcap = logs / ("%s.lora.jsonl" % STEM), logs / ("%s.lora.pcap" % STEM)
    packets.write_text('{"rec":"header"}\n')
    pcap.write_bytes(b"\xd4\xc3\xb2\xa1")
    deleted, failed = logbook.delete_logs([packets])
    assert not packets.exists() and not pcap.exists() and pcap in deleted and not failed


def _controller(tmp_path):
    from qmdesk.core import Controller
    return Controller(cfg=config.load(os.devnull), root=tmp_path / "data", demo=True)


def test_logs_page_opens_filters_and_deletes(app, tmp_path):
    from qmdesk import theme
    from qmdesk.logview import LogAnalyzer
    from qmdesk.window import MainWindow
    app.setStyleSheet(theme.STYLE)
    ctl = _controller(tmp_path)
    write_drive(ctl.root)
    w = MainWindow(ctl, splash=False)
    w.resize(960, 600)
    w.show()
    try:
        w.open_page("Logs")
        page = w.pages["Logs"]
        page.refresh()
        kinds = {f["kind"] for f in page._paths}
        assert kinds == {"Wi-Fi + BT", "Aircraft", "Mesh", "LoRa packets"}
        wigle_row = next(i for i, f in enumerate(page._paths) if f["kind"] == "Wi-Fi + BT")
        page.table.selectRow(wigle_row)
        page.open_logs()
        an = page.analyzer
        an.open(an.paths, wait=True)
        app.processEvents()
        assert page.stack.currentIndex() == 1
        assert not page.b_open.isVisible()                 # list buttons step aside in the analyzer
        assert an.buttons["aircraft"].count == 4

        an.open_section("wifi")
        app.processEvents()
        assert an.proxy.rowCount() == 133
        an.toggle_facet("security", "WEP")
        assert an.proxy.rowCount() == 20
        assert all(r["security"] == "WEP" for r in an.proxy.source_rows())
        assert len(an.map.rows) == 20
        an.search.setText("home1")
        an._apply_search()
        assert 0 < an.proxy.rowCount() < 20
        an.search.setText("no-such-network-anywhere")
        an._apply_search()
        assert an.body_stack.currentIndex() == 1 and an.b_none.isVisibleTo(an)
        an._clear_all()
        assert an.proxy.rowCount() == 133 and an.body_stack.currentIndex() == 0
        an.open_section("cell")                             # none in this log: says so, nothing to clear
        assert an.body_stack.currentIndex() == 1 and not an.b_none.isVisibleTo(an)
        an.open_section("wifi")
        # Never scrolls sideways: columns step aside on a small screen.
        assert an.table.horizontalScrollBar().maximum() == 0
        assert an.table.hidden_keys                       # 960 wide minus the side bar: not every column fits

        an.open_section("aircraft")
        an.table.selectRow(0)
        app.processEvents()
        assert an.details.row is not None and an.map.selection is an.details.row
        path = an.export()
        assert path.exists() and "Callsign" in path.read_text()

        # Portrait (a rotated screen): the list goes over the map, and still never scrolls sideways.
        from PySide6.QtCore import Qt
        tall = LogAnalyzer(root=ctl.root)
        tall.resize(560, 900)
        tall.show()
        tall.open(an.paths, wait=True)
        tall.open_section("wifi")
        app.processEvents()
        assert tall.portrait()
        assert tall.body.orientation() == Qt.Orientation.Vertical
        assert tall.table.horizontalScrollBar().maximum() == 0
        tall.resize(1000, 600)
        app.processEvents()
        assert not tall.portrait() and tall.body.orientation() == Qt.Orientation.Horizontal
        tall.close()

        old, generation = an.book, an._generation
        page.show_list()
        assert page.stack.currentIndex() == 0
        an._loaded(generation, old, None)    # a late reader must not bring the closed book back
        assert an.book is None and not an.model.rows and not an.map.rows and not an.map.trace
        assert an.details.section is None and an.map.selection is None
        air = next(f for f in page._paths if f["kind"] == "Aircraft")
        page.delete([air], confirm=False)
        assert not air["path"].exists()
        assert all(f["kind"] != "Aircraft" for f in page._paths)
    finally:
        w.close()
        ctl.close()
