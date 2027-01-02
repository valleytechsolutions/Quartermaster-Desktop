"""Everything plugged in, while wardriving: aircraft and LoRa on the Wardrive map with their bars, who each plane is,
Bluetooth on every adapter without a gap, and the siren for an Axon body camera."""

import math
import os
import time

import pytest
from PySide6.QtCore import QRect
from PySide6.QtWidgets import QApplication

from quartermaster import config, drive_watch, tones

from qmdesk import WINDOWS, drivefeeds, enginefit, planeid
from qmdesk.bluetooth import AllBle
from qmdesk.core import Controller
from qmdesk.deskwatch import AXON_GAP, SIREN, DeskWatch, ReconSound
from qmdesk.settingspage import CONTINUOUS, MAXIMUM, upgrade

enginefit.apply()


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def run(app, seconds, window):
    end = time.time() + seconds
    while time.time() < end:
        t = time.time()
        while time.time() - t < 0.3:
            app.processEvents()
            time.sleep(0.02)
        window.ctl.tick()
        window.refresh()


# Who a plane is

def test_n_numbers_follow_the_faa_mapping():
    assert planeid.n_number("a00001") == "N1"
    assert planeid.n_number("A00002") == "N1A"
    assert planeid.n_number("a061d9") == "N12345"
    assert planeid.n_number("adf7c7") == "N99999"
    assert planeid.n_number("adf7c8") == ""             # past the last N-number: state aircraft
    assert planeid.n_number("400abc") == "" and planeid.n_number("zz") == ""


def test_describe_names_the_airline_kind_country_and_emergency():
    ual = planeid.describe("a061d9", "UAL1234 ", "A3", "7700")
    assert ual["name"] == "UAL1234" and ual["operator"] == "United" and ual["kind"] == "Airliner"
    assert ual["registration"] == "N12345" and ual["country"] == "United States"
    assert ual["emergency"] == "Emergency" and ual["line"].startswith("EMERGENCY")
    reach = planeid.describe("ae1234", "RCH123", "A5")
    assert reach["military"] == "US Air Force (Reach)" and reach["operator"] == ""
    assert planeid.describe("ae1234")["military"] == "US military or government"
    baw = planeid.describe("400abc", "BAW12", "A5")
    assert baw["country"] == "United Kingdom" and baw["kind"] == "Heavy jet"
    ga = planeid.describe("3c1234", "DEABC", "A1")
    assert ga["operator"] == "" and ga["country"] == "Germany" and ga["name"] == "DEABC"
    heli = planeid.describe("c01234", "", "A7")
    assert heli["name"] == "C01234" and heli["kind"] == "Helicopter" and heli["country"] == "Canada"
    assert planeid.airline("N123AB") == "" and planeid.airline("UAL") == ""


def test_planes_are_carried_along_their_heading_between_positions():
    plane = {"lat": 40.0, "lon": -83.0, "at": 100.0, "gs": 400.0, "heading": 90.0}
    lat, lon = drivefeeds.ahead(plane, 110.0)
    assert lat == pytest.approx(40.0, abs=1e-6) and lon > -83.0
    far = drivefeeds.ahead(plane, 1000.0)                # never for longer than a position is good for
    assert far[1] == pytest.approx(drivefeeds.ahead(plane, 100.0 + drivefeeds.PLACED_SECONDS)[1])


class SparseSky:
    """A stick that hears a plane all along, but its position only now and then."""

    def __init__(self, seen, points):
        self.seen, self.points, self.now = seen, points, 0.0

    def mono(self):
        return self.now

    def planes(self, _order, _here):
        return [(self.seen, None, None)]

    def track(self, _code):
        return list(self.points)


