"""Where a network or device probably is, from the signal heard at the places you passed.

One Wi-Fi or Bluetooth antenna cannot tell direction. What it can do is hear the same device from many places as you
move. Each reading gives a rough distance (a strong signal is near, a weak one far), and the place that fits all the
readings best is the estimate. Its radius says how sure it is: it shrinks as readings from different directions come
in, and stays large while you have only driven past in a straight line or stood still.
"""

from collections import OrderedDict, deque
import math
import time

EARTH_M = 6371000.0
SPOT_M = 6.0               # readings this close together are one spot, their signal averaged
MAX_SAMPLES = 96           # spots kept per device; the oldest goes first
RESOLVE_S = 3.0            # a place is worked out again at most this often, or
RESOLVE_READINGS = 4       # after this many new readings
SOLVE_BUDGET_S = 0.10      # time per second the screen thread may spend on places; the rest wait their turn
MIN_SPREAD_M = 18.0        # below this the readings were all taken in one spot: distance only
# Signal at 1 m and how fast it fades (log-distance path loss). Typical values for a street, not exact for any device.
MODELS = {"WIFI": (-38.0, 2.8), "BLE": (-59.0, 2.2), "BT": (-59.0, 2.2), "wifi": (-38.0, 2.8), "ble": (-59.0, 2.2)}
MAX_RANGE_M = 450.0
SIGNAL_NOISE_DB = 5.0      # how much one reading strays from the fade with distance (walls, bodies, fading)
POWER_SPREAD_DB = 8.0      # how much devices of one kind differ in power
HOLD_90 = 2.146            # radius over the longest spread that holds about 90 % of a 2-D normal
MIN_RADIUS_M = 6.0
LINE_WIDTH_M = 6.0         # readings this close to one line cannot tell its two sides apart
FIXED_RADIUS_M = 60.0      # a place surer than this is shown as found
SIDE_RADIUS_M = 100.0      # each of two mirror places must be at least this sure to be shown


def rssi_distance(rssi, kind="WIFI"):
    """Metres from a signal level: rough, but right in its order of size."""
    p1, n = MODELS.get(kind, MODELS["WIFI"])
    return max(1.0, min(MAX_RANGE_M, 10 ** ((p1 - rssi) / (10.0 * n))))


def to_xy(lat, lon, lat0, lon0):
    x = math.radians(lon - lon0) * EARTH_M * math.cos(math.radians(lat0))
    y = math.radians(lat - lat0) * EARTH_M
    return x, y


def to_latlon(x, y, lat0, lon0):
    lat = lat0 + math.degrees(y / EARTH_M)
    lon = lon0 + math.degrees(x / (EARTH_M * math.cos(math.radians(lat0))))
    return lat, lon


def bearing_distance(a, b):
    """Degrees from north and metres from a to b, both (lat, lon)."""
    x, y = to_xy(b[0], b[1], a[0], a[1])
    return (math.degrees(math.atan2(x, y)) + 360) % 360, math.hypot(x, y)


class Track:
    __slots__ = ("kind", "samples", "recent", "estimate", "dirty", "added", "solved_added", "solved_at")

    def __init__(self, kind):
        self.kind = kind
        self.samples = deque(maxlen=MAX_SAMPLES)   # [lat, lon, mean rssi, last time, readings]
        self.recent = deque(maxlen=5)              # the last raw signal readings
        self.estimate = None
        self.dirty = False
        self.added = self.solved_added = 0
        self.solved_at = -1e9


