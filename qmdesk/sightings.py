"""Sightings: every alert and detection from every past drive, merged into one picture of where things are.

A Flock camera on your way to work is heard on every drive past it. Each drive's log has it once more; this module
puts those together: one entry per device, with every drive it was heard on, every place it was heard from, and
whether it stays put (a camera, a skimmer) or moves (a tag, a drone, a body camera).

Reads the Drive Alerts and Recon logs (recon/drive_*.jsonl, recon/recon_*.jsonl) and runs the Recon signatures over
the WiGLE logs too (logs/quartermaster_*.wigle.csv, plain or gzipped, and any other WiGLE CSV you add), so a device
that never made it into a live log is still found. What each file gave is cached by size and time, so opening the page
again only reads the files that are new or changed.

No Qt in here, so it can run in a worker thread and be tested on its own.
"""

from collections import Counter
import csv
import io
import json
import os
from pathlib import Path
import re
import tempfile
import time
from xml.sax.saxutils import escape

from quartermaster import recon, wigle

from . import analysis

CACHE_VERSION = 2
PLACE_M = 200.0        # sightings this close together are one place
MOVING_M = 600.0       # places further apart than this: the device moves
SESSION_GAP = 600.0    # logs this close in time are the same drive (the live log and the WiGLE log of one drive)
RANK = {"low": 1, "medium": 2, "high": 3}
CONFIDENCE_NAMES = {"low": "Low", "medium": "Medium", "high": "High"}

try:
    from quartermaster import drive_watch
    LABELS = dict(drive_watch.LABELS)
    NAMES = dict(drive_watch.NAMES)
    PRIORITY = dict(drive_watch.PRIORITY)
except Exception:          # an engine without Drive Alerts: Recon's own names are enough
    LABELS, NAMES, PRIORITY = dict(recon.CATEGORY_LABELS), {}, dict(recon.PRIORITY)

# Kinds that are made to move: they count as moving from the first place, a camera only once it is seen far apart.
MOVERS = {"airtag", "samsung_tag", "google_tag", "tile", "drone", "axon", "glasses", "ibeacon"}

FIXED, MOVING = "fixed", "moving"


def label_of(category):
    return LABELS.get(category, category.replace("_", " ").capitalize())


SHORT = {"flock": "Flock", "alpr": "ALPR", "axon": "Axon", "ring": "Ring", "camera": "Cameras", "glasses": "Meta glasses",
         "drone": "Drones", "skimmer": "Skimmers", "raven": "Raven", "airtag": "AirTags", "samsung_tag": "SmartTags",
         "google_tag": "Find Hub tags", "tile": "Tile", "ibeacon": "Beacons", "hacker": "Hacker gear",
         "listener": "Speakers", "deauth": "Deauth", "eviltwin": "Evil twins", "lorawan": "LoRaWAN", "mine": "Mine"}


def short_of(category):
    """The name on a filter chip: as short as it can be and still be clear."""
    return SHORT.get(category) or plural_of(category)


def plural_of(category):
    return NAMES.get(category) or label_of(category) + "s"


def distance_m(a, b):
    return analysis.distance_m(a, b)


def _weight(rssi):
    """How much a reading counts toward where a device is: a strong signal was heard close by."""
    if not isinstance(rssi, (int, float)):
        return 1.0
    return 10 ** ((max(-110, min(-20, rssi)) + 110) / 20.0)


# Reading the logs
def _fact(r, source):
    """The few fields of one log record that the merge needs, or None when it has no place or no time."""
    where = r.get("receiver") or {}
    lat, lon, t = where.get("latitude"), where.get("longitude"), r.get("time")
    if not all(isinstance(v, (int, float)) for v in (lat, lon, t)):
        return None
    if abs(lat) > 90 or abs(lon) > 180 or (abs(lat) < 1e-6 and abs(lon) < 1e-6):
        return None
    rssi = r.get("rssi_dbm", r.get("rssi"))
    return {"c": r["category"], "l": r.get("label") or "", "a": (r.get("address") or "").upper(),
            "n": r.get("name") or "", "v": r.get("vendor") or "", "x": r.get("transport") or "",
            "k": r.get("confidence") or "low", "e": r.get("evidence") or "", "al": bool(r.get("alert")),
            "f": bool(r.get("following")), "o": r.get("owner") or "", "ri": r.get("remote_id") or "",
            "ch": r.get("channel"), "sec": r.get("security") or "",
            "t": float(t), "lat": float(lat), "lon": float(lon),
            "r": rssi if isinstance(rssi, (int, float)) else None, "s": source}


