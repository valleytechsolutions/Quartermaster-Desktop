"""The Kismet-style extras: network checks, sub-GHz sensors with the car-following alert, and the exports."""

import json
import os
import time
import xml.etree.ElementTree as ET

import pytest
from PySide6.QtWidgets import QApplication

from quartermaster import config, drive_watch

from qmdesk import enginefit, exports, sensors, wids
from qmdesk.core import Controller
from qmdesk.deskwatch import NEW_TYPES, DeskWatch

enginefit.apply()


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def net(bssid, ssid, security="WPA2", rssi=-60):
    return {"bssid": bssid, "ssid": ssid, "security": security, "rssi": rssi, "channel": 6, "frequency": 2437,
            "band": "2.4"}


def kinds(found):
    return [f.kind for f in found]


# Network checks

def test_security_drop_needs_two_sweeps_each_way():
    checks = wids.NetworkChecks()
    ap = "AA:BB:CC:00:11:22"
    assert checks.observe([net(ap, "Cafe", "WPA2")], 0) == []
    assert checks.observe([net(ap, "Cafe", "WPA2")], 10) == []
    assert checks.observe([net(ap, "Cafe", "OPEN")], 20) == []          # one odd scan never alerts
    found = checks.observe([net(ap, "Cafe", "OPEN")], 30)
    assert kinds(found) == ["cryptodrop"]
    assert "was WPA2 and is now OPEN" in found[0].evidence and found[0].address == ap


def test_security_drop_heard_by_turns_reads_as_a_copy():
    checks = wids.NetworkChecks()
    ap = "AA:BB:CC:00:11:23"
    found = []
    for i, security in enumerate(("WPA3", "WPA3", "OPEN", "WPA3", "OPEN")):
        found += checks.observe([net(ap, "Office", security)], i * 5)
    assert kinds(found) == ["cryptodrop"]
    assert "by turns" in found[0].evidence


def test_upgrades_and_normal_changes_do_not_alert():
    checks = wids.NetworkChecks()
    found = []
    for i, security in enumerate(("OPEN", "OPEN", "WPA2", "WPA2", "WPA2")):        # set a password: fine
        found += checks.observe([net("AA:BB:CC:00:00:01", "New", security)], i)
    for i, security in enumerate(("WPA3", "WPA3", "WPA2", "WPA2")):                 # WPA3 to WPA2: settings
        found += checks.observe([net("AA:BB:CC:00:00:02", "Home", security)], i)
    for i, security in enumerate(("WPA2", "WPA2", "OPEN", "OPEN")):                 # renamed as well: not a drop
        found += checks.observe([net("AA:BB:CC:00:00:03", "Old" if i < 2 else "Other", security)], i)
    assert found == []


def test_spoofed_network_from_an_address_that_is_not_yours():
    checks = wids.NetworkChecks(["HomeNet = 10:20:30:40:50:60", "not an entry", "Mesh = 70:80:90"])
    mine = [net("10:20:30:40:50:60", "HomeNet"), net("12:20:30:40:50:61", "HomeNet"),   # its guest radio
            net("70:80:90:01:02:03", "Mesh")]
    assert checks.observe(mine, 0) == [] and checks.observe(mine, 5) == []
    rogue = net("DE:AD:BE:EF:00:01", "HomeNet", "OPEN")
    assert checks.observe([rogue], 10) == []
    found = checks.observe([rogue], 20)
    assert kinds(found) == ["spoof"] and found[0].address == "DE:AD:BE:EF:00:01"
    assert wids.parse_my_network("HomeNet") is None
    assert wids.parse_my_network("A = 11:22") is None
    assert wids.parse_my_network("Name with = sign = 11:22:33:44:55:66")[0] == "Name with = sign"