def sparse_flight(gaps, says_speed=True, turn_at=None):
    """Every frame of a plane at 364 kt whose positions are heard only after each gap: [(time, drawn place, where it
    really is, its row)]."""
    from types import SimpleNamespace
    seen = SimpleNamespace(hex="a1b2c3", flight="N172QM", category="A1", squawk="", lat=None, lon=None, pos_time=None,
                           last=0.0, first=0.0, heading=90.0 if says_speed else None, altitude=9000,
                           gs=364.0 if says_speed else None)
    sky, glide = SparseSky(seen, []), drivefeeds.Glide()
    heard = [sum(gaps[:i]) for i in range(len(gaps) + 1)]
    lat, lon, heading, frames, row = 40.0, -83.0, 90.0, [], None
    for tick in range(int(heard[-1] * 10) + 1):
        now = sky.now = tick / 10
        if turn_at is not None and now >= turn_at:
            heading = seen.heading = 0.0
        if tick:
            metres = 364.0 * drivefeeds.KNOT / 10
            lat += metres * math.cos(math.radians(heading)) / 111320.0
            lon += metres * math.sin(math.radians(heading)) / (111320.0 * math.cos(math.radians(lat)))
        if heard and now >= heard[0]:
            heard.pop(0)
            seen.lat, seen.lon, seen.pos_time = lat, lon, now
            sky.points.append((now, lat, lon, 9000))
        seen.last = now
        if tick % 10 == 0:
            row = drivefeeds.sky_planes(sky, None, now, lookup=lambda _code: {})[0]
        frames.append((now, glide.spot(row, now), (lat, lon), row))
    return frames


def off_by(a, b):
    return drivefeeds.metres_off(a[0] - b[0], a[1] - b[1], 40.0)


def test_a_plane_whose_positions_come_far_apart_keeps_flying():
    """On a small antenna positions came 18 to 70 seconds apart: the plane stood still, then hopped 4 miles."""
    frames = sparse_flight([2, 24, 36, 70, 5])
    assert all(spot is not None for _t, spot, _true, _row in frames)
    steps = [off_by(a[1], b[1]) for a, b in zip(frames, frames[1:])]
    assert min(steps) > 15 and max(steps) < 25              # 18.7 m in each tenth of a second, all along
    assert max(off_by(spot, true) for _t, spot, true, _row in frames) < 50
    assert not drivefeeds.estimated(frames[20][3], 2.0) and drivefeeds.estimated(frames[500][3], 50.0)


def test_a_plane_turns_where_it_is_when_only_its_heading_is_heard():
    frames = sparse_flight([60, 2], turn_at=40.0)
    steps = [off_by(a[1], b[1]) for a, b in zip(frames, frames[1:])]
    assert max(steps) < 60                                  # it turns; it does not swing round from its last position
    assert off_by(frames[590][1], frames[590][2]) < 300


def test_a_plane_that_never_says_its_speed_flies_as_its_positions_say():
    frames = sparse_flight([5, 5, 40, 2], says_speed=False)
    row = frames[200][3]
    assert row["gs"] is None and row["fly"][0] == pytest.approx(364, rel=0.01)
    later = [off_by(a[1], b[1]) for a, b in zip(frames[120:], frames[121:])]
    assert min(later) > 10 and max(later) < 30


def test_a_plane_far_off_slides_there_and_one_on_the_ground_stays():
    glide = drivefeeds.Glide()
    plane = {"code": "a1b2c3", "lat": 40.0, "lon": -83.0, "at": 0.0, "gs": 0.0, "heading": 0.0, "feet": 9000}
    glide.spot(plane, 0.0)
    moved = dict(plane, lat=40.06, at=1.0)                  # 6.7 km, as the one that hopped
    places = [glide.spot(moved, 1.0 + i / 10)[0] for i in range(41)]
    steps = [b - a for a, b in zip(places, places[1:])]
    assert places[0] == pytest.approx(40.0) and places[-1] == pytest.approx(40.06)
    assert min(steps) >= 0 and max(steps) < 0.06 / 10 and not glide.easing(5.0)
    # One that never said how fast or which way it flies is not left standing in the air for as long.
    from types import SimpleNamespace
    seen = SimpleNamespace(hex="a1b2c3", flight="", category="", squawk="", lat=40.0, lon=-83.0, pos_time=0.0,
                           last=70.0, first=0.0, heading=None, altitude=9000, gs=None)
    sky = SparseSky(seen, [(0.0, 40.0, -83.0, 9000)])
    assert drivefeeds.sky_planes(sky, None, 50.0, lookup=lambda _code: {})[0]["lat"] == 40.0
    assert drivefeeds.sky_planes(sky, None, 70.0, lookup=lambda _code: {})[0]["lat"] is None
    seen.gs, seen.heading = 364.0, 90.0
    row = drivefeeds.sky_planes(sky, (40.0, -84.0), 70.0, lookup=lambda _code: {})[0]
    assert row["lat"] == 40.0 and 95 < row["km"] < 101      # 85 km, and the 13 km flown since
    taxiing = dict(plane, gs=20.0, feet="ground")
    assert drivefeeds.ahead(taxiing, 100.0) == drivefeeds.ahead(taxiing, drivefeeds.GROUND_SECONDS)


