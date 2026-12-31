"""The RTL-SDR tab (0.2.41): the side bar item under its new name, aircraft heard outside a wardrive saved for
WDGWars and Wardrift, planes that glide on both maps, the stick's reach, routes and photos looked up for the plane
picked, and the bug sweep (a place marked clean, and what is new elsewhere)."""

import gzip
import json
import os
import time
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication

from quartermaster import adsb, config, skyview, uploads
from qmdesk import airinfo, airlog, drivefeeds, sdrcheck, sdrset, spectrum
from qmdesk.core import Controller
from qmdesk.sdrpage import NAME

NOW = 1_764_650_000.0           # 2025-12-02, a believable clock
HERE = (40.0, -105.0)


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def ctl(tmp_path):
    sdrcheck.forget()
    controller = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    yield controller
    controller.demo = True
    controller.drive = None
    controller.close()
    sdrset.load({})
    sdrcheck.forget()


class Viewer:
    """Stands in for skyview.Viewer: the planes it holds, its own clock, shared or not."""

    def __init__(self):
        self.seen, self.shared, self.clock = {}, False, [1000.0]
        self.mono = lambda: self.clock[0]

    def status(self):
        return {"shared": self.shared, "state": "running"}

    def here(self, fix=None):
        fix = fix or {}
        return (fix["latitude"], fix["longitude"]) if fix.get("valid") else None

    def planes(self, order="near", here=None):
        return [(seen, None, None) for seen in self.seen.values()]

    def hear(self, code, lat=None, lon=None, flight="UAL123", alt=31000, gs=450.0, track=90.0, rssi=-12.0):
        now = self.clock[0]
        seen = self.seen.get(code) or skyview.Seen(code, now)
        seen.flight, seen.alt_baro, seen.gs, seen.track, seen.rssi, seen.last = flight, alt, gs, track, rssi, now
        seen.squawk, seen.category = "1200", "A3"
        if lat is not None:
            seen.lat, seen.lon, seen.pos_time = lat, lon, now
        self.seen[code] = seen
        return seen