def test_karma_access_point_answers_to_many_names():
    checks = wids.NetworkChecks()
    found = []
    for i, name in enumerate(("Starbucks", "attwifi", "Home-5G", "xfinitywifi", "eduroam")):
        found += checks.observe([net("02:13:37:00:00:01", name, "OPEN")], i * 20)
    assert "karma" in kinds(found)
    calm = wids.NetworkChecks()
    quiet = []
    for i in range(20):                      # one name, heard again and again
        quiet += calm.observe([net("AA:00:00:00:00:01", "Library", "OPEN")], i * 20)
    assert quiet == []


def test_malformed_names():
    assert wids.bad_name("Normal Cafe") == ""
    assert wids.bad_name("50% off") == ""
    assert wids.bad_name("100% secure") == "" and wids.bad_name("Free 50% public wifi") == ""
    assert wids.bad_name("Deals%s") == ""                           # one conversion can be a typo
    assert wids.bad_name("Cafe\x00\x00") == ""                      # padding, not an attack
    assert "control" in wids.bad_name("bad\x1b[2Jname")
    assert "format" in wids.bad_name("%n%n%n%n")
    assert "format" in wids.bad_name("x%s%x")
    assert "script" in wids.bad_name("<script>alert(1)</script>")
    assert "script" in wids.bad_name("$(reboot)")
    checks = wids.NetworkChecks()
    found = checks.observe([net("AA:BB:CC:DD:EE:01", "a\x07b")], 0)
    assert kinds(found) == ["badname"] and "\\x07" in found[0].name
    assert checks.observe([net("AA:BB:CC:DD:EE:01", "a\x07b")], 1) == []     # once per access point


def test_connected_network_from_iw():
    text = "Connected to 10:20:30:40:50:60 (on wlan0)\n\tSSID: HomeNet\n\tfreq: 5180\n"
    assert wids.parse_link(text) == ("HomeNet", "10:20:30:40:50:60")
    assert wids.parse_link("Not connected.") is None

    def runner(args, **_):
        class Done:
            stdout = "phy#0\n\tInterface wlan0\n\t\ttype managed\n" if args == ["iw", "dev"] else text
        return Done()
    assert wids.connected_networks(runner) == [("HomeNet", "10:20:30:40:50:60")]
    assert wids.my_network_entry("HomeNet", ["10:20:30:40:50:60"]) == "HomeNet = 10:20:30:40:50:60"


# Drive Alerts with the new kinds

class Fix:
    def snapshot(self):
        return {"valid": True, "latitude": 40.0, "longitude": -83.0}


class Quiet:
    failed = False

    def play(self, *a, **k):
        return True

    def available(self):
        return True


def make_watch(tmp_path, types=None, networks=()):
    cfg = config.load(os.devnull)
    cfg["drive_alert_types"] = list(types if types is not None else drive_watch.TYPES)
    # Each read of the watch's clock is a little later than the last. time.monotonic() steps every ~16 ms on
    # Windows, so sweeps a test sends back to back could share one time, and "first heard" ties are not a drop.
    ticks = [time.monotonic()]

    def monotonic():
        ticks[0] += 0.05
        return ticks[0]
    watch = DeskWatch(cfg, Fix(), tmp_path, my_networks=networks, player=Quiet(), threads=False, monotonic=monotonic)
    watch.start(time.time())
    return watch


def test_new_kinds_are_registered_and_kept_by_the_settings_file(tmp_path):
    for kind in NEW_TYPES:
        assert kind in drive_watch.TYPES and kind in drive_watch.LABELS and kind in drive_watch.INCIDENTS
        assert drive_watch.DEFAULT_TONES[kind] != "silent"
    path = tmp_path / "config.json"
    cfg = config.load(os.devnull)
    cfg["drive_alert_types"] = list(drive_watch.TYPES)
    config.save(cfg, path)
    assert set(NEW_TYPES) <= set(config.load(path)["drive_alert_types"])


def test_update_adds_the_new_kinds_and_keeps_your_choice():
    from qmdesk.settingspage import with_new_kinds
    cfg = config.load(os.devnull)
    cfg["drive_alert_types"] = ["flock", "mine"]
    cfg.update(with_new_kinds(cfg))
    assert set(cfg["drive_alert_types"]) == {"flock", "mine"} | set(NEW_TYPES)