def read_live_log(path):
    """One Drive Alerts or Recon log: (facts, first time, last time). Broken lines are skipped."""
    facts, start, end = [], None, None
    source = "recon" if Path(path).name.startswith("recon_") else "drive"
    try:
        f = open(path, encoding="utf-8", errors="replace")
    except OSError:
        return facts, start, end
    with f:
        for line in f:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if not isinstance(r, dict):
                continue
            t = r.get("time")
            if isinstance(t, (int, float)):
                start = t if start is None else min(start, t)
                end = t if end is None else max(end, t)
            if not r.get("category") or r.get("ignored"):
                continue
            fact = _fact(r, source)
            if fact is not None:
                facts.append(fact)
    return facts, start, end


def read_wigle_log(path, classify=True):
    """The devices of one WiGLE log that a Recon signature knows, each where it most likely was."""
    report = analysis.Report()
    fixes = []
    analysis.read_log(path, report, fixes)
    analysis._finish_devices(report, classify)
    times = [f[0] for f in fixes]
    start, end = (min(times), max(times)) if times else (None, None)
    facts = []
    for d in report.devices.values():
        det = d.detection
        where = d.where
        if not det or not where:
            continue
        t = d.first if d.first is not None else start
        if t is None:
            continue
        facts.append({"c": det["category"], "l": det["label"], "a": d.mac.upper(), "n": d.name,
                      "v": det["vendor"] or "", "x": "wifi" if d.kind == analysis.WIFI else "ble",
                      "k": det["confidence"], "e": det["evidence"], "al": False, "f": d.travelled, "o": "", "ri": "",
                      "ch": d.channel, "sec": d.security, "t": float(t), "lat": where[0], "lon": where[1],
                      "r": d.best, "s": "log", "cnt": d.count})
        # A device heard over a long way: its first and furthest places too, so the map shows the whole trail.
        if d.travelled:
            for at in (d.start, d.far_at):
                if at and at[2] is not None:
                    facts.append(dict(facts[-1], lat=at[0], lon=at[1], t=float(at[2]), r=None, cnt=1))
    return facts, start, end


def live_logs(root):
    folder = Path(root) / "recon"
    try:
        return sorted(list(folder.glob("drive_*.jsonl")) + list(folder.glob("recon_*.jsonl")))
    except OSError:
        return []


def wigle_logs(root):
    folder = Path(root) / "logs"
    try:
        return sorted(set(folder.glob(wigle.LOG_GLOB)) | set(folder.glob(wigle.LOG_GLOB + ".gz")))
    except OSError:
        return []


class Cache:
    """What each log gave last time, keyed by its path, size and modification time."""

    def __init__(self, path=None):
        self.path = Path(path) if path else None
        self.files = {}
        self.dirty = False
        if self.path is not None:
            try:
                data = json.loads(self.path.read_text())
                if data.get("version") == CACHE_VERSION and isinstance(data.get("files"), dict):
                    self.files = data["files"]
            except (OSError, ValueError, AttributeError):
                self.files = {}

    @staticmethod
    def stamp(path):
        try:
            st = Path(path).stat()
        except OSError:
            return None
        return [st.st_size, int(st.st_mtime_ns // 1000000)]

    def get(self, path):
        entry = self.files.get(str(path))
        stamp = self.stamp(path)
        if entry and stamp and entry.get("stamp") == stamp:
            return entry
        return None

    def put(self, path, facts, start, end):
        self.files[str(path)] = {"stamp": self.stamp(path), "facts": facts, "start": start, "end": end}
        self.dirty = True

    def keep_only(self, paths):
        wanted = {str(p) for p in paths}
        for key in list(self.files):
            if key not in wanted:
                del self.files[key]
                self.dirty = True

    def save(self):
        if self.path is None or not self.dirty:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".sightings-", dir=str(self.path.parent))
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"version": CACHE_VERSION, "files": self.files}, f, separators=(",", ":"))
            os.replace(tmp, self.path)
            self.dirty = False
        except OSError:
            pass


def cache_path(root):
    return Path(root) / "cache" / "sightings.json"


