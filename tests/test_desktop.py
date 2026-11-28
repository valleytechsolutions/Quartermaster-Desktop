"""The desktop app drives the real Quartermaster engine through a made-up drive."""

import os
import time

import pytest
from PySide6.QtWidgets import QApplication

from quartermaster import config, wigle

from qmdesk import enginefit
from qmdesk.core import Controller, DemoGps, distance_m
from qmdesk.tilemap import latlon, world_px


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def run(app, seconds, window=None):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.02)
        if window is not None:
            window.ctl.tick()


def test_projection_round_trip():
    for zoom in (3, 12, 18):
        x, y = world_px(39.96, -82.99, zoom)
        lat, lon = latlon(x, y, zoom)
        assert abs(lat - 39.96) < 1e-6 and abs(lon + 82.99) < 1e-6


def test_demo_gps_moves_along_its_streets():
    now = [0.0]
    gps = DemoGps(clock=lambda: now[0])
    first = gps.snapshot()
    now[0] = 30.0
    later = gps.snapshot()
    assert first["valid"] and later["valid"]
    assert 200 < distance_m((first["latitude"], first["longitude"]), (later["latitude"], later["longitude"])) < 400


def test_log_header_names_the_desktop_app():
    enginefit.apply()
    header = wigle.pre_header("Parrot 6.2", display_profile="desktop")
    assert header[0] == "WigleWifi-1.6"
    assert header[1].startswith("appRelease=Quartermaster Desktop ")
    assert wigle.pre_header(display_profile="cardputer")[2] == "model=CardputerZero"


def test_wardrive_logs_a_wigle_file_and_builds_the_map(app, tmp_path):
    from qmdesk.window import MainWindow
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    ctl.gps.speed = 40.0
    window = MainWindow(ctl, splash=False)
    window.resize(1280, 800)
    window.show()
    window.pages["Wardrive"].toggle()
    assert ctl.wardriving
    run(app, 8, window)
    window.refresh()
    status = ctl.status()
    assert status["wifi"] > 50 and status["ble"] > 0
    assert len(ctl.route) >= 3 and ctl.heat
    assert window.pages["Wardrive"].model.rowCount() > 0
    for name in ("Recon", "Aircraft", "Logs", "Uploads", "Hardware", "Nodes", "Settings", "About"):
        window.open_page(name)
        window.refresh()
    window.pages["Wardrive"].toggle()
    assert not ctl.wardriving
    logs = list((tmp_path / "logs").glob(wigle.LOG_GLOB))
    assert len(logs) == 1
    lines = logs[0].read_text().splitlines()
    assert lines[0].startswith("WigleWifi-1.6,appRelease=Quartermaster Desktop")
    assert lines[1].startswith("MAC,SSID,AuthMode")
    assert len(lines) > 50
    ctl.close()


def test_settings_follow_the_engine_list_and_lock_while_driving(app, tmp_path):
    from qmdesk.settingspage import LOCKED_WHILE_SCANNING, SettingsPage
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    page = SettingsPage(ctl)
    page.refresh()
    shown = set(page.combos) | set(page.values)
    every = {key for _, entries in config.SECTIONS for key, _, _, _ in entries}
    assert shown == every - {"lora", "gps_power"}
    combo = page.combos["drive_alert_volume"]
    combo.setCurrentIndex(combo.values.index("high"))
    assert ctl.cfg["drive_alert_volume"] == "high"
    hub = page.combos["hub_power"]
    hub.setCurrentIndex(1)
    assert ctl.cfg["hub_power"] is True
    ctl.start_wardrive()
    page.refresh()
    assert "wifi_bands" in LOCKED_WHILE_SCANNING and not page.combos["wifi_bands"].isEnabled()
    ctl.close()


def test_recon_finds_flagged_devices(app, tmp_path):
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    ctl.start_recon()
    run(app, 6)
    summary = ctl.recon.summary()
    assert summary["wifi"] > 0
    ctl.close()


