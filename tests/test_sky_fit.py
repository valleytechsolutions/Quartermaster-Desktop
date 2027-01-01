"""Aircraft reach the map from one position message when the stick's place is known, planes on the ground are
placed, and nothing is placed that could be somewhere else."""

import math
import os
import random

import pytest
from PySide6.QtWidgets import QApplication

from quartermaster import config, modes, skyview

from qmdesk import enginefit, skyfit
from qmdesk.core import Controller

enginefit.apply()

HERE = (40.0, -105.0)
PLANE = 0xA00001


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def cpr(lat, lon, odd, surface=False):
    """The two 17 bit numbers a transponder sends for a place."""
    span = 90.0 if surface else 360.0
    dlat = span / (59 if odd else 60)
    yz = math.floor(131072 * ((lat % dlat) / dlat) + 0.5)
    rlat = dlat * (yz / 131072.0 + math.floor(lat / dlat))
    dlon = span / max(modes.nl(rlat) - odd, 1)
    xz = math.floor(131072 * ((lon % dlon) / dlon) + 0.5)
    return yz & 0x1FFFF, xz & 0x1FFFF


def frame(address, me, df=17):
    body = bytes([df << 3 | 5, address >> 16, address >> 8 & 255, address & 255]) + me.to_bytes(7, "big")
    return body + modes.syndrome(body + b"\0\0\0").to_bytes(3, "big")


def airborne(address, lat, lon, feet, odd):
    n = (feet + 1000) // 25
    yz, xz = cpr(lat, lon, odd)
    return frame(address, 11 << 51 | (((n & 0x7F0) << 1) | 0x10 | (n & 0xF)) << 36 | odd << 34 | yz << 17 | xz)


def surface(address, lat, lon, odd, movement=30, track=None):
    yz, xz = cpr(lat, lon, odd, surface=True)
    heading = 0 if track is None else 1 << 43 | (round(track * 128 / 360.0) & 0x7F) << 36
    return frame(address, 7 << 51 | movement << 44 | heading | odd << 34 | yz << 17 | xz)