# Drives
class Session:
    """One drive (or one Recon session): every log that covers the same stretch of time."""

    __slots__ = ("id", "start", "end", "files", "kind")

    def __init__(self, sid, start, end):
        self.id, self.start, self.end = sid, start, end
        self.files = []
        self.kind = "drive"

    @property
    def title(self):
        if self.start is None:
            return self.files[0].name if self.files else "Unknown"
        return time.strftime("%a %d %b %Y, %H:%M", time.localtime(self.start))

    @property
    def wigle_files(self):
        return [f for f in self.files if ".csv" in f.name]


def _sessions(spans):
    """spans: [(path, start, end)] -> {path: Session}, joining logs whose times overlap."""
    timed = sorted((s, e if e is not None else s, p) for p, s, e in spans if s is not None)
    sessions, by_path = [], {}
    for start, end, path in timed:
        last = sessions[-1] if sessions else None
        if last is not None and start <= last.end + SESSION_GAP:
            last.end = max(last.end, end)
        else:
            last = Session(len(sessions), start, end)
            sessions.append(last)
        last.files.append(Path(path))
        by_path[str(path)] = last
    for p, s, _e in spans:
        if s is None:
            lone = Session(len(sessions), None, None)
            lone.files.append(Path(p))
            sessions.append(lone)
            by_path[str(p)] = lone
    for s in sessions:
        names = [f.name for f in s.files]
        if names and all(n.startswith("recon_") for n in names):
            s.kind = "recon"
    return sessions, by_path


# Devices
class Spot:
    """One device over every drive: what it is, every sighting, the places it was heard from."""

    __slots__ = ("key", "category", "label", "address", "name", "vendor", "transport", "confidence", "evidence",
                 "alert", "following", "owner", "remote_id", "channel", "security", "sources", "sightings",
                 "sessions", "first", "last", "best", "lat", "lon", "places", "motion", "spread", "heard")

    def __init__(self, key, fact):
        self.key = key
        self.category = fact["c"]
        self.label = fact["l"] or label_of(fact["c"])
        self.address, self.name, self.vendor = fact["a"], fact["n"], fact["v"]
        self.transport = fact["x"]
        self.confidence, self.evidence = fact["k"], fact["e"]
        self.alert = self.following = False
        self.owner = self.remote_id = self.security = ""
        self.channel = None
        self.sources = set()
        self.sightings = []          # [(lat, lon, epoch, rssi or None, session id)]
        self.heard = 0               # how many log lines (or WiGLE rows) it was in
        self.sessions = set()
        self.first = self.last = self.best = None
        self.lat = self.lon = None
        self.places = []
        self.motion = FIXED
        self.spread = 0.0

    def add(self, fact, session):
        if RANK.get(fact["k"], 0) > RANK.get(self.confidence, 0):
            self.confidence, self.evidence = fact["k"], fact["e"] or self.evidence
        self.alert = self.alert or fact["al"]
        self.following = self.following or fact["f"]
        for attr, key in (("name", "n"), ("vendor", "v"), ("owner", "o"), ("remote_id", "ri"), ("security", "sec"),
                          ("transport", "x")):
            if fact.get(key) and not getattr(self, attr):
                setattr(self, attr, fact[key])
        if fact.get("ch") and not self.channel:
            self.channel = fact["ch"]
        self.sources.add(fact["s"])
        self.heard += int(fact.get("cnt") or 1)
        self.sightings.append((fact["lat"], fact["lon"], fact["t"], fact["r"], session))

    @property
    def title(self):
        return self.name or self.address or self.label

    @property
    def drives(self):
        return len(self.sessions)

    def finish(self):
        """Work out where it is, the places it was heard from, and whether it moves."""
        s = self.sightings
        if not s:
            return self
        s.sort(key=lambda x: x[2])
        self.sessions = {x[4] for x in s}
        self.first, self.last = s[0][2], s[-1][2]
        rssis = [x[3] for x in s if x[3] is not None]
        self.best = max(rssis) if rssis else None
        places = []
        for lat, lon, t, rssi, sid in sorted(s, key=lambda x: -(x[3] if x[3] is not None else -999)):
            w = _weight(rssi)
            for pl in places:
                if distance_m((pl["lat"], pl["lon"]), (lat, lon)) <= PLACE_M:
                    break
            else:
                pl = {"lat": lat, "lon": lon, "w": 0.0, "slat": 0.0, "slon": 0.0, "count": 0, "sessions": set(),
                      "first": t, "last": t, "best": None}
                places.append(pl)
            pl["w"] += w
            pl["slat"] += lat * w
            pl["slon"] += lon * w
            pl["lat"], pl["lon"] = pl["slat"] / pl["w"], pl["slon"] / pl["w"]
            pl["count"] += 1
            pl["sessions"].add(sid)
            pl["first"], pl["last"] = min(pl["first"], t), max(pl["last"], t)
            if rssi is not None and (pl["best"] is None or rssi > pl["best"]):
                pl["best"] = rssi
        places.sort(key=lambda pl: (-pl["count"], pl["first"]))
        for pl in places:
            del pl["w"], pl["slat"], pl["slon"]
        self.places = places
        lead = places[0]
        self.lat, self.lon = lead["lat"], lead["lon"]
        self.spread = max((distance_m((a["lat"], a["lon"]), (b["lat"], b["lon"]))
                           for i, a in enumerate(places) for b in places[i + 1:]), default=0.0)
        moves = self.spread > MOVING_M or (self.following and len(places) > 1) or \
            (self.category in MOVERS and len(places) > 1)
        self.motion = MOVING if moves else FIXED
        if self.motion == FIXED and len(places) > 1:
            # One place really, heard from a few streets around it: the signal-weighted middle of all of them.
            tw = sum(_weight(x[3]) for x in s)
            self.lat = sum(x[0] * _weight(x[3]) for x in s) / tw
            self.lon = sum(x[1] * _weight(x[3]) for x in s) / tw
        return self

    def narrowed(self, keep):
        """A copy holding only the sightings keep() accepts, worked out again; None when none are left."""
        picked = [x for x in self.sightings if keep(x)]
        if not picked:
            return None
        if len(picked) == len(self.sightings):
            return self
        other = Spot.__new__(Spot)
        for name in Spot.__slots__:
            setattr(other, name, getattr(self, name))
        other.sightings = picked
        other.sources = set(self.sources)
        return other.finish()

    def row(self):
        return {"category": self.category, "label": self.label, "address": self.address, "name": self.name,
                "vendor": self.vendor, "transport": self.transport, "confidence": self.confidence,
                "evidence": self.evidence, "alert": self.alert, "following": self.following, "motion": self.motion,
                "drives": self.drives, "sightings": len(self.sightings), "heard": self.heard,
                "first": self.first, "last": self.last, "best": self.best, "lat": self.lat, "lon": self.lon,
                "places": len(self.places), "spread_m": round(self.spread)}