def test_network_findings_alert_once_through_drive_alerts(tmp_path):
    watch = make_watch(tmp_path, networks=["HomeNet = 10:20:30:40:50:60"])
    for i in range(3):
        watch.offer_wifi([net("DE:AD:BE:EF:00:01", "HomeNet", "OPEN"), net("AA:BB:CC:00:11:22", "Cafe",
                                                                            "WPA2" if i < 2 else "OPEN")])
        watch.drain()
    watch.offer_wifi([net("AA:BB:CC:00:11:22", "Cafe", "OPEN")])
    watch.drain()
    shown = {a["category"]: a for a in watch.alert_list()}
    assert set(shown) == {"spoof", "cryptodrop"}
    assert shown["spoof"]["label"] == "Spoofed network"
    lines = [json.loads(line) for line in watch.log_path.read_text().splitlines()]
    assert sorted(r["category"] for r in lines) == ["cryptodrop", "spoof"]
    assert all(r["receiver"]["latitude"] == 40.0 for r in lines)
    watch.stop()


def test_networks_change_during_a_drive(tmp_path):
    watch = make_watch(tmp_path)
    watch.set_networks(["HomeNet = 10:20:30:40:50:60"])
    for _ in range(2):
        watch.offer_wifi([net("DE:AD:BE:EF:00:01", "HomeNet")])
    watch.drain()
    assert [a["category"] for a in watch.alert_list()] == ["spoof"]
    watch.stop()


def test_kinds_turned_off_are_logged_but_do_not_alert(tmp_path):
    watch = make_watch(tmp_path, types=["flock"])
    watch.offer_wifi([net("AA:BB:CC:DD:EE:01", "x%n%n")])
    watch.drain()
    assert watch.alert_list() == []
    record = json.loads(watch.log_path.read_text().splitlines()[0])
    assert record["category"] == "badname" and record["alert"] is False
    watch.stop()


# Sensors

def tpms(ident, model="Schrader", **extra):
    return dict({"model": model, "type": "TPMS", "id": ident, "pressure_kPa": 230, "rssi": -9.0}, **extra)


def fix_at(km_east):
    return {"valid": True, "latitude": 40.0, "longitude": -83.0 + km_east / 85.0}


def test_sensor_kinds_keys_and_readings():
    assert sensors.kind_of(tpms("1")) == sensors.TYRE
    assert sensors.kind_of({"model": "Acurite-Tower", "temperature_C": 20, "humidity": 50}) == sensors.WEATHER
    assert sensors.kind_of({"model": "ERT-SCM", "consumption_data": 5}) == sensors.METER
    assert sensors.kind_of({"model": "Honeywell-ActivLink", "event": "ring"}) == sensors.REMOTE
    assert sensors.kind_of({"model": "Generic-Doorbell"}) == sensors.REMOTE
    assert sensors.kind_of({"model": "Honeywell-Security", "state": "open"}) == sensors.SECURITY
    assert sensors.kind_of({"model": "Generic-Remote", "cmd": 3}) == sensors.REMOTE
    assert sensors.sensor_key({"model": "Acurite-Tower", "id": 7, "channel": "A"}) == "Acurite-Tower/7/A"
    assert sensors.sensor_key({"model": "No-Id"}) is None
    assert sensors.reading({"pressure_kPa": 231.4, "temperature_C": 21.0}) == "231 kPa, 21.0 °C"
    assert "battery low" in sensors.reading({"temperature_C": 1, "battery_ok": 0})


def test_sensor_plans_and_stick_choice():
    assert sensors.plan_for("auto", "US") == "315" and sensors.plan_for("auto", "DE") == "433"
    assert sensors.plan_for("auto", "AU") == "915" and sensors.plan_for("433", "US") == "433"
    stick = [{"usb_id": "0bda:2838"}]
    assert sensors.sdr_index([], "auto")[0] is None
    assert sensors.sdr_index(stick, "auto")[0] is None and "Aircraft" in sensors.sdr_index(stick, True)[1]
    assert sensors.sdr_index(stick, False) == (0, "")
    assert sensors.sdr_index(stick * 2, "auto") == (1, "")
    args = sensors.command(1, "315", "rtl_433")
    assert args[:3] == ["rtl_433", "-d", "1"] and "315M" in args and "-H" in args and "json" in args


