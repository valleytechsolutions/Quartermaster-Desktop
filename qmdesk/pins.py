"""Pins: spots marked by hand while driving (a Pin press or P), kept on disk and shown on the Wardrive and Plan maps.

A pin is where you were when you pressed it (the map's centre with no GPS fix), the time, and a name you can give it
later. Handy for a network worth coming back to, a place the signal was odd, a parking spot for a foxhunt, or a cell
you want to take in WDGWars. Pins go out with the plan's GPX.
"""

import json
import os
import time
from pathlib import Path

FILE = "pins.json"
MAX_PINS = 2000


class Pins:
    def __init__(self, root, clock=time.time):
        self.path = Path(root) / FILE
        self.clock = clock
        self.items = []
        self._load()

    def _load(self):
        try:
            data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return
        for item in data if isinstance(data, list) else []:
            try:
                lat, lon, when = float(item["lat"]), float(item["lon"]), float(item["when"])
            except (KeyError, TypeError, ValueError):
                continue
            if -90 <= lat <= 90 and -180 <= lon <= 180:
                self.items.append({"lat": lat, "lon": lon, "when": when, "name": str(item.get("name") or "")[:60]})

    def _save(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".part")
            tmp.write_text(json.dumps(self.items))
            os.replace(tmp, self.path)
        except OSError:
            pass

    def add(self, lat, lon, name=""):
        pin = {"lat": round(lat, 6), "lon": round(lon, 6), "when": round(self.clock(), 1), "name": name[:60]}
        self.items.append(pin)
        del self.items[:-MAX_PINS]
        self._save()
        return pin

    def find(self, when):
        return next((pin for pin in self.items if pin["when"] == when), None)

    def remove(self, when):
        before = len(self.items)
        self.items = [pin for pin in self.items if pin["when"] != when]
        if len(self.items) != before:
            self._save()
            return True
        return False

    def rename(self, when, name):
        pin = self.find(when)
        if pin is not None:
            pin["name"] = name.strip()[:60]
            self._save()
        return pin

    @staticmethod
    def label(pin):
        return pin.get("name") or "Pin " + time.strftime("%H:%M", time.localtime(pin["when"]))

    @staticmethod
    def detail(pin, here=None, miles=False):
        from . import units
        from .wars import km
        lines = [Pins.label(pin)]
        lines.append(time.strftime("%a %d %b, %H:%M", time.localtime(pin["when"])) +
                     "  ·  %.5f, %.5f" % (pin["lat"], pin["lon"]))
        if here is not None:
            lines.append("%s from you" % units.distance(km(here, (pin["lat"], pin["lon"])) * 1000, miles))
        lines.append("Tap here to remove this pin")
        return "\n".join(lines)

    def gpx_points(self):
        """<wpt> lines for a GPX file."""
        from xml.sax.saxutils import escape
        out = []
        for pin in self.items:
            stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(pin["when"]))
            out.append('<wpt lat="%.6f" lon="%.6f"><time>%s</time><name>%s</name><type>pin</type></wpt>'
                       % (pin["lat"], pin["lon"], stamp, escape(self.label(pin))))
        return out


def for_controller(ctl):
    pins = getattr(ctl, "pins", None)
    if pins is None:
        pins = Pins(ctl.root)
        ctl.pins = pins
    return pins
