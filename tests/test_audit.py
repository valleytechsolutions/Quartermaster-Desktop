"""The audit of 0.2.30: the ADS-B map never loses its planes, Flock caws whenever one is alerted, and the other
fixes found in it."""

import os
import time

import pytest
from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QApplication

from quartermaster import config

from qmdesk import enginefit, skypage
from qmdesk.core import Controller

enginefit.apply()


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def settle(app, rounds=6):
    for _ in range(rounds):
        app.processEvents()
        time.sleep(0.02)


def aircraft_page(app, tmp_path):
    from qmdesk.window import MainWindow
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    window = MainWindow(ctl, splash=False)
    window.timer.stop()
    window.resize(1280, 800)
    window.show()
    window.open_page("ADS-B")
    settle(app)
    page = window.pages["Aircraft"]
    if ctl.sky is None:
        page.toggle()
    window.refresh()
    settle(app)
    return ctl, window, page


def test_a_height_no_plane_flies_at_still_has_a_colour(app):
    assert skypage.altitude_color(120000) == skypage.feet_colors()[-1][1]
    assert skypage.altitude_color(None) == skypage.altitude_color("ground") == skypage.theme.MUTED
    m = skypage.SkyMap()
    m.resize(400, 300)
    m.center = (40.0, -83.0)
    m.planes = [("a1", 40.0, -83.0, 90, 120000, "GARBLED", [(40.0, -83.01), (40.0, -83.0)], False, False),
                ("a2", 40.01, -83.0, None, None, "QUIET", [], False, False)]
    image = m.grab().toImage()         # used to stop drawing at the first plane, and could crash the app
    assert not image.isNull()


def test_the_aircraft_map_shows_every_plane_again_after_it_is_moved(app, tmp_path):
    ctl, window, page = aircraft_page(app, tmp_path)
    m = page.map
    assert m.following and len(m.planes) >= 5
    inside = sum(1 for p in m.planes if m.rect().contains(m.to_screen(p[1], p[2]).toPoint()))
    assert inside == len(m.planes)
    # Dragged far away: the planes are off the map, marked at its edge, and the map stays where it was put...
    m.user_moved()
    m.center = (m.center[0] + 3.0, m.center[1] + 3.0)
    window.refresh()
    settle(app)
    assert not m.following and m._resume.isActive() and m.resume_after == skypage.FIT_AGAIN
    assert sum(1 for p in m.planes if m.rect().contains(m.to_screen(p[1], p[2]).toPoint())) == 0
    assert not m.grab().toImage().isNull()
    # ...until it fits them all in again by itself, also with no GPS.
    m.position = None
    m._come_back()
    window.refresh()
    settle(app)
    assert m.following
    assert sum(1 for p in m.planes if m.rect().contains(m.to_screen(p[1], p[2]).toPoint())) == len(m.planes)
    ctl.close()


def test_a_plane_is_picked_on_the_map_and_let_go_when_it_is_gone(app, tmp_path):
    ctl, window, page = aircraft_page(app, tmp_path)
    m = page.map
    code, lat, lon = m.planes[0][:3]
    m._tapped(*m.to_latlon(m.to_screen(lat, lon) + QPointF(6, 4)))
    assert m.selected == code and not m.following
    ctl.sky.seen.pop(code)              # it flew out of range
    window.refresh()
    settle(app)
    assert m.selected is None and m.following
    ctl.close()


# Every way each kind is found, end to end through a fresh install's Drive Alerts: the alert, and its sound.

class Player:
    def __init__(self):
        self.played = []

    def play(self, tone, volume="high", kind=None, priority=50, preview=False):
        self.played.append((tone, kind))
        return True

    def available(self):
        return True


class Fix:
    def snapshot(self):
        return {"valid": True, "latitude": 40.0, "longitude": -83.0}


