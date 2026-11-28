"""Where a network or device probably is, from the signal heard at the places you passed.

One Wi-Fi or Bluetooth antenna cannot tell direction. What it can do is hear the same device from many places as you
move. Each reading gives a rough distance (a strong signal is near, a weak one far), and the place that fits all the
readings best is the estimate. Its radius says how sure it is: it shrinks as readings from different directions come
in, and stays large while you have only driven past in a straight line or stood still.
"""

from collections import deque
import math

EARTH_M = 6371000.0
MIN_MOVE_M = 4.0           # a new reading once you moved this far, or
MIN_GAP_S = 4.0            # after this long in the same place
MAX_SAMPLES = 48
MIN_SPREAD_M = 18.0        # below this the readings were all taken in one spot: distance only
# Signal at 1 m and how fast it fades (log-distance path loss). Typical values for a street, not exact for any device.
MODELS = {"WIFI": (-38.0, 2.8), "BLE": (-59.0, 2.2), "BT": (-59.0, 2.2), "wifi": (-38.0, 2.8), "ble": (-59.0, 2.2)}
MAX_RANGE_M = 450.0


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
    __slots__ = ("kind", "samples", "estimate", "dirty")

    def __init__(self, kind):
        self.kind = kind
        self.samples = deque(maxlen=MAX_SAMPLES)   # (lat, lon, rssi, time)
        self.estimate = None
        self.dirty = False


class Locator:
    def __init__(self, limit=20000):
        self.tracks = {}
        self.limit = limit

    def add(self, key, kind, lat, lon, rssi, when):
        if rssi is None or lat is None:
            return
        track = self.tracks.get(key)
        if track is None:
            if len(self.tracks) >= self.limit:
                return
            track = self.tracks[key] = Track(kind)
        if track.samples:
            last = track.samples[-1]
            moved = math.hypot(*to_xy(lat, lon, last[0], last[1]))
            if moved < MIN_MOVE_M and when - last[3] < MIN_GAP_S:
                if rssi > last[2]:  # keep the strongest reading of a spot
                    track.samples[-1] = (last[0], last[1], rssi, last[3])
                    track.dirty = True
                return
        track.samples.append((lat, lon, rssi, when))
        track.dirty = True

    def samples(self, key):
        track = self.tracks.get(key)
        return list(track.samples) if track else []

    def locate(self, key):
        """{"lat", "lon", "radius", "fixed"} or None. fixed is False while there is only a distance to go by."""
        track = self.tracks.get(key)
        if track is None or not track.samples:
            return None
        if track.dirty or track.estimate is None:
            track.estimate = solve(list(track.samples), track.kind)
            track.dirty = False
        return track.estimate

    def forget(self, key):
        self.tracks.pop(key, None)


def solve(samples, kind):
    lat0, lon0 = samples[0][0], samples[0][1]
    pts = [(*to_xy(lat, lon, lat0, lon0), rssi_distance(rssi, kind), rssi) for lat, lon, rssi, _ in samples]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    spread = math.hypot(max(xs) - min(xs), max(ys) - min(ys))
    best = max(pts, key=lambda p: p[3])
    if len(pts) < 3 or spread < MIN_SPREAD_M:
        lat, lon = to_latlon(best[0], best[1], lat0, lon0)
        return {"lat": lat, "lon": lon, "radius": best[2], "fixed": False, "samples": len(pts)}
    # Weighted centre of the readings: the strong ones count most.
    top = best[3]
    weights = [10 ** ((p[3] - top) / 10.0) for p in pts]
    total = sum(weights)
    cx = sum(p[0] * w for p, w in zip(pts, weights)) / total
    cy = sum(p[1] * w for p, w in zip(pts, weights)) / total
    # A device beside a straight street could be on either side of it: start on both sides and keep the better fit.
    ex, ey = max(xs) - min(xs), max(ys) - min(ys)
    nx, ny = (-ey, ex) if (ex or ey) else (1.0, 0.0)
    norm = math.hypot(nx, ny) or 1.0
    nx, ny = nx / norm, ny / norm
    off = min(best[2], 60.0)
    fits = sorted((fit(pts, weights, cx + sx * nx * off, cy + sx * ny * off) for sx in (-1.0, 0.0, 1.0)),
                  key=lambda f: f[2])
    x, y, err = fits[0]
    ambiguous = len(fits) > 1 and fits[1][2] < err * 1.15 and math.hypot(fits[1][0] - x, fits[1][1] - y) > 25
    radius = max(8.0, err * 1.5 + 400.0 / max(spread, 1.0))
    if ambiguous:
        radius = max(radius, math.hypot(fits[1][0] - x, fits[1][1] - y) / 2)
    # Readings along one straight line cannot tell which side of it the device is on.
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    sxx = sum((v - mx) ** 2 for v in xs) / len(xs)
    syy = sum((v - my) ** 2 for v in ys) / len(ys)
    sxy = sum((a - mx) * (b - my) for a, b in zip(xs, ys)) / len(xs)
    half, root = (sxx + syy) / 2, math.sqrt(max(0.0, ((sxx - syy) / 2) ** 2 + sxy ** 2))
    if math.sqrt(max(0.0, half - root)) < 6.0:
        angle = 0.5 * math.atan2(2 * sxy, sxx - syy)
        side = abs(-(x - mx) * math.sin(angle) + (y - my) * math.cos(angle))
        if side > 8.0:
            radius = max(radius, 2 * side)  # it may be the same distance on the other side
    lat, lon = to_latlon(x, y, lat0, lon0)
    return {"lat": lat, "lon": lon, "radius": min(radius, MAX_RANGE_M), "fixed": radius < 150, "samples": len(pts)}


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