def test_locator_finds_a_device_off_the_street():
    import math
    import random
    from qmdesk.locate import Locator, bearing_distance, to_latlon
    rnd = random.Random(1)
    lat0, lon0 = 39.96, -82.99
    device = to_latlon(40, 30, lat0, lon0)
    path = [(x, 0) for x in range(-150, 151, 10)] + [(150, y) for y in range(10, 151, 10)]
    locator, when = Locator(), 0
    for x, y in path:
        d = math.hypot(x - 40, y - 30)
        rssi = -38 - 28 * math.log10(max(d, 1)) + rnd.gauss(0, 3)
        lat, lon = to_latlon(x, y, lat0, lon0)
        locator.add("ap", "WIFI", lat, lon, rssi, when)
        when += 5
    spot = locator.locate("ap")
    assert spot["fixed"]
    assert bearing_distance(device, (spot["lat"], spot["lon"]))[1] < 30


def test_locator_gives_distance_only_when_standing_still():
    from qmdesk.locate import Locator
    locator = Locator()
    for t in range(10):
        locator.add("ap", "WIFI", 39.96, -82.99, -60, t * 5)
    assert locator.locate("ap")["fixed"] is False


def test_foxhunt_follows_a_device_from_the_radar(app, tmp_path):
    from qmdesk.window import MainWindow
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    ctl.gps.speed = 30.0
    window = MainWindow(ctl, splash=False)
    window.show()
    window.open_page("Recon")
    window.pages["Recon"].toggle()
    run(app, 6, window)
    window.refresh()
    items = window.pages["Recon"].radar.items
    assert items
    window._hunt_from_radar(items[0])
    run(app, 3, window)
    window.refresh()
    page = window.pages["Foxhunt"]
    assert page.target["key"] == items[0]["key"]
    assert page.signal.text().endswith("dBm")
    page.stop_hunt()
    ctl.close()


def test_aircraft_page_maps_planes(app, tmp_path):
    from qmdesk.window import MainWindow
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    window = MainWindow(ctl, splash=False)
    window.show()
    window.open_page("Aircraft")
    page = window.pages["Aircraft"]
    page.toggle()
    run(app, 2)
    window.refresh()
    assert len(page.map.planes) == 6 and page.table.rowCount() == 6
    page.toggle()
    assert ctl.sky is None
    ctl.close()


def test_maximum_coverage_profile(app, tmp_path):
    from qmdesk.settingspage import MAXIMUM
    from qmdesk.window import MainWindow
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    window = MainWindow(ctl, splash=False)
    window.pages["Settings"]._profile(MAXIMUM)
    assert ctl.cfg["deep_scan"] is True and ctl.cfg["wifi_pause"] == 0.0 and ctl.cfg["min_rssi"] == -100
    ctl.close()


def test_plan_a_drive(app, tmp_path):
    from qmdesk.plans import covered, export_gpx, load_plan, save_plan
    from qmdesk.window import MainWindow
    plan = [(40.0, -105.0), (40.0, -104.99), (40.005, -104.99)]
    path = save_plan(tmp_path, "Main St / loop", plan)
    assert path.name == "Main St  loop.geojson" and load_plan(path) == plan
    export_gpx(tmp_path / "p.gpx", "a<b", plan)
    assert "a&lt;b" in (tmp_path / "p.gpx").read_text()
    # Driving the first leg only covers a little over half of the plan.
    route = [(40.0, -105.0 + i * 0.0001) for i in range(101)]
    share = covered(plan, route)
    assert 0.5 < share < 0.7 and covered(plan, []) == 0.0
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    window = MainWindow(ctl, splash=False)
    window.show()
    window.open_page("Plan")
    page = window.pages["Plan"]
    for lat, lon in plan:
        page._add(lat, lon)
    page.name.setText("Test drive")
    page._save()
    page._use()
    assert ctl.prefs["plan"].endswith("Test drive.geojson") and ctl.prefs["show_plan"] is True
    window.open_page("Wardrive")
    assert window.pages["Wardrive"]._plan_points() == plan
    ctl.close()