def fresh_drive(tmp_path):
    from quartermaster import drive_watch
    from qmdesk.deskwatch import DeskWatch
    from qmdesk.settingspage import upgrade
    cfg = config.load(os.devnull)
    cfg.update(upgrade(cfg, 0))
    now = [1000.0]
    player = Player()
    watch = DeskWatch(cfg, Fix(), tmp_path, player=player, threads=False, monotonic=lambda: now[0])
    watch.start(time.time())
    # A fresh install watches for every kind but the opt-in ADULT DEVICE.
    assert set(watch.settings["types"]) == set(drive_watch.TYPES) - {"adult"}
    return watch, player, now


def ble(name="", uuids=(), manufacturer=None, address="D0:11:22:33:44:55", kind=1, rssi=-60):
    return {"address": address, "address_type": kind, "name": name, "uuids": list(uuids),
            "manufacturer": dict(manufacturer or {}), "service_data": {}, "rssi": rssi}


def wifi(bssid, ssid, rssi=-60):
    return {"bssid": bssid, "ssid": ssid, "rssi": rssi, "channel": 6, "frequency": 2437, "security": "Open"}


def probe(sender):
    mac = bytes.fromhex(sender.replace(":", ""))
    return b"\x40\x00\x00\x00" + b"\xff" * 6 + mac + b"\xff" * 6 + b"\x00\x00" + b"\x00\x00" + b"\x01\x04\x02\x04\x0b\x16"


FLOCK_SERVICE = "e8ccbb38-9532-46a8-9fe5-1814df172e6f"
FLOCK_WAYS = {
    "setup network in Flock's own block": ("wifi", wifi("B4:1E:52:AB:CD:EF", "Flock-ABCDEF")),
    "old battery by name and block": ("ble", ble("FS Ext Battery", address="58:8E:81:01:02:03", kind=0)),
    "new battery by its serial": ("ble", ble("", manufacturer={0x09C8: b"\x01TN72023022000771"})),
    "new battery by its name": ("ble", ble("Penguin-2012345678")),
    "Flock's own Bluetooth service": ("ble", ble("", [FLOCK_SERVICE])),
    "Deep scan, a hopping wildcard prober": ("frame", {"address": "B4:1E:52:01:02:03",
                                                       "frame": probe("B4:1E:52:01:02:03"), "hopping": True,
                                                       "rssi": -60, "channel": 6}),
}
AXON_WAYS = {
    "Axon's company number": ("ble", ble("", manufacturer={0x034D: b"\x01\x02"})),
    "Axon's address block": ("ble", ble("", manufacturer={0x0006: b"\x01"}, address="00:25:DF:01:02:03", kind=0)),
}


def offer(watch, how, item):
    if how == "wifi":
        watch.offer_wifi([item])
    elif how == "ble":
        watch.offer_ble(item)
    else:
        watch.offer_frames([item])
    watch.drain()


@pytest.mark.parametrize("way", sorted(FLOCK_WAYS))
def test_every_flock_way_alerts_and_caws_from_the_first_second(tmp_path, way):
    watch, player, now = fresh_drive(tmp_path)
    how, item = FLOCK_WAYS[way]
    offer(watch, how, item)
    assert [a["category"] for a in watch.alerts] == ["flock"], way
    assert player.played == [("crow", "flock")], way           # in the drive's first minute too
    watch.stop()


@pytest.mark.parametrize("way", sorted(AXON_WAYS))
def test_every_axon_way_alerts_with_the_siren(tmp_path, way):
    watch, player, now = fresh_drive(tmp_path)
    how, item = AXON_WAYS[way]
    offer(watch, how, item)
    assert [a["category"] for a in watch.alerts] == ["axon"], way
    assert player.played == [("siren", "axon")], way
    watch.stop()