class Atlas:
    """Every device from every log, with the drives they came from."""

    def __init__(self):
        self.spots = []
        self.sessions = []
        self.files = []
        self.errors = []             # [(file name, reason)]
        self.read = 0                # files read this time (the rest came from the cache)
        self.built = time.time()

    # What is there
    def categories(self, spots=None):
        return Counter(s.category for s in (self.spots if spots is None else spots))

    def session(self, sid):
        return self.sessions[sid] if 0 <= sid < len(self.sessions) else None

    @property
    def drives(self):
        return [s for s in self.sessions if any(s.id in spot.sessions for spot in self.spots)]

    def filter(self, categories=None, alerts_only=False, since=None, session=None, search="", repeat=False,
               motion=None):
        """The devices that match, each narrowed to the sightings that match. categories None means every kind."""
        text = search.strip().lower()
        needle = re.sub(r"[^0-9a-f]", "", text) if text else ""
        out = []
        narrow = since is not None or session is not None
        for spot in self.spots:
            if categories is not None and spot.category not in categories:
                continue
            if alerts_only and not spot.alert:
                continue
            if text:
                hay = " ".join((spot.name, spot.address, spot.vendor, spot.label, spot.owner, spot.remote_id)).lower()
                if text not in hay and not (len(needle) >= 4 and needle in spot.address.lower().replace(":", "")):
                    continue
            if narrow:
                spot = spot.narrowed(lambda x: (since is None or x[2] >= since) and (session is None or
                                                                                    x[4] == session))
                if spot is None:
                    continue
            if repeat and spot.drives < 2:
                continue
            if motion and spot.motion != motion:
                continue
            out.append(spot)
        return out

    @staticmethod
    def pins(spots):
        """Map pins: one where a device that stays put is, one for each place a moving device was heard from."""
        out = []
        for spot in spots:
            if spot.lat is None:
                continue
            places = spot.places if spot.motion == MOVING else [{"lat": spot.lat, "lon": spot.lon,
                                                                  "sessions": spot.sessions,
                                                                  "count": len(spot.sightings), "first": spot.first,
                                                                  "last": spot.last}]
            for pl in places:
                out.append({"lat": pl["lat"], "lon": pl["lon"], "category": spot.category, "label": spot.label,
                            "alert": spot.alert, "first": pl["first"], "spot": spot, "drives": len(pl["sessions"]),
                            "count": pl["count"], "moving": spot.motion == MOVING})
        return out

    @staticmethod
    def bounds(spots):
        return [(x[0], x[1]) for s in spots for x in s.sightings]

    @staticmethod
    def hotspots(spots, radius=PLACE_M, limit=8):
        """The places with the most different devices around them: [(lat, lon, [spots])], busiest first."""
        fixed = [s for s in spots if s.lat is not None]
        fixed.sort(key=lambda s: -s.drives)
        groups = []
        for s in fixed:
            for g in groups:
                if distance_m((g[0], g[1]), (s.lat, s.lon)) <= radius:
                    g[2].append(s)
                    break
            else:
                groups.append((s.lat, s.lon, [s]))
        groups = [g for g in groups if len(g[2]) > 1]
        groups.sort(key=lambda g: (-len(g[2]), -max(s.drives for s in g[2])))
        return groups[:limit]