def test_tile_numbers_round_trip():
    from qmdesk.offline import tileid_to_zxy, zxy_to_tileid
    assert zxy_to_tileid(0, 0, 0) == 0 and zxy_to_tileid(1, 0, 0) == 1 and zxy_to_tileid(2, 0, 0) == 5
    for z, x, y in ((1, 1, 0), (5, 17, 9), (14, 3410, 6200), (15, 9000, 12000)):
        assert tileid_to_zxy(zxy_to_tileid(z, x, y)) == (z, x, y)


def test_offline_region_download_and_drawing(app, tmp_path):
    from PySide6.QtGui import QColor
    from mapfixture import RangeServer, make_town
    from qmdesk import tilemap, vector
    from qmdesk.offline import Download, Library, area_around, tile_range
    from qmdesk.tilemap import TileMap
    build = tmp_path / "build.pmtiles"
    make_town(build, area_around(40.0, -105.0, 8), maxzoom=14)
    server = RangeServer(build)
    try:
        job = Download("Testville", area_around(40.0, -105.0, 2), maxzoom=14, folder=tmp_path / "maps",
                       source=server.url).start()
        job.wait(60)
    finally:
        server.close()
    st = job.state
    assert st["error"] is None and st["finished"], st
    want = sum((x1 - x0 + 1) * (y1 - y0 + 1) for x0, y0, x1, y1 in
               (tile_range(area_around(40.0, -105.0, 2), z) for z in range(10, 15)))
    assert st["done"] >= want and server.requests < st["done"] / 4  # close tiles come in one request
    library = Library(tmp_path / "maps")
    files = library.scan(force=True)
    assert [f.path.name for f in files] == ["Testville.mbtiles"] and files[0].vector and files[0].maxzoom == 14
    x0, y0, _, _ = tile_range(area_around(40.0, -105.0, 1), 14)
    layers = vector.decode(files[0].tile(14, x0, y0))
    assert {"roads", "water", "landuse", "buildings", "places"} <= set(layers)
    assert files[0].covers(17, x0 * 8, y0 * 8) and not files[0].covers(14, 0, 0)
    image = vector.render(layers, 16, 0, 0, 1)
    colors = {image.pixelColor(px, py).name() for px in range(0, 256, 4) for py in range(0, 256, 4)}
    assert vector.STYLE["water"] in colors and vector.STYLE["green"] in colors
    # The map draws from the file, also deeper than the file goes, and never asks the network for it.
    renderer = tilemap.renderer()
    renderer.library = library
    renderer.clear()
    tilemap.set_source("offline")
    try:
        m = TileMap()
        m.resize(600, 400)
        m.center, m.zoom = (40.0, -105.0), 17
        m.show()
        end = time.time() + 10
        while time.time() < end:
            app.processEvents()
            m.repaint()
            if m._vector_shown and not renderer._queue:
                break
            time.sleep(0.05)
        assert m._vector_shown and not m._pending
        shot = m.grab().toImage()
        assert shot.pixelColor(300, 200) != QColor("#10141c")
    finally:
        tilemap.set_source("auto")
        renderer.library = Library()
        renderer.clear()


def test_settings_downloads_a_region(app, tmp_path, monkeypatch):
    from mapfixture import make_town
    from qmdesk import tilemap
    from qmdesk.offline import Library, area_around
    from qmdesk.window import MainWindow
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    window = MainWindow(ctl, splash=False)
    run(app, 1.5, window)
    fix = ctl.gps_fix()
    make_town(tmp_path / "build.pmtiles", area_around(fix["latitude"], fix["longitude"], 12), maxzoom=13)
    monkeypatch.setenv("QMDESK_PMTILES", str(tmp_path / "build.pmtiles"))
    renderer = tilemap.renderer()
    renderer.library = Library(tmp_path / "maps")
    try:
        card = window.pages["Settings"].maps
        card.name.setText("Home")
        card._download()
        end = time.time() + 30
        while card.job is not None and time.time() < end:
            run(app, 0.2)
            card.refresh()
        assert (tmp_path / "maps" / "Home.mbtiles").exists() and "Saved Home.mbtiles" in card.status.text()
        assert card.files.count() == 1 and "Home" in card.files.item(0).text()
        card.source.setCurrentIndex(1)
        assert tilemap.SOURCE["mode"] == "offline" and ctl.prefs["map_source"] == "offline"
        card.files.setCurrentRow(0)
        card._delete()
        assert not (tmp_path / "maps" / "Home.mbtiles").exists()
    finally:
        tilemap.set_source("auto")
        renderer.library = Library()
        ctl.close()


