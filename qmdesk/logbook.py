"""The log analyzer: open any log from the Logs page and see everything in it, one kind of radio at a time.

A drive leaves up to three files: the WiGLE CSV (Wi-Fi, Bluetooth and cell towers), the aircraft file (ADS-B) and
the mesh file (Meshtastic and MeshCore nodes heard over LoRa), plus the Drive Alerts and Recon logs in recon/.
open_logs() reads whichever of them are picked, adds the files that belong to the same drive, and gives back one
Book: a Section per kind (Wi-Fi, Bluetooth, Cell, LoRa, Aircraft, Alerted), each a list of plain rows with the
same fields, so the page can sort, filter, map and export any of them the same way.

The Wi-Fi and Bluetooth reading is analysis.analyze(), the same as the Analyze page, so both always agree.
No Qt in here, so a book can be built in a worker thread and tested on its own.
"""

import calendar
from collections import Counter
import csv
import gzip
import io
import json
import math
from pathlib import Path
import time

from quartermaster import adsb, mesh, unlocated, wigle
from quartermaster.config import is_mac

from . import analysis
from .analysis import BLE, WIFI

READ_LIMIT = 64 * 1024 * 1024

# Kinds of file
WIGLE_LOG, AIRCRAFT_LOG, MESH_LOG, LORA_LOG = "wigle", "aircraft", "mesh", "lora"
LOCAL_LOG = "local"
LORA_GLOB = "quartermaster_*.lora.jsonl"     # every LoRa packet heard by a USB radio, one JSON object a line


def file_kind(path):
    name = Path(path).name
    if unlocated.is_local(path):
        return LOCAL_LOG
    if adsb.is_aircraft(name):
        return AIRCRAFT_LOG
    if mesh.is_mesh(name):
        return MESH_LOG
    if name.endswith(".lora.jsonl"):
        return LORA_LOG
    return WIGLE_LOG


def companions(path):
    """Every file of the drive that path belongs to, path first: its WiGLE log, aircraft file and mesh file."""
    path = Path(path)
    original = path
    if unlocated.is_local(path):
        path = unlocated.base(path)
    name = path.name
    for suffix in (".aircraft.json.gz", ".mesh.json.gz", ".lora.jsonl"):
        if name.endswith(suffix):
            stem = name[:-len(suffix)]
            break
    else:
        stem = name.split(".wigle.csv")[0] if ".wigle.csv" in name else None
    out = [original]
    if stem is None:
        return out
    for other in (stem + ".wigle.csv", stem + ".wigle.csv.gz", stem + ".aircraft.json.gz", stem + ".mesh.json.gz",
                  stem + ".lora.jsonl"):
        p = path.with_name(other)
        if p != original and p.exists():
            out.append(p)
    out.extend(p for p in unlocated.companions(path) if p not in out)
    return out


def drive_of(name):
    """The drive a file name belongs to: quartermaster_20261128-101500 for all of its files."""
    return str(name).split(", ")[0].split(".")[0]


def summary_files(path):
    """The small CSV tables the engine writes beside an aircraft or mesh file."""
    kind = file_kind(path)
    if kind == AIRCRAFT_LOG:
        return [adsb.summary_path(Path(path))]
    if kind == MESH_LOG:
        return [mesh.summary_path(Path(path))]
    return []


def held(path):
    """What an aircraft or mesh file holds, from the small table beside it: {"count", "placed", "packets", "seconds"}.
    None when there is no table to read, as with a packet log."""
    kind = file_kind(path)
    if kind not in (AIRCRAFT_LOG, MESH_LOG):
        return None
    place = "ClosestLatitude" if kind == AIRCRAFT_LOG else "OwnLatitude"
    out, first, last = {"count": 0, "placed": 0, "packets": 0, "seconds": 0}, "", ""
    try:
        with open(summary_files(path)[0], encoding="utf-8", errors="replace", newline="") as f:
            for row in csv.DictReader(f):
                out["count"] += 1
                out["placed"] += bool(row.get(place))
                if (row.get("Heard") or "").isdigit():
                    out["packets"] += int(row["Heard"])
                if row.get("FirstSeen"):
                    first = min(first or row["FirstSeen"], row["FirstSeen"])
                last = max(last, row.get("LastSeen") or "")
    except (OSError, csv.Error):
        return None
    if first and last:
        start, end = _utc(first), _utc(last)
        if start is not None and end is not None:
            out["seconds"] = max(0, int(end - start))
    return out


def started(name):
    """When the log of this name was begun, from its UTC stamp, or None."""
    try:
        return calendar.timegm(time.strptime(str(name)[14:29], "%Y%m%d-%H%M%S"))
    except ValueError:
        return None


# Columns: (key, title, type, priority). Lower priority numbers stay on screen longest when space runs out.
TEXT, NUM, TIME, RSSI, MONO, FLAG = "text", "num", "time", "rssi", "mono", "flag"


class Column:
    __slots__ = ("key", "title", "type", "priority")

    def __init__(self, key, title, type_=TEXT, priority=5):
        self.key, self.title, self.type, self.priority = key, title, type_, priority


class Section:
    """One kind of thing found: its rows, the columns to show, the filters that make sense and the facts to lead with."""

    def __init__(self, key, title, color, columns, facets=(), detail=()):
        self.key, self.title, self.color = key, title, color
        self.columns = columns
        self.facets = list(facets)          # [(field, title)]: the filter menus
        self.detail = list(detail)          # [(field, title)]: the order of the details pane
        self.rows = []
        self.facts = []                     # [(label, value)] for the overview card
        self.highlights = []                # [(level, sentence)]

    def __len__(self):
        return len(self.rows)

    def facet_values(self, field):
        c = Counter()
        for r in self.rows:
            v = r.get(field)
            if isinstance(v, (list, tuple)):
                c.update(x for x in v if x)
            elif v not in (None, ""):
                c[v] += 1
        return c.most_common()

    @property
    def mapped(self):
        return sum(1 for r in self.rows if r.get("lat") is not None)


class Book:
    def __init__(self):
        self.files = []                     # every file read
        self.missing = []                   # (file, why) for what could not be read
        self.report = None                  # analysis.Report of the WiGLE logs, when there were any
        self.sections = {}
        self.started = self.ended = None
        self.route = []

    def section(self, key):
        return self.sections.get(key)

    @property
    def order(self):
        return [self.sections[k] for k in SECTION_ORDER if k in self.sections]

    @property
    def total(self):
        return sum(len(s) for s in self.sections.values())

    def _span(self, first, last):
        for t in (first, last):
            if isinstance(t, (int, float)) and t > wigle.MIN_EPOCH:
                self.started = t if self.started is None else min(self.started, t)
                self.ended = t if self.ended is None else max(self.ended, t)


SECTION_ORDER = ("alerted", "wifi", "bluetooth", "cell", "lora", "aircraft")


def _when(epoch):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(epoch)) if epoch else ""


