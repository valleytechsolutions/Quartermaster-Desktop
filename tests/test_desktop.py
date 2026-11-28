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
