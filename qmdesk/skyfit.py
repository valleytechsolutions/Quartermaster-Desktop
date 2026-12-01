"""Aircraft get a place on the map sooner: one position message is enough when the stick's own place is known,
and planes on the ground are placed too.

A plane sends its position in two halves, an "even" and an "odd" message, a few times a second. The engine's
decoder (modes.py) needs both halves heard within ten seconds, and then a third message that agrees, before it
gives the plane a place. With a small antenna in a car or indoors most of those messages are lost: the plane is
heard, its altitude and speed are listed, and it never reaches the map.

Each half alone says where the plane is inside a zone at least 360 nautical miles (667 km) wide. A half that
reads as within NEAR_KM (150 km) of the stick could otherwise only be a plane more than 517 km away, which is past
the horizon even for one at 50,000 ft, so it can only be in that one zone: the answer is exact, the same one a
readsb or dump1090 gives once it is told where it stands. A place found this way is still held back until a second
message agrees with it, as before, and both halves heard together still come first and correct it.

A plane taxiing or parked tells its place in another message, with zones a quarter the size (167 km), that the
engine skips. One half of that read from the stick would put a plane 110 to 230 km away a whole zone off, and such
a plane is heard now and then (from a hill, or one that sends the ground message while it flies). So it is read
from where the plane itself was a moment ago, or from the stick when both halves, each read alone, give the same
place: a zone off, the two are 2.8 km apart or more. Its altitude is then "ground", as a readsb says it.

Kept apart from the engine (tools/sync-engine.sh), and put in place by enginefit.apply().
"""

import math

from quartermaster import modes

NEAR_KM = 150.0             # a 667 km zone, less the 517 km no plane is heard beyond (the horizon at 50,000 ft)
GROUND_AFTER_S = 120.0      # its own last place serves for this long: it cannot have left the 167 km ground zone
GROUND_MOVED_KM = 40.0
GROUND_PAIR_KM = 0.25       # the two halves of one place agree to a few metres; a zone off they are 2.8 km apart
GROUND_ROLL_KM_S = 0.1      # and it rolls no faster than this between the two (190 knots)
GROUND_LEFT_S = 15.0        # no word from the ground for this long, and radar replies give its altitude again
_MOVE = ((124, 124, 175.0, 0.0), (109, 123, 100.0, 5.0), (94, 108, 70.0, 2.0), (39, 93, 15.0, 1.0),
         (13, 38, 2.0, 0.5), (9, 12, 1.0, 0.25), (2, 8, 0.125, 0.125), (1, 1, 0.0, 0.0))
_AIRBORNE = frozenset(range(9, 23))
_ENGINE = {}


def ground_speed(code):
    """Knots from the 7 bit movement field of a surface position, or None when it tells nothing."""
    for first, last, base, step in _MOVE:
        if first <= code <= last:
            return round(base + (code - first) * step, 3)
    return None


def surface_local(lat_cpr, lon_cpr, odd, ref_lat, ref_lon):
    """(lat, lon) of one surface position, from a reference less than half a ground zone (83 km) away."""
    lat_c, lon_c = lat_cpr / 131072.0, lon_cpr / 131072.0
    dlat = 90.0 / (59 if odd else 60)
    j = math.floor(ref_lat / dlat) + math.floor(0.5 + (ref_lat % dlat) / dlat - lat_c)
    lat = dlat * (j + lat_c)
    if abs(lat) > 90:
        return None
    dlon = 90.0 / max(modes.nl(lat) - odd, 1)
    m = math.floor(ref_lon / dlon) + math.floor(0.5 + (ref_lon % dlon) / dlon - lon_c)
    lon = dlon * (m + lon_c)
    if lon >= 180:
        lon -= 360
    elif lon < -180:
        lon += 360
    return lat, lon


def _within(fix, ref, km):
    return fix if fix is not None and modes.distance_km(ref[0], ref[1], fix[0], fix[1]) <= km else None


def _ground_fix(self, plane, odd, lat_cpr, lon_cpr, now):
    """(fix or None, whether two messages already agree on it)."""
    mine = (lat_cpr, lon_cpr, now, True)            # the fourth marks a ground half: never paired with one in the air
    other = plane.even if odd else plane.odd
    if odd:
        plane.odd = mine
    else:
        plane.even = mine
    before = (plane.lat, plane.lon, plane.pos_time) if plane.placed else plane.held
    if before is not None and now - before[2] <= GROUND_AFTER_S:
        fix = _within(surface_local(lat_cpr, lon_cpr, odd, before[0], before[1]), before, GROUND_MOVED_KM)
        if fix is not None:
            return fix, False
    here = self.receiver
    if here is None or other is None or len(other) < 4 or not 0 <= now - other[2] <= modes.PAIR_SECONDS:
        return None, False
    fix = surface_local(lat_cpr, lon_cpr, odd, here[0], here[1])
    twin = surface_local(other[0], other[1], 1 - odd, here[0], here[1])
    if fix is None or twin is None:
        return None, False
    apart = modes.distance_km(fix[0], fix[1], twin[0], twin[1])
    return (fix, True) if apart <= GROUND_PAIR_KM + GROUND_ROLL_KM_S * (now - other[2]) else (None, False)


