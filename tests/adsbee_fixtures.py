import json
import os
from pathlib import Path

FIX = {"valid": True, "latitude": 25.07805, "longitude": -77.34312, "satellites": 14, "hdop": .8, "age_seconds": .3}
NOW = 1800000000.0

class Gps:
    mode, power = "auto", True

    def __init__(self, fix=FIX, said=None):
        self.fix, self.said = fix, said

    def snapshot(self):
        return dict(self.fix)

    def told(self):
        return self.said

def sky_json(path, planes, now):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps({"now": now, "messages": 1000, "aircraft": list(planes)}))
    os.replace(tmp, path)

def plane(code, lat=None, lon=None, **fields):
    """One aircraft as readsb reports it."""
    found = {"hex": code, "flight": "TST%s  " % code[-3:].upper(), "alt_baro": 32000, "gs": 451.2, "track": 87.5,
             "squawk": "1200", "category": "A3", "rssi": -18.4, "messages": 80, "seen": 0.4}
    if lat is not None:
        found.update(lat=lat, lon=lon, seen_pos=0.8)
    found.update(fields)
    return found
