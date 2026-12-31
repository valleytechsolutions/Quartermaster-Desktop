"""Analyze: everything a finished wardrive can tell you, worked out from its logs.

Reads WigleWifi-1.6 CSV logs (the app's own, the CardputerZero's, and any other WiGLE-format log, plain or gzipped)
and the Drive Alerts and Recon logs (JSON lines) saved next to them. Gives back one Report: the route driven,
every device with where it most likely was, security, bands and channels, vendors, the most seen networks, what
travelled with you, and every alert and detection with where it happened.

No Qt in here, so a report can be built in a worker thread and tested on its own.
"""

from bisect import bisect_left, bisect_right
import calendar
from collections import Counter, defaultdict
import csv
import gzip
import json
import math
from pathlib import Path
import re
import time
import zlib

from quartermaster import recon

from .oui import RANDOM, UNKNOWN, VENDORS, is_random

WIFI, BLE, BT = "WIFI", "BLE", "BT"
CELL_TYPES = ("GSM", "LTE", "WCDMA", "NR", "CDMA")
KIND_NAMES = {WIFI: "Wi-Fi", BLE: "BLE", BT: "Bluetooth", "CELL": "Cell"}

ROUTE_STEP_M = 8.0         # keep a route point once you have moved this far
GAP_SECONDS = 300.0        # a longer pause starts a new piece of the route
JUMP_MPS = 70.0            # faster than this between two fixes is a GPS jump, not driving
TRAVEL_MIN_M = 400.0       # heard over this much ground ...
TRAVEL_MIN_S = 180.0       # ... for this long: it may be travelling with you
ALERT_WINDOW = 600.0       # Drive Alerts and Recon records this close to the drive belong to it

# Security, worst first. The risk is what the name promises: anyone can join, or the key can be broken.
SECURITY_ORDER = ("Open", "WEP", "WPA", "WPA2", "WPA2/WPA3", "WPA3", "OWE", "Enterprise")
SECURITY_RISK = {"Open": "high", "WEP": "high", "WPA": "high", "WPA2": "ok", "WPA2/WPA3": "good", "WPA3": "good",
                 "OWE": "good", "Enterprise": "good"}
SECURITY_NOTES = {
    "Open": "No password. Anyone nearby can join and read unencrypted traffic.",
    "WEP": "Broken since 2001. The key can be recovered from captured traffic in minutes.",
    "WPA": "First-generation WPA with TKIP. Retired, with known weaknesses.",
    "WPA2": "The common standard. As strong as its password.",
    "WPA2/WPA3": "Transition mode: WPA3 for new devices, WPA2 for old ones.",
    "WPA3": "Current standard (SAE). Resists offline password guessing.",
    "OWE": "Enhanced Open: no password, but each connection is encrypted.",
    "Enterprise": "802.1X logins per user, as businesses and campuses use.",
}

# What a network name says about the network. Heuristics, shown as such.
NAME_KINDS = (
    ("Factory name", re.compile(
        r"^(NETGEAR\d{2,3}(-5G)?|ATT[A-Za-z0-9]{3,6}|SpectrumSetup-\w+|MySpectrumWiFi\w*|TP-?Link_[0-9A-Fa-f]{4}(_5G)?|"
        r"Linksys\d{0,5}(_5GHz)?|dlink(-\w{4})?|HOME-[0-9A-F]{4}|CenturyLink\d{4}|Verizon_\w{6}|Fios-\w{5}|"
        r"TELUS\d{4}|BELL\d{3}|SKY[A-Z0-9]{5}|BTHub\d?-\w{4}|VM\d{7}|Vodafone-\w+|ASUS(_[0-9A-F]{2})?(_5G)?|"
        r"Tenda_\w{6}|HUAWEI-\w{4,}|WiFi-\w{4,}|NOWTV-\w+|TALKTALK-\w+|ARRIS-\w{4}|MOTOROLA-\w{5}|"
        r"Xfinity\w{0,2}-\w{4}|Belkin[._]\w+|ZyXEL\w*|Optimum\w*|ubnt|default|setup)$", re.I)),
    ("Phone hotspot", re.compile(r"(iPhone|iPad|Pixel[ _]?\d|Galaxy|AndroidAP|Android ?Hotspot|OnePlus|moto |Redmi|"
                                 r"Xiaomi|'s Phone|Hotspot)", re.I)),
    ("Vehicle", re.compile(r"(MyChevrolet|MyGMC|MyBuick|MyCadillac|Tesla|FordPass|SYNC|Uconnect|Toyota|Honda|Hyundai|"
                           r"Kia|Subaru|VW[ _]|Audi|BMW|Mercedes|Volvo|Jeep|RAM ?\d|Nissan|CarPlay|Car ?WiFi)", re.I)),
    ("Printer", re.compile(r"(^DIRECT-..-(HP|EPSON|Brother|Canon)|HP-Print|HP ?LaserJet|ENVY|OfficeJet|EPSON|"
                           r"Brother|Canon)", re.I)),
    ("Public or guest", re.compile(r"(xfinitywifi|attwifi|Google Starbucks|Starbucks|McDonalds|Free ?Wi-?Fi|Guest|"
                                   r"Public|Library|Airport|Hotel|eduroam|CableWiFi|Boingo|Spectrum ?WiFi$)", re.I)),
    ("Smart home or camera", re.compile(r"(^ESP[_-]|Ring|Wyze|Roku|Chromecast|Govee|Tuya|SmartLife|Nest|Arlo|Blink|"
                                        r"Sonos|Echo|Alexa|Hue|Kasa|Shelly|Tasmota|Eufy|Reolink|Camera|Cam[_-])", re.I)),
)