def drive(hub, idents, minutes=14, step_s=30, km_per_min=0.6, start=0.0):
    """Your drive with these tyre sensors heard every step, a little apart from each other. start is minutes into
    the drive, so a drive can go on where the last call stopped."""
    out = []
    for i in range(int(minutes * 60 / step_s)):
        t = 1000.0 + start * 60 + i * step_s
        km = km_per_min * (start + i * step_s / 60.0)
        for j, ident in enumerate(idents):
            out.append(hub.feed(tpms(ident), fix_at(km), now=t + j * 0.5))
    return out


def test_a_car_that_follows_you_alerts_once_for_all_its_tyres():
    follows = []
    hub = sensors.SensorHub(on_follow=follows.append)
    drive(hub, ["a1", "a2", "a3", "a4"])
    assert len(follows) == 1
    follow = follows[0]
    assert len(follow["sensors"]) == 4 and follow["spread"] >= sensors.FOLLOW_SPAN_M
    assert "4 sensors of one car" in follow["evidence"]


def test_your_own_car_and_parked_sensors_never_alert():
    follows = []
    hub = sensors.SensorHub(mine=["Schrader/m1"], on_follow=follows.append)
    drive(hub, ["m1"])
    drive(hub, ["parked"], km_per_min=0.0)              # heard all the time, but never anywhere else
    drive(hub, ["short"], minutes=4)                    # a car that went by for a few minutes
    assert follows == []
    rows = {r["id"]: r for r in hub.rows()}
    assert rows["m1"]["mine"] and not rows["parked"]["mine"]


def test_a_car_heard_now_and_then_all_day_is_not_following():
    follows = []
    hub = sensors.SensorHub(on_follow=follows.append)
    for i, km in enumerate((0, 3, 6, 9, 12, 15)):            # heard once an hour, in a new place each time
        hub.feed(tpms("n1"), fix_at(km), now=1000.0 + i * 3600)
    assert follows == [] and not hub.rows()[0]["followed"]


def test_follower_is_offered_again_until_drive_alerts_takes_it():
    offered, wardriving = [], [False]

    def take(follow):
        offered.append(follow)
        return wardriving[0]
    hub = sensors.SensorHub(on_follow=take)
    drive(hub, ["c1"], minutes=12)
    early = len(offered)
    assert 1 <= early <= 5 and hub.rows()[0]["followed"]     # offered every 30 s at most, shown at once
    wardriving[0] = True
    drive(hub, ["c1"], minutes=1, start=12)
    assert len(offered) == early + 1 and "members" not in offered[-1]
    count = len(offered)
    drive(hub, ["c1"], minutes=10, start=13)
    assert len(offered) == count          # taken: never again


def test_sensor_log_lines_are_thinned_and_placed(tmp_path):
    hub = sensors.SensorHub(log_path=tmp_path / "s.jsonl")
    for i in range(10):
        hub.feed(tpms("x1"), fix_at(0), now=100.0 + i)
    hub.feed(tpms("x1", pressure_kPa=200), fix_at(0), now=111.0)       # a new reading is always logged
    hub.close()
    lines = [json.loads(line) for line in (tmp_path / "s.jsonl").read_text().splitlines()]
    assert len(lines) == 2 and lines[0]["latitude"] == 40.0 and lines[0]["kind"] == sensors.TYRE