def test_the_bar_says_an_emergency_first():
    info = planeid.describe("a061d9", "UAL1234", "A3", "7700")
    planes = [{"code": "a061d9", "km": 12.0, "feet": 9000, "squawk": "7700", "info": info, "gs": 250,
               "heading": 0, "rate": 0}]
    values, detail, alarm = drivefeeds.sky_bar(planes, 40, "", False)
    assert alarm and "7700" in detail and values == [("1", "now"), ("40", "logged")]
    planes[0]["squawk"], planes[0]["info"] = "1200", planeid.describe("a061d9", "UAL1234", "A3", "1200")
    values, detail, alarm = drivefeeds.sky_bar(planes, 40, "", False)
    assert not alarm and detail.startswith("Nearest UAL1234 United") and "12.0 km" in detail


# The Wardrive map

def test_wardrive_map_shows_planes_and_lora_with_their_bars(app, tmp_path):
    from qmdesk.window import MainWindow
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    window = MainWindow(ctl, splash=False)
    window.resize(960, 600)
    window.show()
    start = ctl.gps.t0
    for i in range(120):                     # the demo mesh, heard along the streets
        ctl.gps.t0 = start - i * 4
        ctl.demo_lora.step()
    ctl.gps.t0 = start
    page = window.pages["Wardrive"]
    run(app, 0.6, window)
    assert not page.sky_bar.isVisible()      # nothing listens for aircraft before the drive
    page.toggle()
    try:
        run(app, 3, window)
        assert ctl.sky is not None and ctl.sky_by_drive is ctl.drive
        assert page.sky_bar.isVisible() and page.mesh_bar.isVisible()
        assert len(page.map.planes) == 8 and page.map.nodes
        assert page.sky_bar.values[0] == ("8", "now") and page.sky_bar.values[1][1] == "logged"
        assert page.mesh_bar.values[1][1] == "nodes" and int(page.mesh_bar.values[1][0]) == len(page.map.nodes)
        for size in ((960, 600), (600, 960), (1280, 800)):
            window.resize(*size)
            run(app, 0.8, window)
            area = page.map.rect()
            bars = [page.radio_line, page.sky_bar, page.mesh_bar]
            rects = [QRect(b.mapTo(page.map, b.rect().topLeft()), b.size()) for b in bars if b.isVisible()]
            for rect in rects:
                assert area.contains(rect), (size, rect, area)
                assert rect.width() >= 120
            for i, a in enumerate(rects):
                for b in rects[i + 1:]:
                    assert not a.intersects(b), (size, a, b)
        window.resize(960, 600)
        run(app, 0.6, window)
        if not WINDOWS:  # The default Linux test font fits all three bars at 960 pixels.
            assert page.feeds.height() <= drivefeeds.FeedBar.HEIGHT + 2
        # Tapping a plane says who it is; tapping again elsewhere closes it.
        plane = next(p for p in page.map.planes if p["lat"] is not None)
        page.map.set_zoom(10)
        page.map.follow(False)
        page.map.center = page.map.plane_spot(plane)
        page.map._clicked(*page.map.plane_spot(plane))
        run(app, 0.4, window)
        assert page.pick_note.isVisible() and plane["info"]["name"] in page.pick_note.text()
        page._map_picked(None, clear=True)
        assert not page.pick_note.isVisible()
        # Turned off for the map, kept off.
        page._layer("drive_map_planes", "show_planes", False)
        assert ctl.prefs["drive_map_planes"] is False and page.sky_bar.dimmed
        page._layer("drive_map_planes", "show_planes", True)
        # Full screen keeps the bars on the map with the counters.
        page.full_screen(True)
        run(app, 0.6, window)
        assert page.sky_bar.isVisible() and page.map.isAncestorOf(page.sky_bar)
        page.full_screen(False)
        # Stopped on the Aircraft page: not opened again for this drive.
        window.pages["Aircraft"].toggle()
        run(app, 1.2, window)
        assert ctl.sky is None
    finally:
        page.toggle()
    run(app, 1.0, window)
    assert ctl.sky is None and ctl.sky_by_drive is None
    page.toggle()                             # a new drive: the planes come back
    run(app, 1.5, window)
    assert ctl.sky is not None
    page.toggle()
    run(app, 0.5, window)
    assert ctl.sky is None
    window.close()