def security_of(auth):
    """Security name for a WiGLE AuthMode string such as "[WPA2-PSK-CCMP][WPS][ESS]"."""
    a = (auth or "").upper()
    if "WEP" in a:
        return "WEP"
    if "OWE" in a:
        return "OWE"
    if "EAP" in a or "802.1X" in a or "SUITE-B" in a:
        return "Enterprise"
    sae = "SAE" in a or "WPA3" in a
    psk = "PSK" in a or "WPA2" in a or ("RSN" in a and not sae)
    if sae and psk:
        return "WPA2/WPA3"
    if sae:
        return "WPA3"
    if "WPA2" in a or "RSN" in a:
        return "WPA2"
    if "WPA" in a:
        return "WPA"
    return "Open"


_FLAGS = {}


def flags_of(auth):
    """Shared, read-only: a long log has hundreds of thousands of networks and a handful of AuthMode strings."""
    got = _FLAGS.get(auth)
    if got is None:
        got = _FLAGS[auth] = _flags_of(auth)
        if len(_FLAGS) > 4096:
            _FLAGS.clear()
    return got


def _flags_of(auth):
    a = (auth or "").upper()
    return {"wps": "[WPS]" in a, "tkip": "TKIP" in a and "CCMP" not in a, "adhoc": "[IBSS]" in a,
            "mesh": "[MESH]" in a}


def band_of(freq, channel):
    try:
        f = int(float(freq)) if freq not in (None, "") else 0
    except ValueError:
        f = 0
    if 2400 <= f <= 2500:
        return "2.4"
    if 4900 <= f < 5925:
        return "5"
    if 5925 <= f <= 7125:
        return "6"
    try:
        ch = int(channel)
    except (TypeError, ValueError):
        return ""
    if 1 <= ch <= 14:
        return "2.4"
    return "5" if 32 <= ch <= 177 else ""


def name_kind(ssid):
    if not ssid:
        return ""
    for kind, pattern in NAME_KINDS:
        if pattern.search(ssid):
            return kind
    return ""


def distance_m(a, b):
    lat1, lon1 = map(math.radians, a)
    lat2, lon2 = map(math.radians, b)
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371000 * math.asin(min(1.0, math.sqrt(h)))


_STAMPS = {}


_DAYS = {}


def _fast_stamp(text):
    """ "YYYY-MM-DD HH:MM:SS" without strptime, which costs most of reading a big imported library: the day is worked
    out once, the time of day by hand. None when the text has another shape."""
    if len(text) < 19 or text[4] != "-" or text[10] not in " T" or text[13] != ":" or text[16] != ":":
        return None
    day = _DAYS.get(text[:10])
    if day is None:
        day = _DAYS[text[:10]] = calendar.timegm(time.strptime(text[:10], "%Y-%m-%d"))
    h, m, sec = int(text[11:13]), int(text[14:16]), int(text[17:19])
    if h > 23 or m > 59 or sec > 60:
        raise ValueError(text)
    return float(day + h * 3600 + m * 60 + sec)


def epoch_of(text):
    """UTC "YYYY-MM-DD HH:MM:SS" (WiGLE's FirstSeen) to seconds, or None."""
    got = _STAMPS.get(text)
    if got is not None or text in _STAMPS:
        return got
    try:
        value = _fast_stamp(text)
        if value is None:
            value = float(calendar.timegm(time.strptime(text.strip()[:19], "%Y-%m-%d %H:%M:%S")))
    except (ValueError, AttributeError):
        try:
            value = float(text)
            value = value / 1000.0 if value > 1e11 else value
        except (TypeError, ValueError):
            value = None
    if len(_STAMPS) > 200000:
        _STAMPS.clear()
    _STAMPS[text] = value
    return value


