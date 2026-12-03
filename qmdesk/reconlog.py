"""Recon history: every flagged device of every past Recon session and drive, read back from the logs and summed up
for the Recon page's History view.

Recon writes one line per flagged device every half a minute, and again when anything about it changes
(recon/recon_*.jsonl); a wardrive's Drive Alerts write the same kind of line (recon/drive_*.jsonl). This module turns
those lines into the numbers and series the charts draw: what kinds were found, when in the week they show up, how
many new ones each hour brought, which devices keep coming back, and how close each one came.

Unlike Sightings, a line with no GPS fix still counts here: Recon is often run sitting still, with no fix at all.

What each file gave is cached by its size and time, so opening the page again only reads new or changed logs.
No Qt in here, so it runs in a worker thread and is tested on its own.
"""

from collections import Counter
import json
import os
from pathlib import Path
import tempfile
import time

CACHE_VERSION = 1
RANK = {"low": 1, "medium": 2, "high": 3}
CONFIDENCE_NAMES = {1: "Weak indicator", 2: "Medium evidence", 3: "Strong signature"}
GAP = 600.0                 # a device unheard this long and heard again is a new visit
STEPS = (60, 300, 900, 1800, 3600, 3 * 3600, 6 * 3600, 86400, 7 * 86400)
MAX_BINS = 72
SERIES_POINTS = 240         # signal readings kept for a device's chart
# How close a device came, by its best signal: (name, lowest dBm in the band)
CLOSENESS = (("Very close", -55), ("Close", -67), ("Nearby", -78), ("Far", -200))
DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")

try:
    from quartermaster import drive_watch
    # The engine's own table (it holds Recon's kinds too), not a copy: the desktop app adds kinds to it at start,
    # and they must have their names here whichever was read first.
    LABELS = drive_watch.LABELS
except Exception:           # the tests of this module do not need the engine
    LABELS = {}


def label_of(category):
    return LABELS.get(category) or str(category).replace("_", " ").capitalize()


def logs(root):
    folder = Path(root) / "recon"
    try:
        return sorted(list(folder.glob("recon_*.jsonl")) + list(folder.glob("drive_*.jsonl")))
    except OSError:
        return []


# Reading one log
# A line is kept as a short list, so the cache stays small:
# [time, category, address, transport, rssi or None, rank 1-3, alert 0/1, following 0/1, name, label, vendor, evidence]
T, CAT, ADDR, X, RSSI, RANK_I, ALERT, FOLLOW, NAME, LABEL, VENDOR, EVIDENCE = range(12)


def read(path):
    """One log: {"start", "end", "lines"}. Broken lines and lines without a time or a kind are skipped."""
    lines, start, end = [], None, None
    try:
        f = open(path, encoding="utf-8", errors="replace")
    except OSError:
        return {"start": None, "end": None, "lines": []}
    with f:
        for raw in f:
            try:
                r = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(r, dict):
                continue
            t = r.get("time")
            if not isinstance(t, (int, float)) or isinstance(t, bool) or t <= 0:
                continue
            start = t if start is None else min(start, t)
            end = t if end is None else max(end, t)
            category = r.get("category")
            address = r.get("address")
            if not category or not isinstance(category, str) or not address or r.get("ignored"):
                continue
            rssi = r.get("rssi_dbm", r.get("rssi"))
            rssi = int(rssi) if isinstance(rssi, (int, float)) and not isinstance(rssi, bool) and -130 < rssi < 10 \
                else None
            lines.append([float(t), category, str(address).upper(), r.get("transport") or "", rssi,
                          RANK.get(r.get("confidence"), 1), 1 if r.get("alert") else 0,
                          1 if r.get("following") else 0, str(r.get("name") or ""), str(r.get("label") or ""),
                          str(r.get("vendor") or ""), str(r.get("evidence") or "")])
    lines.sort(key=lambda line: line[T])
    return {"start": start, "end": end, "lines": lines}