# Bluetooth

class DBusException(Exception):
    def __init__(self, name=""):
        super().__init__(name)
        self.name = name

    def get_dbus_name(self):
        return self.name


class FakeBlueZ:
    """Enough of python3-dbus and BlueZ for AllBle."""

    class exceptions:
        pass

    def __init__(self):
        self.exceptions.DBusException = DBusException
        self.objects = {}
        self.calls = []

    def adapter(self, name, discovering=False, powered=True):
        self.objects["/org/bluez/" + name] = {"org.bluez.Adapter1": {"Discovering": discovering,
                                                                     "Powered": powered}}

    def device(self, adapter, mac, rssi):
        path = "/org/bluez/%s/dev_%s" % (adapter, mac.replace(":", "_"))
        self.objects[path] = {"org.bluez.Device1": {"Address": mac, "RSSI": rssi, "AddressType": "random"}}

    # dbus
    def SystemBus(self, **kwargs):
        return self

    def close(self):
        pass

    def get_object(self, service, path):
        return path

    def Boolean(self, v):
        return bool(v)

    def String(self, v):
        return str(v)

    def Interface(self, path, name):
        bluez = self

        class Proxy:
            def GetManagedObjects(self, **kwargs):
                return bluez.objects

            def GetAll(self, iface, **kwargs):
                return dict(bluez.objects[path][iface])

            def SetDiscoveryFilter(self, f, **kwargs):
                bluez.calls.append(("filter", path, f["Transport"]))

            def StartDiscovery(self, **kwargs):
                bluez.calls.append(("start", path))
                bluez.objects[path]["org.bluez.Adapter1"]["Discovering"] = True

            def StopDiscovery(self, **kwargs):
                bluez.calls.append(("stop", path))

            def Set(self, iface, prop, value, **kwargs):
                bluez.calls.append(("set", path, prop, value))
                bluez.objects[path]["org.bluez.Adapter1"][prop] = value
        return Proxy()


def test_bluetooth_scans_every_adapter_and_restarts_a_stopped_one():
    bluez = FakeBlueZ()
    bluez.adapter("hci0")
    bluez.adapter("hci1", powered=False)
    bluez.device("hci0", "AA:BB:CC:00:00:01", -80)
    bluez.device("hci1", "AA:BB:CC:00:00:01", -60)     # the same device, louder on the long-range dongle
    bluez.device("hci1", "AA:BB:CC:00:00:02", -70)
    now = [0.0]
    scanner = AllBle(dbus_module=bluez, clock=lambda: now[0])
    seen = {d["address"]: d["rssi"] for d in scanner.scan()}
    assert seen == {"AA:BB:CC:00:00:01": -60, "AA:BB:CC:00:00:02": -70}
    assert ("filter", "/org/bluez/hci0", "le") in bluez.calls        # the first never leaves Low Energy
    assert ("filter", "/org/bluez/hci1", "auto") in bluez.calls      # the second also hears classic
    assert ("set", "/org/bluez/hci1", "Powered", True) in bluez.calls
    assert [a["discovering"] for a in scanner.status()] == [True, True]
    # Discovery stopped (a suspend, the adapter switched off and on): started again within a few seconds.
    bluez.objects["/org/bluez/hci0"]["org.bluez.Adapter1"]["Discovering"] = False
    bluez.calls.clear()
    now[0] += 6
    scanner.scan()
    assert ("start", "/org/bluez/hci0") in bluez.calls
    assert scanner.adapters["/org/bluez/hci0"]["restarts"] == 1
    # The dongle unplugged: the laptop's own keeps going.
    for path in [p for p in bluez.objects if p.startswith("/org/bluez/hci1")]:
        del bluez.objects[path]
    now[0] += 6
    assert [d["address"] for d in scanner.scan()] == ["AA:BB:CC:00:00:01"]
    assert [a["name"] for a in scanner.status()] == ["hci0"]
    scanner.close()
    assert ("stop", "/org/bluez/hci0") in bluez.calls


def test_bluetooth_with_no_adapter_says_so():
    from quartermaster.wifi import ScanUnavailable
    scanner = AllBle(dbus_module=FakeBlueZ())
    with pytest.raises(ScanUnavailable):
        scanner.scan()


