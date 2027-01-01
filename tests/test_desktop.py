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
    for name in ("Recon", "Aircraft", "Logs", "Hardware", "Nodes", "Settings", "About"):
        window.open_page(name)
        window.refresh()
    window.pages["Wardrive"].toggle()
    assert not ctl.wardriving
    logs = list((tmp_path / "logs").glob(wigle.LOG_GLOB))
    assert len(logs) == 1
    lines = logs[0].read_text(encoding="utf-8").splitlines()
    assert lines[0].startswith("WigleWifi-1.6,appRelease=Quartermaster Desktop")
    assert lines[1].startswith("MAC,SSID,AuthMode")
    assert len(lines) > 50
    ctl.close()


def test_settings_follow_the_engine_list_and_lock_while_driving(app, tmp_path):
    from qmdesk import WINDOWS
    from qmdesk.settingspage import LOCKED_WHILE_SCANNING, SettingsPage
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    page = SettingsPage(ctl)
    page.refresh()
    shown = set(page.combos) | set(page.values)
    every = {key for _, entries in config.SECTIONS for key, _, _, _ in entries}
    hidden = {"lora", "gps_power"}
    if WINDOWS:
        hidden.update({"wifi_adapters", "power_guard"})
        hidden.update(key for name, entries in config.SECTIONS if name == "DEEP SCAN" for key, _, _, _ in entries)
    assert shown == every - hidden
    assert page.combos["adaptive_wardriving"].isEnabled() is not WINDOWS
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
    run(app, 0.2)
    assert ctl.sky is not None          # an RTL-SDR stick is plugged in (the demo has two): it listens by itself
    run(app, 2)
    window.refresh()
    assert len(page.map.planes) == 8 and page.list.count() == 8     # one of them military
    page.toggle()
    assert ctl.sky is None
    ctl.close()


def test_maximum_coverage_profile(app, tmp_path):
    from qmdesk import WINDOWS
    from qmdesk.settingspage import MAXIMUM
    from qmdesk.window import MainWindow
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    window = MainWindow(ctl, splash=False)
    window.pages["Settings"]._profile(MAXIMUM)
    assert ctl.cfg["deep_scan"] is not WINDOWS and ctl.cfg["wifi_pause"] == 0.0 and ctl.cfg["min_rssi"] == -100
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
    from qmdesk.offline import Library
    from qmdesk.roads import RoadNetwork
    page.planner.net = RoadNetwork(Library(tmp_path / "no-maps"), online=None)
    page.set_mode("stops")
    for lat, lon in plan:
        page._tap(lat, lon)
    end = time.time() + 10
    while (page.pending or page._soon.isActive()) and time.time() < end:
        app.processEvents()
        time.sleep(0.02)
    # From where you are, then straight between the destinations: there is no street map here.
    fix = ctl.gps_fix()
    assert page.points[1:] == plan and distance_m(page.points[0], (fix["latitude"], fix["longitude"])) < 50
    page.name.setText("Test drive")
    page._save()
    page._use()
    assert ctl.prefs["plan"].endswith("Test drive.geojson") and ctl.prefs["show_plan"] is True
    window.open_page("Wardrive")
    assert window.pages["Wardrive"]._plan_points()[1:] == plan
    ctl.close()


def test_tile_numbers_round_trip():
    from qmdesk.offline import tileid_to_zxy, zxy_to_tileid
    assert zxy_to_tileid(0, 0, 0) == 0 and zxy_to_tileid(1, 0, 0) == 1 and zxy_to_tileid(2, 0, 0) == 5
    for z, x, y in ((1, 1, 0), (5, 17, 9), (14, 3410, 6200), (15, 9000, 12000)):
        assert tileid_to_zxy(zxy_to_tileid(z, x, y)) == (z, x, y)