class Locator:
    def __init__(self, limit=20000, clock=time.monotonic):
        # Oldest heard first: past the limit the device unheard for longest makes room. A long drive hears far more
        # than the limit, and a new device (the one being hunted, an access point to place) must still be placed.
        self.tracks = OrderedDict()
        self.limit = limit
        self.clock = clock
        self._window, self._spent = 0.0, 0.0

    def add(self, key, kind, lat, lon, rssi, when):
        if rssi is None or lat is None:
            return
        track = self.tracks.get(key)
        if track is None:
            while len(self.tracks) >= self.limit:
                self.tracks.popitem(last=False)
            track = self.tracks[key] = Track(kind)
        else:
            self.tracks.move_to_end(key)
        track.recent.append(rssi)
        track.added += 1
        track.dirty = True
        # The same spot heard again: average its signal, which steadies it, rather than letting it crowd out the
        # spots heard from other directions, which are what tell where the device is.
        kx = math.cos(math.radians(lat)) * EARTH_M * math.pi / 180.0
        ky = EARTH_M * math.pi / 180.0
        limit = SPOT_M * SPOT_M
        for spot in reversed(track.samples):
            if ((spot[1] - lon) * kx) ** 2 + ((spot[0] - lat) * ky) ** 2 < limit:
                spot[4] += 1
                spot[2] += (rssi - spot[2]) / spot[4]
                spot[3] = when
                return
        track.samples.append([lat, lon, float(rssi), when, 1])

    def samples(self, key):
        """(lat, lon, rssi, time) of each spot a device was heard from, oldest first."""
        track = self.tracks.get(key)
        return [tuple(spot[:4]) for spot in track.samples] if track else []

    def recent(self, key):
        """The last few signal readings of a device, as heard."""
        track = self.tracks.get(key)
        return list(track.recent) if track else []

    def known(self, key):
        """The place last worked out, without working it out again."""
        track = self.tracks.get(key)
        return track.estimate if track else None

    def locate(self, key, urgent=False):
        """{"lat", "lon", "radius", "fixed"} or None. fixed is False while there is only a distance to go by.

        A place is worked out again once enough new readings came in, inside a time budget so that a street full of
        devices never stalls the screen. urgent (the device being hunted) skips the budget."""
        track = self.tracks.get(key)
        if track is None or not track.samples:
            return None
        if not track.dirty and track.estimate is not None:
            return track.estimate
        now = self.clock()
        due = track.estimate is None or now - track.solved_at >= RESOLVE_S or \
            track.added - track.solved_added >= RESOLVE_READINGS
        if not due and not urgent:
            return track.estimate
        if now - self._window >= 1.0:
            self._window, self._spent = now, 0.0
        if not urgent and self._spent >= SOLVE_BUDGET_S:
            return track.estimate
        start = time.perf_counter()
        track.estimate = solve(self.samples(key), track.kind)
        self._spent += time.perf_counter() - start
        track.dirty = False
        track.solved_at, track.solved_added = now, track.added
        return track.estimate

    def forget(self, key):
        self.tracks.pop(key, None)


def solve(samples, kind):
    """Where the device most likely is, and how sure: a fit on the signal levels themselves.

    Every place around the readings is tried. For each, the device's own power at 1 m is the one that best explains
    the readings (devices differ by many dB, so it is never assumed), and the place scores by how well the signal
    then fades with distance as it should. The scores make a map of how likely each place is: its centre is the
    estimate, and the radius holds about nine in ten of it. A device beside a straight road scores the same on both
    sides, so the radius then spans both and the place is not claimed as found."""
    lat0, lon0 = samples[0][0], samples[0][1]
    pts = [(*to_xy(lat, lon, lat0, lon0), rssi) for lat, lon, rssi, _ in samples]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    spread = math.hypot(max(xs) - min(xs), max(ys) - min(ys))
    best = max(pts, key=lambda p: p[2])
    if len(pts) < 3 or spread < MIN_SPREAD_M:
        lat, lon = to_latlon(best[0], best[1], lat0, lon0)
        return {"lat": lat, "lon": lon, "radius": rssi_distance(best[2], kind), "fixed": False,
                "samples": len(pts)}
    try:
        import numpy as np
    except ImportError:
        return _solve_plain(pts, kind, spread, lat0, lon0)
    p1, n = MODELS.get(kind, MODELS["WIFI"])
    x = np.array(xs)
    y = np.array(ys)
    r = np.array([p[2] for p in pts], dtype=float)
    margin = min(MAX_RANGE_M, max(60.0, spread))
    x0, x1, y0, y1 = x.min() - margin, x.max() + margin, y.min() - margin, y.max() + margin
    step = max(1.5, max(x1 - x0, y1 - y0) / 80.0)
    gx, gy = np.meshgrid(np.arange(x0, x1 + step, step), np.arange(y0, y1 + step, step))
    d = np.hypot(gx[..., None] - x, gy[..., None] - y)
    fade = -10.0 * n * np.log10(np.maximum(d, 1.0))
    # The power at 1 m that fits best, held near what such devices send (within about 8 dB).
    noise2, prior2 = SIGNAL_NOISE_DB ** 2, POWER_SPREAD_DB ** 2
    power = ((r - fade).sum(axis=-1) / noise2 + p1 / prior2) / (len(r) / noise2 + 1.0 / prior2)
    cost = ((r - power[..., None] - fade) ** 2).sum(axis=-1) / noise2 + (power - p1) ** 2 / prior2
    least = cost.min()
    # How noisy these readings really are sets how wide the likely area is.
    residual = float(((r - power.flat[cost.argmin()] - fade.reshape(-1, len(r))[cost.argmin()]) ** 2).mean())
    temper = max(1.0, residual / noise2)
    weight = np.exp(-(cost - least) / (2.0 * temper))
    total = weight.sum()
    cx, cy = float((weight * gx).sum() / total), float((weight * gy).sum() / total)
    sxx = float((weight * (gx - cx) ** 2).sum() / total)
    syy = float((weight * (gy - cy) ** 2).sum() / total)
    sxy = float((weight * (gx - cx) * (gy - cy)).sum() / total)
    half, root = (sxx + syy) / 2, math.sqrt(max(0.0, ((sxx - syy) / 2) ** 2 + sxy ** 2))
    radius = max(MIN_RADIUS_M, step, HOLD_90 * math.sqrt(half + root))
    lat, lon = to_latlon(cx, cy, lat0, lon0)
    radius = min(radius, MAX_RANGE_M)
    radius = float(radius)
    out = {"lat": lat, "lon": lon, "radius": radius, "fixed": radius < FIXED_RADIUS_M, "samples": len(pts)}
    if not out["fixed"]:
        sides = _sides(np, x, y, r, gx, gy, weight, total, lat0, lon0, step)
        if sides:
            out["sides"] = sides
    return out