class Device:
    """One radio across every row that saw it."""

    __slots__ = ("kind", "mac", "_names", "_seen", "auth", "security", "flags", "channel", "freq", "band", "first", "last",
                 "count", "best", "best_at", "sum_w", "sum_lat", "sum_lon", "start", "spread", "far_at", "mfgr",
                 "vendor", "random", "detection", "_logs")

    def __init__(self, kind, mac):
        self.kind, self.mac = kind, mac
        self._names = None           # one name (a str) until a second one is heard, then a Counter
        self._seen = 0               # how often the one name was heard
        self.auth = ""
        self.security = ""
        self.flags = {}
        self.channel = self.freq = None
        self.band = ""
        self.first = self.last = None
        self.count = 0
        self.best = None
        self.best_at = None          # (lat, lon, epoch)
        self.sum_w = self.sum_lat = self.sum_lon = 0.0
        self.start = None            # (lat, lon, epoch) of the first sighting
        self.spread = 0.0            # how far from the first sighting it was still heard
        self.far_at = None
        self.mfgr = None
        self.vendor = ""
        self.random = False
        self.detection = None
        self._logs = None            # one log's name (a str) until a second log, then a set: every log ever
                                     # can hold a million devices, and most are heard under one name in one log

    @property
    def name(self):
        n = self._names
        if n is None:
            return ""
        return n if n.__class__ is str else n.most_common(1)[0][0]

    @property
    def names(self):
        n = self._names
        if n is None:
            return Counter()
        return Counter({n: self._seen}) if n.__class__ is str else n

    def heard_name(self, ssid):
        n = self._names
        if n is None:
            self._names, self._seen = ssid, 1
        elif n.__class__ is str:
            if n == ssid:
                self._seen += 1
            else:
                self._names = Counter({n: self._seen, ssid: 1})
        else:
            n[ssid] += 1

    @property
    def logs(self):
        n = self._logs
        if n is None:
            return set()
        return {n} if n.__class__ is str else n

    def in_log(self, name):
        n = self._logs
        if n is None:
            self._logs = name
        elif n.__class__ is str:
            if n != name:
                self._logs = {n, name}
        else:
            n.add(name)

    @property
    def where(self):
        """Signal-weighted centre of where it was heard: closer to the truth than the single strongest reading."""
        if self.sum_w > 0:
            return (self.sum_lat / self.sum_w, self.sum_lon / self.sum_w)
        return self.best_at[:2] if self.best_at else None

    @property
    def seconds(self):
        return (self.last - self.first) if self.first is not None and self.last is not None else 0.0

    @property
    def travelled(self):
        return self.spread >= TRAVEL_MIN_M and self.seconds >= TRAVEL_MIN_S

    def row(self):
        where = self.where
        return {"kind": self.kind, "type": KIND_NAMES.get(self.kind, self.kind), "mac": self.mac, "name": self.name,
                "security": self.security, "auth": self.auth, "channel": self.channel, "band": self.band,
                "vendor": self.vendor, "random": self.random, "count": self.count, "best": self.best,
                "first": self.first, "last": self.last, "spread": self.spread,
                "lat": where[0] if where else None, "lon": where[1] if where else None,
                "wps": bool(self.flags.get("wps")), "name_kind": name_kind(self.name) if self.kind == WIFI else "",
                "detection": self.detection}