def test_listener_reads_rtl_433_and_names_a_missing_program(tmp_path):
    hub = sensors.SensorHub()
    missing = sensors.Listener(hub, None, 0, "433", which=lambda name: None)
    assert not missing.start() and missing.error == sensors.INSTALL_HINT
    listener = sensors.Listener(hub, Fix(), 1, "315", launcher=sensors.demo_launcher(gap=0.01),
                                which=lambda name: name)
    assert listener.start()
    deadline = time.time() + 5
    while hub.messages < 30 and time.time() < deadline:
        time.sleep(0.02)
    listener.stop()
    assert hub.messages >= 30 and listener.state == "idle"
    found = hub.counts()
    assert found[sensors.TYRE] >= 4 and found[sensors.WEATHER] == 1 and found[sensors.METER] == 1


def test_follower_reaches_drive_alerts(tmp_path):
    watch = make_watch(tmp_path)
    hub = sensors.SensorHub(on_follow=watch.offer_follower)
    drive(hub, ["b1", "b2"])
    watch.drain()
    shown = watch.alert_list()
    assert [a["category"] for a in shown] == ["follower"]
    assert shown[0]["label"] == "Car following you?" and "Schrader" in shown[0]["name"]
    watch.stop()


def test_sensors_page_lists_and_marks_your_car(app, tmp_path):
    from qmdesk.sensorspage import SensorsPage
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    page = SensorsPage(ctl)
    assert ctl.start_sensors() == "" and ctl.sensors_running()
    deadline = time.time() + 8
    while ctl.sensor_hub.messages < 12 and time.time() < deadline:
        app.processEvents()
        time.sleep(0.05)
    page.refresh()
    assert page.table.rowCount() >= 4 and "Listening" in page.state.text()
    keys = ctl.sensor_hub.recent_tyres()[:4]
    ctl.set_my_sensors(keys)
    page.refresh()
    assert all(r["mine"] for r in ctl.sensor_hub.rows() if r["key"] in keys)
    ctl.stop_sensors()
    assert not ctl.sensors_running()
    assert list((tmp_path / "sensors").glob("sensors_*.jsonl"))
    ctl.close()


# Exports

def write_log(path):
    rows = ["WigleWifi-1.6,appRelease=Quartermaster Desktop test,model=x,release=x,device=x,display=x,board=x,"
            "brand=x,star=Sol,body=3,subBody=0",
            "MAC,SSID,AuthMode,FirstSeen,Channel,Frequency,RSSI,CurrentLatitude,CurrentLongitude,AltitudeMeters,"
            "AccuracyMeters,RCOIs,MfgrId,Type"]
    for i in range(30):
        when = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(1700000000 + i * 10))
        rows.append("AA:BB:CC:00:00:%02X,Net%d,[WPA2-PSK-CCMP][ESS],%s,6,2437,-%d,%.6f,%.6f,200,5,,,WIFI" % (
            i % 8, i % 8, when, 50 + i, 40.0 + i * 0.0002, -83.0 + i * 0.0002))
    rows.append("AA:BB:CC:00:00:99,\"bad\x07name<&>\",[ESS],%s,1,2412,-70,40.001,-83.001,200,5,,,WIFI" % (
        time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(1700000300))))
    rows.append("11:22:33:44:55:66,Buds,Misc [LE],%s,0,,-80,40.002,-83.002,200,5,,76,BLE" % (
        time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(1700000100))))
    path.write_text("\n".join(rows) + "\n")
    return path