# The siren

class Player:
    failed = False

    def __init__(self):
        self.played = []

    def play(self, tone, volume="high", kind=None, priority=50, preview=False):
        self.played.append((tone, kind, priority))
        return True

    def available(self):
        return True


class Fix:
    def snapshot(self):
        return {"valid": True, "latitude": 40.0, "longitude": -83.0}


def test_axon_gets_the_siren_from_the_first_second(tmp_path):
    assert tones.TONES["siren"] == SIREN and drive_watch.DEFAULT_TONES["axon"] == "siren"
    now = [1000.0]
    player = Player()
    cfg = config.load(os.devnull)
    watch = DeskWatch(cfg, Fix(), tmp_path, player=player, threads=False, monotonic=lambda: now[0])
    watch.start(time.time())
    assert watch._sound("axon", now[0])                  # no quiet minute at the start for a body camera
    assert player.played[-1][:2] == ("siren", "axon")
    now[0] += AXON_GAP / 2
    assert not watch._sound("axon", now[0])              # one siren for one patrol car going by
    for _ in range(12):                                  # and never an hourly limit
        now[0] += AXON_GAP + 1
        assert watch._sound("axon", now[0])
    cfg["drive_alert_sounds"] = dict(cfg.get("drive_alert_sounds") or {}, axon="silent")
    watch.configure(cfg)
    now[0] += AXON_GAP + 1
    assert not watch._sound("axon", now[0])              # turned off on purpose stays off


def test_recon_plays_the_siren_for_an_axon_the_crow_for_a_flock_and_the_beep_otherwise():
    player, now = Player(), [0.0]

    class Recon:
        alerts = [{"category": "axon"}]
        cfg = {}
    sound = ReconSound(player, lambda: Recon, clock=lambda: now[0])
    assert sound.play("high") and player.played[-1][:2] == ("siren", "axon")
    Recon.alerts = [{"category": "flock"}]
    sound.play()
    assert player.played[-1][:2] == ("crow", "flock")
    count = len(player.played)
    sound.play()
    assert len(player.played) == count            # the same camera does not caw again at once
    Recon.alerts = [{"category": "ring"}]
    sound.play()
    assert player.played[-1][0] == "beep"
    now[0] += 100
    Recon.alerts, Recon.cfg = [{"category": "flock"}], {"drive_alert_sounds": {"flock": "ping"}}
    sound.play()
    assert player.played[-1][0] == "ping"         # the tone picked in Settings is used in Recon too


def test_upgrade_puts_back_continuous_scanning_and_the_axon_siren():
    cfg = config.load(os.devnull)
    cfg.update(wifi_pause=5.0, ble=False, ble_interval=4.0, drive_alert_sounds={"axon": "blip", "flock": "ping"})
    changes = upgrade(cfg, 3)
    assert all(changes[key] == MAXIMUM[key] for key in CONTINUOUS)
    assert changes["wifi_pause"] == 0.0 and changes["ble"] is True
    assert changes["drive_alert_sounds"]["axon"] == "siren" and changes["drive_alert_sounds"]["flock"] == "crow"
    cfg["drive_alert_sounds"] = {"axon": "silent", "flock": "silent"}
    assert upgrade(cfg, 3)["drive_alert_sounds"] == {"axon": "silent", "flock": "silent"}
    cfg.update(drive_alert_types=["axon"], recon_categories=["ring"], deep_scan=False, drive_alert_sounds={})
    five = upgrade(cfg, 4)
    assert "flock" in five["drive_alert_types"] and "flock" in five["recon_categories"] and five["deep_scan"] is True
    assert five["drive_alert_sounds"] == {"flock": "crow", "axon": "siren"}
    cfg["direct_scan"] = True           # version 8 switches it on; tests/scan/test_desktop_scan_ui.py has that one
    # Version 7 keeps ADULT DEVICE off and gives it the Oo la la.
    assert set(upgrade(cfg, 5)) == {"drive_alert_types", "recon_categories"}       # version 7: ADULT DEVICE off
    assert upgrade(dict(cfg, drive_alert_sounds={"adult": "scream"}), 6)["drive_alert_sounds"] == {"adult": "oolala"}
    assert upgrade(cfg, 7) == {}
    fresh = upgrade(config.load(os.devnull), 0)
    assert fresh["wifi_pause"] == 0.0 and fresh["drive_alert_sounds"]["axon"] == "siren"
    assert fresh["drive_alert_sounds"]["flock"] == "crow"