def test_hardware_watch_reports_what_comes_and_goes():
    from qmdesk.devices import HardwareWatch
    found = {"adapters": [{"interface": "wlan1", "label": "ALFA"}], "bluetooth": [], "gps_ports": [],
             "serial_ports": [], "sdr": [], "decoder": "",
             "stalled": [{"usb_id": "0bda:8812", "label": "RTL8812AU", "port": "1-4", "plugged": "7"}],
             "explain": lambda item: dict(item, why="firmware", package="firmware-realtek")}
    watch = HardwareWatch(reader=lambda: {k: (list(v) if isinstance(v, list) else v) for k, v in found.items()})
    watch.refresh()
    assert watch.take_changes() == []
    assert watch.stalled == []          # a driver gets a few seconds before it is called stuck
    watch._since = {k: v - 60 for k, v in watch._since.items()}
    found["sdr"] = [{"usb_id": "0bda:2838", "label": "RTL-SDR"}]
    found["adapters"] = []
    watch.refresh()
    assert ("added", "SDR RTL-SDR") in watch.take_changes()
    assert watch.stalled[0]["package"] == "firmware-realtek"
    assert watch.take_changes() == []


def test_hardware_watch_changes_are_listed_once():
    from qmdesk.devices import HardwareWatch
    found = {"adapters": [], "sdr": []}
    watch = HardwareWatch(reader=lambda: dict(found, adapters=list(found["adapters"]), sdr=list(found["sdr"])))
    watch.refresh()
    found["sdr"] = [{"label": "RTL-SDR Blog V4"}]
    watch.refresh()
    assert watch.take_changes() == [("added", "SDR RTL-SDR Blog V4")]
    found["sdr"] = []
    watch.refresh()
    assert watch.take_changes() == [("removed", "SDR RTL-SDR Blog V4")]


def test_nodes_page_names_pairs_and_flashes(app, tmp_path):
    from qmdesk.window import MainWindow
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    w = MainWindow(ctl, splash=False)
    page = w.pages["Nodes"]
    page.confirm = lambda *a: True
    w.open_page("Nodes")
    ctl.hw.refresh()
    w.refresh()
    assert len(ctl.nodes.known()) == 3 and len(ctl.nodes.found()) == 1
    # Pairing a wireless node through the hub.
    page._pair()
    run(app, 0.3, w)
    w.refresh()
    assert ctl.nodes.joining()
    page._admit(0)
    assert any(n["id"] == "c3e5b00d05" for n in ctl.nodes.known())
    # Flashing the board on old firmware brings it up to date.
    targets = ctl.flash_targets()
    old = next(t for t in targets if t["node"] == "c5d4c00d04")
    job = ctl.flash(old, old["mode"])
    job.wait(10)
    assert job.state == "done", job.error
    assert ctl.nodes.node("c5d4c00d04")["updating"] is False
    # Flashing is refused while a wardrive runs, because it restarts the board.
    ctl.start_wardrive()
    assert isinstance(ctl.flash(old, "update"), str)
    ctl.stop_wardrive()
    ctl.close()


def test_new_install_watches_for_everything():
    from quartermaster import drive_watch, recon
    from qmdesk.settingspage import EVERYTHING, watching_everything
    cfg = dict(config.DEFAULTS)
    cfg.update(EVERYTHING)
    assert watching_everything(cfg)
    for kind in ("flock", "axon", "hacker", "airtag", "skimmer", "drone"):
        assert kind in cfg["recon_categories"] and kind in recon.CATEGORIES
    for kind in ("deauth", "eviltwin"):
        assert kind in cfg["drive_alert_types"] and kind in drive_watch.TYPES