def _air_fix(self, plane, odd, lat_cpr, lon_cpr, now):
    """(fix or None, whether both halves gave it): the engine's two ways, then this message alone from the stick."""
    mine = (lat_cpr, lon_cpr, now)
    other = plane.even if odd else plane.odd
    if odd:
        plane.odd = mine
    else:
        plane.even = mine
    if other is not None and len(other) == 3 and now - other[2] <= modes.PAIR_SECONDS:
        fix = modes.cpr_global(other, mine, True) if odd else modes.cpr_global(mine, other, False)
        if fix is not None:
            return fix, True
    before = (plane.lat, plane.lon, plane.pos_time) if plane.placed else plane.held
    if before is not None and now - before[2] <= modes.REFERENCE_SECONDS:
        fix = _within(modes.cpr_local(lat_cpr, lon_cpr, odd, before[0], before[1]), before, modes.LOCAL_KM)
        if fix is not None:
            return fix, False
    here = self.receiver
    if here is not None:
        return _within(modes.cpr_local(lat_cpr, lon_cpr, odd, here[0], here[1]), here, NEAR_KM), False
    return None, False


def _position(self, plane, odd, lat_cpr, lon_cpr, now):
    """Decoder._position: a fix becomes the plane's place when it agrees with the one before, as in the engine,
    or when it is the place two ground messages gave apart from each other."""
    if not lat_cpr and not lon_cpr:
        return
    sure = paired = False
    if getattr(self, "_grounded", False):
        fix, sure = _ground_fix(self, plane, odd, lat_cpr, lon_cpr, now)
    else:
        fix, paired = _air_fix(self, plane, odd, lat_cpr, lon_cpr, now)
    if fix is None:
        return
    here = self.receiver
    before = (plane.lat, plane.lon, plane.pos_time) if plane.placed else plane.held
    if here is not None and modes.distance_km(here[0], here[1], fix[0], fix[1]) > modes.RANGE_KM:
        if paired:
            plane.placed, plane.held = False, None
        return
    if sure or before is not None and modes.distance_km(before[0], before[1], fix[0], fix[1]) <= \
            modes.SLACK_KM + modes.FASTEST_KM_S * max(0.0, now - before[2]):
        plane.lat, plane.lon, plane.pos_time, plane.placed, plane.held = fix[0], fix[1], now, True, None
    else:
        plane.placed, plane.held = False, (fix[0], fix[1], now)


def _surface(self, plane, me, now):
    """A surface position (type 5 to 8): it is on the ground, how fast it rolls, which way, and where."""
    plane.alt_baro, plane.alt_time = "ground", now
    # What it said in the air is not what it does now.
    plane.alt_geom = plane.geom_delta = plane.baro_rate = plane.geom_rate = plane.ias = plane.tas = None
    speed = ground_speed((me >> 44) & 0x7F)
    if speed is not None:
        plane.gs = speed
    plane.track = round(((me >> 36) & 0x7F) * 360 / 128.0, 1) if (me >> 43) & 1 else None
    self._grounded = True
    try:
        # Through the decoder's own method, so that a viewer that watches it for moves hears of this one too.
        self._position(plane, (me >> 34) & 1, (me >> 17) & 0x1FFFF, me & 0x1FFFF, now)
    finally:
        self._grounded = False


def _extended(self, plane, me, now):
    tc = me >> 51
    if 5 <= tc <= 8:
        _surface(self, plane, me, now)
        return
    if plane.alt_baro == "ground" and tc in _AIRBORNE:
        # It took off. The altitude it says next is its altitude; the place it had on the runway still stands.
        plane.alt_baro = plane.alt_time = plane.alt_seen = None
    _ENGINE["extended"](self, plane, me, now)


def _reply_altitude(plane, feet, now):
    """A radar reply carries the altitude the plane reads, on the ground too. While the plane itself says it is on
    the ground that stays; when it has stopped saying so, two replies that agree give the altitude again."""
    if plane.alt_baro != "ground":
        _ENGINE["reply"](plane, feet, now)
        return
    if feet is None:
        return
    seen, plane.alt_seen = plane.alt_seen, feet
    if seen is not None and abs(feet - seen) <= 100 and now - plane.alt_time > GROUND_LEFT_S:
        plane.alt_baro, plane.alt_time = feet, now


def apply():
    """Put the rules above into the engine's decoder. Safe to call more than once."""
    decoder = modes.Decoder
    if decoder._position is _position:
        return
    _ENGINE["extended"], _ENGINE["reply"] = decoder._extended, decoder._reply_altitude
    decoder._position = _position
    decoder._extended = _extended
    decoder._reply_altitude = staticmethod(_reply_altitude)