def test_the_crow_is_a_real_sound_of_three_calls():
    from quartermaster import tones
    from qmdesk import sounds
    sounds.register()
    samples = tones.render("crow", "high")
    assert 0.9 < len(samples) / tones.RATE < 1.8
    assert 20000 < int(abs(samples.astype(int)).max()) < 32767     # loud, never clipped flat
    loud = (abs(samples.astype(float)) > 2000).astype(int)
    starts = sum(1 for i in range(1, len(loud)) if loud[i] and not loud[i - 1] and not loud[max(0, i - 800):i].any())
    assert starts == 3
    assert tones.render("blip", "high").size          # the engine's own tones still render
    assert "crow" in tones.ORDER


def test_more_tones_each_its_own_sound():
    """AAAAAAAA, sonar, klaxon, radar lock, laser, owl, arcade, the three 8-bit jingles (quest chime, pixel hop,
    robo charge), the two 80s arcade ones (high score, warp alarm), the Oo la la and Rangers: all different, none clipped,
    listed after the engine's tones with Silent last, and a changed list gets a new folder for its sound files."""
    import numpy as np
    from quartermaster import tones
    from qmdesk import deskwatch, sounds
    sounds.register()
    sounds.register()                                   # twice is the same as once
    new = ("scream", "sonar", "klaxon", "radar", "laser", "owl", "arcade", "quest", "hop", "robo", "hiscore", "warp",
           "oolala", "rangers")
    assert sounds.NEW == new and len(set(new)) == 14
    assert tones.ORDER == ("crow", "siren", "yelp", "chirp", "shutter", "ping", "blip") + new + ("silent",)
    assert tones.name("scream") == "AAAAAAAA" and tones.name("radar") == "Radar lock"
    assert (tones.name("quest"), tones.name("hop"), tones.name("robo")) == ("Quest chime", "Pixel hop", "Robo charge")
    assert (tones.name("hiscore"), tones.name("warp"), tones.name("oolala")) == ("High score", "Warp alarm",
                                                                                 "Oo la la")
    heard = {}
    for tone in new:
        samples = tones.render(tone, "high")
        seconds = len(samples) / tones.RATE
        assert 0.5 < seconds <= 2.6, (tone, seconds)                # an alert, not a song
        peak = int(np.abs(samples.astype(int)).max())
        assert 20000 < peak < 32767, (tone, peak)                   # loud, never clipped flat
        assert abs(int(samples[0])) < 2500 and abs(int(samples[-1])) < 2500, tone      # no click at either end
        assert tones.render(tone, "low").astype(int).max() < peak / 2                   # the volume setting works
        spectrum = np.abs(np.fft.rfft(samples.astype(float)))
        heard[tone] = (round(seconds, 2), int(np.argmax(spectrum) * tones.RATE / len(samples)))
        assert tones.wav_bytes(tone)[:4] == b"RIFF"
    assert len(set(heard.values())) == 14, heard                    # fourteen different sounds
    # The scream is one long held "ah": sound from start to end with no gap, strongest where a shouted "ah" is.
    scream = tones.render("scream", "high").astype(float)
    window = tones.RATE // 20
    loud = [np.abs(scream[i:i + window]).max() for i in range(window, int(len(scream) * 0.9), window)]
    assert min(loud) > 6000 and len(scream) / tones.RATE >= 2.4
    assert 300 < heard["scream"][1] < 1600
    # The owl is low and the laser high.
    assert heard["owl"][1] < 500 < heard["radar"][1]
    before = deskwatch.tone_folder()
    label, shape = tones.TONES["owl"]
    tones.TONES["owl"] = (label, [shape[0][:4] + (99,) + shape[0][5:]])
    try:
        assert deskwatch.tone_folder() != before
    finally:
        tones.TONES["owl"] = (label, shape)