def test_exports_are_valid_kml_gpx_and_geojson(tmp_path):
    log = write_log(tmp_path / "WigleWifi_20231114.csv")
    done = exports.export([log], "kml", tmp_path / "out.kml")
    assert done["wifi"] == 9 and done["bluetooth"] == 1 and done["route"] >= 2
    root = ET.parse(tmp_path / "out.kml").getroot()
    ns = {"k": "http://www.opengis.net/kml/2.2"}
    names = [e.text for e in root.iterfind(".//k:Placemark/k:name", ns)]
    assert "Net3" in names and "Buds" in names and any(n.startswith("bad\\x07name<&>") for n in names)
    assert root.find(".//k:LineString", ns) is not None
    exports.export([log], "gpx", tmp_path / "out.gpx")
    gpx = ET.parse(tmp_path / "out.gpx").getroot()
    points = gpx.findall(".//{http://www.topografix.com/GPX/1/1}trkpt")
    assert len(points) >= 2 and points[0].find("{http://www.topografix.com/GPX/1/1}time") is not None
    exports.export([log], "geojson", tmp_path / "out.geojson")
    data = json.loads((tmp_path / "out.geojson").read_text())
    layers = [f["properties"]["layer"] for f in data["features"]]
    assert layers.count("wifi") == 9 and layers.count("bluetooth") == 1 and layers[0] == "route"
    assert exports.default_name([log], "gpx") == "WigleWifi_20231114.gpx"
    assert exports.with_suffix("/x/drive.kml", "gpx") == "/x/drive.gpx"
    assert exports.with_suffix("/x/drive", "geojson") == "/x/drive.geojson"
    described = exports._describe({"channel": 0, "best_rssi": None, "alerted": False, "wps": False})
    assert "Channel</b>: 0" in described and "Alerted</b>: no" in described and "Wps" not in described
    with pytest.raises(ValueError):
        exports.export([log], "pcap", tmp_path / "x")


def test_export_from_the_command_line(tmp_path, capsys):
    from qmdesk.__main__ import main
    log = write_log(tmp_path / "drive.csv")
    assert main(["--export", str(log), "--format", "geojson"]) == 0
    assert (tmp_path / "drive.geojson").is_file() and "Wrote" in capsys.readouterr().out
    assert main(["--export", str(tmp_path / "missing.csv")]) == 2


def test_column_fitter_cancels_pending_fit_when_table_is_deleted(app, monkeypatch):
    from PySide6.QtCore import QCoreApplication, QEvent, QTimer
    from qmdesk.pages import ColumnFitter, fit_columns, table

    called, destroyed, drained = [], [], []
    monkeypatch.setattr(ColumnFitter, "fit", staticmethod(lambda: called.append(True)))
    widget = table(["Kind", "Reading"])
    fit_columns(widget, (0, 1))
    widget.destroyed.connect(lambda: destroyed.append(True))
    widget.setRowCount(1)

    widget.deleteLater()
    QCoreApplication.sendPostedEvents(widget, QEvent.Type.DeferredDelete)
    QTimer.singleShot(0, lambda: drained.append(True))
    app.processEvents()

    assert destroyed and drained
    assert not called


def test_column_fitter_keeps_hidden_headers_measured(app):
    """Qt gives a hidden column's header no width: the fitter must remember it, or hidden columns look as if they
    fit, come back, and squeeze the stretching column."""
    from qmdesk.pages import cell, fit_columns, table
    t = table(["Kind", "Reading", "A long header here", "Another long header"], stretch=1)
    t.setRowCount(1)
    for col, value in enumerate(("Tyre sensor", "33.5 psi, 77.0 °F", "x", "y")):
        t.setItem(0, col, cell(value))
    t.resize(1600, 200)
    t.show()
    app.processEvents()
    header = t.horizontalHeader()
    cells = [t.sizeHintForColumn(c) for c in range(t.columnCount())]
    heads = [header.sectionSizeHint(c) for c in range(t.columnCount())]
    # Leave space for either short cell, but neither long header. Font and style widths vary by platform.
    spare = max(cells[2:]) + 2
    assert spare < min(heads[2:])
    room = max(cells[0], heads[0]) + max(cells[1], heads[1]) + spare
    fitter = fit_columns(t, (0, 1, 2, 3))
    fitter.fit()
    t.resize(room + t.width() - t.viewport().width(), 200)
    app.processEvents()
    for _ in range(3):
        fitter.fit()
        assert [c for c in range(t.columnCount()) if not t.isColumnHidden(c)] == [0, 1]
    used = sum(t.horizontalHeader().sectionSize(c) for c in range(4) if not t.isColumnHidden(c))
    assert used <= t.viewport().width() + 1
    t.close()
    app.processEvents()