def velocity(address, east_kt, north_kt, delta_feet=0):
    we, ns = (1 << 42) if east_kt < 0 else 0, (1 << 31) if north_kt < 0 else 0
    delta = (abs(delta_feet) // 25 + 1) | (0x80 if delta_feet < 0 else 0) if delta_feet else 0
    return frame(address, 19 << 51 | 1 << 48 | we | (abs(east_kt) + 1) << 32 | ns | (abs(north_kt) + 1) << 21 | delta)


def away(here, km, bearing):
    lat = here[0] + km / 111.32 * math.cos(math.radians(bearing))
    return lat, here[1] + km / (111.32 * math.cos(math.radians(here[0]))) * math.sin(math.radians(bearing))


def test_one_half_and_the_sticks_place_is_enough():
    d = modes.Decoder()
    d.receiver = HERE
    lat, lon = away(HERE, 80, 70)
    d.frame(airborne(PLANE, lat, lon, 31000, 0), 10.0)
    plane = d.planes[PLANE]
    assert not plane.placed and plane.held is not None            # one message alone is held back, as before
    d.frame(airborne(PLANE, lat + 0.001, lon, 31000, 0), 40.0)    # the same half again, half a minute later
    assert plane.placed and modes.distance_km(plane.lat, plane.lon, lat + 0.001, lon) < 0.02
    report = plane.report(40.0)
    assert abs(report["lat"] - (lat + 0.001)) < 5e-5 and report["alt_baro"] == 31000


def test_without_a_place_of_its_own_the_engine_rule_stands():
    d = modes.Decoder()
    lat, lon = away(HERE, 80, 70)
    for i in range(6):                                            # six times the same half: never a place
        d.frame(airborne(PLANE, lat, lon, 31000, 0), 10.0 + i)
    assert not d.planes[PLANE].placed and d.planes[PLANE].held is None
    d.frame(airborne(PLANE, lat, lon, 31000, 1), 17.0)            # both halves: held
    assert not d.planes[PLANE].placed and d.planes[PLANE].held is not None
    d.frame(airborne(PLANE, lat, lon, 31000, 0), 17.5)            # and a third that agrees
    assert d.planes[PLANE].placed and modes.distance_km(d.planes[PLANE].lat, d.planes[PLANE].lon, lat, lon) < 0.02


def test_a_far_plane_waits_for_both_halves_and_is_then_right():
    d = modes.Decoder()
    d.receiver = HERE
    for km in (skyfit.NEAR_KM + 5, 250, 330, 420):
        address = PLANE + int(km)
        lat, lon = away(HERE, km, 200)
        for i in range(4):
            d.frame(airborne(address, lat, lon, 38000, 0), 10.0 + i)
        plane = d.planes[address]
        assert not plane.placed and plane.held is None, km
        d.frame(airborne(address, lat, lon, 38000, 1), 14.5)
        d.frame(airborne(address, lat, lon, 38000, 0), 15.0)
        assert plane.placed and modes.distance_km(plane.lat, plane.lon, lat, lon) < 0.02, km


def test_every_place_given_is_the_true_one():
    """Planes all around, near and far, most messages lost: whatever gets a place is where the plane is."""
    rnd = random.Random(11)
    placed = 0
    for trial in range(300):
        d = modes.Decoder()
        d.receiver = HERE
        km, bearing = rnd.uniform(2, 440), rnd.uniform(0, 360)
        lat, lon = away(HERE, km, bearing)
        t, odd = 0.0, 0
        while t < 90.0:
            t += 0.5
            odd ^= 1
            lat += 0.0009
            if rnd.random() < 0.06:
                d.frame(airborne(PLANE, lat, lon, 36000, odd), t)
                plane = d.planes[PLANE]
                if plane.placed and plane.pos_time == t:
                    placed += 1
                    assert modes.distance_km(plane.lat, plane.lon, lat, lon) < 0.02, (km, bearing)
    assert placed > 300


def test_weak_reception_places_far_more_planes_than_before():
    def share(fit):
        rnd, got = random.Random(3), 0
        for trial in range(200):
            d = modes.Decoder()
            d.receiver = HERE
            lat, lon = away(HERE, rnd.uniform(5, 140), rnd.uniform(0, 360))
            t, odd = 0.0, 0
            while t < 60.0 and not (PLANE in d.planes and d.planes[PLANE].placed):
                t += 0.5
                odd ^= 1
                if rnd.random() < 0.03:
                    if fit:
                        d.frame(airborne(PLANE, lat, lon, 30000, odd), t)
                    else:
                        d.receiver = None           # the engine's own rule: both halves, then a third
                        d.frame(airborne(PLANE, lat, lon, 30000, odd), t)
            got += PLANE in d.planes and d.planes[PLANE].placed
        return got / 200.0
    before, after = share(False), share(True)
    assert after > 0.5 and after > before * 1.8, (before, after)


def test_a_plane_on_the_ground_is_placed_and_says_so():
    assert skyfit.ground_speed(0) is None and skyfit.ground_speed(1) == 0.0 and skyfit.ground_speed(2) == 0.125
    assert skyfit.ground_speed(12) == 1.75 and skyfit.ground_speed(13) == 2.0 and skyfit.ground_speed(38) == 14.5
    assert skyfit.ground_speed(39) == 15.0 and skyfit.ground_speed(93) == 69.0 and skyfit.ground_speed(94) == 70.0
    assert skyfit.ground_speed(108) == 98.0 and skyfit.ground_speed(109) == 100.0 and skyfit.ground_speed(123) == 170.0
    assert skyfit.ground_speed(124) == 175.0 and skyfit.ground_speed(125) is None
    d = modes.Decoder()
    d.receiver = HERE
    lat, lon = away(HERE, 6, 300)                                  # the airport you drive past
    d.frame(surface(PLANE, lat, lon, 0, movement=30, track=90), 5.0)
    plane = d.planes[PLANE]
    assert plane.alt_baro == "ground" and plane.gs == 10.5 and abs(plane.track - 90) < 1.5 and not plane.placed
    d.frame(surface(PLANE, lat, lon + 0.0002, 1, movement=30, track=90), 6.0)
    assert plane.placed and modes.distance_km(plane.lat, plane.lon, lat, lon + 0.0002) < 0.005
    assert plane.report(6.0)["alt_baro"] == "ground"
    # A radar reply with the airfield's altitude does not lift it off the ground.
    d.frame(reply(PLANE, 5400), 6.5)
    d.frame(reply(PLANE, 5400), 7.0)
    assert plane.alt_baro == "ground"
    # A parked plane tells no heading.
    d.frame(surface(PLANE, lat, lon + 0.0002, 0, movement=1), 8.0)
    assert plane.gs == 0.0 and plane.track is None


def test_a_ground_message_from_far_away_is_never_put_a_zone_off():
    """One half read from the stick puts a plane 110 to 230 km away 167 km from where it is, close to you. Both
    halves have to give the same place; whatever is placed, or kept to be placed, is where the plane is."""
    def hear(km, bearing, halves, step):
        d = modes.Decoder()
        d.receiver = HERE
        lat, lon = away(HERE, km, bearing)
        for i, odd in enumerate(halves):
            d.frame(surface(PLANE, lat, lon, odd), 10.0 + i * step)
        plane = d.planes[PLANE]
        for kept in ((plane.lat, plane.lon) if plane.placed else None, plane.held):
            if kept is not None:
                assert modes.distance_km(kept[0], kept[1], lat, lon) < 0.05, (km, bearing, halves)
        return plane.placed

    for bearing in range(0, 360, 5):
        for km in range(86, 235, 4):
            # Both halves, in turn. Past the corner of the half zone around the stick (118 km) there is no telling.
            assert not hear(km, bearing, (0, 1, 0, 1), 1.0) or km < 122, (km, bearing)
            assert not hear(km, bearing, (0, 0, 0), 5.0), (km, bearing)           # a parked plane, one half heard
            assert not hear(km, bearing, (1, 1, 1), 5.0), (km, bearing)
        for km in (1, 20, 50, 80):
            assert hear(km, bearing, (0, 1), 1.0), (km, bearing)                  # near: both halves place it
            assert hear(km, bearing, (1, 0), 5.0), (km, bearing)
            assert not hear(km, bearing, (0, 0, 0), 5.0), (km, bearing)           # and one half alone never does


def test_a_plane_that_lands_far_away_stays_where_it_is():
    """Tracked in the air 150 km away, then it sends the ground message: its own last place is what that is read
    from, not the stick, so it does not jump 167 km to beside you."""
    d = modes.Decoder()
    d.receiver = HERE
    lat, lon = away(HERE, 150, 90)
    for i in range(4):
        d.frame(airborne(PLANE, lat, lon, 3000, i & 1), 1.0 + i)
    plane = d.planes[PLANE]
    assert plane.placed and modes.distance_km(plane.lat, plane.lon, lat, lon) < 0.02
    for i in range(6):
        d.frame(surface(PLANE, lat, lon, i & 1, movement=90), 6.0 + i)
        assert plane.placed and modes.distance_km(plane.lat, plane.lon, lat, lon) < 0.02
    assert plane.alt_baro == "ground"
    # Long after its last place, with only the stick to go by, it is not placed anew: the old place is not moved.
    for i in range(6):
        d.frame(surface(PLANE, lat, lon, i & 1, movement=1), 400.0 + i)
        assert modes.distance_km(plane.lat, plane.lon, lat, lon) < 0.02 and plane.pos_time < 20
    # It takes off: a ground half and an air half are never read as one pair.
    d.frame(surface(PLANE, lat, lon, 0), 500.0)
    d.frame(airborne(PLANE, lat, lon, 500, 1), 500.5)
    d.frame(airborne(PLANE, lat, lon, 500, 0), 501.0)
    d.frame(airborne(PLANE, lat, lon, 500, 1), 501.5)
    assert plane.placed and plane.pos_time == 501.5 and modes.distance_km(plane.lat, plane.lon, lat, lon) < 0.02


def reply(address, feet):
    """A DF4 altitude reply, as a radar gets it: the parity carries the address."""
    n = (feet + 1000) // 25
    ac13 = ((n & 0x7E0) << 2) | ((n & 0x10) << 1) | 0x10 | (n & 0xF)
    body = bytes([4 << 3, 0, ac13 >> 8, ac13 & 255])
    return body + (modes.syndrome(body + b"\0\0\0") ^ address).to_bytes(3, "big")


def test_take_off_and_landing_keep_the_altitude_honest():
    d = skyview._Decoder()                       # the viewer's decoder, which tells of every move
    d.receiver = HERE
    lat, lon = away(HERE, 4, 45)
    d.frame(surface(PLANE, lat, lon, 0, movement=60, track=80), 1.0)
    d.frame(surface(PLANE, lat, lon, 1, movement=80, track=80), 1.5)
    plane = d.planes[PLANE]
    assert plane.placed and plane.alt_baro == "ground"
    assert d.moved and d.moved[-1][1][3] == "ground"                # the viewer heard of the move, on the ground
    # In the air: its speed message first (with the GPS altitude difference), then its position.
    d.frame(velocity(PLANE, 140, 30, delta_feet=175), 3.0)
    assert plane.alt_baro is None and plane.geom_delta == 175 and plane.gs > 140
    d.frame(airborne(PLANE, lat + 0.01, lon + 0.02, 6200, 0), 3.5)
    assert plane.alt_baro == 6200 and plane.placed and plane.pos_time == 3.5
    # It lands again: what it said in the air is not carried onto the ground.
    d.frame(surface(PLANE, lat, lon, 0, movement=70, track=260), 200.0)
    assert plane.alt_baro == "ground" and plane.geom_delta is None and plane.alt_geom is None
    # It has stopped telling of the ground, and radar replies agree on an altitude: that is its altitude again.
    d.frame(reply(PLANE, 7000), 230.0)
    assert plane.alt_baro == "ground"
    d.frame(reply(PLANE, 7025), 231.0)
    assert plane.alt_baro == 7025


def test_the_aircraft_page_draws_what_the_real_viewer_decodes(app, tmp_path):
    from qmdesk.window import MainWindow

    class Gps:
        def snapshot(self):
            return {"valid": True, "latitude": HERE[0], "longitude": HERE[1], "age_seconds": 0.5, "hdop": 1.0,
                    "satellites": 9, "status": "fix", "source": "test", "fix_mode": 3}

    clock = [100.0]
    # Not the demo, so it gets a settings file of its own and a country already chosen: nothing is guessed and
    # saved, and nothing of the settings of whoever runs this is read.
    ctl = Controller(cfg=dict(config.load(os.devnull), country_set=True), gps=Gps(), root=tmp_path, demo=False,
                     config_path=tmp_path / "config.json")
    w = MainWindow(ctl, splash=False)
    w.resize(1100, 700)
    w.show()
    try:
        sky = skyview.Viewer(tmp_path, ctl.gps, drive=lambda: None, dongles=lambda: [], threads=False,
                             mono=lambda: clock[0], diy=True)
        ctl.sky = sky
        air, ground, quiet = away(HERE, 30, 120), away(HERE, 3, 200), 0xA00003

        def hear(raw):
            clock[0] += 0.5
            sky.take([b"*" + raw.hex().encode() + b";\r"], clock[0])
            sky._drain()
        hear(airborne(PLANE, air[0], air[1], 12000, 0))
        hear(airborne(PLANE, air[0], air[1], 12000, 0))            # two of the same half, nothing else
        hear(surface(PLANE + 1, ground[0], ground[1], 1, movement=20, track=10))
        hear(surface(PLANE + 1, ground[0], ground[1], 0, movement=20, track=10))
        hear(velocity(quiet, 200, 200))                            # one that never tells where it is
        hear(velocity(quiet, 200, 200))
        page = w.pages["Aircraft"]
        page.stopped = True                                         # this test brings its own viewer
        w.open_page("Aircraft")
        page.refresh()
        drawn = {p[0]: p for p in page.map.planes}
        assert set(drawn) == {"a00001", "a00002"}
        assert modes.distance_km(drawn["a00001"][1], drawn["a00001"][2], air[0], air[1]) < 0.02
        assert drawn["a00002"][4] == 0                              # on the ground: drawn in the lowest colour
        assert "3 aircraft" in page.count.text() and "2 on the map" in page.count.text()
        assert "1 with no position yet" in page.count.text()
        from qmdesk.skylist import ROW
        rows = {page.list.item(r).text(): page.list.item(r).data(ROW) for r in range(page.list.count())}
        assert rows["N1A"]["high"] == "On the ground"               # N1A is what a00002 is registered as
        silent = next(r for r in rows.values() if r["code"] == "a00003")
        assert silent["far"] == "no position yet" and silent["bearing"] is None
        page.map.grab()
        # Every plane and you fit in the map, the labels too.
        for code, lat, lon, *_ in page.map.planes:
            pt = page.map.to_screen(lat, lon)
            assert 20 <= pt.x() <= page.map.width() - 20 and 20 <= pt.y() <= page.map.height() - 20
        # What the pane says of one with no place: never that it sent none, which nobody can know.
        from qmdesk import skypage
        from qmdesk.drivefeeds import sky_planes
        rows = {r["code"]: r for r in sky_planes(sky, HERE, clock[0])}

        def where(row, now):
            return {name: words for name, words, _colour in dict(skypage.plane_facts(row, False, now))["WHERE"]}
        said = where(rows["a00003"], clock[0])
        assert said["Position"].startswith("not known yet. Many military") and "Position heard" not in said
        # One that was on the map and went quiet about its place: said as that, beside how long ago it was.
        clock[0] += 130
        hear(velocity(PLANE, 200, 200))                             # still heard, with no word of where
        row = next(r for r in sky_planes(sky, HERE, clock[0]) if r["code"] == "a00001")
        assert row["lat"] is None and row["at"] is not None
        said = where(row, clock[0])
        assert said["Position"] == "not known now: its last one is too old to show"
        assert said["Position heard"].startswith("2 min")
    finally:
        ctl.sky = None
        w.close()
        ctl.close()


def test_one_plane_and_no_gps_does_not_zoom_into_nothing(app, tmp_path):
    from qmdesk.window import MainWindow

    class Gps:
        def snapshot(self):
            return {"valid": False, "status": "no_fix", "source": "none"}

    clock = [100.0]
    # Not the demo, so it gets a settings file of its own and a country already chosen: nothing is guessed and
    # saved, and nothing of the settings of whoever runs this is read.
    ctl = Controller(cfg=dict(config.load(os.devnull), country_set=True), gps=Gps(), root=tmp_path, demo=False,
                     config_path=tmp_path / "config.json")
    w = MainWindow(ctl, splash=False)
    w.resize(1100, 700)
    w.show()
    try:
        sky = skyview.Viewer(tmp_path, ctl.gps, drive=lambda: None, dongles=lambda: [], threads=False,
                             mono=lambda: clock[0], diy=True)
        ctl.sky = sky
        lat, lon = away(HERE, 30, 120)
        for i in range(4):
            clock[0] += 0.5
            sky.take([b"*" + airborne(PLANE, lat, lon, 12000, i & 1).hex().encode() + b";\r"], clock[0])
            sky._drain()
        page = w.pages["Aircraft"]
        page.stopped = True
        w.open_page("Aircraft")
        page.refresh()
        assert len(page.map.planes) == 1 and page.map.zoom <= 10
    finally:
        ctl.sky = None
        w.close()
        ctl.close()