def _key(fact):
    if fact["a"]:
        return (fact["c"], fact["a"])
    if fact["n"]:
        return (fact["c"], "name:" + fact["n"].lower())
    return None


def build(root=None, live_paths=None, wigle_paths=None, extra=(), cache=None, classify=True, progress=None):
    """Read every log (or only the ones given) and merge them. cache: a Cache, a path, or None for the default."""
    if live_paths is None:
        live_paths = live_logs(root) if root is not None else []
    if wigle_paths is None:
        wigle_paths = wigle_logs(root) if root is not None else []
    wigle_paths = list(wigle_paths) + [Path(p) for p in extra if Path(p) not in wigle_paths]
    if not isinstance(cache, Cache):
        cache = Cache(cache if cache is not None else (cache_path(root) if root is not None else None))
    atlas = Atlas()
    jobs = [(Path(p), "live") for p in live_paths] + [(Path(p), "wigle") for p in wigle_paths]
    spans, facts_of = [], {}
    for i, (path, kind) in enumerate(jobs):
        if progress:
            progress("Reading %s" % path.name, i / max(1, len(jobs)))
        entry = cache.get(path)
        if entry is None:
            try:
                if kind == "live":
                    facts, start, end = read_live_log(path)
                else:
                    facts, start, end = read_wigle_log(path, classify)
            except Exception as exc:     # one broken log must never hide the rest
                atlas.errors.append((path.name, str(exc) or exc.__class__.__name__))
                continue
            cache.put(path, facts, start, end)
            atlas.read += 1
        else:
            facts, start, end = entry["facts"], entry["start"], entry["end"]
        atlas.files.append(path)
        spans.append((path, start, end))
        facts_of[str(path)] = facts
    cache.keep_only([p for p, _ in jobs])
    cache.save()
    if progress:
        progress("Putting the drives together", 0.9)
    atlas.sessions, by_path = _sessions(spans)
    spots = {}
    for path, facts in facts_of.items():
        sid = by_path[path].id if path in by_path else -1
        for fact in facts:
            key = _key(fact)
            if key is None:
                continue
            spot = spots.get(key)
            if spot is None:
                spot = spots[key] = Spot(key, fact)
            spot.add(fact, sid)
    atlas.spots = sorted((s.finish() for s in spots.values()),
                         key=lambda s: (not s.alert, -PRIORITY.get(s.category, 0), -s.drives, -(s.last or 0)))
    if progress:
        progress("Done", 1.0)
    return atlas


# Export
def _when(epoch):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(epoch)) if epoch else ""


def to_geojson(spots):
    features = []
    for s in spots:
        if s.lat is None:
            continue
        props = s.row()
        props.update(first=_when(s.first), last=_when(s.last))
        features.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [round(s.lon, 7),
                                                                                         round(s.lat, 7)]},
                         "properties": props})
        if s.motion == MOVING and len(s.places) > 1:
            trail = [[round(x[1], 7), round(x[0], 7)] for x in s.sightings]
            features.append({"type": "Feature", "geometry": {"type": "LineString", "coordinates": trail},
                             "properties": {"address": s.address, "category": s.category, "trail": True}})
    return json.dumps({"type": "FeatureCollection", "features": features}, indent=1)


