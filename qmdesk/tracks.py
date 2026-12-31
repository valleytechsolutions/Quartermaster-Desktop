"""The way each past drive went: a light route for every log, kept so old drives can sit under the alerts map.

A WiGLE log has where you were on every row; a Drive Alerts or Recon log has it on every alert. This reads only those
(time, latitude, longitude) and keeps a point every TRACK_STEP_M metres, in pieces split where the GPS dropped out or
jumped. What each log gave is cached by size and time (<data root>/cache/tracks.json), like the sightings cache, so
only new or grown logs are read.

A route outlives its log the same way the alerts do: when a log is deleted, its route stays in the cache for as long as
the sightings history keeps what that log found. Only a drive that was thrown away (Discard) loses it (forget()).

No Qt in here, so it can run in a worker thread and be tested on its own.
"""

import csv
import json
import os
from pathlib import Path
import tempfile
import threading

from . import analysis

VERSION = 1
TRACK_STEP_M = 25.0      # a point once you have moved this far: a 100 km drive is about 4,000 points
GAP_S = analysis.GAP_SECONDS
JUMP_MPS = analysis.JUMP_MPS

_lock = threading.Lock()


def cache_path(root):
    return Path(root) / "cache" / "tracks.json"


def _good(lat, lon):
    return (isinstance(lat, (int, float)) and isinstance(lon, (int, float)) and abs(lat) <= 90 and abs(lon) <= 180
            and not (abs(lat) < 1e-6 and abs(lon) < 1e-6))


def _fixes_of_wigle(path):
    with analysis._open_text(path) as source:
        return _read_wigle_fixes(source, path)


def _read_wigle_fixes(f, path):
    reader = csv.reader(f)
    first = next(reader, None)
    if first is None:
        return []
    header = first
    if first and first[0].startswith("WigleWifi"):
        header = next(reader, None) or []
    col = {name.strip(): i for i, name in enumerate(header)}
    if not all(n in col for n in ("CurrentLatitude", "CurrentLongitude", "FirstSeen")):
        raise ValueError("%s is not a WiGLE CSV log" % Path(path).name)
    i_lat, i_lon, i_time = col["CurrentLatitude"], col["CurrentLongitude"], col["FirstSeen"]
    width = max(i_lat, i_lon, i_time) + 1
    fixes, last = [], None
    num, epoch_of = analysis._num, analysis.epoch_of
    for row in reader:
        if len(row) < width:
            continue
        stamp = row[i_time]
        if last is not None and stamp == last[0] and row[i_lat] == last[1] and row[i_lon] == last[2]:
            continue                       # the same fix as the row before: most rows are
        last = (stamp, row[i_lat], row[i_lon])
        lat, lon, t = num(row[i_lat]), num(row[i_lon]), epoch_of(stamp)
        if t is not None and _good(lat, lon):
            fixes.append((t, lat, lon))
    return fixes


def _fixes_of_live(path):
    fixes = []
    try:
        f = open(path, encoding="utf-8", errors="replace")
    except OSError:
        return fixes
    with f:
        for line in f:
            if '"receiver"' not in line:
                continue
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if not isinstance(r, dict):
                continue
            where = r.get("receiver")
            if not isinstance(where, dict):
                continue
            t = r.get("time")
            lat, lon = where.get("latitude"), where.get("longitude")
            if isinstance(t, (int, float)) and _good(lat, lon):
                fixes.append((float(t), float(lat), float(lon)))
    return fixes


def simplify(fixes, step=TRACK_STEP_M):
    """[(epoch, lat, lon)] -> pieces [[[lat, lon, epoch], ...], ...]: a point every step metres, split at gaps."""
    fixes = sorted(fixes)
    pieces, piece, last = [], [], None
    for t, lat, lon in fixes:
        if last is None:
            piece, last = [[round(lat, 6), round(lon, 6), int(t)]], (t, lat, lon)
            continue
        dt = t - last[0]
        d = analysis.distance_m(last[1:], (lat, lon))
        if dt > GAP_S or (dt > 0 and d / dt > JUMP_MPS) or (dt <= 0 and d > 500):
            if len(piece) > 1:
                pieces.append(piece)
            piece, last = [[round(lat, 6), round(lon, 6), int(t)]], (t, lat, lon)
            continue
        if d < step:
            continue
        piece.append([round(lat, 6), round(lon, 6), int(t)])
        last = (t, lat, lon)
    if len(piece) > 1:
        pieces.append(piece)
    return pieces