def test_a_flock_caws_right_after_another_tone_and_past_the_hourly_limit(tmp_path):
    from quartermaster import drive_watch
    watch, player, now = fresh_drive(tmp_path)
    now[0] += drive_watch.START_SILENCE + 1
    assert watch._sound("ring", now[0]) and player.played[-1][1] == "ring"
    now[0] += 1
    assert watch._sound("flock", now[0]) and player.played[-1] == ("crow", "flock")
    now[0] += 5
    assert not watch._sound("flock", now[0])                   # the same crossing: one caw
    for _ in range(drive_watch.TONES_PER_HOUR + 5):
        now[0] += 31
        assert watch._sound("flock", now[0])
    watch.configure(dict(watch.cfg if hasattr(watch, "cfg") else {}, drive_alert_sounds={"flock": "silent"}))
    now[0] += 31
    assert not watch._sound("flock", now[0])                   # turned off on purpose stays off
    watch.stop()


def test_a_long_drive_still_places_the_devices_it_hears_last():
    from qmdesk.locate import Locator
    locator = Locator(limit=50)
    for i in range(200):                          # far more devices than the locator keeps
        locator.add(("wifi", "dev%d" % i), "wifi", 40.0, -83.0 + i * 1e-4, -60, float(i))
    assert len(locator.tracks) == 50
    assert locator.samples(("wifi", "dev199")) and not locator.samples(("wifi", "dev0"))
    locator.add(("wifi", "dev150"), "wifi", 40.001, -83.0, -55, 300.0)     # heard again: kept over older ones
    locator.add(("wifi", "new"), "wifi", 40.0, -83.0, -50, 301.0)
    assert locator.samples(("wifi", "dev150")) and not locator.samples(("wifi", "dev151"))


def test_recon_keeps_its_graded_networks_in_bounds(tmp_path):
    from qmdesk.core import Recon
    scan = Recon(config.load(os.devnull), Fix(), root=tmp_path, adapters=[], ble=None)
    for i in range(Recon.CACHE_LIMIT + 50):
        scan.classify("wifi", {"bssid": "02:00:00:%02X:%02X:%02X" % (i >> 16, i >> 8 & 255, i & 255),
                               "ssid": "net%d" % i})
    assert len(scan._cache) <= Recon.CACHE_LIMIT + 1


def test_the_route_heat_of_a_long_drive_is_worked_out_a_piece_at_a_time():
    import random
    from qmdesk.core import Controller

    def plain(route):
        counts = [c for _, _, c in route]
        smooth = [sum(counts[max(0, i - 2):i + 3]) / len(counts[max(0, i - 2):i + 3]) for i in range(len(counts))]
        top = max(smooth) or 1.0
        return [(lat, lon, v / top) for (lat, lon, _), v in zip(route, smooth)]

    ctl = Controller.__new__(Controller)
    rnd = random.Random(3)
    ctl.route = []
    assert ctl.route_heat() == []
    for step in range(600):
        if ctl.route and rnd.random() < 0.5:
            lat, lon, c = ctl.route[-1]
            ctl.route[-1] = (lat, lon, c + rnd.choice((0, 0, 1, 5, 40)))
        else:
            ctl.route.append((40.0 + step * 1e-5, -83.0, rnd.choice((0, 0, 1, 2, 30))))
        got, want = ctl.route_heat(), plain(ctl.route)
        assert len(got) == len(want)
        assert all(abs(a[2] - b[2]) < 1e-9 and a[:2] == b[:2] for a, b in zip(got, want)), step
    ctl.route = [(40.0 + i * 1e-5, -83.0, i % 7) for i in range(80000)]
    ctl.route_heat()
    ctl.route[-1] = (ctl.route[-1][0], ctl.route[-1][1], 3)
    started = time.perf_counter()
    ctl.route_heat()
    assert time.perf_counter() - started < 0.02


def test_recon_reads_bluetooth_as_often_as_a_wardrive():
    from quartermaster import recon_engine
    from qmdesk.settingspage import MAXIMUM
    assert recon_engine.BLE_INTERVAL <= MAXIMUM["ble_interval"]