class Cache:
    """What each log gave last time, keyed by its path, size and modification time."""

    def __init__(self, path=None):
        self.path = Path(path) if path else None
        self.files, self.dirty = {}, False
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

    def read(self, path):
        stamp = self.stamp(path)
        entry = self.files.get(str(path))
        if entry and stamp and entry.get("stamp") == stamp:
            return entry
        entry = dict(read(path), stamp=stamp)
        self.files[str(path)] = entry
        self.dirty = True
        return entry

    def keep_only(self, paths):
        wanted = {str(p) for p in paths}
        for key in [k for k in self.files if k not in wanted]:
            del self.files[key]
            self.dirty = True

    def save(self):
        if self.path is None or not self.dirty:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".recon-history-", dir=str(self.path.parent))
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"version": CACHE_VERSION, "files": self.files}, f, separators=(",", ":"))
            os.replace(tmp, self.path)
            self.dirty = False
        except OSError:
            pass


def cache_path(root):
    return Path(root) / "cache" / "recon_history.json"


# Sessions and devices
class Session:
    """One log: a Recon session or one drive's Drive Alerts."""

    __slots__ = ("id", "path", "kind", "start", "end", "lines")

    def __init__(self, sid, path, entry):
        self.id = sid
        self.path = Path(path)
        self.kind = "recon" if self.path.name.startswith("recon_") else "drive"
        self.start, self.end = entry.get("start"), entry.get("end")
        self.lines = entry.get("lines") or []

    @property
    def length(self):
        return max(0.0, (self.end or 0) - (self.start or 0))

    @property
    def title(self):
        when = time.strftime("%a %d %b %Y, %H:%M", time.localtime(self.start)) if self.start else self.path.name
        return ("Recon · " if self.kind == "recon" else "Drive · ") + when

    def devices(self):
        return {(line[CAT], line[ADDR]) for line in self.lines}

    def alerts(self):
        return sum(line[ALERT] for line in self.lines)


class Device:
    """One flagged device over every log in view."""

    __slots__ = ("key", "category", "address", "transport", "name", "label", "vendor", "evidence", "rank",
                 "first", "last", "heard", "best", "alerts", "following", "sessions", "visits", "series")

    def __init__(self, key, line):
        self.key = key
        self.category, self.address = key
        self.transport = line[X]
        self.name, self.label, self.vendor, self.evidence = line[NAME], line[LABEL], line[VENDOR], line[EVIDENCE]
        self.rank = line[RANK_I]
        self.first = self.last = line[T]
        self.heard = self.alerts = self.visits = 0
        self.best = None
        self.following = False
        self.sessions = set()
        self.series = []            # [(time, rssi)] of every reading with a signal

    def add(self, line, sid):
        t = line[T]
        sessions = self.sessions
        if self.heard == 0 or t - self.last > GAP or sid not in sessions:
            self.visits += 1
            sessions.add(sid)
        self.heard += 1
        if t < self.first:
            self.first = t
        if t > self.last:
            self.last = t
        if line[ALERT]:
            self.alerts += line[ALERT]
        if line[FOLLOW]:
            self.following = True
        if line[RANK_I] > self.rank:
            self.rank, self.evidence = line[RANK_I], line[EVIDENCE] or self.evidence
        # The first of each that a line gives is kept (most lines repeat them, so this is checked cheaply).
        if not self.name and line[NAME]:
            self.name = line[NAME]
        if not self.label and line[LABEL]:
            self.label = line[LABEL]
        if not self.vendor and line[VENDOR]:
            self.vendor = line[VENDOR]
        if not self.evidence and line[EVIDENCE]:
            self.evidence = line[EVIDENCE]
        if not self.transport and line[X]:
            self.transport = line[X]
        rssi = line[RSSI]
        if rssi is not None:
            self.series.append((t, rssi))
            if self.best is None or rssi > self.best:
                self.best = rssi

    @property
    def kind(self):
        return self.label or label_of(self.category)

    @property
    def title(self):
        return self.name or self.address

    @property
    def confidence(self):
        return CONFIDENCE_NAMES.get(self.rank, "")

    def trace(self, points=SERIES_POINTS):
        """The signal readings for a chart, thinned to `points`, keeping each stretch's strongest reading."""
        s = self.series
        if len(s) <= points:
            return list(s)
        size = len(s) / float(points)
        out = []
        for k in range(points):
            chunk = s[int(k * size):max(int(k * size) + 1, int((k + 1) * size))]
            out.append(max(chunk, key=lambda reading: reading[1]))
        return out