@pytest.mark.parametrize("hold_center", [False, True])
def test_offline_region_download_and_drawing(app, tmp_path, monkeypatch, hold_center):
    import threading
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
    release_center = threading.Event()
    m = None
    try:
        m = TileMap()
        m.resize(600, 400)
        m.center, m.zoom = (40.0, -105.0), 17
        started_center = threading.Event()
        cx, cy = world_px(*m.center, m.zoom)
        center_key = (m.zoom, int(cx // 256), int(cy // 256), m._scale())
        if hold_center:
            draw = renderer._draw

            def controlled_draw(file, generation, *key):
                if key == center_key:
                    started_center.set()
                    if not release_center.wait(10):
                        raise TimeoutError("test did not release the center tile")
                return draw(file, generation, *key)

            monkeypatch.setattr(renderer, "_draw", controlled_draw)
        m.show()

        def wait_for(predicate):
            end = time.monotonic() + 10
            while time.monotonic() < end:
                app.processEvents()
                m.repaint()
                if predicate():
                    return True
                time.sleep(0.01)
            return False

        if hold_center:
            # Workers remove a job from _queue before drawing it. Other tiles
            # can already be visible while the center is still in flight.
            assert wait_for(lambda: started_center.is_set() and m._vector_shown and not renderer._queue)
            assert center_key in renderer._queued and renderer.cached(center_key) is None
            assert m.grab().toImage().pixelColor(300, 200) == QColor("#10141c")
            release_center.set()
        # _queued includes waiting AND actively drawn jobs; an empty work list
        # alone does not mean that every visible tile has reached the cache.
        assert wait_for(lambda: m._vector_shown and not renderer._queued)
        assert m._vector_shown and not m._pending
        shot = m.grab().toImage()
        assert shot.pixelColor(300, 200) != QColor("#10141c")
    finally:
        release_center.set()
        if m is not None:
            m.close()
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


def test_hardware_reads_rtl_sdr_sticks_on_windows_too(monkeypatch):
    from qmdesk import devices
    stick = {"usb_id": "0bda:2838", "label": "NESDR Nano 2", "ready": True}
    for name in ("wifi_adapters", "bluetooth_adapters", "adsbee_receivers", "stalled_usb_adapters"):
        monkeypatch.setattr(devices.hardware, name, lambda: [])
    monkeypatch.setattr(devices.hardware, "gps_candidates", lambda **kw: [])
    monkeypatch.setattr(devices, "serial_ports", lambda: [])
    monkeypatch.setattr(devices.hardware, "rtl_sdr_dongles", lambda: [stick])
    monkeypatch.setattr(devices.adsb, "find_decoder", lambda: "readsb")
    for windows, decoder in ((True, ""), (False, "readsb")):
        monkeypatch.setattr(devices, "WINDOWS", windows)
        found = devices.read_hardware()
        assert found["sdr"] == [stick] and found["decoder"] == decoder


def test_aircraft_radio_words_name_the_stick_and_what_it_still_needs():
    from qmdesk.hwpages import aircraft_radio_words
    good = {"label": "NESDR Nano 2", "ready": True, "driver": "WinUSB", "problem": 0}
    bare = {"label": "RTL2838", "ready": False, "driver": "", "problem": 28}
    assert "No RTL-SDR stick" in aircraft_radio_words([], "", True)
    assert aircraft_radio_words([good], "", True) == "NESDR Nano 2 plugged in. Use it on the RTL-SDR page."
    said = aircraft_radio_words([good, bare], "", True)
    assert said.startswith("RTL2838: ") and "Zadig" in said
    assert "heard with readsb" in aircraft_radio_words([good], "readsb", False)
    assert "no ADS-B decoder" in aircraft_radio_words([good], "", False)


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
    # Flashing: pick the board, then which ESP32 it is, then flash. The Stamp-C5 is known, so step 2 fills itself.
    w.refresh()
    row = next(i for i, t in enumerate(page._targets) if t["node"] == "c5d4c00d04")
    page.targets.selectRow(row)
    assert page._board() is not None and page._board()[1] == "esp32c5"
    page._flash_selected()
    ctl.flash_job.wait(10)
    assert ctl.flash_job.state == "done", ctl.flash_job.error
    assert ctl.nodes.node("c5d4c00d04")["updating"] is False
    # A board picked as the wrong chip is stopped before anything is written.
    old = page._targets[row]
    job = ctl.flash(old, "update", chip="esp32s3")
    job.wait(10)
    assert job.state == "failed" and "ESP32-C5" in job.error and "ESP32-S3" in job.error
    # A new board needs its kind picked before Flash does anything.
    page.board.setCurrentIndex(0)
    assert not page.b_flash.isEnabled()
    # Flashing is refused while a wardrive runs, because it restarts the board.
    ctl.start_wardrive()
    assert isinstance(ctl.flash(old, "update"), str)
    ctl.stop_wardrive()
    ctl.close()


def test_the_hub_shows_its_radio_address_and_other_firmware_says_what_it_reports(app, tmp_path):
    from qmdesk import hwpages
    from qmdesk.window import MainWindow
    assert hwpages.radio_address({"id": "a0b1c2d3e4f5"}) == "A0:B1:C2:D3:E4:F5"
    assert hwpages.radio_address({"id": "c3e5b00d05"}) == "" and hwpages.radio_address({"id": "zzb1c2d3e4f5"}) == ""
    assert hwpages.radio_address({}) == ""
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    w = MainWindow(ctl, splash=False)
    try:
        page = w.pages["Nodes"]
        w.open_page("Nodes")
        ctl.hw.refresh()
        w.refresh()
        hub = next(n for n in ctl.nodes.known() if n["hub"])
        page._node = lambda: dict(hub, id="a0b1c2d3e4f5")
        page._detail()
        assert page.hub_address.text().endswith("A0:B1:C2:D3:E4:F5")
        assert not page.hub_address.isHidden() and not page.b_copy.isHidden()
        page._copy_address()
        assert QApplication.clipboard().text() == "A0:B1:C2:D3:E4:F5"
        # A C5 Wardriver node on the hub: no address to copy, and a plain word on what it cannot do.
        page._node = lambda: dict(hub, id="a0b1c2d3e4f6", hub=False, wireless=True, port="", firmware="jcmk")
        page._detail()
        assert page.hub_address.isHidden() and page.b_copy.isHidden()
        assert "C5 Wardriver" in page.d_facts.text() and "no Bluetooth alerts" in page.d_facts.text()
        page._node = lambda: None
        page._detail()
        assert page.hub_address.isHidden() and page.b_copy.isHidden()
    finally:
        ctl.close()
        w.close()


def test_new_install_watches_for_everything():
    from quartermaster import drive_watch, recon
    from qmdesk.settingspage import everything, watching_everything
    cfg = config.load(os.devnull)
    cfg["drive_alert_sounds"]["flock"] = "silent"
    cfg["recon_sound"] = False
    assert not watching_everything(cfg)
    cfg.update(everything(cfg))
    assert watching_everything(cfg)
    assert cfg["drive_alert_tones"] and cfg["recon_sound"]
    assert all(tone != "silent" for tone in cfg["drive_alert_sounds"].values())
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


def test_keep_awake_is_quick_and_lets_go(app):
    import time as _time
    from qmdesk.awake import KeepAwake
    awake = KeepAwake()
    start = _time.monotonic()
    ways = awake.start()
    assert _time.monotonic() - start < 3
    assert ways >= 0 and awake.on
    awake.stop()
    assert not awake.on and awake.ways() == 0 and not awake.procs


def test_quit_button_and_no_demo_flag(app, tmp_path):
    from qmdesk.__main__ import main
    from qmdesk.window import MainWindow
    with pytest.raises(SystemExit):
        main(["--demo"])
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    w = MainWindow(ctl, splash=False)
    w.resize(1280, 800)
    w.show()
    assert w.b_quit.isVisible() and "Quit" in w.b_quit.text()
    w.b_quit.click()
    assert not w.isVisible()


def test_radio_tools_are_found_from_a_menu_launch():
    """A menu launch on Debian or Parrot has no sbin folders in PATH, where iw lives: Wi-Fi would never scan."""
    import importlib
    import qmdesk
    saved = os.environ["PATH"]
    try:
        original = os.pathsep.join(("/usr/local/bin", "/usr/bin", "/bin"))
        os.environ["PATH"] = original
        importlib.reload(qmdesk)
        if qmdesk.WINDOWS:
            assert os.environ["PATH"] == original
        else:
            assert "/usr/sbin" in os.environ["PATH"].split(os.pathsep)
            assert "/sbin" in os.environ["PATH"].split(os.pathsep)
    finally:
        os.environ["PATH"] = saved


DUMP = """BSS 11:22:33:44:55:66(on wlan1)
\tfreq: 6115
\tsignal: -61.00 dBm
\tlast seen: 200 ms ago
\tSSID: SixNet
\tRSN:\t * Version: 1
\t\t * Pairwise ciphers: CCMP
\t\t * Authentication suites: SAE
BSS 22:33:44:55:66:77(on wlan1)
\tfreq: 2437
\tsignal: -70.00 dBm
\tlast seen: 90000 ms ago
\tSSID: Stale
"""


class _Done:
    def __init__(self, code=0, out="", err=""):
        self.returncode, self.stdout, self.stderr = code, out, err


def test_busy_radio_shares_the_running_scan_instead_of_failing():
    """NetworkManager sweeping the same adapter answers ours with "resource busy". The scan in progress is read
    instead: no error, no extra NetworkManager rescan, and the helper is kept for the next sweep."""
    from quartermaster import radio_helper, wifi

    class Helper:
        def request(self, cmd, **args):
            raise radio_helper.HelperError("command failed: Device or resource busy (-16)")

    calls = []

    def runner(args, **kw):
        calls.append(args)
        return _Done(out=DUMP) if args[-1] == "dump" else _Done(1, err="unexpected")

    helper = Helper()
    scanner = wifi.AdapterScanner({"interface": "wlan1", "helper": helper}, runner=runner)
    scanner.sleep = lambda s: None
    nets = scanner.scan()
    assert [n["ssid"] for n in nets] == ["SixNet"] and nets[0]["band"] == "6"
    assert scanner.method == "shared" and scanner.last_error == ""
    assert scanner.adapter["helper"] is helper
    assert not any(a[0] == "nmcli" for a in calls) and not any(a[-1] == "scan" for a in calls)


def test_six_ghz_off_by_the_country_is_named():
    from quartermaster import hardware
    phy = """Wiphy phy1
\tBand 1:
\t\tFrequencies:
\t\t\t* 2412.0 MHz [1] (20.0 dBm)
\tBand 4:
\t\tFrequencies:
\t\t\t* 5955.0 MHz [1] (disabled)
\t\t\t* 5975.0 MHz [5] (disabled)
\tSupported interface modes:
\t\t * managed
\t\t * monitor
"""
    info = hardware.parse_iw_phy(phy)
    assert info["bands"] == ["2.4"] and info["six_off"] and info["monitor"]
    on = hardware.parse_iw_phy(phy.replace("(disabled)", "(23.0 dBm) (no IR)"))
    assert on["bands"] == ["2.4", "6"] and not on["six_off"]


def test_wifi_country_from_the_time_zone(tmp_path, monkeypatch):
    from qmdesk import country
    table = tmp_path / "zone.tab"
    table.write_text("# comment\nUS\t+404251-0740023\tAmerica/New_York\tEastern\nCH,DE\t+4723+00832\tEurope/Zurich\n")
    assert country.from_time_zone("America/New_York", [str(table)]) == "US"
    assert country.from_time_zone("Europe/Zurich", [str(table)]) == ""
    assert country.from_time_zone("", [str(table)]) == ""

    class Client:
        sent = []

        def request(self, cmd, **args):
            Client.sent.append((cmd, args))
            return {"regdom": "US", "changed": True}

        def close(self):
            pass

    assert country.apply({"country": "US", "country_set": False}, connect=lambda: (Client(), "ready", "")) is None
    answer = country.apply({"country": "us", "country_set": True}, connect=lambda: (Client(), "ready", ""))
    assert answer["changed"] and Client.sent == [("set_country", {"country": "US", "timeout": 10})]
    Client.sent.clear()
    country.apply({"country": "US", "country_set": True, "country_picked": True},
                  connect=lambda: (Client(), "ready", ""))
    assert Client.sent == [("set_country", {"country": "US", "replace": True, "timeout": 10})]


def test_helper_sets_a_country_only_when_none_is_set():
    pytest.importorskip("fcntl")
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location(
        "radiod", Path(__file__).resolve().parent.parent / "engine" / "packaging" / "radiod.py")
    radiod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(radiod)

    class System:
        def __init__(self, reg):
            self.reg, self.ran = reg, []

        def regdom(self):
            return self.reg

        def run(self, *words, timeout=10):
            self.ran.append(words)
            self.reg = words[-1]
            return 0, "", ""

    session = radiod.Session.__new__(radiod.Session)
    session.system = System("00")
    assert session.do_set_country("US") == {"regdom": "US", "changed": True}
    session.system = System("GB")
    assert session.do_set_country("US") == {"regdom": "GB", "changed": False} and session.system.ran == []
    assert session.do_set_country("US", replace=True) == {"regdom": "US", "changed": True}
    assert session.do_set_country("US", replace=True)["changed"] is False
    with pytest.raises(radiod.Refused):
        session.do_set_country("GB", replace="yes")
    with pytest.raises(radiod.Refused):
        session.do_set_country("../x")


def test_update_check_and_the_update_script(tmp_path):
    import json
    from qmdesk import updater

    def answer(tag):
        return lambda url, current: json.dumps({"tag_name": tag}).encode()

    assert updater.latest("0.2.2", answer("v0.2.3")) == (updater.AVAILABLE, "0.2.3")
    assert updater.latest("0.2.2", answer("v0.2.2")) == (updater.UP_TO_DATE, "0.2.2")
    assert updater.latest("0.2.10", answer("v0.2.9"))[0] == updater.UP_TO_DATE
    assert updater.latest("0.2.64+lg290p.1", answer("v0.2.65")) == (updater.AVAILABLE, "0.2.65")
    assert updater.latest("0.2.64+lg290p.1", answer("v0.2.64")) == (updater.UP_TO_DATE, "0.2.64")

    def offline(url, current):
        raise OSError("no network")

    assert updater.latest("0.2.2", offline) == (updater.OFFLINE, None)
    found = []
    checker = updater.Checker("0.2.2", answer("v0.3.0"), on_found=found.append)
    checker.check()
    assert checker.state == updater.AVAILABLE and found == ["0.3.0"]
    checker.opener = offline
    checker.check()
    assert checker.state == updater.AVAILABLE and checker.version == "0.3.0"   # a failed check keeps what was found

    text = updater.script(4242, "0.3.0")
    assert "kill -0 4242" in text and "| bash" in text and "setsid" in text and "0.3.0" in text
    assert updater.terminal(lambda name: None) is None
    assert updater.terminal(lambda name: "/usr/bin/" + name if name == "konsole" else None) == ["/usr/bin/konsole", "-e"]
    ran = []
    assert updater.start_update("0.3.0", pid=1, folder=tmp_path, popen=lambda cmd, **kw: ran.append(cmd),
                                which=lambda name: "/usr/bin/xterm" if name == "xterm" else None)
    assert ran == [["/usr/bin/xterm", "-e", "bash", str(tmp_path / "update.sh")]]
    if os.name != "nt":
        assert (tmp_path / "update.sh").stat().st_mode & 0o777 == 0o700


@pytest.mark.skipif(os.name == "nt", reason="Runs the Linux update script")
def test_update_installs_main_and_checks_the_version_it_got(tmp_path):
    """GitHub's default branch is not always main: the installer must clone main, where releases are cut, and the
    update window must notice when the version it installed is not the one it went for."""
    import subprocess
    from pathlib import Path
    from qmdesk import updater
    installer = (Path(__file__).resolve().parent.parent / "install.sh").read_text()
    assert 'BRANCH="${QMDESK_BRANCH:-main}"' in installer
    assert 'git clone -q --depth 1 --branch "$BRANCH"' in installer
    app = tmp_path / "app"
    (app / "qmdesk").mkdir(parents=True)
    for installed, warned in (("0.3.0", False), ("0.2.3", True)):
        (app / "qmdesk" / "__init__.py").write_text('__version__ = "%s"\n' % installed)
        text = updater.script(1, "0.3.0", installer="file:///dev/null", launcher=tmp_path / "none", app=app)
        # Run it with curl and the wait loop stubbed out, answering the "press Enter" prompt.
        text = text.replace("while kill -0 1", "while false").replace("curl -fsSL file:///dev/null", "true")
        text = text.replace("sleep 4", "true")
        out = subprocess.run(["bash", "-c", text], input="\n", capture_output=True, text=True, timeout=20).stdout
        assert ("not 0.3.0" in out) == warned, out
        assert "Opening Quartermaster Desktop" in out


def test_update_button_sits_above_quit(app, tmp_path):
    from qmdesk.window import MainWindow
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    w = MainWindow(ctl, splash=False)
    try:
        side = w.b_quit.parentWidget().layout()
        assert side.indexOf(w.b_update) == side.indexOf(w.b_quit) - 1
        assert w.b_update.text().endswith("Update")
        w._update_found("9.9.9")
        assert w.b_update.text().endswith("Update to 9.9.9") and w.b_update.property("available")
    finally:
        w.updates.stop()
        ctl.close()


def test_side_bar_scrolls_on_a_short_screen(app, tmp_path):
    from qmdesk import theme
    from qmdesk.window import MainWindow
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    window = MainWindow(ctl, splash=False)
    window.setStyleSheet(theme.STYLE)     # the real button sizes
    window.show()
    window.resize(1280, 800)
    run(app, 0.3)
    assert not window.nav_area.verticalScrollBar().isVisible()
    # Idle status must not reserve an empty row: at 960x600 the compact sidebar
    # includes Device History and every page still fits without shrinking buttons.
    window.resize(960, 600)
    run(app, 0.3)
    viewport = window.nav_area.viewport()
    assert window.rec.isHidden()
    assert "Device History" in window.navs
    for b in window.navs.values():
        bottom = b.mapTo(viewport, b.rect().bottomLeft()).y()
        assert bottom <= viewport.height()
    idle_height = viewport.height()
    window._rec_text("● REC logging", theme.RED)
    app.processEvents()
    assert window.rec.isVisible() and viewport.height() < idle_height
    window._rec_text("")
    app.processEvents()
    assert window.rec.isHidden() and viewport.height() == idle_height
    # With the big names of the wide bar, the page buttons scroll instead (where the font lets the wide bar name
    # them: a font too big for it, as on Windows CI, gives icons only, which fit).
    ctl.prefs["sidebar"] = "wide"
    window._fit_sidebar()
    run(app, 0.3)
    bar = window.nav_area.verticalScrollBar()
    assert bar.isVisible() == (window._side_mode == "wide")
    # Window, Update and Quit stay inside the window, below the page buttons.
    for b in (window.b_window, window.b_update, window.b_quit):
        assert b.isVisible() and b.mapTo(window, b.rect().bottomLeft()).y() <= window.height()
    window.open_page("About")
    run(app, 0.3)
    about = window.navs["About"]
    top = about.mapTo(window.nav_area.viewport(), about.rect().topLeft()).y()
    assert 0 <= top and top + about.height() <= window.nav_area.viewport().height()
    window.close()
    ctl.close()