def read_track(path):
    """One log's route: {"pieces", "start", "end"}. Raises on a file that is not a log."""
    p = Path(path)
    fixes = _fixes_of_live(p) if p.name.endswith(".jsonl") else _fixes_of_wigle(p)
    times = [f[0] for f in fixes]
    return {"pieces": simplify(fixes), "start": min(times) if times else None, "end": max(times) if times else None}


def stamp_of(path):
    try:
        st = Path(path).stat()
    except OSError:
        return None
    return [st.st_size, int(st.st_mtime_ns // 1000000)]


class TrackCache:
    """{path: {"stamp", "pieces", "start", "end"}}. An entry whose log is gone is kept (an archived drive)."""

    def __init__(self, path=None):
        self.path = Path(path) if path else None
        self.files = {}
        self.dirty = False
        if self.path is not None:
            try:
                data = json.loads(self.path.read_text())
                if data.get("version") == VERSION and isinstance(data.get("files"), dict):
                    self.files = {k: v for k, v in data["files"].items() if isinstance(v, dict) and
                                  isinstance(v.get("pieces"), list)}
            except (OSError, ValueError, AttributeError, TypeError):
                self.files = {}

    def get(self, path):
        """The cached route of a log as it is now; of a log that is gone, the last one read; else None."""
        entry = self.files.get(str(path))
        if entry is None:
            return None
        stamp = stamp_of(path)
        if stamp is None or entry.get("stamp") == stamp:
            return entry
        return None

    def put(self, path, track):
        self.files[str(path)] = dict(track, stamp=stamp_of(path))
        self.dirty = True

    def drop(self, path):
        if self.files.pop(str(path), None) is not None:
            self.dirty = True

    def save(self):
        if self.path is None or not self.dirty:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".tracks-", dir=str(self.path.parent))
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"version": VERSION, "files": self.files}, f, separators=(",", ":"))
            os.replace(tmp, self.path)
            self.dirty = False
        except OSError:
            pass


def collect(root, paths, keep=(), prune=True):
    """The routes of these logs, read or from the cache: {str(path): pieces}. keep: logs that are gone but still
    remembered (the sightings history); their cached routes are returned too. With prune, any other gone log is
    dropped from the cache."""
    out = {}
    with _lock:
        cache = TrackCache(cache_path(root) if root is not None else None)
        for p in paths:
            entry = cache.get(p)
            if entry is None:
                if not Path(p).exists():
                    continue
                try:
                    entry = read_track(p)
                except Exception:          # a broken log has no route; its alerts are still shown
                    entry = {"pieces": [], "start": None, "end": None}
                cache.put(p, entry)
            out[str(p)] = entry["pieces"]
        wanted = {str(p) for p in paths} | {str(k) for k in keep}
        for key in list(cache.files):
            if key in wanted:
                if key not in out:
                    out[key] = cache.files[key]["pieces"]
            elif prune and not Path(key).exists():
                cache.drop(key)
        cache.save()
    return out


def forget(root, paths):
    """A drive thrown away: its routes go with it."""
    if root is None:
        return
    with _lock:
        cache = TrackCache(cache_path(root))
        for p in paths:
            if not Path(p).exists():
                cache.drop(p)
        cache.save()


def length_m(pieces):
    return sum(analysis.distance_m(a[:2], b[:2]) for piece in pieces for a, b in zip(piece, piece[1:]))


def where_at(pieces, epoch):
    """Where the route was closest in time to epoch: (lat, lon, epoch), or None."""
    best = None
    for piece in pieces:
        for pt in piece:
            if len(pt) > 2 and (best is None or abs(pt[2] - epoch) < abs(best[2] - epoch)):
                best = pt
    return tuple(best) if best is not None else None