KML_COLORS = {"red": "ff5e4dff", "amber": "ff20b0ff", "violet": "ffff7ba7", "cyan": "ffe0d633", "blue": "ffffa34d",
              "pink": "ffd15aff", "gold": "ff01b3f5"}
KML_STYLE_OF = {"flock": "red", "alpr": "red", "axon": "red", "deauth": "red", "eviltwin": "red", "ring": "amber",
                "camera": "amber", "raven": "amber", "skimmer": "amber", "airtag": "violet", "samsung_tag": "violet",
                "google_tag": "violet", "tile": "violet", "drone": "cyan", "listener": "cyan", "glasses": "pink",
                "hacker": "pink", "lorawan": "blue", "ibeacon": "blue", "mine": "gold"}


def to_kml(spots):
    out = ['<?xml version="1.0" encoding="UTF-8"?>', '<kml xmlns="http://www.opengis.net/kml/2.2"><Document>',
           "<name>Quartermaster sightings</name>"]
    for name, color in KML_COLORS.items():
        out.append('<Style id="%s"><IconStyle><color>%s</color><scale>1.1</scale></IconStyle></Style>' % (name, color))
    by_kind = {}
    for s in spots:
        if s.lat is not None:
            by_kind.setdefault(s.category, []).append(s)
    for category, group in sorted(by_kind.items(), key=lambda kv: -PRIORITY.get(kv[0], 0)):
        out.append("<Folder><name>%s (%d)</name>" % (escape(plural_of(category)), len(group)))
        for s in group:
            text = "%s<br/>%s<br/>Seen on %d drive%s, %d time%s. %s. First %s, last %s.%s" % (
                escape(s.label), escape(s.address or ""), s.drives, "" if s.drives == 1 else "s", len(s.sightings),
                "" if len(s.sightings) == 1 else "s", "Moves" if s.motion == MOVING else "Stays put",
                _when(s.first), _when(s.last), ("<br/>" + escape(s.evidence)) if s.evidence else "")
            out.append("<Placemark><name>%s</name><styleUrl>#%s</styleUrl><description><![CDATA[%s]]></description>"
                       "<Point><coordinates>%.7f,%.7f,0</coordinates></Point></Placemark>" % (
                           escape(s.title), KML_STYLE_OF.get(category, "amber"), text, s.lon, s.lat))
        out.append("</Folder>")
    out.append("</Document></kml>")
    return "\n".join(out)


CSV_FIELDS = ("label", "category", "name", "address", "vendor", "confidence", "alert", "motion", "drives",
              "sightings", "places", "spread_m", "best", "first", "last", "lat", "lon", "evidence")


def to_csv(spots):
    buf = io.StringIO()
    w = csv.DictWriter(buf, CSV_FIELDS, extrasaction="ignore", lineterminator="\n")
    w.writeheader()
    for s in spots:
        row = s.row()
        row.update(first=_when(s.first), last=_when(s.last), lat="%.7f" % s.lat if s.lat is not None else "",
                   lon="%.7f" % s.lon if s.lon is not None else "", alert="yes" if s.alert else "")
        w.writerow(row)
    return buf.getvalue()


EXPORTS = {"geojson": to_geojson, "kml": to_kml, "csv": to_csv}


def export(spots, root, fmt="geojson", now=None):
    """Write the devices to <root>/reports/sightings-<time>.<fmt> and give back the path."""
    folder = Path(root) / "reports"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now or time.time()))
    path = folder / ("sightings-%s.%s" % (stamp, fmt))
    path.write_text(EXPORTS[fmt](spots), encoding="utf-8")
    return path


def nearest(spots, lat, lon):
    """The device nearest a place, and how far: for 'what is this pin' and tests."""
    best = None
    for s in spots:
        if s.lat is None:
            continue
        d = distance_m((s.lat, s.lon), (lat, lon))
        if best is None or d < best[1]:
            best = (s, d)
    return best


def span_text(seconds):
    days = seconds / 86400.0
    if days < 1:
        return "today"
    if days < 14:
        return "%d day%s" % (round(days), "" if round(days) == 1 else "s")
    if days < 60:
        return "%d weeks" % round(days / 7)
    if days < 730:
        return "%d months" % round(days / 30.4)
    return "%d years" % round(days / 365.25)