def drive_past(path, seed, trials=60):
    """Devices at random spots in a block; readings as a car hears them, noisy and down to -95 dBm."""
    import math
    import random
    from qmdesk.locate import Locator, to_latlon
    rnd = random.Random(seed)
    lat0, lon0 = 39.96, -82.99
    for _ in range(trials):
        dx, dy = rnd.uniform(-80, 80), rnd.uniform(25, 90)
        power = rnd.uniform(-45, -32)
        locator = Locator()
        for i, (x, y) in enumerate(path):
            rssi = power - 27 * math.log10(max(math.hypot(x - dx, y - dy), 1)) + rnd.gauss(0, 4)
            if rssi >= -95:
                locator.add("d", "WIFI", *to_latlon(x, y, lat0, lon0), rssi, i * 2)
        yield to_latlon(dx, dy, lat0, lon0), locator.locate("d")


def test_locator_circle_holds_the_device():
    """Around a block: a place shown as found must hold the device in its circle, and be close."""
    from qmdesk.locate import bearing_distance
    path = [(x, 0) for x in range(-200, 201, 8)] + [(200, y) for y in range(8, 121, 8)] + \
        [(x, 120) for x in range(192, -201, -8)]
    fixed = inside = far = 0
    for device, spot in drive_past(path, 7):
        if spot and spot["fixed"]:
            miss = bearing_distance(device, (spot["lat"], spot["lon"]))[1]
            fixed += 1
            inside += miss <= spot["radius"]
            far += miss > 30
    assert fixed >= 12
    assert inside / fixed >= 0.85
    assert far == 0


def test_locator_straight_pass_gives_both_sides():
    """Past in a straight line, the device could be either side: both places are offered, never one claimed."""
    from qmdesk.locate import bearing_distance
    path = [(x, 0) for x in range(-200, 201, 8)]
    sides = held = 0
    for device, spot in drive_past(path, 7):
        assert not (spot and spot["fixed"])
        if spot and spot.get("sides"):
            sides += 1
            held += any(bearing_distance(device, (s["lat"], s["lon"]))[1] <= s["radius"] for s in spot["sides"])
    assert sides >= 15
    assert held / sides >= 0.85


def test_locator_keeps_to_its_time_budget():
    import random
    from qmdesk.locate import Locator, SOLVE_BUDGET_S, to_latlon
    clock = [0.0]
    locator = Locator(clock=lambda: clock[0])
    rnd = random.Random(3)
    for key in range(200):
        for i in range(30):
            locator.add(key, "WIFI", *to_latlon(rnd.uniform(-150, 150), rnd.uniform(-60, 60), 39.96, -82.99),
                        rnd.uniform(-90, -50), i)
    import time as _time
    start = _time.perf_counter()
    solved = sum(locator.locate(key) is not None for key in range(200))
    spent = _time.perf_counter() - start
    assert 0 < solved < 200
    assert spent < SOLVE_BUDGET_S + 0.2
    assert locator.locate(199, urgent=True) is not None   # the hunted device never waits


def test_recon_list_bar_follows_the_signal(app):
    from qmdesk.reconpage import SignalList, closeness
    assert closeness(-100) == 0 and closeness(-30) == 1 and closeness(-20) == 1
    assert closeness(-50) > closeness(-70) > closeness(-90)
    bars = SignalList()
    bars.set_level("a", closeness(-45))
    for _ in range(60):
        bars._glide()
    assert abs(bars.level("a") - closeness(-45)) < 0.01
    bars.set_level("a", closeness(-85))
    bars._glide()
    assert closeness(-85) < bars.level("a") < closeness(-45)     # glides down, does not jump
    bars.forget(set())
    assert bars.level("a") == 0.0


def test_radar_marks_each_device_honestly(app, tmp_path):
    from qmdesk.reconpage import radar_items
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    ctl.start_recon()
    run(app, 8)
    ctl.tick()
    items = radar_items(ctl, ctl.recon.device_list(show_all=True))
    assert items
    for item in items:
        assert item["kind"] in ("fixed", "sides", "ring")
        assert item["distance"] > 0
        if item["kind"] == "fixed":
            assert item["bearing"] is not None and item["radius"]
        if item["kind"] == "sides":
            assert len(item["sides"]) == 2
    ctl.close()
