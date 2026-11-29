"""Several past drives through one town, with the same cameras on most of them: for the Sightings tests and pictures."""

import json
import math
import time

LAT, LON = 39.9612, -82.9988
DAY = 86400

# Things that stay put: (category, label, address, name, lat offset, lon offset)
FIXED = (
    ("flock", "Flock camera", "B4:1E:52:00:10:01", "Flock-5A1001", 0.0000, 0.0040),
    ("flock", "Flock camera", "B4:1E:52:00:10:02", "Flock-5A1002", 0.0030, 0.0040),
    ("flock", "Flock camera", "B4:1E:52:00:10:03", "", 0.0030, -0.0030),
    ("alpr", "ALPR", "00:1C:7E:44:00:01", "", -0.0020, 0.0010),
    ("ring", "Ring camera", "34:3E:A4:10:00:01", "Ring-Doorbell", 0.0012, 0.0012),
    ("ring", "Ring camera", "34:3E:A4:10:00:02", "Ring Setup", 0.0012, -0.0015),
    ("ring", "Ring camera", "34:3E:A4:10:00:03", "", 0.0030, 0.0000),
    ("camera", "Camera", "9C:8E:CD:00:00:01", "IPC-Front", -0.0020, -0.0030),
    ("skimmer", "Card skimmer", "98:D3:31:00:00:01", "HC-05", 0.0000, -0.0030),
    ("raven", "Raven sensor", "C4:4F:33:00:00:01", "", -0.0020, 0.0040),
)


def loop(n=120, lat=LAT, lon=LON):
    """A loop round the block: east, north, west, south, back."""
    corners = [(0, -0.004), (0, 0.0045), (0.0032, 0.0045), (0.0032, -0.0035), (-0.0022, -0.0035),
               (-0.0022, 0.0045), (0, 0.0045)]
    pts = []
    for (a, b), (c, d) in zip(corners, corners[1:]):
        for i in range(n // len(corners)):
            f = i / (n // len(corners))
            pts.append((lat + a + (c - a) * f, lon + b + (d - b) * f))
    return pts


def _dist(a, b):
    return math.hypot((a[0] - b[0]) * 111000, (a[1] - b[1]) * 85000)


def drive(root, start, skip=(), tag=None, alerts=("flock", "alpr", "ring", "skimmer"), lat=LAT, lon=LON):
    """One drive's Drive Alerts log in root/recon/. skip: indexes of FIXED it missed."""
    (root / "recon").mkdir(parents=True, exist_ok=True)
    path = root / "recon" / ("drive_%s.jsonl" % time.strftime("%Y%m%d-%H%M%S", time.localtime(start)))
    lines = []
    route = loop(lat=lat, lon=lon)
    for i, here in enumerate(route):
        t = start + i * 6
        for j, (cat, lab, mac, name, dlat, dlon) in enumerate(FIXED):
            if j in skip:
                continue
            spot = (lat + dlat, lon + dlon)
            d = _dist(here, spot)
            if d < 160 and i % 3 == 0:
                lines.append({"time": t, "transport": "wifi" if cat != "skimmer" else "ble", "address": mac,
                              "rssi_dbm": int(-45 - d / 4), "name": name, "category": cat, "label": lab,
                              "confidence": "high" if cat in ("flock", "alpr") else "medium",
                              "evidence": "known %s address range" % lab, "vendor": "", "alert": cat in alerts,
                              "source": "scan", "receiver": {"latitude": here[0], "longitude": here[1]}})
        if tag and i % 8 == 0:
            lines.append({"time": t, "transport": "ble", "address": tag, "rssi_dbm": -52, "name": "",
                          "category": "airtag", "label": "AirTag", "confidence": "high", "evidence": "Find My",
                          "vendor": "Apple", "alert": i > 40, "following": i > 40, "source": "scan",
                          "receiver": {"latitude": here[0], "longitude": here[1]}})
    if not skip:
        here = route[70]
        lines.append({"time": start + 420, "transport": "wifi", "address": "60:60:1F:00:00:01", "rssi_dbm": -70,
                      "name": "DJI-MAVIC", "category": "drone", "label": "Drone", "confidence": "high",
                      "evidence": "Remote ID", "vendor": "DJI", "alert": True, "remote_id": "1581F5BKD22",
                      "source": "scan", "receiver": {"latitude": here[0], "longitude": here[1]}})
    lines.append({"time": start + 500})            # a line with no category is skipped
    path.write_text("".join(json.dumps(x) + "\n" for x in lines) + "{broken\n")
    return path


def town(root, now=None, drives=4, lat=LAT, lon=LON):
    """drives past drives, a day apart, ending yesterday."""
    now = now or time.time()
    paths = []
    for k in range(drives):
        start = int(now - (drives - k) * DAY)
        skip = () if k % 2 == 0 else (2, 6, 9)
        tag = "D2:00:00:00:%02X:99" % k if k in (1, 3) else None
        paths.append(drive(root, start, skip, tag, lat=lat, lon=lon))
    return paths