class Report:
    """Everything Analyze shows. Built by analyze()."""

    def __init__(self):
        self.files = []
        self.unreadable = []         # [(path, why)]: logs left out because they could not be read
        self.meta = {}               # the pre-header of the first log: app, model, ...
        self.rows = 0
        self.skipped = 0
        self.devices = {}            # (kind, mac) -> Device
        self.route = []              # [[(lat, lon, epoch), ...], ...]: one list per piece
        self.route_heat = []         # [(lat, lon, 0..1)], one per route point: how much was new there
        self.distance_m = 0.0
        self.moving_s = 0.0
        self.top_speed = 0.0         # m/s
        self.started = self.ended = None
        self.alerts = []             # grouped detections, see _group()
        self.alert_files = []
        self.timeline = []           # [(bar start epoch, new wifi, new bluetooth, alerts)]
        self.bin_seconds = 60        # how long each timeline bar is

    # Lists
    def of(self, *kinds):
        return [d for d in self.devices.values() if d.kind in kinds]

    @property
    def wifi(self):
        return self.of(WIFI)

    @property
    def bluetooth(self):
        return self.of(BLE, BT)

    @property
    def duration(self):
        return (self.ended - self.started) if self.started is not None else 0.0

    def days(self):
        """On how many different days (local time) the logs were made: one for a drive, hundreds for every log."""
        days = set()
        for piece in self.route:
            for p in (piece[0], piece[-1]):
                if p[2] is not None:
                    days.add(time.localtime(p[2])[:3])
        if not days:
            for d in self.devices.values():
                if d.first is not None:
                    days.add(time.localtime(d.first)[:3])
        return len(days)

    @property
    def bounds(self):
        """Every place that has to be in view: the route, or the devices when there is none, and every alert."""
        pts = [(p[0], p[1]) for piece in self.route for p in piece]
        if not pts:
            pts = [d.where for d in self.devices.values() if d.where]
        return pts + [(a["lat"], a["lon"]) for a in self.alerts if a["lat"] is not None]

    def security(self):
        c = Counter(d.security for d in self.wifi)
        return [(name, c[name]) for name in SECURITY_ORDER if c[name]]

    def bands(self):
        c = Counter(d.band or "?" for d in self.wifi)
        return [(b, c[b]) for b in ("2.4", "5", "6", "?") if c[b]]

    def channels(self, band):
        c = Counter(d.channel for d in self.wifi if d.band == band and d.channel)
        return sorted(c.items())

    def vendors(self, kinds=(WIFI,), limit=15):
        c = Counter(d.vendor for d in self.devices.values() if d.kind in kinds and d.vendor not in (RANDOM, UNKNOWN))
        return c.most_common(limit)

    def random_share(self, kinds=(WIFI,)):
        ds = [d for d in self.devices.values() if d.kind in kinds]
        return (sum(d.random for d in ds), len(ds))

    def top_names(self, limit=15):
        """Network names by how many access points carry them: chains, ISPs and mesh systems come first."""
        groups = defaultdict(list)
        for d in self.wifi:
            if d.name:
                groups[d.name].append(d)
        out = []
        for name, ds in groups.items():
            out.append({"name": name, "aps": len(ds), "seen": sum(d.count for d in ds),
                        "security": Counter(d.security for d in ds).most_common(1)[0][0],
                        "best": max((d.best for d in ds if d.best is not None), default=None)})
        out.sort(key=lambda r: (-r["aps"], -r["seen"], r["name"].lower()))
        return out[:limit]

    def most_seen(self, kinds=(WIFI, BLE, BT), limit=15):
        return sorted((d for d in self.devices.values() if d.kind in kinds), key=lambda d: -d.count)[:limit]

    def strongest(self, kinds=(WIFI,), limit=15):
        return sorted((d for d in self.devices.values() if d.kind in kinds and d.best is not None),
                      key=lambda d: -d.best)[:limit]

    def travelled(self, limit=25):
        """Heard over a long stretch of the drive: buses, other cars, phones, and anything following you."""
        return sorted((d for d in self.devices.values() if d.travelled), key=lambda d: -d.spread)[:limit]

    def name_kinds(self):
        c = Counter(name_kind(d.name) for d in self.wifi)
        c.pop("", None)
        return c.most_common()

    def risky(self):
        """Networks worth a look: no password, broken encryption, or WPS left on."""
        out = []
        for d in self.wifi:
            why = []
            if d.security in ("Open", "WEP", "WPA"):
                why.append(d.security)
            if d.flags.get("wps"):
                why.append("WPS on")
            if d.flags.get("tkip") and d.security not in ("WEP", "WPA"):
                why.append("TKIP only")
            if why:
                out.append((d, ", ".join(why)))
        order = {"WEP": 0, "WPA": 1, "Open": 2}
        out.sort(key=lambda x: (order.get(x[0].security, 3), -(x[0].best or -200)))
        return out

    def findings(self):
        """Plain sentences about the drive, most important first: (level, sentence, the tab with the details)."""
        out = []
        alerts = [a for a in self.alerts if a["alert"]]
        if alerts:
            kinds = Counter(a["label"] for a in alerts)
            out.append(("bad", "%d alert%s on this drive: %s." % (
                len(alerts), "" if len(alerts) == 1 else "s",
                ", ".join("%d %s" % (n, label) for label, n in kinds.most_common(4))), "Alerts"))
        follow = [a for a in self.alerts if a.get("following")]
        travelled = [d for d in self.travelled() if d.kind != WIFI and d.detection]
        if follow or travelled:
            names = [a["name"] or a["label"] for a in follow] + [d.detection["label"] for d in travelled]
            out.append(("bad", "%d tracker-like device%s stayed with you over distance: %s." % (
                len(names), "" if len(names) == 1 else "s", ", ".join(sorted(set(names))[:4])), "Most seen"))
        others = [a for a in self.alerts if not a["alert"]]
        if others:
            out.append(("warn", "%d more detection%s below the alert level, mapped under Alerts." % (
                len(others), "" if len(others) == 1 else "s"), "Alerts"))
        wifi = self.wifi
        if wifi:
            sec = dict(self.security())
            weak = sec.get("WEP", 0) + sec.get("WPA", 0)
            if weak:
                out.append(("bad", "%d network%s still use%s WEP or first-generation WPA, which can be broken." % (
                    weak, "" if weak == 1 else "s", "s" if weak == 1 else ""), "Security"))
            open_n = sec.get("Open", 0)
            if open_n:
                out.append(("warn", "%d of %d networks (%d%%) have no password." % (
                    open_n, len(wifi), round(100.0 * open_n / len(wifi))), "Security"))
            wps = sum(1 for d in wifi if d.flags.get("wps"))
            if wps:
                out.append(("warn", "%d network%s advertise WPS, which is often left open to PIN guessing." % (
                    wps, "" if wps == 1 else "s"), "Security"))
            factory = sum(1 for d in wifi if name_kind(d.name) == "Factory name")
            if factory:
                out.append(("warn", "%d router%s still use the factory network name, a hint the factory password "
                                    "may be unchanged too." % (factory, "" if factory == 1 else "s"), "Security"))
            modern = sec.get("WPA3", 0) + sec.get("WPA2/WPA3", 0) + sec.get("OWE", 0)
            out.append(("ok", "%d%% of networks offer WPA3 or Enhanced Open." % round(100.0 * modern / len(wifi)),
                        "Security"))
            hidden = sum(1 for d in wifi if not d.name)
            if hidden:
                out.append(("info", "%d hidden network%s (no name broadcast)." % (hidden, "" if hidden == 1 else "s"),
                            "Security"))
            bands = dict(self.bands())
            if bands.get("6"):
                out.append(("info", "%d network%s on 6 GHz (Wi-Fi 6E/7)." % (bands["6"], "" if bands["6"] == 1
                                                                            else "s"), "Most seen"))
            top = self.top_names(1)
            if top and top[0]["aps"] > 1:
                out.append(("info", "Most common network: %s, on %d access points." % (top[0]["name"],
                                                                                        top[0]["aps"]), "Most seen"))
            vendors = self.vendors(limit=1)
            if vendors:
                out.append(("info", "Most common router maker: %s (%d)." % vendors[0], "Vendors"))
        rnd, total = self.random_share((BLE, BT))
        if total:
            out.append(("info", "%d%% of Bluetooth devices hide behind private addresses." % round(100.0 * rnd / total),
                        "Vendors"))
        busy = self.busiest()
        if busy:
            out.append(("info", "Busiest stretch: %d new devices in %s at %s." % (
                busy[1], span_name(self.bin_seconds), time.strftime("%H:%M", time.localtime(busy[0]))), "Map"))
        return out

    def busiest(self):
        if not self.timeline:
            return None
        best = max(self.timeline, key=lambda t: t[1] + t[2])
        return (best[0], best[1] + best[2]) if best[1] + best[2] else None

    # Scores and curves, shared by the page and the report
    def grade(self):
        """How well the Wi-Fi heard on this drive is protected, as a school grade.

        Each network scores what its security is worth (SECURITY_SCORE), less a little for WPS or TKIP; the grade
        is the average. Gives {"letter", "score" 0..100, "color", "verdict", "networks"}, or None with no Wi-Fi."""
        wifi = self.wifi
        if not wifi:
            return None
        total = 0.0
        for d in wifi:
            s = SECURITY_SCORE.get(d.security, 50)
            if d.flags.get("wps"):
                s -= 10
            if d.flags.get("tkip") and d.security not in ("WEP", "WPA"):
                s -= 15
            total += max(0, s)
        score = round(total / len(wifi))
        for letter, floor, color, verdict in GRADES:
            if score >= floor:
                return {"letter": letter, "score": score, "color": color, "verdict": verdict, "networks": len(wifi)}

    def discovery(self, points=120):
        """Devices found so far against time: [(epoch, wifi so far, bluetooth so far)], at most points long."""
        firsts = sorted((d.first, d.kind == WIFI) for d in self.devices.values()
                        if d.first is not None and d.kind != "CELL")
        if not firsts:
            return []
        start, end = firsts[0][0], firsts[-1][0]
        step = max(1e-6, (end - start) / max(1, points - 1))
        out, w, b, i = [], 0, 0, 0
        for k in range(points):
            t = start + k * step if k < points - 1 else end
            while i < len(firsts) and firsts[i][0] <= t:
                if firsts[i][1]:
                    w += 1
                else:
                    b += 1
                i += 1
            out.append((t, w, b))
            if end <= start:
                break
        return out

    def signal_spread(self, kinds=(WIFI,)):
        """How strong the best reading of each device was, in steps: [(label, count, lower edge dBm)]."""
        counts = [0] * len(RSSI_STEPS)
        for d in self.devices.values():
            if d.kind not in kinds or d.best is None:
                continue
            for i, (_, floor) in enumerate(RSSI_STEPS):
                if d.best >= floor:
                    counts[i] += 1
                    break
        return [(name, counts[i], floor) for i, (name, floor) in enumerate(RSSI_STEPS)]

    def summary(self):
        """The headline numbers, worked out once for the counters, the overview and the report."""
        wifi, bt = self.wifi, self.bluetooth
        sec = dict(self.security())
        bands = dict(self.bands())
        alerts = [a for a in self.alerts if a["alert"]]
        km = self.distance_m / 1000.0
        minutes = self.duration / 60.0
        found = len(wifi) + len(bt)
        return {
            "wifi": len(wifi), "bluetooth": len(bt), "ble": len(self.of(BLE)), "classic": len(self.of(BT)),
            "cells": len(self.of("CELL")), "devices": found,
            "alerts": len(alerts), "detections": len(self.alerts), "following": sum(1 for a in self.alerts
                                                                                       if a.get("following")),
            "open": sec.get("Open", 0), "weak": sec.get("WEP", 0) + sec.get("WPA", 0),
            "at_risk": sec.get("Open", 0) + sec.get("WEP", 0) + sec.get("WPA", 0),
            "modern": sec.get("WPA3", 0) + sec.get("WPA2/WPA3", 0) + sec.get("OWE", 0),
            "wps": sum(1 for d in wifi if d.flags.get("wps")), "hidden": sum(1 for d in wifi if not d.name),
            "band_24": bands.get("2.4", 0), "band_5": bands.get("5", 0), "band_6": bands.get("6", 0),
            "names": len({d.name for d in wifi if d.name}),
            "makers": len({d.vendor for d in self.devices.values() if d.vendor not in ("", RANDOM, UNKNOWN)}),
            "private_bt": sum(1 for d in bt if d.random),
            "distance_m": self.distance_m, "duration": self.duration, "moving_s": self.moving_s,
            "avg_kmh": self.distance_m / self.moving_s * 3.6 if self.moving_s else 0.0,
            "top_kmh": self.top_speed * 3.6,
            "per_km": found / km if km >= 0.2 else None,
            "per_min": found / minutes if minutes >= 0.5 else None,
            "travelled": len(self.travelled(10 ** 6)),
        }