def _line_time(pair):
    return pair[0][T]


class View:
    """The sums and series of some of the logs: all of them, or one session, and optionally one kind of device."""

    def __init__(self, sessions, category=None):
        self.sessions = [s for s in sessions if s.lines or s.start is not None]
        self.category = category
        self.lines = []
        for s in self.sessions:
            for line in s.lines:
                if category is None or line[CAT] == category:
                    self.lines.append((line, s.id))
        self.lines.sort(key=_line_time)
        self._punch = None
        self.devices = {}
        for line, sid in self.lines:
            key = (line[CAT], line[ADDR])
            d = self.devices.get(key)
            if d is None:
                d = self.devices[key] = Device(key, line)
            d.add(line, sid)

    # Headline numbers
    def totals(self):
        devices = list(self.devices.values())
        return {"sessions": len(self.sessions), "devices": len(devices),
                "alerts": sum(line[ALERT] for line, _ in self.lines),
                "following": sum(1 for d in devices if d.following),
                "strong": sum(1 for d in devices if d.rank >= 3),
                "close": sum(1 for d in devices if d.best is not None and d.best >= CLOSENESS[0][1]),
                "repeat": sum(1 for d in devices if len(d.sessions) > 1),
                "watched": sum(s.length for s in self.sessions),
                "wifi": sum(1 for d in devices if d.transport == "wifi"),
                "ble": sum(1 for d in devices if d.transport == "ble"),
                "first": min((s.start for s in self.sessions if s.start), default=None),
                "last": max((s.end for s in self.sessions if s.end), default=None)}

    def categories(self):
        """[(category, devices)] most first."""
        counts = Counter(d.category for d in self.devices.values())
        return sorted(counts.items(), key=lambda kv: (-kv[1], label_of(kv[0])))

    def punchcard(self):
        """7 x 24 counts (Monday first, local time): how many different devices were heard in each hour of the week,
        each device once per hour it was heard in."""
        if self._punch is not None:
            return [row[:] for row in self._punch]
        grid = [[0] * 24 for _ in range(7)]
        seen = set()
        # Every time zone is a whole number of quarter hours from UTC, so a quarter hour is always inside one local
        # hour: its local time is worked out once, not once per line (most of the time this took).
        hours = {}
        for line, _sid in self.lines:
            t = line[T]
            q = int(t // 900)
            hour = hours.get(q)
            if hour is None:
                lt = time.localtime(q * 900)
                hour = hours[q] = (lt.tm_year, lt.tm_yday, lt.tm_hour, lt.tm_wday)
            mark = (line[CAT], line[ADDR], hour)
            if mark in seen:
                continue
            seen.add(mark)
            grid[hour[3]][hour[2]] += 1
        self._punch = grid
        return [row[:] for row in grid]

    def busiest(self):
        """(weekday name, hour, count) of the busiest hour of the week, or None."""
        grid = self.punchcard()
        best = max(((grid[d][h], d, h) for d in range(7) for h in range(24)), default=(0, 0, 0))
        return (DAYS[best[1]], best[2], best[0]) if best[0] else None

    def timeline(self):
        """(bins, step): [(start, new Wi-Fi, new Bluetooth, alerts)] from the first line to the last, in as few
        steps as give MAX_BINS bars or less. A device counts in the bar it was first heard in."""
        if not self.lines:
            return [], 60
        t0, t1 = self.lines[0][0][T], self.lines[-1][0][T]
        span = max(1.0, t1 - t0)
        step = next((s for s in STEPS if span / s <= MAX_BINS), STEPS[-1])
        start = t0 - (t0 % step) if step < 86400 else _midnight(t0)
        n = int((t1 - start) // step) + 1
        bins = [[start + i * step, 0, 0, 0] for i in range(n)]
        first = set()
        for line, _sid in self.lines:
            i = min(n - 1, max(0, int((line[T] - start) // step)))
            key = (line[CAT], line[ADDR])
            if key not in first:
                first.add(key)
                bins[i][2 if line[X] == "ble" else 1] += 1
            bins[i][3] += line[ALERT]
        return [tuple(b) for b in bins], step

    def closeness(self):
        """[(band name, devices)] by each device's best signal; devices with no signal are left out."""
        counts = Counter()
        for d in self.devices.values():
            if d.best is None:
                continue
            for name, floor in CLOSENESS:
                if d.best >= floor:
                    counts[name] += 1
                    break
        return [(name, counts[name], floor) for name, floor in CLOSENESS]

    def ranked(self, limit=None):
        """Devices most worth a look first: the ones that followed you, then the ones back on the most sessions,
        then the ones that set off the most alerts, the strongest evidence and the closest signal."""
        out = sorted(self.devices.values(),
                     key=lambda d: (d.following, len(d.sessions), d.visits, d.alerts, d.rank,
                                    d.best if d.best is not None else -999, d.last), reverse=True)
        return out[:limit] if limit else out


def _midnight(t):
    lt = time.localtime(t)
    return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))


class History:
    """Every log under a data folder."""

    def __init__(self, sessions):
        self.sessions = sorted(sessions, key=lambda s: -(s.start or 0))

    def session(self, sid):
        return next((s for s in self.sessions if s.id == sid), None)

    def view(self, session=None, category=None, kind=None):
        """session: one session's id, or None for every log. kind: "recon" or "drive" to keep to one kind of log."""
        chosen = self.sessions
        if session is not None:
            chosen = [s for s in chosen if s.id == session]
        elif kind:
            chosen = [s for s in chosen if s.kind == kind]
        return View(chosen, category)


def build(root=None, paths=None, cache=None, save=True):
    """Reads the logs (paths, or every Recon and Drive Alerts log under root) into a History.

    cache: a Cache kept between calls, so only new or grown logs are read again and the cache file is not read
    back each time. save=False leaves writing the cache file for later (a log that grows every few seconds while
    Recon runs would have the whole file written each time)."""
    if paths is None:
        paths = logs(root) if root is not None else []
    if cache is None:
        cache = Cache(cache_path(root)) if root is not None else Cache()
    sessions = []
    for i, path in enumerate(paths):
        entry = cache.read(path)
        if entry.get("start") is None and not entry.get("lines"):
            continue
        sessions.append(Session(i, path, entry))
    cache.keep_only(paths)
    if save:
        cache.save()
    return History(sessions)


class Prepared:
    """A View with every number and series the History tab draws, worked out ahead (in a worker thread when the
    logs are big), so the window only has to put them on screen."""

    def __init__(self, history, session=None, kind=None, category=None, top=300):
        self.args = (session, kind, category)
        self.view = view = history.view(session=session, kind=kind, category=category)
        self.totals = view.totals()
        self.categories = view.categories() if category is None else \
            history.view(session=session, kind=kind).categories()
        self.punchcard = view.punchcard()
        self.busiest = view.busiest()
        self.timeline = view.timeline()
        self.closeness = view.closeness()
        self.ranked = view.ranked(top)
        self.flagged_sessions = len({sid for _line, sid in view.lines})


def line_count(history, session=None, kind=None):
    """How many log lines a choice holds: whether it is worth working out away from the window."""
    chosen = history.sessions
    if session is not None:
        chosen = [s for s in chosen if s.id == session]
    elif kind:
        chosen = [s for s in chosen if s.kind == kind]
    return sum(len(s.lines) for s in chosen)


def span_text(seconds):
    seconds = int(max(0, seconds or 0))
    if seconds < 60:
        return "%d s" % seconds
    if seconds < 3600:
        return "%d min" % (seconds // 60)
    if seconds < 86400:
        return "%d h %02d min" % (seconds // 3600, seconds % 3600 // 60)
    return "%d d %d h" % (seconds // 86400, seconds % 86400 // 3600)


def when_text(epoch, now=None):
    """'Today 14:02', 'Yesterday 09:15', 'Sat 14:02' within the week, '29 Nov 2026' before that."""
    if not epoch:
        return ""
    now = time.time() if now is None else now
    day = _midnight(now)
    if epoch >= day:
        return time.strftime("Today %H:%M", time.localtime(epoch))
    if epoch >= day - 86400:
        return time.strftime("Yesterday %H:%M", time.localtime(epoch))
    if epoch >= day - 6 * 86400:
        return time.strftime("%a %H:%M", time.localtime(epoch))
    return time.strftime("%d %b %Y", time.localtime(epoch))