def _num(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return value
    try:
        return float(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _utc(text):
    return analysis.epoch_of(text) if text else None


def _finish(row, *words):
    """The text a search looks through."""
    row["_search"] = " ".join(str(w) for w in words if w not in (None, "")).lower()
    return row


# Wi-Fi
WIFI_COLUMNS = [
    Column("name", "Network", TEXT, 0), Column("mac", "BSSID", MONO, 1), Column("security", "Security", TEXT, 1),
    Column("band", "Band", TEXT, 2), Column("channel", "Ch", NUM, 2), Column("best", "Best", RSSI, 1),
    Column("vendor", "Vendor", TEXT, 3), Column("count", "Seen", NUM, 3), Column("flags", "Flags", FLAG, 4),
    Column("first", "First seen", TIME, 5), Column("last", "Last seen", TIME, 6), Column("freq", "MHz", NUM, 7),
]
WIFI_FACETS = [("security", "Security"), ("band", "Band"), ("flags", "Flag"), ("vendor", "Vendor"),
               ("name_kind", "Looks like")]
WIFI_DETAIL = [("name", "Network name"), ("mac", "BSSID"), ("vendor", "Vendor"), ("security", "Security"),
               ("auth", "Capabilities"), ("security_note", "What that means"), ("band", "Band"),
               ("channel", "Channel"), ("freq", "Frequency"), ("best", "Strongest signal"), ("count", "Times heard"),
               ("first", "First heard"), ("last", "Last heard"), ("heard_for", "Heard for"),
               ("spread", "Heard over"), ("flags", "Flags"), ("name_kind", "Looks like"),
               ("detection", "Recon match"), ("place", "Most likely place"), ("logs", "In logs")]


def _flags_wifi(d):
    out = []
    if d.security in ("Open", "WEP", "WPA"):
        out.append({"Open": "Open", "WEP": "WEP", "WPA": "Old WPA"}[d.security])
    if d.flags.get("wps"):
        out.append("WPS")
    if d.flags.get("tkip") and d.security not in ("WEP", "WPA"):
        out.append("TKIP only")
    if not d.name:
        out.append("Hidden")
    if analysis.name_kind(d.name) == "Factory name":
        out.append("Factory name")
    if d.random:
        out.append("Random MAC")
    if d.flags.get("adhoc"):
        out.append("Ad hoc")
    if d.flags.get("mesh"):
        out.append("Mesh")
    if d.detection:
        out.append("Recon match")
    return out


def _device_common(d):
    where = d.where
    return {"mac": d.mac.upper(), "name": d.name, "vendor": d.vendor, "best": d.best, "count": d.count,
            "first": d.first, "last": d.last, "heard_for": _span_text(d.seconds), "spread": _metres(d.spread),
            "lat": where[0] if where else None, "lon": where[1] if where else None,
            "place": "%.6f, %.6f" % where if where else "", "logs": ", ".join(sorted(d.logs)),
            "detection": d.detection["label"] if d.detection else "", "random": d.random,
            "trail": [d.start[:2]] + ([d.far_at[:2]] if d.far_at else []) if d.start else []}


def _metres(m):
    if not m:
        return ""
    return "%.1f km" % (m / 1000.0) if m >= 1000 else "%d m" % round(m)


def _span_text(seconds):
    seconds = int(seconds or 0)
    if seconds <= 0:
        return ""
    h, rest = divmod(seconds, 3600)
    m, s = divmod(rest, 60)
    return "%dh %02dm" % (h, m) if h else ("%dm %02ds" % (m, s) if m else "%ds" % s)


def wifi_section(report):
    s = Section("wifi", "Wi-Fi", "wifi", WIFI_COLUMNS, WIFI_FACETS, WIFI_DETAIL)
    for d in report.wifi:
        row = _device_common(d)
        flags = _flags_wifi(d)
        row.update(kind=WIFI, security=d.security, auth=d.auth, band=("%s GHz" % d.band) if d.band else "",
                   band_key=d.band, channel=d.channel, freq=d.freq, flags=flags,
                   security_note=analysis.SECURITY_NOTES.get(d.security, ""),
                   name_kind=analysis.name_kind(d.name),
                   level="bad" if d.security in ("WEP", "Open", "WPA") or d.detection else
                   ("warn" if d.flags.get("wps") else ""))
        s.rows.append(_finish(row, d.name, d.mac, d.vendor, d.security, d.auth, row["band"], d.channel,
                              " ".join(flags), row["name_kind"], row["detection"]))
    n = len(s.rows)
    if n:
        sec = dict(report.security())
        bands = dict(report.bands())
        s.facts = [("Networks", "{:,}".format(n)),
                   ("2.4 / 5 / 6 GHz", "%s / %s / %s" % tuple("{:,}".format(bands.get(b, 0)) for b in ("2.4", "5",
                                                                                                       "6"))),
                   ("Open or broken", "{:,}".format(sec.get("Open", 0) + sec.get("WEP", 0) + sec.get("WPA", 0))),
                   ("WPA3", "{:,}".format(sec.get("WPA3", 0) + sec.get("WPA2/WPA3", 0))),
                   ("Hidden", "{:,}".format(sum(1 for r in s.rows if not r["name"])))]
        weak = sec.get("WEP", 0) + sec.get("WPA", 0)
        if weak:
            s.highlights.append(("bad", "%d network%s on WEP or first-generation WPA." % (weak, _s(weak))))
        if sec.get("Open"):
            s.highlights.append(("warn", "%d open network%s with no password." % (sec["Open"], _s(sec["Open"]))))
    return s


def _s(n):
    return "" if n == 1 else "s"


# Bluetooth
BT_COLUMNS = [
    Column("name", "Name", TEXT, 0), Column("mac", "Address", MONO, 1), Column("type", "Type", TEXT, 1),
    Column("best", "Best", RSSI, 1), Column("vendor", "Maker", TEXT, 2), Column("count", "Seen", NUM, 3),
    Column("flags", "Flags", FLAG, 3), Column("spread", "Heard over", TEXT, 4),
    Column("first", "First seen", TIME, 5), Column("last", "Last seen", TIME, 6),
]
BT_FACETS = [("type", "Type"), ("flags", "Flag"), ("vendor", "Maker"), ("detection", "Recon match")]
BT_DETAIL = [("name", "Name"), ("mac", "Address"), ("type", "Type"), ("address_kind", "Address kind"),
             ("vendor", "Maker"), ("mfgr", "Manufacturer ID"), ("auth", "Capabilities"),
             ("best", "Strongest signal"), ("count", "Times heard"), ("first", "First heard"),
             ("last", "Last heard"), ("heard_for", "Heard for"), ("spread", "Heard over"), ("flags", "Flags"),
             ("detection", "Recon match"), ("evidence", "Why it matched"), ("place", "Most likely place"),
             ("logs", "In logs")]


def bluetooth_section(report):
    s = Section("bluetooth", "Bluetooth", "ble", BT_COLUMNS, BT_FACETS, BT_DETAIL)
    for d in report.bluetooth:
        row = _device_common(d)
        flags = []
        if d.random:
            flags.append("Private address")
        if d.travelled:
            flags.append("Travelled with you")
        if d.detection:
            flags.append("Recon match")
        if not d.name:
            flags.append("No name")
        row.update(kind=d.kind, type="Bluetooth LE" if d.kind == BLE else "Classic", flags=flags,
                   mfgr=("0x%04X" % d.mfgr) if isinstance(d.mfgr, int) else "", auth=d.auth,
                   address_kind="Private (random)" if d.random else "Public (fixed)",
                   evidence=d.detection["evidence"] if d.detection else "",
                   level="bad" if d.detection and d.travelled else ("warn" if d.detection or d.travelled else ""))
        s.rows.append(_finish(row, d.name, d.mac, d.vendor, row["type"], " ".join(flags), row["detection"],
                              row["mfgr"]))
    n = len(s.rows)
    if n:
        le = sum(1 for r in s.rows if r["kind"] == BLE)
        trav = sum(1 for r in s.rows if "Travelled with you" in r["flags"])
        s.facts = [("Devices", "{:,}".format(n)), ("LE / Classic", "{:,} / {:,}".format(le, n - le)),
                   ("Private address", "%d%%" % round(100.0 * sum(r["random"] for r in s.rows) / n)),
                   ("Travelled with you", "{:,}".format(trav)),
                   ("Recon matches", "{:,}".format(sum(1 for r in s.rows if r["detection"])))]
        if trav:
            s.highlights.append(("warn", "%d Bluetooth device%s stayed with you over distance." % (trav, _s(trav))))
    return s


# Cell towers
CELL_COLUMNS = [
    Column("name", "Operator", TEXT, 0), Column("mac", "Cell ID", MONO, 0), Column("network", "Network", MONO, 2),
    Column("best", "Best", RSSI, 1), Column("count", "Seen", NUM, 3), Column("first", "First seen", TIME, 4),
    Column("last", "Last seen", TIME, 5),
]
CELL_DETAIL = [("name", "Operator"), ("mac", "Cell ID"), ("network", "Network code"), ("parts", "MCC / MNC / area / cell"),
               ("best", "Strongest signal"), ("count", "Times heard"), ("first", "First heard"), ("last", "Last heard"),
               ("place", "Most likely place"), ("logs", "In logs")]


def cell_section(report):
    s = Section("cell", "Cell", "cell", CELL_COLUMNS, [("name", "Operator"), ("network", "Network")], CELL_DETAIL)
    for d in report.of("CELL"):
        row = _device_common(d)
        parts = d.mac.upper().replace("-", "_").split("_")
        row.update(kind="CELL", network=d.auth, mac=d.mac.upper(), parts=" / ".join(parts) if len(parts) > 1 else "",
                   flags=[], level="")
        s.rows.append(_finish(row, d.name, d.mac, d.auth))
    if s.rows:
        s.facts = [("Towers", "{:,}".format(len(s.rows))),
                   ("Operators", "{:,}".format(len({r["name"] for r in s.rows if r["name"]})))]
    return s


# Aircraft
# The first part of the ICAO address says which country registered the aircraft (ICAO Annex 10 allocations).
ICAO_BLOCKS = (
    (0xA00000, 0xAFFFFF, "United States"), (0xC00000, 0xC3FFFF, "Canada"), (0x0D0000, 0x0D7FFF, "Mexico"),
    (0x400000, 0x43FFFF, "United Kingdom"), (0x3C0000, 0x3FFFFF, "Germany"), (0x380000, 0x3BFFFF, "France"),
    (0x300000, 0x33FFFF, "Italy"), (0x340000, 0x37FFFF, "Spain"), (0x480000, 0x487FFF, "Netherlands"),
    (0x4B0000, 0x4B7FFF, "Switzerland"), (0x4CA000, 0x4CAFFF, "Ireland"), (0x440000, 0x447FFF, "Austria"),
    (0x448000, 0x44FFFF, "Belgium"), (0x4A8000, 0x4AFFFF, "Sweden"), (0x478000, 0x47FFFF, "Norway"),
    (0x458000, 0x45FFFF, "Denmark"), (0x460000, 0x467FFF, "Finland"), (0x488000, 0x48FFFF, "Poland"),
    (0x490000, 0x497FFF, "Portugal"), (0x4B8000, 0x4BFFFF, "Turkey"), (0x100000, 0x1FFFFF, "Russia"),
    (0x780000, 0x7BFFFF, "China"), (0x840000, 0x87FFFF, "Japan"), (0x718000, 0x71FFFF, "South Korea"),
    (0x7C0000, 0x7FFFFF, "Australia"), (0xC80000, 0xC87FFF, "New Zealand"), (0x800000, 0x83FFFF, "India"),
    (0xE40000, 0xE7FFFF, "Brazil"), (0xE00000, 0xE3FFFF, "Argentina"), (0x0A0000, 0x0A7FFF, "Algeria"),
    (0x008000, 0x00FFFF, "South Africa"), (0x710000, 0x717FFF, "Saudi Arabia"), (0x896000, 0x896FFF, "UAE"),
    (0x738000, 0x73FFFF, "Israel"), (0x880000, 0x887FFF, "Thailand"), (0x750000, 0x757FFF, "Malaysia"),
    (0x768000, 0x76FFFF, "Singapore"), (0x758000, 0x75FFFF, "Philippines"), (0x8A0000, 0x8A7FFF, "Indonesia"),
)
SQUAWKS = {"7500": "Hijack", "7600": "Radio failure", "7700": "Emergency", "1200": "VFR (Americas)",
           "7000": "VFR (Europe)", "2000": "Entering controlled airspace", "1277": "Search and rescue",
           "0000": "No code"}
EMERGENCY_SQUAWKS = ("7500", "7600", "7700")
CATEGORIES = {"A0": "Aircraft", "A1": "Light aircraft", "A2": "Small aircraft", "A3": "Large aircraft",
              "A4": "High-vortex aircraft", "A5": "Heavy aircraft", "A6": "High performance", "A7": "Helicopter",
              "B0": "Other", "B1": "Glider", "B2": "Balloon or airship", "B3": "Parachutist", "B4": "Ultralight",
              "B6": "Drone (UAV)", "B7": "Space vehicle", "C1": "Emergency vehicle", "C2": "Service vehicle",
              "C3": "Obstacle"}

AIR_COLUMNS = [
    Column("callsign", "Callsign", TEXT, 0), Column("mac", "ICAO", MONO, 1), Column("type", "Type", TEXT, 2),
    Column("alt", "Altitude ft", NUM, 1), Column("closest_km", "Closest km", NUM, 2), Column("best", "Best", RSSI, 3),
    Column("country", "Registered", TEXT, 3), Column("squawk", "Squawk", MONO, 4), Column("flags", "Flags", FLAG, 4),
    Column("speed", "Speed kt", NUM, 5), Column("first", "First seen", TIME, 6), Column("last", "Last seen", TIME, 6),
]
AIR_FACETS = [("type", "Type"), ("country", "Registered"), ("flags", "Flag"), ("squawk_name", "Squawk")]
AIR_DETAIL = [("callsign", "Callsign"), ("mac", "ICAO address"), ("country", "Registered in"), ("type", "Type"),
              ("category", "Emitter category"), ("squawk", "Squawk"), ("squawk_name", "Squawk means"),
              ("alt", "Altitude at closest (ft)"), ("speed", "Speed at closest (kt)"), ("track", "Heading at closest"),
              ("closest_km", "Closest to you (km)"), ("furthest_km", "Furthest heard (km)"), ("best", "Strongest signal"),
              ("weakest", "Weakest signal"), ("first", "First heard"), ("last", "Last heard"),
              ("heard_for", "Heard for"), ("flags", "Flags"), ("place", "Closest position"), ("logs", "In logs")]


def icao_country(code):
    try:
        n = int(code, 16)
    except (TypeError, ValueError):
        return ""
    for lo, hi, name in ICAO_BLOCKS:
        if lo <= n <= hi:
            return name
    return ""


def icao_military(code, callsign=""):
    """Words for a military or state aircraft from its address or callsign (planeid.py), else ""."""
    from . import planeid
    return planeid.military(code, callsign)


def _air_row(code, callsign, squawk, category, first, last, best, weakest, near, far, log):
    """near and far are (km, lat, lon, alt, speed, track) or None."""
    code = code.lower()
    callsign = (callsign or "").strip()
    squawk = (squawk or "").strip()
    category = (category or "").strip().upper()
    flags = []
    if squawk in EMERGENCY_SQUAWKS:
        flags.append(SQUAWKS[squawk])
    military = icao_military(code, callsign)
    if military:
        flags.append("Likely military")
    if category == "A7":
        flags.append("Helicopter")
    if category == "B6":
        flags.append("Drone")
    alt = near[3] if near else None
    if alt == "ground":
        flags.append("On the ground")
    elif isinstance(_num(alt), (int, float)) and _num(alt) < 1500:
        flags.append("Low")
    if not callsign:
        flags.append("No callsign")
    lat = near[1] if near else None
    lon = near[2] if near else None
    trail = [(far[1], far[2])] if far and far[1] is not None else []
    row = {"kind": "ADSB", "mac": code.upper(), "name": callsign or code.upper(), "callsign": callsign,
           "country": icao_country(code), "squawk": squawk, "squawk_name": SQUAWKS.get(squawk, ""),
           "category": ("%s, %s" % (category, CATEGORIES[category])) if category in CATEGORIES else category,
           "type": CATEGORIES.get(category, "Aircraft"), "alt": "ground" if alt == "ground" else _num(alt),
           "speed": _num(near[4]) if near else None, "track": _num(near[5]) if near else None,
           "closest_km": _num(near[0]) if near else None, "furthest_km": _num(far[0]) if far else None,
           "best": _num(best), "weakest": _num(weakest), "first": first, "last": last,
           "heard_for": _span_text((last - first) if first and last else 0), "flags": flags,
           "lat": lat, "lon": lon, "place": "%.5f, %.5f" % (lat, lon) if lat is not None else "",
           "trail": trail, "logs": log, "military": military,
           "level": "bad" if squawk in EMERGENCY_SQUAWKS else ("warn" if military else "")}
    return _finish(row, callsign, code, row["country"], row["type"], squawk, row["squawk_name"], " ".join(flags))


def read_aircraft(path):
    """Rows from an aircraft file: from its summary table when it is there (it keeps the first sighting and the
    furthest point), else from the file itself."""
    path = Path(path)
    out = []
    table = adsb.summary_path(path)
    if table.exists():
        with open(table, encoding="utf-8", errors="replace", newline="") as f:
            for r in csv.DictReader(f):
                code = (r.get("ICAO") or "").strip()
                if len(code) != 6:
                    continue

                def point(prefix):
                    lat, lon = _num(r.get(prefix + "Latitude")), _num(r.get(prefix + "Longitude"))
                    if lat is None or lon is None:
                        return None
                    alt = r.get(prefix + "AltitudeFt")
                    return (_num(r.get(prefix + "Km")), lat, lon, "ground" if alt == "ground" else _num(alt),
                            _num(r.get(prefix + "SpeedKt")), _num(r.get(prefix + "Track")))
                out.append(_air_row(code, r.get("Callsign"), r.get("Squawk"), r.get("Category"),
                                    _utc(r.get("FirstSeen")), _utc(r.get("LastSeen")), r.get("StrongestRSSI"),
                                    r.get("WeakestRSSI"), point("Closest"), point("Furthest"), path.name))
        if out:
            return out
    data = adsb.load(path)
    now = data["now"]
    for item in data["aircraft"]:
        if not isinstance(item, dict) or not isinstance(item.get("hex"), str):
            continue
        seen = _num(item.get("seen")) or 0.0
        last = now - seen
        near = None
        if _num(item.get("lat")) is not None and _num(item.get("lon")) is not None:
            near = (None, item["lat"], item["lon"], item.get("alt_baro"), item.get("gs"), item.get("track"))
        out.append(_air_row(item["hex"], item.get("flight"), item.get("squawk"), item.get("category"), last, last,
                            item.get("rssi"), None, near, None, path.name))
    return out


def aircraft_section(rows):
    s = Section("aircraft", "Aircraft", "air", AIR_COLUMNS, AIR_FACETS, AIR_DETAIL)
    merged = {}
    for r in rows:
        old = merged.get(r["mac"])
        if old is None:
            merged[r["mac"]] = r
            continue
        # The same aircraft in two drives: keep the closest pass, the whole span and every log.
        keep, other = (r, old) if (r["closest_km"] or 1e9) < (old["closest_km"] or 1e9) else (old, r)
        firsts = [x for x in (keep["first"], other["first"]) if x]
        lasts = [x for x in (keep["last"], other["last"]) if x]
        keep["first"], keep["last"] = (min(firsts) if firsts else None), (max(lasts) if lasts else None)
        keep["logs"] = ", ".join(sorted(set(keep["logs"].split(", ")) | set(other["logs"].split(", ")) - {""}))
        merged[r["mac"]] = keep
    s.rows = list(merged.values())
    n = len(s.rows)
    if n:
        emerg = [r for r in s.rows if r["squawk"] in EMERGENCY_SQUAWKS]
        mil = sum(1 for r in s.rows if r["military"])
        heli = sum(1 for r in s.rows if r["type"] == "Helicopter")
        near = min((r["closest_km"] for r in s.rows if r["closest_km"] is not None), default=None)
        s.facts = [("Aircraft", "{:,}".format(n)), ("Helicopters", "{:,}".format(heli)),
                   ("Likely military", "{:,}".format(mil)),
                   ("Closest pass", "%.1f km" % near if near is not None else "—"),
                   ("Countries", "{:,}".format(len({r["country"] for r in s.rows if r["country"]})))]
        for r in emerg:
            s.highlights.append(("bad", "%s squawked %s (%s)." % (r["name"], r["squawk"], r["squawk_name"])))
        if mil:
            s.highlights.append(("warn", "%d aircraft in military address ranges." % mil))
    return s


# LoRa: mesh nodes and LoRaWAN networks
LORA_COLUMNS = [
    Column("name", "Name", TEXT, 0), Column("network", "Network", TEXT, 1), Column("mac", "Node", MONO, 1),
    Column("role", "Role", TEXT, 2), Column("best", "RSSI", RSSI, 1), Column("snr", "SNR", NUM, 2),
    Column("hops", "Hops", NUM, 3), Column("count", "Heard", NUM, 3), Column("flags", "Flags", FLAG, 4),
    Column("first", "First seen", TIME, 5), Column("last", "Last seen", TIME, 6),
]
LORA_FACETS = [("network", "Network"), ("role", "Role"), ("flags", "Flag"), ("kinds", "Packet type")]
LORA_DETAIL = [("name", "Name"), ("short", "Short name"), ("network", "Network"), ("mac", "Node ID"),
               ("role", "Role"), ("best", "Strongest signal"), ("snr", "SNR (dB)"), ("hops", "Hops away"),
               ("count", "Packets heard"), ("first", "First heard"), ("last", "Last heard"),
               ("heard_for", "Heard for"), ("packet_mix", "Packets sent"), ("channel_list", "Channels"),
               ("battery_text", "Battery"), ("temperature", "Temperature"), ("position", "Where it is"), ("place", "On the map"),
               ("public_key", "Public key"), ("evidence", "Details"), ("flags", "Flags"), ("logs", "In logs")]
NETWORK_NAMES = {"meshtastic": "Meshtastic", "meshcore": "MeshCore", "lorawan": "LoRaWAN"}


def read_mesh(path):
    path = Path(path)
    data = mesh.load(path)
    out = []
    for node in data["nodes"]:
        if not isinstance(node, dict) or not node.get("node_id"):
            continue
        network = NETWORK_NAMES.get(node.get("network"), str(node.get("network") or "LoRa"))
        reported = node.get("reported") if isinstance(node.get("reported"), dict) else None
        closest = node.get("closest") if isinstance(node.get("closest"), dict) else None
        furthest = node.get("furthest") if isinstance(node.get("furthest"), dict) else None
        lat = lon = None
        position = ""
        if reported and _num(reported.get("lat")) is not None:
            lat, lon = reported["lat"], reported["lon"]
            position = "Its own GPS: %.5f, %.5f" % (lat, lon)
        elif closest and _num(closest.get("lat")) is not None:
            lat, lon = closest["lat"], closest["lon"]
            position = "Near where you heard it best (it sent no position)"
        trail = [(p["lat"], p["lon"]) for p in (closest, furthest) if p and _num(p.get("lat")) is not None
                 and (p["lat"], p["lon"]) != (lat, lon)]
        role = mesh.node_type(node).replace("_", " ").title()
        flags = []
        if reported:
            flags.append("Shares position")
        if node.get("hops") == 0:
            flags.append("Direct")
        if role == "Repeater":
            flags.append("Repeater")
        first, last = _num(node.get("first_seen")), _num(node.get("last_seen"))
        row = {"kind": "LORA", "network": network, "mac": node["node_id"], "name": node.get("name") or node["node_id"],
               "short": node.get("short_name", ""), "role": role, "best": _num(node.get("rssi")),
               "snr": _num(node.get("snr")), "hops": node.get("hops") if isinstance(node.get("hops"), int) else None,
               "count": node.get("heard") or 0, "first": first, "last": last,
               "heard_for": _span_text((last - first) if first and last else 0), "position": position,
               "lat": lat, "lon": lon, "place": "%.5f, %.5f" % (lat, lon) if lat is not None else "",
               "public_key": node.get("public_key", ""), "flags": flags, "trail": trail, "logs": path.name,
               "evidence": "", "level": ""}
        out.append(_finish(row, row["name"], row["short"], network, node["node_id"], role, " ".join(flags)))
    return out


PACKET_NAMES = {"position": "Position", "nodeinfo": "Node info", "text": "Text message", "telemetry": "Telemetry",
                "routing": "Routing", "traceroute": "Traceroute", "neighbors": "Neighbors", "waypoint": "Waypoint",
                "range_test": "Range test", "store_forward": "Store and forward", "map_report": "Map report",
                "admin": "Admin", "encrypted": "Encrypted", "advert": "Advert", "ack": "Ack", "path": "Path",
                "group_text": "Group text", "group_data": "Group data", "request": "Request",
                "response": "Response", "trace": "Trace", "other": "Other"}


def read_lora_packets(path):
    """Nodes from a LoRa packet log (quartermaster-lora-1): one row per node, with what kinds of packet it sent,
    its battery, the position it gave of itself and every place it was heard from. Message text is never in it."""
    path = Path(path)
    nodes = {}
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if not isinstance(r, dict) or r.get("rec") != "packet":
                continue
            node_id = r.get("node")
            t = _num(r.get("t"))
            if not isinstance(node_id, str) or not node_id or t is None:
                continue
            network = NETWORK_NAMES.get(r.get("network"), str(r.get("network") or "LoRa"))
            key = (network, node_id)
            n = nodes.get(key)
            if n is None:
                n = nodes[key] = {"kind": "LORA", "network": network, "mac": node_id, "name": "", "short": "",
                                  "role": "", "best": None, "snr": None, "hops": None, "count": 0, "first": t,
                                  "last": t, "packets": Counter(), "battery": None, "voltage": None, "temperature": "",
                                  "own": None, "heard": [], "best_at": None, "logs": path.name, "evidence": "",
                                  "public_key": "", "channels": set(), "direct_to_you": 0}
            n["count"] += 1
            n["first"], n["last"] = min(n["first"], t), max(n["last"], t)
            for k in ("name", "short", "role"):
                if r.get(k):
                    n[k] = str(r[k])[:40]
            n["packets"][PACKET_NAMES.get(r.get("kind"), "Other")] += 1
            if isinstance(r.get("channel"), int):
                n["channels"].add(r["channel"])
            if isinstance(r.get("hops"), int):
                n["hops"] = r["hops"] if n["hops"] is None else min(n["hops"], r["hops"])
            if r.get("battery") is not None and _num(r.get("battery")) is not None:
                n["battery"] = r["battery"]
            if _num(r.get("voltage")) is not None:
                n["voltage"] = r["voltage"]
            if _num(r.get("temperature")) is not None:
                n["temperature"] = "%.1f °C" % _num(r["temperature"])
            rssi, snr = _num(r.get("rssi")), _num(r.get("snr"))
            lat, lon = _num(r.get("lat")), _num(r.get("lon"))
            if rssi is not None and (n["best"] is None or rssi > n["best"]):
                n["best"], n["snr"] = rssi, snr
                if lat is not None and lon is not None:
                    n["best_at"] = (lat, lon)
            if lat is not None and lon is not None and len(n["heard"]) < 200:
                n["heard"].append((lat, lon))
            nlat, nlon = _num(r.get("node_lat")), _num(r.get("node_lon"))
            if nlat is not None and nlon is not None and not (abs(nlat) < 1e-6 and abs(nlon) < 1e-6):
                n["own"] = (nlat, nlon)
    out = []
    for n in nodes.values():
        lat = lon = None
        if n["own"]:
            (lat, lon), n["position"] = n["own"], "Its own GPS: %.5f, %.5f" % n["own"]
        elif n["best_at"]:
            (lat, lon), n["position"] = n["best_at"], "Near where you heard it best (it sent no position)"
        else:
            n["position"] = ""
        flags = []
        if n["own"]:
            flags.append("Shares position")
        if n["hops"] == 0:
            flags.append("Direct")
        if (n["role"] or "").upper() in ("ROUTER", "REPEATER", "ROUTER_LATE", "ROUTER_CLIENT"):
            flags.append("Repeater")
        if n["packets"].get("Text message") or n["packets"].get("Group text"):
            flags.append("Sends messages")
        if isinstance(n["battery"], (int, float)) and n["battery"] <= 20:
            flags.append("Low battery")
        n.update(name=n["name"] or n["mac"], role=(n["role"] or "").replace("_", " ").title(), lat=lat, lon=lon,
                 place="%.5f, %.5f" % (lat, lon) if lat is not None else "", flags=flags,
                 kinds=[k for k, _ in n["packets"].most_common()],
                 packet_mix=", ".join("%s %d" % (k, v) for k, v in n["packets"].most_common()),
                 channel_list=", ".join(str(c) for c in sorted(n["channels"])),
                 battery_text=("%s%%" % n["battery"] if n["battery"] is not None else "") +
                 (" (%.2f V)" % n["voltage"] if n["voltage"] is not None else ""),
                 trail=[p for p in n["heard"][::max(1, len(n["heard"]) // 40)] if p != (lat, lon)],
                 heard_for=_span_text(n["last"] - n["first"]), level="")
        del n["heard"], n["own"], n["best_at"], n["channels"]
        out.append(_finish(n, n["name"], n["short"], n["network"], n["mac"], n["role"], " ".join(flags),
                           " ".join(n["kinds"])))
    return out


def lorawan_rows(alerts):
    """LoRaWAN networks the Drive Alerts heard: one row per operator, as the alert itself is."""
    out = []
    for a in alerts:
        if a["category"] != "lorawan" and a.get("transport") != "lora":
            continue
        name = a["name"] or a.get("owner") or a["label"]
        row = {"kind": "LORA", "network": "LoRaWAN", "mac": a["address"] or "", "name": name, "short": "",
               "role": "Network operator" if a["category"] == "lorawan" else a["label"], "best": a["best"],
               "snr": None, "hops": None, "count": a["count"], "first": a["first"], "last": a["last"],
               "heard_for": _span_text((a["last"] - a["first"]) if a["first"] and a["last"] else 0),
               "position": "Where you heard it best", "lat": a["lat"], "lon": a["lon"],
               "place": "%.5f, %.5f" % (a["lat"], a["lon"]) if a["lat"] is not None else "", "public_key": "",
               "evidence": a.get("evidence", ""), "flags": ["Alert"] if a["alert"] else [],
               "trail": [(p[0], p[1]) for p in a["sightings"][:50]], "logs": ", ".join(a["files"]),
               "level": "warn" if a["alert"] else ""}
        out.append(_finish(row, name, row["mac"], "lorawan", row["role"], row["evidence"]))
    return out


def lora_section(rows):
    s = Section("lora", "LoRa", "lora", LORA_COLUMNS, LORA_FACETS, LORA_DETAIL)
    merged = {}
    for r in rows:
        key = (r["network"], r["mac"] or r["name"])
        old = merged.get(key)
        if old is None:
            merged[key] = r
            continue
        # The same node in two drives: one row, the strongest hearing, every packet and the whole span.
        keep, other = (r, old) if (r["best"] or -999) > (old["best"] or -999) else (old, r)
        if keep.get("packets") is None and other.get("packets") is not None:
            # The packet log knows more about what it sent; the mesh summary knows its packet count too.
            for k in ("packets", "kinds", "packet_mix", "channel_list", "battery_text"):
                keep[k] = other[k]
        same_drive = drive_of(keep["logs"]) == drive_of(other["logs"])
        keep["count"] = (max if same_drive else sum)((keep["count"] or 0, other["count"] or 0))
        firsts = [x for x in (keep["first"], other["first"]) if x]
        lasts = [x for x in (keep["last"], other["last"]) if x]
        keep["first"], keep["last"] = (min(firsts) if firsts else None), (max(lasts) if lasts else None)
        keep["logs"] = ", ".join(sorted(set(keep["logs"].split(", ")) | set(other["logs"].split(", ")) - {""}))
        keep["flags"] = sorted(set(keep["flags"]) | set(other["flags"]))
        keep["_search"] = keep["_search"] + " " + other["_search"]
        merged[key] = keep
    s.rows = list(merged.values())
    n = len(s.rows)
    if n:
        nets = Counter(r["network"] for r in s.rows)
        s.facts = [("Nodes and networks", "{:,}".format(n))] + [(k, "{:,}".format(v)) for k, v in nets.most_common()]
        s.facts.append(("Share position", "{:,}".format(sum(1 for r in s.rows if "Shares position" in r["flags"]))))
    return s


# Alerted: everything Drive Alerts and Recon flagged, and what the signatures find in the WiGLE logs
ALERT_COLUMNS = [
    Column("label", "What", TEXT, 0), Column("name", "Name", TEXT, 1), Column("mac", "Address", MONO, 2),
    Column("confidence", "Confidence", TEXT, 1), Column("best", "Best", RSSI, 2), Column("count", "Seen", NUM, 3),
    Column("heard_by", "Heard by", TEXT, 3), Column("flags", "Flags", FLAG, 4), Column("first", "First seen", TIME, 5),
    Column("last", "Last seen", TIME, 6),
]
ALERT_FACETS = [("label", "What"), ("confidence", "Confidence"), ("flags", "Flag"), ("heard_by", "Heard by")]
ALERT_DETAIL = [("label", "What"), ("name", "Name"), ("mac", "Address"), ("vendor", "Maker"),
                ("confidence", "Confidence"), ("evidence", "Why"), ("heard_by", "Heard by"), ("best", "Strongest signal"),
                ("count", "Times heard"), ("sightings_n", "Places heard"), ("first", "First heard"),
                ("last", "Last heard"), ("heard_for", "Heard for"), ("owner", "Operator"), ("channel", "Channel"),
                ("security", "Security"), ("flags", "Flags"), ("source", "Found by"), ("place", "Best place"),
                ("logs", "In logs")]
HEARD_BY = {"wifi": "Wi-Fi", "ble": "Bluetooth", "dragon": "Dragon Detector", "lora": "LoRa", "monitor": "Wi-Fi monitor",
            "adsb": "ADS-B", "sensor": "Sub-GHz sensor"}


def alerted_section(alerts):
    s = Section("alerted", "Alerted", "alert", ALERT_COLUMNS, ALERT_FACETS, ALERT_DETAIL)
    for a in alerts:
        flags = []
        if a["alert"]:
            flags.append("Alert")
        else:
            flags.append("Detection")
        if a.get("following"):
            flags.append("Following")
        if a.get("remote_id"):
            flags.append("Remote ID")
        heard_by = HEARD_BY.get(a.get("transport", ""), a.get("transport", "").title())
        row = {"kind": "ALERT", "category": a["category"], "label": a["label"], "name": a["name"],
               "mac": a["address"], "vendor": a.get("vendor", ""), "confidence": (a.get("confidence") or "").title(),
               "evidence": a.get("evidence", ""), "heard_by": heard_by, "best": a["best"], "count": a["count"],
               "sightings_n": len(a["sightings"]), "first": a["first"], "last": a["last"],
               "heard_for": _span_text((a["last"] - a["first"]) if a["first"] and a["last"] else 0),
               "owner": a.get("owner", ""), "channel": a.get("channel", ""), "security": a.get("security", ""),
               "flags": flags, "source": "Live alert log" if a.get("source") == "live" else "Signatures, from the log",
               "lat": a["lat"], "lon": a["lon"], "place": "%.5f, %.5f" % (a["lat"], a["lon"]) if a["lat"] is not None
               else "", "trail": [(p[0], p[1]) for p in a["sightings"][:80] if p], "logs": ", ".join(a["files"]),
               "level": "bad" if a["alert"] or a.get("following") else "warn"}
        s.rows.append(_finish(row, a["label"], a["name"], a["address"], row["vendor"], row["evidence"], heard_by,
                              " ".join(flags), a["category"]))
    n = len(s.rows)
    if n:
        alerts_n = sum(1 for r in s.rows if "Alert" in r["flags"])
        kinds = Counter(r["label"] for r in s.rows)
        s.facts = [("Flagged", "{:,}".format(n)), ("Alerts", "{:,}".format(alerts_n)), ("Detections", "{:,}".format(n - alerts_n))] + \
            [(k, "{:,}".format(v)) for k, v in kinds.most_common(3)]
        if alerts_n:
            s.highlights.append(("bad", "%d alert%s: %s." % (alerts_n, _s(alerts_n), ", ".join(
                "%d %s" % (v, k) for k, v in Counter(r["label"] for r in s.rows if "Alert" in r["flags"])
                .most_common(4)))))
        follow = sum(1 for r in s.rows if "Following" in r["flags"])
        if follow:
            s.highlights.append(("bad", "%d device%s seemed to follow you." % (follow, _s(follow))))
    return s


# Reading it all
def read_local(path, unlocated_only=False):
    """Read bounded local summary/row CSVs without manufacturing coordinates."""
    path = Path(path)
    if not unlocated_only and path.stat().st_size > READ_LIMIT:
        raise ValueError("Local recording exceeds the 64 MiB report limit")
    summary = path.name.endswith(".summary.csv")
    found = {}

    def number(value):
        parsed = _num(value)
        return parsed if parsed is not None and math.isfinite(parsed) else None

    with analysis._open_text(path) as source:
        header = next(csv.reader(source), [])
        if header and header[0].startswith("WigleWifi"):
            header = next(csv.reader(source), [])
        reader = csv.DictReader(source, fieldnames=header)
        required = {"MAC", "Type", "Sightings", "Name"} if summary else set(unlocated.COLUMNS)
        if not required <= set(reader.fieldnames or ()):
            raise ValueError("Not a Quartermaster local recording")
        for item in reader:
            kind, mac = item.get("Type"), item.get("MAC", "").upper()
            if kind not in ("WIFI", "BLE", "BT") or not is_mac(mac):
                continue
            if unlocated_only:
                lat, lon = (number(item.get(k)) for k in ("CurrentLatitude", "CurrentLongitude"))
                if lat is not None and lon is not None and -90 <= lat <= 90 and -180 <= lon <= 180 and \
                        not (abs(lat) < 1e-6 and abs(lon) < 1e-6):
                    continue  # The normal report already accounts for this positioned observation.
            first = number(_utc(item.get("FirstSeen", "")))
            last = number(_utc(item.get("LastSeen", ""))) if summary else first
            count = max(0, int(number(item.get("Sightings")) or 0)) if summary else 1
            best = number(item.get("StrongestRSSI" if summary else "RSSI"))
            frequency = number(item.get("FrequencyMHz" if summary else "Frequency"))
            band = item.get("Band", "") if summary else \
                "2.4" if frequency and 2400 <= frequency < 2500 else \
                "6" if frequency and 5925 <= frequency <= 7125 else "5" if frequency and 4900 <= frequency < 5925 else ""
            lat, lon = (number(item.get(k)) for k in ("StrongestLatitude", "StrongestLongitude"))
            if lat is None or lon is None or not -90 <= lat <= 90 or not -180 <= lon <= 180:
                lat = lon = None
            if summary and lat is not None and not (number(item.get("UnlocatedSightings")) or 0):
                # Ordinary positioned summaries already have their WiGLE report;
                # only local observations extend it here.
                continue
            name = item.get("Name" if summary else "SSID", "")
            row = {"kind": kind, "mac": mac, "name": name, "count": count, "best": best,
                   "first": first, "last": last, "security": item.get("Security", ""),
                   "auth": item.get("AuthMode", ""), "channel": number(item.get("Channel")),
                   "freq": frequency, "band": "%s GHz" % band if band else "", "band_key": band,
                   "lat": lat, "lon": lon, "place": "%.5f, %.5f" % (lat, lon) if lat is not None else "No position recorded",
                   "trail": [], "flags": ["Local observations"], "logs": path.name, "vendor": "",
                   "type": "Bluetooth LE" if kind == "BLE" else "Classic" if kind == "BT" else "Wi-Fi",
                   "heard_for": _span_text(last - first) if first is not None and last is not None else "",
                   "level": "", "detection": "", "spread": "", "name_kind": "", "_summary": summary}
            key = kind, mac
            old = found.get(key)
            if old is not None:
                row["count"] += old["count"]
                for field, choose in (("first", min), ("last", max), ("best", max)):
                    values = [v for v in (old[field], row[field]) if v is not None]
                    row[field] = choose(values) if values else None
                if not name:
                    row["name"] = old["name"]
            found[key] = _finish(row, row["name"], mac, kind, row["security"], "local observations")
    return list(found.values())


def _add_local(book, rows):
    for key, title, color, columns, facets, details in (
            ("wifi", "Wi-Fi", "wifi", WIFI_COLUMNS, WIFI_FACETS, WIFI_DETAIL),
            ("bluetooth", "Bluetooth", "ble", BT_COLUMNS, BT_FACETS, BT_DETAIL)):
        section = book.sections.setdefault(key, Section(key, title, color, columns, facets, details))
        known = {(row["kind"], row["mac"].upper()): row for row in section.rows}
        for row in rows:
            if (row["kind"] == "WIFI") != (key == "wifi"):
                continue
            old = known.get((row["kind"], row["mac"]))
            if old is None:
                section.rows.append(row)
                known[(row["kind"], row["mac"])] = row
            else:
                # The summary covers the same drive's positioned and local
                # sightings. Summing them would count positioned rows twice.
                old["count"] = max(old.get("count", 0), row["count"]) if row["_summary"] else \
                    old.get("count", 0) + row["count"]
                old["flags"] = sorted(set(old.get("flags", ())) | {"Local observations"})
                old["logs"] = ", ".join(sorted(set(old["logs"].split(", ")) | {row["logs"]}))
                for field, choose in (("first", min), ("last", max), ("best", max)):
                    values = [value for value in (old.get(field), row.get(field)) if value is not None]
                    old[field] = choose(values) if values else None
                first, last = old.get("first"), old.get("last")
                old["heard_for"] = _span_text(last - first) if first is not None and last is not None else ""
            book._span(row["first"], row["last"])
        if any((row["kind"] == "WIFI") == (key == "wifi") for row in rows):
            section.facts = [("Devices", "{:,}".format(len(section.rows))), ("With a position", "{:,}".format(section.mapped))]
            section.highlights.append(("info", "Local observations are kept on this computer and are never uploaded."))


def open_logs(paths, root=None, with_companions=True, progress=None):
    """Read the logs picked (and, with_companions, the other files of the same drives) into one Book."""
    book = Book()
    seen, ordered = set(), []
    for p in paths:
        for q in (companions(p) if with_companions else [Path(p)]):
            q = Path(q)
            if q not in seen:
                seen.add(q)
                ordered.append(q)
    wigle_logs = [p for p in ordered if file_kind(p) == WIGLE_LOG]
    air_rows, lora_rows, local_rows = [], [], []
    local_summaries = {unlocated.base(p) for p in ordered if p.name.endswith(".summary.csv")}
    for i, p in enumerate(ordered):
        kind = file_kind(p)
        if kind == WIGLE_LOG:
            continue
        if progress:
            progress("Reading %s" % p.name, i / max(1, len(ordered)))
        try:
            if kind == AIRCRAFT_LOG:
                air_rows.extend(read_aircraft(p))
            elif kind == LORA_LOG:
                lora_rows.extend(read_lora_packets(p))
            elif kind == LOCAL_LOG:
                if p.name.endswith(".summary.csv") or unlocated.base(p) not in local_summaries:
                    local_rows.extend(read_local(p))
            else:
                lora_rows.extend(read_mesh(p))
            book.files.append(p)
        except (OSError, ValueError, EOFError, gzip.BadGzipFile) as exc:
            book.missing.append((p, str(exc) or exc.__class__.__name__))
    for r in air_rows + lora_rows:
        book._span(r["first"], r["last"])

    report = None
    good = []
    for p in wigle_logs:
        try:
            # A quick look at the header first, so one foreign file can't stop the rest.
            with analysis._open_text(p) as f:
                head = f.read(4096)
            if "MAC" not in head:
                raise ValueError("%s is not a WiGLE CSV log" % p.name)
            if p.parent.name == "imported":
                from . import importlogs
                imported = importlogs.about(root or p.parent.parent.parent, p.name)
                if imported.get("unlocated", 1):
                    local_rows.extend(read_local(p, unlocated_only=True))
            good.append(p)
        except (OSError, ValueError, EOFError, gzip.BadGzipFile) as exc:
            book.missing.append((p, str(exc) or exc.__class__.__name__))
    if good:
        if progress:
            progress("Reading %d WiGLE log%s" % (len(good), _s(len(good))), 0.5)
        try:
            report = analysis.analyze(good, root=root)
        except Exception as exc:        # none of them could be read after all: the other logs still show
            book.missing.extend((p, str(exc) or exc.__class__.__name__) for p in good)
    if report is not None:
        book.report = report
        book.missing.extend(report.unreadable)
        book.files.extend(p for p in good if p in report.files)
        book._span(report.started, report.ended)
        book.route = report.route
        alerts = report.alerts
    else:
        alerts = []
        if root is not None and book.started is not None:
            records = []
            for p in analysis.alert_logs(root):
                records.extend(analysis.read_alert_log(p, book.started, book.ended))
            alerts = analysis._group(records, analysis.Report())
    lora_rows.extend(lorawan_rows(alerts))

    sections = [alerted_section([a for a in alerts if a["category"] != "lorawan"])]
    if report is not None:
        sections += [wifi_section(report), bluetooth_section(report), cell_section(report)]
    sections += [lora_section(lora_rows), aircraft_section(air_rows)]
    for s in sections:
        book.sections[s.key] = s
    if local_rows:
        _add_local(book, local_rows)
    book.files.sort(key=lambda p: p.name)
    if progress:
        progress("Done", 1.0)
    return book


def highlights(book):
    """Every section's headline facts, most serious first."""
    order = {"bad": 0, "warn": 1, "ok": 2, "info": 3}
    out = [(level, text, s.key) for s in book.order for level, text in s.highlights]
    out.sort(key=lambda x: order.get(x[0], 9))
    return out


# Exporting what is on screen
def to_csv(section, rows):
    out = io.StringIO()
    keys = [c.key for c in section.columns] + [k for k, _ in section.detail if k not in {c.key for c in section.columns}]
    keys += [k for k in ("lat", "lon") if k not in keys]
    titles = {c.key: c.title for c in section.columns}
    titles.update({k: t for k, t in section.detail if k not in titles})
    titles.update(lat="Latitude", lon="Longitude")
    w = csv.writer(out, lineterminator="\n")
    w.writerow([titles.get(k, k) for k in keys])
    for r in rows:
        line = []
        for k in keys:
            v = r.get(k)
            if k in ("first", "last") and isinstance(v, (int, float)):
                v = _when(v)
            elif isinstance(v, (list, tuple)):
                v = "; ".join(str(x) for x in v)
            elif isinstance(v, bool):
                v = "yes" if v else ""
            line.append("" if v is None else v)
        w.writerow(line)
    return out.getvalue()


# Deleting logs
def files_to_delete(path):
    """A log and the files that only make sense beside it: an engine file's summary tables, and a LoRa packet log's
    capture of the same frames (.lora.pcap)."""
    path = Path(path)
    out = [path] + [p for p in summary_files(path) if p.exists()]
    if file_kind(path) in (WIGLE_LOG, LOCAL_LOG):
        out += [p for p in unlocated.companions(path) if p not in out]
    if path.name.endswith(".lora.jsonl"):
        pcap = path.with_name(path.name[:-len(".lora.jsonl")] + ".lora.pcap")
        if pcap.exists():
            out.append(pcap)
    return out


def delete_logs(paths, active=None):
    """Delete logs (never the one being recorded). Returns (deleted, [(path, why)])."""
    deleted, failed = [], []
    active = Path(active) if active else None
    for p in paths:
        p = Path(p)
        active_base = wigle.log_of(active) if active is not None and active.name.endswith(".wigle.csv.part") else active
        if active is not None and (p == active or unlocated.base(p) == unlocated.base(active_base)):
            failed.append((p, "it is being recorded"))
            continue
        for q in files_to_delete(p):
            try:
                q.unlink()
                deleted.append(q)
            except FileNotFoundError:
                pass
            except OSError as exc:
                failed.append((q, exc.strerror or str(exc)))
    return deleted, failed


def json_safe(book):
    """A short summary, for logs and tests."""
    return json.dumps({s.key: len(s) for s in book.order})