# What each kind of security is worth to the grade, and the grades themselves.
SECURITY_SCORE = {"Open": 0, "WEP": 5, "WPA": 25, "WPA2": 70, "WPA2/WPA3": 88, "WPA3": 100, "OWE": 80,
                  "Enterprise": 100}
GRADES = (("A", 85, "#2fd27a", "Well protected: modern encryption almost everywhere."),
          ("B", 72, "#9bd35a", "Mostly sound: WPA2 dominates, with few weak spots."),
          ("C", 58, "#f5b301", "Mixed: a real share of networks is open or poorly set up."),
          ("D", 42, "#ff7a45", "Weak: many networks are open, outdated or leaking WPS."),
          ("F", 0, "#ff4d5e", "Exposed: most of what was heard has little or no protection."))
RSSI_STEPS = (("≥ -50", -50), ("-50 to -60", -60), ("-60 to -70", -70), ("-70 to -80", -80),
              ("-80 to -90", -90), ("< -90", -999))


def clock(seconds):
    """A length of time the way people say it: 40 s, 12 min, 1 h 05 min, 2 d 3 h."""
    s = int(round(seconds or 0))
    if s < 60:
        return "%d s" % s
    if s < 3600:
        return "%d min" % (s // 60) if s >= 600 else "%d m %02d s" % (s // 60, s % 60)
    if s < 86400:
        return "%d h %02d min" % (s // 3600, s % 3600 // 60)
    return "%d d %d h" % (s // 86400, s % 86400 // 3600)


# Reading
def _open_text(path):
    """Open plain or gzip text without materializing the whole decoded log."""
    with Path(path).open("rb") as probe:
        compressed = probe.read(2) == b"\x1f\x8b"
    opener = gzip.open if compressed else open
    return opener(path, "rt", encoding="utf-8", errors="replace", newline="")


def _num(value, cast=float):
    try:
        return cast(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        try:
            return cast(float(value))
        except (TypeError, ValueError):
            return None


def read_log(path, report, fixes):
    """Add one WiGLE CSV to the report. fixes collects (epoch, lat, lon) for the route."""
    with _open_text(path) as source:
        return _read_log(source, path, report, fixes)


def _read_log(f, path, report, fixes):
    reader = csv.reader(f)
    first = next(reader, None)
    if first is None:
        return 0
    header = first
    if first and first[0].startswith("WigleWifi"):
        if not report.meta:
            report.meta = dict(item.split("=", 1) for item in first[1:] if "=" in item)
            report.meta["format"] = first[0]
        header = next(reader, None) or []
    col = {name.strip(): i for i, name in enumerate(header)}
    need = ("MAC", "CurrentLatitude", "CurrentLongitude")
    if not all(n in col for n in need):
        raise ValueError("%s is not a WiGLE CSV log" % Path(path).name)
    i_mac, i_lat, i_lon = col["MAC"], col["CurrentLatitude"], col["CurrentLongitude"]
    i_ssid, i_auth, i_time = col.get("SSID"), col.get("AuthMode"), col.get("FirstSeen")
    i_ch, i_freq, i_rssi, i_type, i_mfgr = (col.get("Channel"), col.get("Frequency"), col.get("RSSI"),
                                            col.get("Type"), col.get("MfgrId"))
    width = max(col.values()) + 1
    name = Path(path).name
    devices = report.devices
    auths = {}
    rows = 0
    last_fix = None
    for row in reader:
        if len(row) < width:
            if len(row) < 3:
                continue
            row = row + [""] * (width - len(row))
        lat, lon = _num(row[i_lat]), _num(row[i_lon])
        if lat is None or lon is None or (abs(lat) < 1e-6 and abs(lon) < 1e-6) or abs(lat) > 90 or abs(lon) > 180:
            report.skipped += 1
            continue
        mac = row[i_mac].strip().lower()
        if not mac:
            report.skipped += 1
            continue
        kind = (row[i_type].strip().upper() if i_type is not None else "") or WIFI
        if kind in CELL_TYPES:
            kind = "CELL"
        when = epoch_of(row[i_time]) if i_time is not None else None
        rssi = _num(row[i_rssi], int) if i_rssi is not None else None
        rows += 1
        if when is not None:
            fix = (when, lat, lon)
            if fix != last_fix:
                fixes.append(fix)
                last_fix = fix
        key = (kind, mac)
        d = devices.get(key)
        at = (lat, lon, when)        # one tuple for start, best and furthest: every log ever holds a million devices
        if d is None:
            d = devices[key] = Device(kind, mac)
            d.start = at
        d.count += 1
        d.in_log(name)
        ssid = row[i_ssid].strip() if i_ssid is not None else ""
        if ssid:
            d.heard_name(ssid)
        if i_auth is not None and row[i_auth] and (not d.auth or kind == WIFI):
            auth = row[i_auth]
            d.auth = auths.setdefault(auth, auth)
        if kind == WIFI:
            ch = _num(row[i_ch], int) if i_ch is not None else None
            if ch:
                d.channel = ch
            fq = _num(row[i_freq], int) if i_freq is not None else None
            if fq:
                d.freq = fq
        if i_mfgr is not None and row[i_mfgr]:
            d.mfgr = _num(row[i_mfgr], int)
        if when is not None:
            d.first = when if d.first is None else min(d.first, when)
            d.last = when if d.last is None else max(d.last, when)
        if rssi is not None:
            if d.best is None or rssi > d.best:
                d.best, d.best_at = rssi, at
            w = 10 ** ((max(-110, min(-20, rssi)) + 110) / 20.0)
            d.sum_w += w
            d.sum_lat += lat * w
            d.sum_lon += lon * w
        elif d.best_at is None:
            d.best_at = at
        if d.start is not None and d.count % 3 == 1:
            gone = distance_m(d.start[:2], (lat, lon))
            if gone > d.spread:
                d.spread, d.far_at = gone, at
    report.rows += rows
    return rows


def _finish_devices(report, classify=True):
    for d in report.devices.values():
        d.random = is_random(d.mac)
        d.vendor = VENDORS.name(d.mac, d.mfgr)
        if d.kind == WIFI:
            d.security = security_of(d.auth)
            d.flags = flags_of(d.auth)
            d.band = band_of(d.freq, d.channel)
        if classify:
            key = (d.kind, d.mac, d.name, d.mfgr, d.random)
            got = _CLASSIFIED.get(key, _CLASSIFIED)
            if got is _CLASSIFIED:
                got = _classify(d)
                if len(_CLASSIFIED) > 500000:
                    _CLASSIFIED.clear()
                _CLASSIFIED[key] = got
            d.detection = dict(got) if got else got


# What the signatures said about a device, for the next log that holds the same one: every log ever saved hears most
# devices on many drives (one imported Biscuit backup: 4 million rows, 400 thousand devices).
_CLASSIFIED = {}


def _classify(d):
    """Run the Recon signatures over what the log kept of a device: its address and its name."""
    try:
        if d.kind == WIFI:
            result = recon.classify_wifi(d.mac.upper(), d.name)
        elif d.kind in (BLE, BT):
            manufacturer = {d.mfgr: b""} if isinstance(d.mfgr, int) else None
            ad = recon.advertisement_from_properties(name=d.name or None, manufacturer=manufacturer)
            if not ad:
                ad = b"\x02\x01\x06"
            result = recon.classify_ble(d.mac.upper(), 1 if d.random else 0, ad)
        else:
            return None
    except Exception:
        return None
    if not result.get("category") or result.get("hint_only"):
        return None
    return {"category": result["category"], "label": result.get("label") or result["category"],
            "confidence": recon.CONFIDENCE_KEYS.get(result.get("confidence"), "low"),
            "evidence": result.get("evidence", ""), "vendor": result.get("vendor", "")}


def _route(report, fixes):
    fixes.sort()
    pieces, piece, last = [], [], None
    distance = moving = top = 0.0
    speeds = []
    for when, lat, lon in fixes:
        if last is None:
            piece = [(lat, lon, when)]
            last = (when, lat, lon)
            continue
        dt = when - last[0]
        step = distance_m(last[1:], (lat, lon))
        if dt > GAP_SECONDS or (dt > 0 and step / dt > JUMP_MPS) or (dt <= 0 and step > 500):
            if len(piece) > 1:
                pieces.append(piece)
            piece = [(lat, lon, when)]
            last = (when, lat, lon)
            continue
        if step < ROUTE_STEP_M and dt < 60:
            continue
        distance += step
        moving += dt
        if dt >= 3:
            speeds.append(step / dt)
        piece.append((lat, lon, when))
        last = (when, lat, lon)
    if len(piece) > 1:
        pieces.append(piece)
    if speeds:
        speeds.sort()
        top = speeds[int(0.98 * (len(speeds) - 1))]
    report.route, report.distance_m, report.moving_s, report.top_speed = pieces, distance, moving, top
    times = [f[0] for f in fixes]
    if times:
        report.started, report.ended = times[0], times[-1]
    # How much was new along each stretch: the heat line.
    firsts = sorted(d.first for d in report.devices.values() if d.first is not None)
    heat = []
    for piece in pieces:
        values = []
        for a, b in zip(piece, piece[1:] + [piece[-1]]):
            n = bisect_right(firsts, b[2]) - bisect_left(firsts, a[2])
            span = max(1.0, distance_m(a[:2], b[:2]))
            values.append(n / span)
        heat.append(values)
    flat = sorted(v for vs in heat for v in vs)
    top_v = flat[int(0.95 * (len(flat) - 1))] if flat else 0
    for piece, values in zip(pieces, heat):
        for (lat, lon, _), v in zip(piece, values):
            report.route_heat.append((lat, lon, min(1.0, v / top_v) if top_v else 0.0))


BIN_STEPS = (10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200, 86400, 172800, 604800,
             1209600, 2592000)     # up to 30 days a bar: every log ever saved can span years
MAX_BARS = 90


def span_name(seconds):
    if seconds < 60:
        return "%d seconds" % seconds
    if seconds == 60:
        return "one minute"
    if seconds < 3600:
        return "%d minutes" % (seconds // 60)
    if seconds == 3600:
        return "one hour"
    if seconds < 86400:
        return "%d hours" % (seconds // 3600)
    if seconds == 86400:
        return "one day"
    if seconds == 604800:
        return "one week"
    if seconds % 604800 == 0:
        return "%d weeks" % (seconds // 604800)
    return "%d days" % (seconds // 86400)


def _timeline(report):
    """New devices over the drive, in as many bars as read well: seconds for a short drive, hours for a week."""
    if report.started is None:
        return
    span = max(1.0, report.ended - report.started)
    step = next((s for s in BIN_STEPS if span / s <= MAX_BARS), BIN_STEPS[-1])
    report.bin_seconds = step
    start = int(report.started // step * step)
    end = int(report.ended // step * step)
    bins = defaultdict(lambda: [0, 0, 0])
    for d in report.devices.values():
        if d.first is not None:
            bins[int(d.first // step * step)][0 if d.kind == WIFI else 1] += 1
    for a in report.alerts:
        if a["alert"] and a["first"]:
            bins[int(a["first"] // step * step)][2] += 1
    report.timeline = [(t, *bins.get(t, (0, 0, 0))) for t in range(start, end + step, step)]


# Alerts
def alert_logs(root):
    folder = Path(root) / "recon"
    try:
        return sorted(list(folder.glob("drive_*.jsonl")) + list(folder.glob("recon_*.jsonl")))
    except OSError:
        return []


def read_alert_log(path, start=None, end=None):
    out = []
    try:
        f = open(path, encoding="utf-8", errors="replace")
    except OSError:
        return out
    with f:
        for line in f:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if not isinstance(r, dict) or not r.get("category"):
                continue
            t = r.get("time")
            if not isinstance(t, (int, float)):
                continue
            if start is not None and not (start - ALERT_WINDOW <= t <= end + ALERT_WINDOW):
                continue
            r["_file"] = Path(path).name
            out.append(r)
    return out


def _group(records, report):
    """One entry per device and kind, with every sighting kept for the map."""
    labels = dict(recon.CATEGORY_LABELS)
    try:
        from quartermaster import drive_watch
        labels.update(drive_watch.LABELS)
    except Exception:
        pass
    rank = {"low": 1, "medium": 2, "high": 3}
    groups = {}
    for r in records:
        key = (r["category"], (r.get("address") or "").upper() or r.get("name") or "")
        g = groups.get(key)
        where = r.get("receiver") or {}
        lat, lon = where.get("latitude"), where.get("longitude")
        rssi = r.get("rssi_dbm", r.get("rssi"))
        if g is None:
            g = groups[key] = {"category": r["category"], "label": r.get("label") or labels.get(r["category"],
                                                                                              r["category"]),
                               "address": (r.get("address") or "").upper(), "name": r.get("name") or "",
                               "transport": r.get("transport", ""), "confidence": r.get("confidence", "low"),
                               "evidence": r.get("evidence", ""), "vendor": r.get("vendor", ""),
                               "alert": False, "following": False, "owner": r.get("owner", ""),
                               "first": r["time"], "last": r["time"], "count": 0, "best": None,
                               "lat": None, "lon": None, "sightings": [], "source": "live",
                               "files": set()}
        g["count"] += 1
        g["files"].add(r.get("_file", ""))
        g["first"], g["last"] = min(g["first"], r["time"]), max(g["last"], r["time"])
        g["alert"] = g["alert"] or bool(r.get("alert"))
        g["following"] = g["following"] or bool(r.get("following"))
        if r.get("name") and not g["name"]:
            g["name"] = r["name"]
        if rank.get(r.get("confidence"), 0) > rank.get(g["confidence"], 0):
            g["confidence"], g["evidence"] = r["confidence"], r.get("evidence", g["evidence"])
        for field in ("owner", "vendor", "channel", "security", "remote_id"):
            if r.get(field) and not g.get(field):
                g[field] = r[field]
        if isinstance(lat, (int, float)) and isinstance(lon, (int, float)):
            g["sightings"].append((lat, lon, r["time"], rssi))
            if g["lat"] is None or (isinstance(rssi, (int, float)) and (g["best"] is None or rssi > g["best"])):
                g["lat"], g["lon"] = lat, lon
                if isinstance(rssi, (int, float)):
                    g["best"] = rssi
    # A device the live logs missed but the signatures find in the WiGLE log.
    known = {g["address"] for g in groups.values() if g["address"]}
    for d in report.devices.values():
        det = d.detection
        if not det or d.mac.upper() in known:
            continue
        where = d.where
        groups[(det["category"], d.mac.upper())] = {
            "category": det["category"], "label": det["label"], "address": d.mac.upper(), "name": d.name,
            "transport": "wifi" if d.kind == WIFI else "ble", "confidence": det["confidence"],
            "evidence": det["evidence"], "vendor": det["vendor"] or d.vendor, "alert": False,
            "following": d.travelled, "owner": "", "first": d.first, "last": d.last, "count": d.count,
            "best": d.best, "lat": where[0] if where else None, "lon": where[1] if where else None,
            "sightings": [d.best_at] if d.best_at else [], "source": "log", "files": set(d.logs)}
    out = sorted(groups.values(), key=lambda g: (not g["alert"], -rank.get(g["confidence"], 0), g["first"] or 0))
    for g in out:
        g["files"] = sorted(f for f in g["files"] if f)
    return out


def analyze(paths, root=None, alert_paths=None, classify=True, progress=None):
    """Build a Report from WiGLE logs. root is the app's data folder, whose recon/ logs are matched by time."""
    report = Report()
    fixes = []
    for i, path in enumerate(paths):
        if progress:
            progress("Reading %s" % Path(path).name, i / max(1, len(paths)))
        try:
            read_log(path, report, fixes)
        except (OSError, ValueError, EOFError, csv.Error, zlib.error) as exc:
            # One broken or foreign file among many leaves the rest to be shown; with none readable it is said.
            report.unreadable.append((Path(path), str(exc) or exc.__class__.__name__))
            if len(report.unreadable) == len(paths):
                raise
            continue
        report.files.append(Path(path))
    if progress:
        progress("Working out the route", 0.8)
    _finish_devices(report, classify)
    _route(report, fixes)
    if alert_paths is None:
        alert_paths = alert_logs(root) if root is not None else []
    records = []
    if report.started is not None:
        for p in alert_paths:
            got = read_alert_log(p, report.started, report.ended)
            if got:
                report.alert_files.append(Path(p))
                records.extend(got)
    report.alerts = _group(records, report)
    _timeline(report)
    if progress:
        progress("Done", 1.0)
    return report