def test_rangers_is_six_beeps_from_the_file_that_ships():
    """Rangers plays the recording in assets/: six beeps in a second and a half, found wherever the app is installed."""
    import numpy as np
    from quartermaster import tones
    from qmdesk import sounds
    sounds.register()
    assert sounds.RANGERS_FILE.is_file() and tones.name("rangers") == "Rangers"
    raw = sounds.samples("rangers")
    assert 1.4 < len(raw) / tones.RATE < 1.7 and abs(float(np.mean(raw))) < 0.02
    step = tones.RATE // 50
    notes = []
    for i in range(0, len(raw) - step * 2, step):
        part = raw[i:i + step * 2]
        if np.sqrt(np.mean(part ** 2)) > 0.2:
            notes.append(int(np.argmax(np.abs(np.fft.rfft(part * np.hanning(len(part))))) * tones.RATE / len(part)))
    assert 3900 < min(notes) < 4200 and 5200 < max(notes) < 5500      # three pitches, the highest near the end
    assert len(sounds.rangers_samples(48000)) == int(len(raw) * 48000 / tones.RATE)


def test_the_8bit_jingles_sound_like_an_old_sound_chip():
    """Quest chime, Pixel hop and Robo charge are made only of what an old console's chip could play, each is a run
    of separate notes (a jingle, not one tone), and none sits off-centre on the speaker."""
    import numpy as np
    from quartermaster import tones
    from qmdesk import sounds
    sounds.register()
    rate = tones.RATE
    for tone, least in (("quest", 6), ("hop", 4), ("robo", 3), ("hiscore", 6), ("warp", 4)):
        raw = sounds.samples(tone)
        assert abs(float(np.mean(raw))) < 0.02, tone                       # no DC push on the cone
        # Count the notes: the strongest pitch in each 30 ms window, and how often it moves by a semitone or more.
        win = int(rate * 0.03)
        pitches = []
        for i in range(0, len(raw) - win, win):
            seg = raw[i:i + win]
            if np.abs(seg).max() < 0.1:
                continue
            spec = np.abs(np.fft.rfft(seg * np.hanning(win)))
            pitches.append(max(1, int(np.argmax(spec[3:]) + 3)) * rate / win)
        moves = sum(1 for a, b in zip(pitches, pitches[1:]) if abs(math.log2(b / a)) > 1 / 12)
        assert moves >= least, (tone, moves, pitches)
    # Robo charge climbs while it charges: its pitch late in the charge is well above where it starts.
    robo = sounds.samples("robo")
    def top(seg):
        return np.argmax(np.abs(np.fft.rfft(seg * np.hanning(len(seg))))[3:]) + 3
    early, late = robo[int(rate * 0.02):int(rate * 0.12)], robo[int(rate * 0.45):int(rate * 0.55)]
    assert top(late) > 2.5 * top(early)
    # The chip noise is the 15-bit register: it repeats every 32767 clocks and never before.
    noise = sounds._chip_noise(np, 70000, rate, rate)
    assert np.array_equal(noise[:1000], noise[32767:33767]) and not np.array_equal(noise[:1000], noise[100:1100])


def test_the_tone_picker_shows_names_and_keeps_keys(tmp_path):
    from PySide6.QtWidgets import QApplication
    from quartermaster import drive_watch, tones
    from qmdesk import deskwatch
    from qmdesk.settingspage import CheckEditor
    QApplication.instance() or QApplication([])
    deskwatch.register()
    kinds = [(k, drive_watch.NAMES.get(k, k)) for k in drive_watch.TYPES]
    dlg = CheckEditor("Alert me about", kinds, ["flock"], None, sounds={"flock": "scream", "axon": "beep"}, muted=[])
    combo = dlg.tones["flock"]
    assert combo.currentText() == "AAAAAAAA" and combo.currentData() == "scream"
    assert [combo.itemData(i) for i in range(combo.count())] == list(tones.ORDER)
    assert "Crow caw" in [combo.itemText(i) for i in range(combo.count())]
    assert dlg.tones["axon"].currentData() == "beep"            # a tone set by hand is kept, not swapped
    other = next(k for k in drive_watch.TYPES if k not in ("flock", "axon"))
    assert dlg.tones[other].currentData() == drive_watch.DEFAULT_TONES.get(other, "blip")


# The aircraft list: exact types