def fix(valid=True, lat=HERE[0], lon=HERE[1]):
    return {"valid": valid, "latitude": lat, "longitude": lon, "age_seconds": 0,
            "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(NOW))}


def a_log(tmp_path, viewer, gps=None, **kw):
    clock = kw.pop("clock", None) or [NOW]
    log = airlog.AirLog(tmp_path / "logs", lambda: viewer[0], gps or (lambda: fix()), clock=lambda: clock[0],
                        threads=False, **kw)
    return log, clock


# Aircraft heard outside a wardrive

def test_planes_heard_on_the_tab_become_a_file_wdgwars_and_wardrift_take(tmp_path):
    v = Viewer()
    viewer = [v]
    log, clock = a_log(tmp_path, viewer)
    v.hear("a1b2c3", 40.3, -104.8)
    v.hear("ae0001", flight="RCH871")              # no position yet: still counted, as a wardrive does
    log.step()
    st = log.status()
    assert st["logging"] and st["aircraft"] == 2 and st["file"].endswith(".aircraft.json.gz")
    v.clock[0] += 5
    v.hear("a1b2c3", 40.1, -104.95)                # closer
    log.step()
    viewer[0] = None                               # Stop listening: the file is finished
    log.step()
    saved = list((tmp_path / "logs").glob(adsb.FILE_GLOB))
    assert len(saved) == 1 and log.status()["saved"] == 1 and not log.status()["logging"]
    data = adsb.load(saved[0])
    planes = {p["hex"]: p for p in data["aircraft"]}
    assert set(planes) == {"a1b2c3", "ae0001"}
    near = planes["a1b2c3"]
    assert (near["lat"], near["lon"]) == (40.1, -104.95) and near["flight"] == "UAL123" and near["alt_baro"] == 31000
    assert planes["ae0001"]["flight"] == "RCH871" and "lat" not in planes["ae0001"]
    assert adsb.summary_path(saved[0]).exists()
    # The uploader picks it up for WDGWars and Wardrift only, as a wardrive's.
    up = uploads.Uploader(tmp_path, {}, active=lambda: None)
    assert saved[0] in up.logs() and set(uploads.sites(saved[0].name)) == {"wdgwars", "wardrift"}
    body = json.loads(gzip.decompress(next(adsb.batches(data, NOW + 60))))
    assert len(body["aircraft"]) == 2 and body["now"] == NOW + 60
    # Nothing hidden is left behind.
    assert not list((tmp_path / "logs").glob(".*"))


def test_nothing_is_kept_while_a_wardrive_logs_the_planes_itself(tmp_path):
    v = Viewer()
    v.shared = True
    log, _clock = a_log(tmp_path, [v])
    v.hear("a1b2c3", 40.3, -104.8)
    log.step()
    assert not log.status()["logging"] and not (tmp_path / "logs").exists()


def test_a_wardrive_taking_the_stick_finishes_the_file_first(tmp_path):
    v = Viewer()
    log, _clock = a_log(tmp_path, [v])
    v.hear("a1b2c3", 40.3, -104.8)
    log.step()
    v.shared = True                                # now reading the wardrive's receiver
    v.clock[0] += 5
    v.hear("a1b2c4", 40.2, -104.8)
    log.step()
    saved = list((tmp_path / "logs").glob(adsb.FILE_GLOB))
    assert len(saved) == 1 and [p["hex"] for p in adsb.load(saved[0])["aircraft"]] == ["a1b2c3"]


def test_a_long_watch_is_saved_hour_by_hour_and_a_journal_survives_a_crash(tmp_path):
    v = Viewer()
    log, clock = a_log(tmp_path, [v], roll=3600, journal_every=0)
    v.hear("a1b2c3", 40.3, -104.8)
    log.step()
    journals = list((tmp_path / "logs").glob(adsb.JOURNAL_GLOB))
    assert len(journals) == 1                      # on disk already: a power cut loses none of it
    # A crash: the next listen finishes it.
    v2 = Viewer()
    log2, _ = a_log(tmp_path, [v2])
    v2.hear("a00002", 40.0, -104.0)
    log2.step()
    assert len(list((tmp_path / "logs").glob(adsb.FILE_GLOB))) == 1
    log2.finish()
    assert len(list((tmp_path / "logs").glob(adsb.FILE_GLOB))) == 2
    # An hour on, the first log rolls over into a file and starts another.
    clock[0] += 3601
    v.clock[0] += 3601
    v.hear("a1b2c3", 40.31, -104.8)
    log.step()
    assert len(list((tmp_path / "logs").glob(adsb.FILE_GLOB))) >= 2
    names = sorted(p.name for p in (tmp_path / "logs").glob(adsb.FILE_GLOB))
    assert len(set(names)) == len(names)


def test_no_clock_no_file(tmp_path):
    v = Viewer()
    gps = lambda: {"valid": False}
    log, clock = a_log(tmp_path, [v], gps=gps, clock=[1000.0])     # the clock of a Pi with no battery
    v.hear("a1b2c3", 40.3, -104.8)
    log.step()
    assert not log.status()["logging"]


def test_the_controller_keeps_the_tabs_own_planes_only(ctl):
    ctl.demo = False
    ctl.sky = object()
    assert ctl._sky_to_log() is ctl.sky
    ctl.prefs["sky_log"] = False
    assert ctl._sky_to_log() is None
    ctl.prefs["sky_log"] = True
    ctl.sky_by_drive = object()                    # opened by a wardrive for its map
    assert ctl._sky_to_log() is None
    ctl.sky = ctl.sky_by_drive = None
    ctl.demo = True


# The side bar item

def test_the_page_is_rtl_sdr_and_its_old_name_still_opens_it(ctl, app):
    from qmdesk.window import MainWindow
    w = MainWindow(ctl, splash=False)
    try:
        assert NAME == "RTL-SDR" and NAME in w.navs and "ADS-B" not in w.navs
        hub = w.pages[NAME]
        assert w.pages["ADS-B"] is hub and "ADS-B" in w.pages
        w.open_page("ADS-B")
        assert w.stack.currentWidget() is hub and w.navs[NAME].isChecked() and w.title.text() == "RTL-SDR"
    finally:
        w.close()


# Planes that glide

def test_a_plane_glides_and_slides_to_a_new_position_instead_of_hopping():
    g = drivefeeds.Glide()
    plane = {"code": "a1b2c3", "lat": 40.0, "lon": -105.0, "at": 0.0, "gs": 400.0, "heading": 90.0}
    first = g.spot(plane, 0.0)
    later = g.spot(plane, 2.0)
    assert later[1] > first[1] and abs(later[0] - first[0]) < 1e-6      # carried east at its speed
    metres = drivefeeds.metres_off(0, later[1] - first[1], 40.0)
    assert 400 < metres < 420                                           # 400 kt for 2 s is 411 m
    # The next position puts it 300 m further north: it slides there over EASE_SECONDS, never in one frame.
    moved = dict(plane, lat=40.0027, lon=later[1], at=2.0)
    step = g.spot(moved, 2.1)
    assert drivefeeds.metres_off(step[0] - later[0], step[1] - later[1], 40.0) < 80
    assert g.easing(2.1)
    settled = g.spot(moved, 2.0 + drivefeeds.EASE_SECONDS + 0.1)
    target = drivefeeds.ahead(moved, 2.0 + drivefeeds.EASE_SECONDS + 0.1)
    assert settled == pytest.approx(target) and not g.easing(4.0)
    # A position far off, or a map not drawn for a while, is simply drawn where it is.
    far = dict(plane, lat=41.0, at=5.0)
    assert g.spot(far, 5.0) == pytest.approx(drivefeeds.ahead(far, 5.0))
    g.keep(set())
    assert not g.state


def test_the_reach_outline_keeps_the_furthest_plane_each_way():
    from qmdesk.skypage import Reach
    r = Reach()
    r.add(10, 50.0, 40.4, -105.0)
    r.add(12, 80.0, 40.7, -105.0)                  # further, same slice
    r.add(100, 30.0, 40.0, -104.6)
    assert r.outline() == []                       # two directions are no outline yet
    r.add(200, 60.0, 39.5, -105.2)
    assert r.outline() == [(40.7, -105.0), (40.0, -104.6), (39.5, -105.2)] and r.furthest() == 80.0
    r.add(None, 10, 1, 1)
    assert len(r.far) == 3


def test_the_aircraft_tab_draws_gliding_planes_and_says_where_they_are_saved(ctl, app, tmp_path):
    from qmdesk.skypage import AircraftPage
    page = AircraftPage(ctl)
    page.resize(960, 560)
    page.show()
    ctl.sky_open()
    try:
        deadline = time.time() + 5
        while time.time() < deadline and not page.map.planes:
            page.refresh()
            app.processEvents()
            time.sleep(0.05)
        assert page.map.planes and page.map.motion
        code = page.map.planes[0][0]
        spot = page.map.spot(code, page.map.planes[0][1], page.map.planes[0][2])
        assert spot is not None
        assert page.map._flying.isActive() == any(r.get("gs") for r in page.map.motion.values())
        page.map.repaint()
    finally:
        ctl.sky_close()
        page.refresh()
        page.close()
    assert not page.map.motion


# Planes not on the map: why, said on it; a bad plane; listening back after a wardrive

def test_the_map_says_why_no_plane_is_on_it():
    from qmdesk.skypage import Pulse, QUIET_SECONDS, empty_map_words
    on = {"listening": True, "raw": True}
    assert empty_map_words({"listening": False}, True, 0, 0, 0, HERE) == ""
    assert empty_map_words(on, True, 5, 3, 3, HERE) == ""                     # planes shown: nothing to say
    assert "filter" in empty_map_words(on, False, 5, 3, 0, HERE)
    assert empty_map_words(on, False, 4, 0, 0, HERE).startswith("4 aircraft heard, none has sent its position")
    assert "GPS" in empty_map_words(on, False, 4, 0, 0, None)
    assert empty_map_words(on, False, 0, 0, 0, HERE).startswith("Listening for aircraft")
    assert "antenna" in empty_map_words(on, True, 0, 0, 0, HERE)
    # A stick that hears nothing for QUIET_SECONDS is quiet; one message in that time is not.
    pulse, sky = Pulse(), object()
    for t in range(0, QUIET_SECONDS + 2, 2):
        pulse.add(sky, 7, 100.0 + t)
    assert pulse.quiet()
    pulse.add(sky, 8, 100.0 + QUIET_SECONDS + 3)
    assert not pulse.quiet()
    pulse.add(object(), 0, 200.0)                                               # a new listen starts again
    assert not pulse.quiet() and len(pulse.marks) == 1


def test_one_plane_that_cannot_be_drawn_leaves_the_others_on_the_map(app, monkeypatch):
    from quartermaster import faults
    from qmdesk.skypage import SkyMap
    told = []
    monkeypatch.setattr(faults, "note", lambda *a, **k: told.append(a))
    m = SkyMap()
    m.resize(400, 300)
    m.set_position(HERE[0], HERE[1], 0, center=True)
    drawn = []
    real = m._draw_plane

    def draw(p, plane, *rest):
        if plane[0] == "bad":
            raise ValueError("garbled")
        drawn.append(plane[0])
        return real(p, plane, *rest)
    monkeypatch.setattr(m, "_draw_plane", draw)
    m.planes = [("bad", 40.0, -105.0, 90, 1000, "BAD", []),
                ("a1b2c3", 40.01, -105.0, 90, 31000, "UAL123", [(40.0, -105.1), (40.005, -105.05)])]
    m.grab()
    m.grab()
    assert drawn and set(drawn) == {"a1b2c3"} and len(told) == 1
    m.planes, m.hint = [], "Listening for aircraft."
    m.grab()                                                                    # the hint draws on an empty map


def test_listening_comes_back_after_the_wardrive_that_took_the_stick(ctl, monkeypatch):
    class Own:
        proc = object()
        stopped = False

        def status(self):
            return {"shared": False}

        def stop(self):
            self.stopped = True
    own = Own()
    ctl.demo, ctl.sky = False, own
    ctl.cfg["adsb"] = "auto"                        # as installed (the demo turns it off for its own drives)
    monkeypatch.setattr(ctl, "sky_open", lambda for_drive=None: setattr(ctl, "sky", "reopened"))
    ctl._free_first_stick()
    assert own.stopped and ctl.sky is None and ctl._sky_resume
    ctl._resume_sky()
    assert ctl.sky == "reopened" and not ctl._sky_resume
    # Stop listening pressed during the drive: it stays stopped.
    ctl.sky, ctl._sky_resume = None, True
    ctl.sky_close(by_user=True)
    ctl._resume_sky()
    assert ctl.sky is None
    ctl.demo = True


def test_aircraft_are_heard_at_the_most_gain_once_and_a_gain_picked_later_stays(ctl):
    ctl.prefs.set("sdr_defaults", 0)
    ctl.prefs.set("adsb_gain", "auto")
    ctl._sdr_defaults()
    assert ctl.prefs["adsb_gain"] == "max"
    ctl.prefs.set("adsb_gain", "auto")                                          # picked on the Stick tab
    ctl._sdr_defaults()
    assert ctl.prefs["adsb_gain"] == "auto"


# Following a plane, and planes coloured by what they are

def test_planes_are_coloured_by_what_they_are_and_military_is_green():
    from qmdesk import planeid, theme
    from qmdesk.skypage import TYPE_GROUPS, legend_html, plane_color, type_group
    airliner = planeid.describe("a1b2c3", "UAL123", "A3")
    assert type_group(airliner) == "airliner" and plane_color(airliner, 31000) == theme.BLUE
    assert type_group(planeid.describe("a1b2c4", "N123AB", "A1")) == "light"
    assert type_group(planeid.describe("a1b2c5", "", "A7")) == "heli"
    assert type_group(planeid.describe("a1b2c6", "", "A6")) == "jet"
    assert type_group(planeid.describe("a1b2c7", "", "B6")) == "other"
    assert type_group(planeid.describe("a1b2c8", "DAL55", "")) == "airliner"        # an airline's callsign
    assert type_group({"model": "Robinson R44 Raven"}) == "heli"
    assert type_group(planeid.describe("a1b2c9", "", "")) == "unknown"
    military = planeid.describe("ae1234", "RCH123", "A5")
    assert military["military"] and plane_color(military, 30000) == theme.MILITARY == theme.GREEN
    assert plane_color(military, 30000, by_altitude=True) == theme.GREEN              # green either way
    hijack = planeid.describe("a1b2c3", "UAL123", "A3", squawk="7500")
    assert plane_color(hijack, 30000) == theme.RED
    assert plane_color(airliner, 1000, by_altitude=True) != theme.MILITARY             # no low plane looks military
    # Every colour in use is told in the legend, and no two kinds share one.
    colors = [plane_color({"family": f}, 0) for f in ("large", "fast", "light", "heli", "drone")]
    assert len(set(colors + [theme.MILITARY, theme.RED, theme.CYAN])) == 8
    assert all(words.lower() in legend_html().lower() for _k, words, _c in TYPE_GROUPS)
    assert "ft" in legend_html(by_altitude=True)


def test_a_plane_tapped_in_the_list_is_followed_on_the_map_until_it_is_gone(ctl, app):
    from qmdesk.skypage import AircraftPage
    page = AircraftPage(ctl)
    page.resize(1100, 640)
    page.show()
    ctl.sky_open()
    try:
        deadline = time.time() + 5
        while time.time() < deadline and not page.map.planes:
            page.refresh()
            app.processEvents()
            time.sleep(0.05)
        assert page.map.planes and page.follow_bar.isHidden()
        code = page.map.planes[0][0]
        row = page.codes.index(code)
        page.map.zoom = 6
        page.list.itemClicked.emit(page.list.item(row))    # a tap on its row
        app.processEvents()
        assert page.map.selected == code and page.map.chase and page.map.zoom >= page.PICK_ZOOM
        plane = next(p for p in page.map.planes if p[0] == code)
        spot = page.map.spot(code, plane[1], plane[2])
        assert page.map.center == pytest.approx(spot, abs=0.05)
        assert not page.follow_bar.isHidden() and "Following" in page.follow_title.text()
        assert page.panel.currentIndex() == 1 and page.head.row["code"] == code       # everything about it
        assert plane[10]                               # its altitude, speed and distance on the map
        page.map.grab()
        page.refresh()
        assert page.panel.currentIndex() == 1 and page.map.selected == code    # kept as the list fills again
        # Looking around by hand lets the plane go for a while; the map comes back to it, not to every plane.
        page.map.user_moved()
        assert not page.map.chase
        page.map._come_back()
        assert page.map.chase and not page.map.following
        # Stop following: every plane again.
        page._unpick()
        assert page.map.selected is None and page.map.following and page.follow_bar.isHidden()
        assert page.panel.currentIndex() == 0
        # A plane no longer heard is let go by itself.
        page.map.selected, page.map.chase, page._chosen_name = "ffffff", True, "GONE1"
        page.refresh()
        assert page.map.selected is None and not page.map.chase and page.map.following
    finally:
        ctl.sky_close()
        page.refresh()
        page.close()


# Routes and photos

ROUTE = json.dumps({"response": {"flightroute": {
    "callsign": "UAL123", "airline": {"name": "United Airlines", "country": "United States"},
    "origin": {"name": "Denver International Airport", "iata_code": "DEN", "icao_code": "KDEN",
               "municipality": "Denver", "country_name": "United States", "latitude": 39.86, "longitude": -104.67},
    "destination": {"name": "John F Kennedy International Airport", "iata_code": "JFK", "icao_code": "KJFK",
                    "municipality": "New York", "country_name": "United States"}}}}).encode()
AIRCRAFT = json.dumps({"response": {"aircraft": {
    "type": "737 MAX 9", "icao_type": "B39M", "manufacturer": "Boeing", "mode_s": "A1B2C3",
    "registration": "N37522", "registered_owner": "United Airlines", "registered_owner_country_name":
    "United States", "url_photo_thumbnail": None}}}).encode()
PHOTOS = json.dumps({"photos": [{"id": "1", "thumbnail": {"src": "https://t.plnspttrs.net/1_280.jpg"},
                                 "thumbnail_large": {"src": "https://t.plnspttrs.net/1_280.jpg"},
                                 "link": "https://www.planespotters.net/photo/1", "photographer": "A. Spotter"}]}).encode()
JPEG = b"\xff\xd8\xff\xe0" + b"\0" * 64


def test_what_the_sites_answer_is_read_and_a_strange_answer_gives_nothing():
    route = airinfo.read_route(ROUTE)
    assert route["origin"]["code"] == "DEN" and route["destination"]["city"] == "New York"
    assert route["airline"] == "United Airlines" and airinfo.route_words(route) == "DEN Denver → JFK New York"
    plane = airinfo.read_aircraft(AIRCRAFT)
    assert plane["registration"] == "N37522" and plane["type_code"] == "B39M" and plane["photo"] == ""
    photo = airinfo.read_photo(PHOTOS)
    assert photo == {"src": "https://t.plnspttrs.net/1_280.jpg", "link": "https://www.planespotters.net/photo/1",
                     "by": "A. Spotter"}
    for junk in (b"", b"[]", b"{}", b'{"response": "unknown callsign"}', b"<html>", b'{"photos": [{"x": 1}]}',
                 b'{"photos": [{"thumbnail": {"src": "http://not-https"}}]}'):
        assert airinfo.read_route(junk) is None and airinfo.read_aircraft(junk) is None
        assert airinfo.read_photo(junk) is None


def test_a_picked_plane_is_looked_up_once_and_kept(tmp_path):
    asked = []
    answers = {airinfo.ROUTE_URL % "UAL123": (200, ROUTE), airinfo.AIRCRAFT_URL % "a1b2c3": (200, AIRCRAFT),
               airinfo.PHOTO_URL % "a1b2c3": (200, PHOTOS), "https://t.plnspttrs.net/1_280.jpg": (200, JPEG)}

    def fetch(url, limit=0):
        asked.append(url)
        return answers.get(url, (404, b""))
    clock = [NOW]
    look = airinfo.Lookup(tmp_path / "airinfo", fetch=fetch, clock=lambda: clock[0], threads=False)
    assert look.get("a1b2c3", "UAL123 ") == (None, None, None)           # asked for, not waited on
    look._work()
    route, plane, photo = look.get("a1b2c3", "UAL123")
    assert route["origin"]["code"] == "DEN" and plane["registration"] == "N37522"
    assert photo["by"] == "A. Spotter" and open(photo["file"], "rb").read() == JPEG
    count = len(asked)
    look.get("a1b2c3", "UAL123")
    look._work()
    assert len(asked) == count                                          # kept: nothing asked twice
    # Kept on disk too, for the next run of the app and with no signal.
    again = airinfo.Lookup(tmp_path / "airinfo", fetch=lambda *a: pytest.fail("asked again"),
                           clock=lambda: clock[0], threads=False)
    assert again.get("a1b2c3", "UAL123")[0]["destination"]["code"] == "JFK"
    # Not known (404) is kept as such; a site out of reach is tried again a little later, not hours.
    look.get("a00001", "")
    look._work()
    assert look.known["aircraft:a00001"][1] is None

    def down(url, limit=0):
        raise OSError("no network")
    off = airinfo.Lookup(tmp_path / "other", fetch=down, clock=lambda: clock[0], threads=False)
    off.get("a00002", "")
    off._work()
    assert "aircraft:a00002" not in off.known and "aircraft:a00002" in off.failed
    off.get("a00002", "")
    assert not off._queue                                               # not hammered
    clock[0] += airinfo.RETRY_SECONDS + 1
    off.get("a00002", "")
    assert off._queue


def test_the_details_show_the_route_the_photo_and_fill_gaps_from_online():
    from qmdesk import planeid
    from qmdesk.skypage import facts_html, plane_facts
    info = planeid.describe("4ca123", "UAL123", "A3", "1200", {})      # Irish: no registration from the address
    row = {"code": "4ca123", "info": info, "squawk": "1200", "feet": 31000, "gs": 450, "rate": 0, "lat": 40.1,
           "lon": -104.9, "km": 12.0, "heading": 90, "category": "A3"}
    route, plane = airinfo.read_route(ROUTE), airinfo.read_aircraft(AIRCRAFT)
    groups = dict(plane_facts(row, False, None, (route, plane, None)))
    flight = {name: value for name, value, _c in groups["FLIGHT"]}
    assert flight["Route"] == "DEN Denver → JFK New York" and flight["Airline"] == "United Airlines"
    who = {name: value for name, value, _c in groups["WHO"]}
    assert who["Registration"] == "N37522" and who["Type"] == "Boeing 737 MAX 9"
    us = dict(row, code="a1b2c3", info=planeid.describe("a1b2c3", "UAL123", "A3", "1200", {}))
    who = {name: value for name, value, _c in dict(plane_facts(us, False, None, (route, plane, None)))["WHO"]}
    assert who["Registration"] == us["info"]["registration"]           # what the address says is kept
    photo = Path("/tmp/x.jpg").resolve()                               # absolute on Windows too (C:\\tmp\\x.jpg)
    text = facts_html(row, False, None, (route, plane, {"file": str(photo), "by": "A. Spotter",
                                                         "link": "https://www.planespotters.net/photo/1"}))
    assert photo.as_uri() in text and "A. Spotter" in text and "planespotters.net/photo/1" in text
    assert "FLIGHT" not in dict(plane_facts(row, False))                # nothing looked up: no empty group


# The bug sweep

def test_what_is_new_since_the_place_marked_clean():
    freqs = np.linspace(100e6, 200e6, 200)
    clean = np.full(200, -40.0)
    clean[50] = -10.0                              # a station that was there already
    now = clean.copy() + np.random.default_rng(1).normal(0, 0.5, 200)
    now[50] = -9.0                                 # the same station: not new
    now[120] = -15.0                               # a transmitter that was not there: new, 25 dB up
    now[160] = -33.0                               # 7 dB up, still near the noise: not new
    found = spectrum.new_signals(now, clean, freqs)
    assert [f["cell"] for f in found] == [120] and found[0]["over"] == pytest.approx(25.0, abs=1.5)
    assert spectrum.new_signals(now, clean[:10], freqs) == [] and spectrum.new_signals(None, clean, freqs) == []


def test_a_clean_place_is_kept_for_its_band_only(tmp_path):
    path = tmp_path / "spectrum" / "clean.json"
    kept = spectrum.Clean(path)
    row = np.arange(500, dtype=float)
    kept.mark(25e6, 525e6, 1e6, row, now=NOW)
    again = spectrum.Clean(path)
    got, when = again.get(25e6, 525e6, 1e6, 500)
    assert np.allclose(got, row) and when == NOW
    assert again.get(525e6, 1025e6, 1e6, 500) == (None, None)
    again.forget(25e6, 525e6, 1e6, 500)
    assert spectrum.Clean(path).get(25e6, 525e6, 1e6, 500) == (None, None)


def test_the_bug_sweep_bands_cover_the_stick_and_listen_by_frequency():
    sweeps = [spectrum.BAND[key] for key in spectrum.SWEEP_BANDS]
    assert [(lo, hi) for _n, lo, hi, _m, _r in sweeps] == [(25.0, 525.0), (525.0, 1025.0), (1025.0, 1525.0)]
    assert spectrum.tune_for(121.5e6, "sweep1") == ("121.5", "am")
    assert spectrum.tune_for(98.1e6, "sweep1") == ("98.1", "wbfm")
    assert spectrum.tune_for(433.92e6, "sweep1") == ("433.92", "fm")


def test_the_spectrum_tab_marks_a_place_clean_and_lists_what_is_new(ctl, app):
    from qmdesk.spectrumpage import CLEAN_SWEEPS, SpectrumPage
    from qmdesk import sdrtools
    page = SpectrumPage(ctl)
    page.resize(960, 560)
    page.show()
    toasts = []
    page.window().toast = lambda words, *a: toasts.append(words)
    assert ctl.start_spectrum(88_000_000, 108_000_000, band="fm",
                              launcher=spectrum.demo_launcher(gap=0.01), which=lambda n: n) == ""
    try:
        deadline = time.time() + 10
        while ctl.spectrum.data.sweeps < CLEAN_SWEEPS and time.time() < deadline:
            time.sleep(0.02)
        page.refresh()
        page.toggle_clean()
        assert "Marked clean" in toasts[-1] and page.b_clean.text() == "Forget clean"
        data = ctl.spectrum.data
        assert page.clean.get(data.lo, data.hi, data.bin, data.count)[0] is not None
        page._drawn = (None, -1)
        page._draw()
        assert page.list_title.text() == "NEW HERE" and page.chart.clean is not None
        page.toggle_clean()
        page._draw()
        assert page.b_clean.text() == "Mark clean" and page.list_title.text() == "STRONGEST"
    finally:
        sdrtools.stop_spectrum(ctl)
        page.close()