def _sides(np, x, y, r, gx, gy, weight, total, lat0, lon0, step):
    """Readings along one straight line: the likely place on each side of it, when each side is sure by itself.

    The line is the one the strong readings lie on: weak readings from far away, round a corner, barely tell the two
    sides apart, so they do not stop the two places being shown."""
    near = 10 ** ((r - r.max()) / 10.0)
    near = near / near.sum()
    mx, my = float((near * x).sum()), float((near * y).sum())
    sxx, syy = float((near * (x - mx) ** 2).sum()), float((near * (y - my) ** 2).sum())
    sxy = float((near * (x - mx) * (y - my)).sum())
    half, root = (sxx + syy) / 2, math.sqrt(max(0.0, ((sxx - syy) / 2) ** 2 + sxy ** 2))
    if math.sqrt(max(0.0, half - root)) > LINE_WIDTH_M:
        return None
    angle = 0.5 * math.atan2(2 * sxy, sxx - syy)
    side = -(gx - mx) * math.sin(angle) + (gy - my) * math.cos(angle)
    found = []
    for mask in (side > 0, side <= 0):
        w = weight * mask
        share = float(w.sum() / total)
        if share < 0.2:
            return None
        cx, cy = float((w * gx).sum() / w.sum()), float((w * gy).sum() / w.sum())
        vx, vy = float((w * (gx - cx) ** 2).sum() / w.sum()), float((w * (gy - cy) ** 2).sum() / w.sum())
        vxy = float((w * (gx - cx) * (gy - cy)).sum() / w.sum())
        h, rt = (vx + vy) / 2, math.sqrt(max(0.0, ((vx - vy) / 2) ** 2 + vxy ** 2))
        radius = max(MIN_RADIUS_M, step, HOLD_90 * math.sqrt(h + rt))
        if radius >= SIDE_RADIUS_M:
            return None
        lat, lon = to_latlon(cx, cy, lat0, lon0)
        found.append({"lat": lat, "lon": lon, "radius": float(radius), "share": share})
    return found


def _solve_plain(pts, kind, spread, lat0, lon0):
    """Without numpy: the strong readings' weighted centre, refined by a fit on distances."""
    rows = [(px, py, rssi_distance(rssi, kind), rssi) for px, py, rssi in pts]
    top = max(p[3] for p in rows)
    weights = [10 ** ((p[3] - top) / 10.0) for p in rows]
    total = sum(weights)
    cx = sum(p[0] * w for p, w in zip(rows, weights)) / total
    cy = sum(p[1] * w for p, w in zip(rows, weights)) / total
    x, y, err = fit(rows, weights, cx, cy)
    radius = min(MAX_RANGE_M, max(MIN_RADIUS_M, err * 1.5 + 400.0 / max(spread, 1.0)))
    lat, lon = to_latlon(x, y, lat0, lon0)
    return {"lat": lat, "lon": lon, "radius": radius, "fixed": False, "samples": len(rows)}


def fit(pts, weights, x, y, rounds=12):
    """Gauss-Newton on |position - reading place| = reading distance. Returns (x, y, rms error in metres)."""
    for _ in range(rounds):
        jtj = [[0.0, 0.0], [0.0, 0.0]]
        jtr = [0.0, 0.0]
        for (px, py, d, _), w in zip(pts, weights):
            dx, dy = x - px, y - py
            r = math.hypot(dx, dy) or 1e-6
            jx, jy = dx / r, dy / r
            res = r - d
            jtj[0][0] += w * jx * jx
            jtj[0][1] += w * jx * jy
            jtj[1][1] += w * jy * jy
            jtr[0] += w * jx * res
            jtr[1] += w * jy * res
        jtj[1][0] = jtj[0][1]
        det = jtj[0][0] * jtj[1][1] - jtj[0][1] ** 2
        if abs(det) < 1e-9:
            break
        sx = (jtj[1][1] * jtr[0] - jtj[0][1] * jtr[1]) / det
        sy = (jtj[0][0] * jtr[1] - jtj[1][0] * jtr[0]) / det
        x, y = x - sx, y - sy
        if abs(sx) + abs(sy) < 0.2:
            break
    total = sum(weights) or 1.0
    err = math.sqrt(sum(w * (math.hypot(x - px, y - py) - d) ** 2 for (px, py, d, _), w in zip(pts, weights)) / total)
    return x, y, err