def test_aircraft_list_in_either_format_gives_the_exact_type(tmp_path):
    import gzip
    from qmdesk import acdb
    lines = ["a061d9;N12345;B738;00;BOEING 737-800;2015;United Airlines"]
    lines += ["ae%04x;;C130;10;LOCKHEED C-130 Hercules;;USAF" % i for i in range(150)]
    source = tmp_path / "aircraft.csv.gz"
    with gzip.open(source, "wt") as out:
        out.write("\n".join(lines) + "\nnot a row\n")
    db = acdb.Aircraft(db=tmp_path / "aircraft.sqlite", sources=(source,))
    assert not db.available() and db.find("a061d9") == {}
    assert db.prepare() and db.available() and db.count == 151
    assert db.find("A061D9") == {"reg": "N12345", "type": "B738", "desc": "BOEING 737-800", "military": 0,
                                 "year": "2015", "owner": "United Airlines"}
    assert db.find("ae0001")["military"] == 1 and db.find("ffffff") == {}
    info = planeid.describe("a061d9", "UAL1234", "A3", "", db.find("a061d9"))
    assert info["model"] == "Boeing 737-800" and info["type_code"] == "B738" and info["what"] == "Boeing 737-800"
    assert "Boeing 737-800" in info["line"]
    assert planeid.describe("ae0001", "", "", "", db.find("ae0001"))["military"]
    # The OpenSky database, with its own columns.
    sky = tmp_path / "opensky.csv"
    rows = ['"icao24","registration","manufacturername","model","typecode","operator","owner","built"']
    rows += ['"%06x","G-%04d","Airbus","A320-214","A320","British Airways","","2010-05-01"' % (0x400000 + i, i)
             for i in range(120)]
    sky.write_text("\n".join(rows) + "\n")
    db2 = acdb.Aircraft(db=tmp_path / "sky.sqlite", sources=(sky,))
    assert db2.prepare()
    assert db2.find("400001") == {"reg": "G-0001", "type": "A320", "desc": "Airbus A320-214", "military": 0,
                                  "year": "2010", "owner": "British Airways"}


def test_plane_detail_says_everything():
    info = planeid.describe("a061d9", "UAL1234", "A3", "1200",
                            {"reg": "N12345", "type": "B738", "desc": "BOEING 737-800", "year": "2015",
                             "owner": "United Airlines"})
    plane = {"code": "a061d9", "km": 12.0, "feet": 34000, "gs": 450, "heading": 270, "rate": -800,
             "squawk": "1200", "info": info, "rssi": -12.5, "messages": 1234, "placed": True}
    text = drivefeeds.plane_detail(plane, False)
    for words in ("UAL1234", "United", "Boeing 737-800", "B738", "Airliner", "built 2015", "reg N12345",
                  "hex A061D9", "United States", "34,000 ft", "450 kt", "270°", "descending 800 ft/min",
                  "12.0 km away", "squawk 1200", "1,234 messages"):
        assert words in text, words


def test_oo_la_la_is_three_sung_syllables_rising_and_the_arcade_ones_are_loud():
    """Oo la la: a long "ooh", then "la" and a higher "LAA", with a dip for each l, sung (its strongest pitch is a
    voice's, not a whistle's). High score and Warp alarm are louder than the earlier 8-bit jingles, as asked."""
    import numpy as np
    from quartermaster import tones
    from qmdesk import sounds
    sounds.register()
    rate = tones.RATE
    voice = sounds.samples("oolala")
    win = int(rate * 0.02)
    level = np.array([np.abs(voice[i:i + win]).max() for i in range(0, len(voice) - win, win)])
    on = level > 0.25
    syllables = sum(1 for i in range(1, len(on)) if on[i] and not on[i - 1]) + int(on[0])
    assert syllables == 3, syllables

    def pitch(start, end):
        seg = voice[int(rate * start):int(rate * end)]
        seg = seg * np.hanning(len(seg))
        # Autocorrelation: the period of the voice, between 150 and 900 Hz.
        corr = np.correlate(seg, seg, "full")[len(seg) - 1:]
        lo, hi = rate // 900, rate // 150
        return rate / (lo + int(np.argmax(corr[lo:hi])))
    oo, la, laa = pitch(0.05, 0.25), pitch(0.86, 1.0), pitch(1.2, 1.4)
    assert 250 < oo < 420 and oo < la < laa < 800, (oo, la, laa)

    def rms(tone):
        x = tones.render(tone, "high").astype(float) / 32767
        return float(np.sqrt(np.mean(x ** 2)))
    for loud in ("hiscore", "warp"):
        assert rms(loud) > 1.6 * max(rms("quest"), rms("hop"), rms("robo")), loud
