"""Local, incremental observation history. No Qt, radio, or network operations.

Each query opens its own small SQLite connection. Import is streaming and atomic;
WAL readers keep using the previous committed index while a refresh is running.
Records retain source references, and exact copies do not multiply observations.
"""

from contextlib import contextmanager
import csv
from datetime import datetime, timezone
import gzip
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
import uuid
import zlib

from . import devicetypes

VERSION = 2
SEARCH_VERSION = 1
PAGE_LIMIT = 500
MAP_LIMIT = 1000
VISIT_LIMIT = 500
VISIT_GAP = 600
MAX_LINE = 1024 * 1024
MAX_FILES = 50000
MAX_DECODED = 8 * 1024 ** 3
KINDS = ("WIFI", "BLE", "BT")
_locks = {}
_replay_locks = {}
_locks_guard = threading.Lock()
_discard_guard = threading.Lock()
_discard_jobs = {}
_discard_revisions = {}
_MAC = re.compile(r"[0-9a-fA-F]{12}\Z")


class Cancelled(Exception):
    """An interrupted import leaves the previous committed index available."""


class DiscardError(OSError):
    """The recording must remain active because its discard intent was not saved."""


def _revision(key):
    with _discard_guard:
        return _discard_revisions.get(key, 0)


def _bump_revision(key):
    with _discard_guard:
        _discard_revisions[key] = _discard_revisions.get(key, 0) + 1


def _write_discard(path, paths):
    if len(paths) > 10000 or any(not isinstance(p, str) or len(p) > 4096 for p in paths):
        raise ValueError("Invalid Device History discard paths")
    payload = json.dumps({"version": 1, "paths": paths}, ensure_ascii=True).encode("utf-8")
    if len(payload) > MAX_LINE:
        raise ValueError("Device History discard intent exceeds the 1 MiB limit")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    try:
        with temporary.open("wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise


class DiscardJob:
    """Persist intent synchronously, then forget on a worker retained through shutdown."""

    def __init__(self, root, paths):
        self.store = DeviceHistory(root)
        self.paths = tuple(sorted({self.store._path(path) for path in paths}))
        self.intent = self.store.path.parent / "discard-pending" / (uuid.uuid4().hex + ".json")
        self.saved, self.done = threading.Event(), threading.Event()
        self.error = ""
        self.thread = threading.Thread(target=self._run, name="device-history-discard", daemon=False)
        try:
            _write_discard(self.intent, self.paths)
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__
            self.done.set()
            _discard_fault("Discard canceled: its recovery intent could not be saved; recording remains active")
            raise DiscardError("Discard canceled: could not save the recovery intent. The recording is still running.") from exc
        self.saved.set()
        with _discard_guard:
            _discard_jobs.setdefault(self.store.key, []).append(self)
            _discard_revisions[self.store.key] = _discard_revisions.get(self.store.key, 0) + 1
        try:
            self.thread.start()
        except (RuntimeError, OSError) as exc:
            self.error = str(exc)
            _discard_fault()
            self.done.set()  # A subsequent history worker can replay the durable intent.

    def _run(self):
        try:
            self.store.forget(self.paths)
            self.intent.unlink(missing_ok=True)
            with _discard_guard:
                jobs = _discard_jobs.get(self.store.key, [])
                if self in jobs:
                    jobs.remove(self)
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__
            _discard_fault()
        finally:
            self.done.set()


def queue_forget(root, paths):
    """Flush a bounded intent before source deletion; do all SQLite work on a worker.

    Discard deliberately permits one small, user-triggered filesystem flush on
    the caller's thread. An intent-write failure raises before the recording is
    stopped, closing the process-crash gap between deleting logs and forgetting
    their retained history. There are no database operations or polling waits
    on the caller's thread. A later history query replays interrupted workers.
    """
    return DiscardJob(root, paths)


def _discard_fault(message="Device History Discard pending; history is withheld until its intent is replayed"):
    try:
        from quartermaster import faults
        faults.note(message)
    except Exception:
        pass  # The retained job.error and intent still reach the next history query.


def _canceled(cancel):
    return bool(cancel and (cancel() if callable(cancel) else cancel.is_set()))


def _check(cancel):
    if _canceled(cancel):
        raise Cancelled("Device History operation canceled")


def address(value):
    value = str(value or "").strip().replace(":", "").replace("-", "").replace(".", "")
    if not _MAC.fullmatch(value):
        return ""
    return ":".join(value[i:i + 2] for i in range(0, 12, 2)).upper()


def _search_terms(value):
    text = str(value or "").strip()[:256]
    return _literal_like(_search_address(text) or text), _literal_like(text)


def _literal_like(value):
    return "%%%s%%" % value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _search_address(value):
    """Normalize complete/partial address input without changing stored identity."""
    compact = re.sub(r"[:.\-\s]", "", str(value or ""))
    if 4 <= len(compact) <= 12 and re.fullmatch(r"[0-9a-fA-F]+", compact):
        return ":".join(compact[i:i + 2] for i in range(0, len(compact), 2)).upper()
    return ""


def _name_search(value, alias):
    # All words belong to one recorded alias. Never combine words from separate
    # names, identities or protocols. SQL metacharacters remain literal input.
    words = list(dict.fromkeys(str(value or "").strip()[:256].split()))
    if len(words) > 16:
        raise ValueError("Search supports at most 16 words")
    return (" AND ".join("%s.name LIKE ? ESCAPE '\\'" % alias for _ in words) or "1",
            [_literal_like(word) for word in words])


def protocol(value):
    key = str(value or "").strip().upper()
    return {"WI-FI": "WIFI", "WI FI": "WIFI", "WLAN": "WIFI", "MONITOR": "WIFI",
            "BLUETOOTH LE": "BLE", "BLUETOOTH LOW ENERGY": "BLE", "BLUETOOTH": "BT",
            "CLASSIC": "BT"}.get(key, key if key in KINDS else "")


def _number(value, integer=False):
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
        return (int(result) if integer else result) if math.isfinite(result) else None
    except (TypeError, ValueError, OverflowError):
        return None


def epoch(value):
    """WiGLE's naive timestamp is UTC; explicit ISO offsets are honored."""
    if isinstance(value, bool):
        return None
    numeric = _number(value)
    if numeric is not None:
        numeric = numeric / 1000 if numeric > 1e11 else numeric
        return numeric if 0 <= numeric <= 253402300799 else None
    text = str(value or "").strip()
    if not text:
        return None
    try:
        stamp = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        result = stamp.timestamp()
        return result if math.isfinite(result) and result >= 0 else None
    except (ValueError, OverflowError, OSError):
        return None


def _position(lat, lon):
    lat, lon = _number(lat), _number(lon)
    if lat is None or lon is None or not -90 <= lat <= 90 or not -180 <= lon <= 180 or (lat == lon == 0):
        return None, None
    return lat, lon


def distance_m(lat, lon, other_lat, other_lon):
    if lat is None or lon is None:
        return None
    a, b = math.radians(lat), math.radians(other_lat)
    dlat, dlon = b - a, math.radians(other_lon - lon)
    h = math.sin(dlat / 2) ** 2 + math.cos(a) * math.cos(b) * math.sin(dlon / 2) ** 2
    return 12742000 * math.asin(min(1.0, math.sqrt(max(0.0, h))))


def _text(value, limit=2048):
    return str(value or "").replace("\x00", "")[:limit]


def _record(kind, mac, name, when, last=None, lat=None, lon=None, rssi=None, channel=None,
            frequency=None, auth="", vendor="", record_type="observation", reported_count=1, random=False, details=None):
    kind, mac = protocol(kind), address(mac)
    if kind not in KINDS or not mac:
        return None
    when, last = epoch(when), epoch(last)
    if last is not None and when is not None and last < when:
        last = None  # A conflicting end is not silently swapped into fabricated order.
    lat, lon = _position(lat, lon)
    return {"kind": kind, "address": mac, "name": _text(name), "epoch": when,
            "end_epoch": last if last is not None else when, "lat": lat, "lon": lon,
            "rssi": _number(rssi), "channel": _number(channel), "frequency": _number(frequency),
            "auth": _text(auth), "vendor": _text(vendor), "record_type": record_type,
            "reported_count": max(0, min(2 ** 53, _number(reported_count, True) or 0)),
            "random": int(bool(random) or kind == "WIFI" and bool(int(mac[:2], 16) & 2)),
            "details": json.dumps(details or {}, ensure_ascii=True, separators=(",", ":"))}


def _raw_open(path):
    if os.name != "nt":
        return Path(path).open("rb")
    # Indexing must never prevent an active recording from rotating/discarding
    # its source. The CRT's usual read handle does not share Windows deletion.
    import ctypes
    from ctypes import wintypes
    import msvcrt
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                  wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.CloseHandle.restype = wintypes.BOOL
    handle = kernel.CreateFileW(str(Path(path).absolute()), 0x80000000, 1 | 2 | 4, None, 3, 0x08000000, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        descriptor = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except BaseException:
        kernel.CloseHandle(handle)
        raise
    try:
        return os.fdopen(descriptor, "rb")
    except BaseException:
        os.close(descriptor)
        raise


@contextmanager
def _binary(path):
    with _raw_open(path) as source:
        magic = source.read(2)
        source.seek(0)
        if magic == b"\x1f\x8b":
            with gzip.GzipFile(fileobj=source) as unzipped:
                yield unzipped
        else:
            yield source


def _hash(path, cancel):
    digest, count = hashlib.sha256(), 0
    with _binary(path) as stream:
        while True:
            _check(cancel)
            block = stream.read(256 * 1024)
            if not block:
                break
            count += len(block)
            if count > MAX_DECODED:
                raise ValueError("Source exceeds the 8 GiB decoded-file limit")
            digest.update(block)
    return digest.hexdigest()


def _lines(stream, cancel):
    size = 0
    while True:
        _check(cancel)
        line = stream.readline(MAX_LINE + 1)
        if not line:
            return
        size += len(line)
        if len(line) > MAX_LINE or size > MAX_DECODED:
            raise ValueError("Source exceeds the bounded line or decoded-file limit")
        yield line


def _csv_records(stream, cancel):
    reader = csv.reader(_lines(stream, cancel), strict=True)
    header = next(reader, [])
    if header and header[0].lstrip("\ufeff").startswith("WigleWifi"):
        header = next(reader, [])
    header = [field.strip().lstrip("\ufeff") for field in header]
    if "MAC" not in header or not ("Type" in header or "CurrentLatitude" in header) or len(header) > 256 or len(set(header)) != len(header):
        raise ValueError("Not a supported Wi-Fi/Bluetooth observation CSV")
    summary = "Sightings" in header and "Name" in header
    for fields in reader:
        if not fields or not any(fields):
            continue
        if len(fields) < len(header):
            raise ValueError("Incomplete CSV record at line %d" % reader.line_num)
        if len(fields) > 256:
            raise ValueError("Observation has too many CSV fields")
        item = dict(zip(header, fields))
        if summary:
            detail = {key: _text(item.get(key)) for key in ("Security", "Band", "LogRows", "UnlocatedSightings",
                      "StrongestRSSI", "StrongestLatitude", "StrongestLongitude", "StrongestTime",
                      "WeakestRSSI", "WeakestLatitude", "WeakestLongitude", "WeakestTime") if item.get(key)}
            row = _record(item.get("Type"), item.get("MAC"), item.get("Name"), item.get("FirstSeen"),
                          item.get("LastSeen"), None, None,
                          item.get("StrongestRSSI"), item.get("Channel"), item.get("FrequencyMHz"),
                          item.get("Security"), item.get("Vendor"), "summary", item.get("Sightings"), details=detail)
        else:
            row = _record(item.get("Type") or "WIFI", item.get("MAC"), item.get("SSID"), item.get("FirstSeen"),
                          lat=item.get("CurrentLatitude"), lon=item.get("CurrentLongitude"), rssi=item.get("RSSI"),
                          channel=item.get("Channel"), frequency=item.get("Frequency"), auth=item.get("AuthMode"),
                          vendor=item.get("MfgrId"))
        if row is not None:
            yield reader.line_num, row
            if summary:
                points = set()
                for prefix in ("Strongest", "Weakest"):
                    lat, lon = _position(item.get(prefix + "Latitude"), item.get(prefix + "Longitude"))
                    if lat is None:
                        continue
                    sample = (lat, lon, epoch(item.get(prefix + "Time")), _number(item.get(prefix + "RSSI")))
                    if sample in points:
                        continue
                    points.add(sample)
                    yield reader.line_num, _record(row["kind"], row["address"], row["name"], sample[2],
                        lat=lat, lon=lon, rssi=sample[3], channel=row["channel"], frequency=row["frequency"],
                        auth=row["auth"], record_type="summary_point", reported_count=0,
                        details={"sample": prefix.lower(), "range_start": row["epoch"], "range_end": row["end_epoch"]})


def _json_records(stream, cancel):
    for number, line in enumerate(_lines(stream, cancel), 1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except ValueError:
            raise ValueError("Invalid JSON record at line %d" % number) from None
        if not isinstance(item, dict) or item.get("ignored"):
            continue
        transport = item.get("transport") or item.get("kind")
        if str(transport).lower() not in ("wifi", "monitor", "ble", "bt", "bluetooth"):
            continue  # A Dragon/LoRa identity is not a Wi-Fi/Bluetooth MAC.
        place = item.get("receiver") or {}
        if not isinstance(place, dict):
            place = {}
        row = _record(transport, item.get("address"), item.get("name"), item.get("time"),
                      lat=place.get("latitude"), lon=place.get("longitude"),
                      rssi=item.get("rssi_dbm", item.get("rssi")), frequency=item.get("frequency"),
                      channel=item.get("channel"), vendor=item.get("vendor"),
                      random=item.get("address_type") in (1, 3, "random", "random-static"))
        if row is not None:
            yield number, row


def records(path, cancel=None):
    with _binary(path) as source:
        with io.TextIOWrapper(source, encoding="utf-8-sig", errors="replace", newline="") as stream:
            yield from (_json_records(stream, cancel) if str(path).lower().endswith((".jsonl", ".jsonl.gz"))
                        else _csv_records(stream, cancel))


_FIELDS = ("kind", "address", "name", "epoch", "end_epoch", "lat", "lon", "rssi", "channel", "frequency",
           "auth", "vendor", "record_type", "reported_count", "random", "details")
_SCHEMA = """
CREATE TABLE IF NOT EXISTS sources(
 id INTEGER PRIMARY KEY, path TEXT UNIQUE NOT NULL, kind TEXT NOT NULL,
 size INTEGER, mtime INTEGER, ctime INTEGER, inode INTEGER, device INTEGER, sha TEXT,
 present INTEGER NOT NULL DEFAULT 1, status TEXT NOT NULL DEFAULT 'ready',
 rows INTEGER NOT NULL DEFAULT 0, first REAL, last REAL, error TEXT NOT NULL DEFAULT '', updated REAL);
CREATE TABLE IF NOT EXISTS observations(
 id INTEGER PRIMARY KEY, digest BLOB UNIQUE NOT NULL, kind TEXT NOT NULL, address TEXT NOT NULL,
 name TEXT NOT NULL, epoch REAL, end_epoch REAL, lat REAL, lon REAL, rssi REAL, channel REAL, frequency REAL,
 auth TEXT NOT NULL, vendor TEXT NOT NULL, record_type TEXT NOT NULL, reported_count INTEGER NOT NULL,
 random INTEGER NOT NULL, details TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS refs(
 source_id INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
 line INTEGER NOT NULL, observation_id INTEGER NOT NULL REFERENCES observations(id) ON DELETE CASCADE,
 PRIMARY KEY(source_id,line,observation_id));
CREATE INDEX IF NOT EXISTS refs_observation ON refs(observation_id,source_id);
CREATE INDEX IF NOT EXISTS observations_device_time ON observations(kind,address,epoch,id);
CREATE INDEX IF NOT EXISTS observations_time ON observations(epoch);
CREATE INDEX IF NOT EXISTS observations_position ON observations(lat,lon);
CREATE TABLE IF NOT EXISTS forgotten(path TEXT PRIMARY KEY, forgotten_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS devices(
 kind TEXT NOT NULL, address TEXT NOT NULL, name TEXT NOT NULL, first REAL, last REAL,
 observations INTEGER NOT NULL, summaries INTEGER NOT NULL, reported_sightings INTEGER NOT NULL,
 sources INTEGER NOT NULL, visits INTEGER NOT NULL, located INTEGER NOT NULL, random INTEGER NOT NULL,
 device_type TEXT NOT NULL DEFAULT 'unknown', device_type_evidence TEXT NOT NULL DEFAULT '',
 PRIMARY KEY(kind,address));
CREATE INDEX IF NOT EXISTS devices_latest ON devices(last DESC,kind,address);
CREATE INDEX IF NOT EXISTS devices_type_latest ON devices(device_type,last DESC,kind,address);
CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS search_aliases(
 kind TEXT NOT NULL,address TEXT NOT NULL,name TEXT NOT NULL,observations INTEGER NOT NULL,
 PRIMARY KEY(kind,address,name)) WITHOUT ROWID;
"""

_SEARCH_TRIGGERS = (
    """CREATE TRIGGER IF NOT EXISTS search_alias_insert AFTER INSERT ON observations
    WHEN NEW.name!='' AND EXISTS(SELECT 1 FROM metadata WHERE key='search_version' AND value='1')
    BEGIN
      INSERT INTO search_aliases(kind,address,name,observations) VALUES(NEW.kind,NEW.address,NEW.name,1)
      ON CONFLICT(kind,address,name) DO UPDATE SET observations=observations+1;
    END""",
    """CREATE TRIGGER IF NOT EXISTS search_alias_delete AFTER DELETE ON observations
    WHEN OLD.name!='' AND EXISTS(SELECT 1 FROM metadata WHERE key='search_version' AND value='1')
    BEGIN
      DELETE FROM search_aliases WHERE kind=OLD.kind AND address=OLD.address AND name=OLD.name AND observations=1;
      UPDATE search_aliases SET observations=observations-1
        WHERE kind=OLD.kind AND address=OLD.address AND name=OLD.name;
    END""",
)


def _stamp(path):
    st = path.stat()
    if not path.is_file() or path.is_symlink():
        raise ValueError("Only regular observation files can be indexed")
    return st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino, st.st_dev


def _page(limit, offset):
    return max(1, min(PAGE_LIMIT, int(limit))), max(0, int(offset))


class DeviceHistory:
    """A lightweight handle: construction never opens files or databases."""

    def __init__(self, root):
        self.root = Path(root).absolute()
        self.path = self.root / "device-history" / "index.sqlite3"
        self.key = os.path.normcase(str(self.path))
        with _locks_guard:
            self._lock = _locks.setdefault(self.key, threading.Lock())
            self._replay_lock = _replay_locks.setdefault(self.key, threading.Lock())

    def _settle_discards(self, cancel=None):
        """Replay durable intents before returning history, including after restart."""
        while not self._replay_lock.acquire(timeout=.05):
            _check(cancel)
        try:
            while True:
                with _discard_guard:
                    jobs = list(_discard_jobs.get(self.key, ()))
                for job in jobs:
                    while not job.done.wait(.05):
                        _check(cancel)
                    if job.error:
                        # A failed worker keeps its immutable intent in memory;
                        # this query is itself on a worker and may retry safely.
                        if not job.intent.exists():
                            _write_discard(job.intent, job.paths)
                            job.saved.set()
                        self.forget(job.paths, cancel=cancel)
                        job.intent.unlink(missing_ok=True)
                        job.error = ""
                        with _discard_guard:
                            current = _discard_jobs.get(self.key, [])
                            if job in current:
                                current.remove(job)
                pending = sorted((self.path.parent / "discard-pending").glob("*.json"))
                if len(pending) > 1024:
                    raise ValueError("Too many pending Device History discards; retain the intent journal for recovery")
                for path in pending:
                    _check(cancel)
                    with path.open("rb") as stream:
                        payload = stream.read(MAX_LINE + 1)
                    if len(payload) > MAX_LINE:
                        raise ValueError("A Device History discard intent is too large")
                    data = json.loads(payload)
                    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("paths"), list) or \
                            len(data["paths"]) > 10000 or any(not isinstance(p, str) or len(p) > 4096 for p in data["paths"]):
                        raise ValueError("Invalid Device History discard intent; retained history is withheld until repaired")
                    self.forget(data["paths"], cancel=cancel)
                    path.unlink(missing_ok=True)
                with _discard_guard:
                    if not _discard_jobs.get(self.key):
                        return _discard_revisions.get(self.key, 0)
        finally:
            self._replay_lock.release()

    @contextmanager
    def _connection(self, *, create=False, cancel=None):
        if not create:
            revision = self._settle_discards(cancel)
            original_cancel = cancel
            cancel = lambda: _canceled(original_cancel) or _revision(self.key) != revision
        if not self.path.exists() and not create:
            yield None
            return
        if create:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(self.path, timeout=2, isolation_level=None)
        con.row_factory = sqlite3.Row
        try:
            con.execute("PRAGMA foreign_keys=ON")
            con.execute("PRAGMA cache_size=-4096")
            con.execute("PRAGMA temp_store=FILE")
            con.create_function("distance_m", 4, distance_m, deterministic=True)
            version = con.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, 1, VERSION):
                raise ValueError("Device History index uses an unsupported schema; retain it and rebuild with a compatible app")
            if version == 0 and not create:
                yield None
                return
            if create:
                con.execute("PRAGMA journal_mode=WAL")
                con.execute("PRAGMA synchronous=NORMAL")
                con.set_progress_handler(lambda: int(_canceled(cancel)), 1000)
                con.execute("BEGIN IMMEDIATE")
                if version == 1:
                    columns = {row[1] for row in con.execute("PRAGMA table_info(devices)")}
                    for field, default in (("device_type", "unknown"), ("device_type_evidence", "")):
                        if field not in columns:
                            con.execute("ALTER TABLE devices ADD COLUMN %s TEXT NOT NULL DEFAULT '%s'" % (field, default))
                for statement in _SCHEMA.split(";"):
                    if statement.strip():
                        con.execute(statement)
                for statement in _SEARCH_TRIGGERS:
                    con.execute(statement)
                con.execute("PRAGMA user_version=%d" % VERSION)
                con.execute("COMMIT")
            con.set_progress_handler(lambda: int(_canceled(cancel)), 1000)
            _check(cancel)
            if not create:
                con.execute("BEGIN")  # One coherent WAL snapshot for all parts of a returned result.
            yield con
            _check(cancel)
        except sqlite3.OperationalError as exc:
            if _canceled(cancel):
                raise Cancelled("Device History query canceled") from exc
            raise
        finally:
            con.set_progress_handler(None, 0)
            con.close()

    def close(self):
        """Connections belong to individual calls; there is no shared Qt-owned handle."""

    def discover(self):
        found = []
        for folder in (self.root / "logs", self.root / "recon"):
            if not folder.exists():
                continue
            for directory, dirs, files in os.walk(folder, followlinks=False):
                dirs[:] = sorted(d for d in dirs if not d.startswith(".") and not (Path(directory) / d).is_symlink())
                for name in sorted(files):
                    lower = name.lower()
                    if name.startswith(".") or not lower.endswith((".csv", ".csv.gz", ".jsonl", ".jsonl.gz")):
                        continue
                    if folder.name == "recon" and not lower.startswith(("recon_", "drive_")):
                        continue
                    if lower.endswith((".aircraft.csv", ".mesh.csv", ".lora.jsonl", ".lora.jsonl.gz")):
                        continue
                    found.append(str((Path(directory) / name).absolute()))
                    if len(found) > MAX_FILES:
                        raise ValueError("More than 50,000 source files; split the local archive before indexing")
        return found

    @staticmethod
    def _path(path):
        return os.path.normcase(str(Path(path).absolute()))

    @contextmanager
    def _writer(self, cancel=None):
        while not self._lock.acquire(timeout=.1):
            _check(cancel)
        try:
            _check(cancel)
            yield
        finally:
            self._lock.release()

    def sync(self, paths=None, *, extra_paths=(), cancel=None, progress=None, verify=True):
        """Refresh atomically. verify=False may reuse an unchanged complete stat tuple.

        Manual refresh defaults to a streaming SHA256 check even when metadata is
        unchanged. An unchanged digest reuses parsed rows, including gzip copies.
        A scoped paths= refresh never marks other sources missing. Normal refresh
        also rechecks previously added external sources, without crawling elsewhere.
        """
        result = {"status": "complete", "files": 0, "indexed": 0, "unchanged": 0,
                  "missing": 0, "errors": [], "observations": 0, "devices": 0}
        try:
            revision = self._settle_discards(cancel)
            original_cancel = cancel
            cancel = lambda: _canceled(original_cancel) or _revision(self.key) != revision
            with self._writer(cancel), self._connection(create=True, cancel=cancel) as con:
                discovered = self.discover() if paths is None else list(paths)
                if paths is None:
                    discovered.extend(r[0] for r in con.execute("SELECT path FROM sources"))
                found = sorted({self._path(p) for p in (*discovered, *extra_paths)})
                if len(found) > MAX_FILES:
                    raise ValueError("More than 50,000 sources requested")
                result["files"] = len(found)
                con.execute("BEGIN IMMEDIATE")
                try:
                    self._prepare_search(con, cancel, progress)
                    changed = False
                    for index, name in enumerate(found):
                        _check(cancel)
                        match = re.match(r"(quartermaster_\d{8}-\d{6}(?:-\d+)?)(?:\.|$)", Path(name).name)
                        family_key = "discard:" + str(Path(name).parent) + os.sep + match[1] if match else ""
                        if con.execute("SELECT 1 FROM forgotten WHERE path=?", (name,)).fetchone() or family_key and con.execute(
                                "SELECT 1 FROM metadata WHERE key=?", (family_key,)).fetchone():
                            continue
                        if progress:
                            progress({"done": index, "total": len(found), "path": name, "phase": "checking", "rows": 0})
                        path = Path(name)
                        old = con.execute("SELECT * FROM sources WHERE path=?", (name,)).fetchone()
                        if not path.exists():
                            if old:
                                con.execute("UPDATE sources SET present=0,status='missing',error='' WHERE id=?", (old["id"],))
                                result["missing"] += 1
                            continue
                        con.execute("SAVEPOINT source_file")
                        try:
                            stamp = _stamp(path)
                            old_stamp = tuple(old[k] for k in ("size", "mtime", "ctime", "inode", "device")) if old else None
                            if not verify and old and old["status"] == "ready" and stamp == old_stamp:
                                con.execute("UPDATE sources SET present=1 WHERE id=?", (old["id"],))
                                result["unchanged"] += 1
                            else:
                                digest = _hash(path, cancel)
                                if _stamp(path) != stamp:
                                    raise ValueError("Source changed while being checked; refresh after recording settles")
                                if old and old["sha"] == digest:
                                    con.execute("UPDATE sources SET size=?,mtime=?,ctime=?,inode=?,device=?,present=1,"
                                                "status='ready',error='',updated=? WHERE id=?", (*stamp, time.time(), old["id"]))
                                    result["unchanged"] += 1
                                else:
                                    evidence_changed = self._import(con, path, stamp, digest, old, cancel, progress, index, len(found))
                                    changed = changed or evidence_changed
                                    result["indexed"] += 1
                            con.execute("RELEASE source_file")
                        except (OSError, ValueError, EOFError, csv.Error, zlib.error) as exc:
                            con.execute("ROLLBACK TO source_file")
                            con.execute("RELEASE source_file")
                            error = _text(str(exc) or type(exc).__name__, 1024)
                            result["errors"].append({"path": name, "error": error})
                            con.execute("INSERT INTO sources(path,kind,present,status,error,updated) VALUES(?,?,1,'error',?,?) "
                                        "ON CONFLICT(path) DO UPDATE SET present=1,status='error',error=excluded.error,updated=excluded.updated",
                                        (name, "jsonl" if name.endswith((".jsonl", ".jsonl.gz")) else "csv", error, time.time()))
                    if changed:
                        if progress:
                            progress({"done": len(found), "total": len(found), "path": "", "phase": "summarizing", "rows": 0})
                        self._rebuild(con)
                    if changed or not self._types_ready(con):
                        self._classify(con, cancel, progress)
                    _check(cancel)
                    con.execute("INSERT OR REPLACE INTO metadata VALUES('last_sync',?)", (str(time.time()),))
                    con.execute("COMMIT")
                except BaseException:
                    con.set_progress_handler(None, 0)
                    con.execute("ROLLBACK")
                    raise
                result.update(self._totals(con))
        except Cancelled:
            result.update(status="canceled", indexed=0, unchanged=0, missing=0)
        return result

    def _import(self, con, path, stamp, digest, old, cancel, progress, index, total):
        name = self._path(path)
        con.execute("INSERT INTO sources(path,kind,size,mtime,ctime,inode,device,sha,present,status,error,updated) "
                    "VALUES(?,?,?,?,?,?,?,?,1,'ready','',?) ON CONFLICT(path) DO UPDATE SET "
                    "size=excluded.size,mtime=excluded.mtime,ctime=excluded.ctime,inode=excluded.inode,device=excluded.device,"
                    "sha=excluded.sha,present=1,status='ready',error='',updated=excluded.updated",
                    (name, "jsonl" if name.endswith((".jsonl", ".jsonl.gz")) else "csv", *stamp, digest, time.time()))
        source_id = con.execute("SELECT id FROM sources WHERE path=?", (name,)).fetchone()[0]
        con.execute("CREATE TEMP TABLE IF NOT EXISTS replaced(id INTEGER PRIMARY KEY)")
        con.execute("DELETE FROM replaced")
        con.execute("INSERT OR IGNORE INTO replaced SELECT observation_id FROM refs WHERE source_id=?", (source_id,))
        had_rows = bool(old and old["rows"]) or con.execute("SELECT 1 FROM replaced LIMIT 1").fetchone() is not None
        con.execute("DELETE FROM refs WHERE source_id=?", (source_id,))
        kind = "jsonl" if name.endswith((".jsonl", ".jsonl.gz")) else "csv"
        duplicate = con.execute("SELECT id,rows,first,last FROM sources WHERE sha=? AND kind=? AND id!=? "
                                "AND status='ready' LIMIT 1", (digest, kind, source_id)).fetchone()
        if duplicate is not None:
            con.execute("INSERT INTO refs SELECT ?,line,observation_id FROM refs WHERE source_id=?", (source_id, duplicate["id"]))
            if _stamp(path) != stamp:
                raise ValueError("Source changed while being indexed; refresh after recording settles")
            con.execute("UPDATE sources SET rows=?,first=?,last=? WHERE id=?",
                        (duplicate["rows"], duplicate["first"], duplicate["last"], source_id))
            con.execute("DELETE FROM observations WHERE id IN (SELECT id FROM replaced) "
                        "AND NOT EXISTS(SELECT 1 FROM refs WHERE observation_id=observations.id)")
            # Duplicate evidence still adds a source reference, so cached source
            # counts must rebuild even when no new observation is inserted.
            return had_rows or bool(duplicate["rows"]) or con.execute(
                "SELECT 1 FROM refs WHERE source_id=? LIMIT 1", (source_id,)).fetchone() is not None
        fields = ",".join('"%s"' % field for field in _FIELDS)
        insert = "INSERT OR IGNORE INTO observations(digest,%s) VALUES(%s)" % (fields, ",".join("?" for _ in range(len(_FIELDS) + 1)))
        count, first, last = 0, None, None
        for line, record in records(path, cancel):
            values = [record[field] for field in _FIELDS]
            # Unknown timestamps cannot identify one event across different
            # recordings. Full-file copies still share their hash and line.
            identity = values + ([digest, line] if record["epoch"] is None else [])
            key = hashlib.sha256(json.dumps(identity, ensure_ascii=True, separators=(",", ":")).encode("ascii")).digest()
            cursor = con.execute(insert, (key, *values))
            row_id = cursor.lastrowid if cursor.rowcount else con.execute("SELECT id FROM observations WHERE digest=?", (key,)).fetchone()[0]
            con.execute("INSERT INTO refs(source_id,line,observation_id) VALUES(?,?,?)", (source_id, line, row_id))
            count += 1
            when, end = record["epoch"], record["end_epoch"]
            if when is not None:
                first = when if first is None else min(first, when)
            if end is not None:
                last = end if last is None else max(last, end)
            if count % 1024 == 0 and progress:
                progress({"done": index, "total": total, "path": name, "phase": "indexing", "rows": count})
        if _stamp(path) != stamp:
            raise ValueError("Source changed while being indexed; refresh after recording settles")
        con.execute("DELETE FROM observations WHERE id IN (SELECT id FROM replaced) "
                    "AND NOT EXISTS(SELECT 1 FROM refs WHERE observation_id=observations.id)")
        line_count = con.execute("SELECT COUNT(DISTINCT line) FROM refs WHERE source_id=?", (source_id,)).fetchone()[0]
        con.execute("UPDATE sources SET rows=?,first=?,last=? WHERE id=?", (line_count, first, last, source_id))
        # A source containing no supported evidence changes only its metadata.
        # Removing prior rows still requires rebuilding the archive summaries.
        return had_rows or bool(line_count)

    @staticmethod
    def _rebuild(con):
        con.execute("DELETE FROM devices")
        con.execute("""
        WITH timing AS (
          SELECT kind,address,epoch,
           MAX(COALESCE(end_epoch,epoch)) OVER(PARTITION BY kind,address ORDER BY epoch,id
             ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING) AS prior_end
          FROM observations WHERE epoch IS NOT NULL AND record_type='observation'
        ), visits AS (
          SELECT kind,address,SUM(CASE WHEN prior_end IS NULL OR epoch-prior_end>? THEN 1 ELSE 0 END) AS n
          FROM timing GROUP BY kind,address
        )
        INSERT INTO devices(kind,address,name,first,last,observations,summaries,reported_sightings,
                            sources,visits,located,random)
        SELECT o.kind,o.address,
          COALESCE((SELECT n.name FROM observations n WHERE n.kind=o.kind AND n.address=o.address AND n.name!=''
                    ORDER BY n.epoch DESC,n.id DESC LIMIT 1),''),
          MIN(o.epoch),MAX(COALESCE(o.end_epoch,o.epoch)),
          SUM(o.record_type='observation'),SUM(o.record_type='summary'),
          SUM(CASE WHEN o.record_type='summary' THEN o.reported_count ELSE 0 END),
          (SELECT COUNT(DISTINCT r.source_id) FROM refs r JOIN observations x ON x.id=r.observation_id
           WHERE x.kind=o.kind AND x.address=o.address),
          COALESCE(v.n,0),SUM(o.lat IS NOT NULL),MAX(o.random)
        FROM observations o LEFT JOIN visits v ON v.kind=o.kind AND v.address=o.address GROUP BY o.kind,o.address
        """, (VISIT_GAP,))

    @staticmethod
    def _search_ready(con):
        row = con.execute("SELECT value FROM metadata WHERE key='search_version'").fetchone() if con else None
        return row is not None and row[0] == str(SEARCH_VERSION)

    @staticmethod
    def _prepare_search(con, cancel=None, progress=None):
        """Build a bounded derived lookup inside the existing refresh transaction.

        SQLite groups existing evidence on disk; no source is reopened and no
        Python list grows with archive size. Triggers maintain counts only after
        this preparation commits. Cancellation preserves the prior index/cache.
        """
        if DeviceHistory._search_ready(con):
            return
        if progress:
            progress({"done": 0, "total": 0, "path": "", "phase": "preparing_search", "rows": 0})
        _check(cancel)
        con.execute("DELETE FROM search_aliases")
        con.execute("INSERT INTO search_aliases SELECT kind,address,name,COUNT(*) FROM observations "
                    "WHERE name!='' GROUP BY kind,address,name")
        _check(cancel)
        con.execute("INSERT OR REPLACE INTO metadata VALUES('search_version',?)", (str(SEARCH_VERSION),))

    @staticmethod
    def _types_ready(con):
        row = con.execute("SELECT value FROM metadata WHERE key='device_type_version'").fetchone() if con else None
        return row is not None and row[0] == str(devicetypes.VERSION)

    @staticmethod
    def _classify(con, cancel=None, progress=None):
        """One worker-side streaming pass over Bluetooth aliases; no source rewrites."""
        if progress:
            progress({"done": 0, "total": 0, "path": "", "phase": "classifying", "rows": 0})
        con.execute("UPDATE devices SET device_type=CASE WHEN kind='WIFI' THEN 'not_applicable' ELSE 'unknown' END,"
                    "device_type_evidence=''")
        active, evidence, count = None, devicetypes.Evidence(), 0

        def save():
            if active is not None:
                key, reason = evidence.result()
                if key != "unknown":
                    con.execute("UPDATE devices SET device_type=?,device_type_evidence=? WHERE kind=? AND address=?",
                                (key, reason, *active))

        rows = con.execute("SELECT DISTINCT kind,address,name FROM observations WHERE kind IN ('BLE','BT') "
                           "AND name!='' ORDER BY kind,address,name")
        for row in rows:
            _check(cancel)
            identity = (row["kind"], row["address"])
            if identity != active:
                save()
                active, evidence = identity, devicetypes.Evidence()
            evidence.add(row["name"])
            count += 1
            if count % 1024 == 0 and progress:
                progress({"done": 0, "total": 0, "path": "", "phase": "classifying", "rows": count})
        save()
        _check(cancel)
        con.execute("INSERT OR REPLACE INTO metadata VALUES('device_type_version',?)", (str(devicetypes.VERSION),))

    @staticmethod
    def _totals(con):
        return {"observations": con.execute("SELECT COUNT(*) FROM observations WHERE record_type='observation'").fetchone()[0],
                "devices": con.execute("SELECT COUNT(*) FROM devices").fetchone()[0]}

    def status(self, cancel=None):
        with self._connection(cancel=cancel) as con:
            if con is None:
                return {"observations": 0, "devices": 0, "sources": 0, "missing": 0, "errors": 0, "last_sync": None,
                        "classification_status": "pending", "search_status": "pending"}
            result = self._totals(con)
            result.update(dict(con.execute("SELECT COUNT(*) AS sources,COALESCE(SUM(present=0),0) AS missing,"
                                           "COALESCE(SUM(status='error'),0) AS errors FROM sources").fetchone()))
            saved = con.execute("SELECT value FROM metadata WHERE key='last_sync'").fetchone()
            result["last_sync"] = float(saved[0]) if saved else None
            result["classification_status"] = "ready" if self._types_ready(con) else "pending"
            result["search_status"] = "ready" if self._search_ready(con) else "pending"
            return result

    def sources(self, cancel=None):
        with self._connection(cancel=cancel) as con:
            if con is None:
                return []
            return [dict(row, name=Path(row["path"]).name, present=bool(row["present"])) for row in con.execute(
                "SELECT id,path,kind,present,status,rows,first,last,error FROM sources ORDER BY first DESC,path")]

    def forget(self, paths, cancel=None):
        """Discard a capture, including already-removed summary/nofix companions.

        Ordinary source disappearance retains history. Discard is different: its
        exact paths and recognized capture-family paths are explicitly forgotten.
        """
        names = {self._path(path) for path in paths}
        if not names:
            return
        _bump_revision(self.key)
        capture = re.compile(r"(quartermaster_\d{8}-\d{6}(?:-\d+)?)(?:\.|$)")
        families = set()
        for name in names:
            match = capture.match(Path(name).name)
            if match:
                families.add((str(Path(name).parent), match[1]))
        with self._writer(cancel), self._connection(create=True, cancel=cancel) as con:
            con.execute("BEGIN IMMEDIATE")
            try:
                for row in con.execute("SELECT path FROM sources"):
                    path = Path(row[0])
                    match = capture.match(path.name)
                    if match and (str(path.parent), match[1]) in families:
                        names.add(row[0])
                for name in sorted(names):
                    _check(cancel)
                    con.execute("INSERT OR REPLACE INTO forgotten VALUES(?,?)", (name, time.time()))
                    con.execute("DELETE FROM sources WHERE path=?", (name,))
                # Family tombstones also cover companions not yet indexed.
                for directory, stem in sorted(families):
                    con.execute("INSERT OR REPLACE INTO metadata VALUES(?,?)", ("discard:" + directory + os.sep + stem, "1"))
                con.execute("DELETE FROM observations WHERE NOT EXISTS(SELECT 1 FROM refs WHERE observation_id=observations.id)")
                self._rebuild(con)
                self._classify(con, cancel)
                con.execute("COMMIT")
            except BaseException:
                con.set_progress_handler(None, 0)
                con.execute("ROLLBACK")
                raise

    def _filters(self, filters, alias="o"):
        data, parts, values = filters or {}, [], []
        source = data.get("source", data.get("path"))
        if source:
            parts.append("EXISTS(SELECT 1 FROM refs r JOIN sources s ON s.id=r.source_id WHERE "
                         "r.observation_id=%s.id AND s.path=?)" % alias)
            values.append(self._path(source))
        elif data.get("source_id") is not None:
            parts.append("EXISTS(SELECT 1 FROM refs r WHERE r.observation_id=%s.id AND r.source_id=?)" % alias)
            values.append(int(data["source_id"]))
        kind = str(data.get("kind", data.get("protocol", "")) or "")
        if kind.lower() == "bluetooth":
            parts.append("%s.kind IN ('BLE','BT')" % alias)
        elif kind and kind.lower() not in ("all", "any"):
            canonical = protocol(kind)
            if not canonical:
                raise ValueError("Unknown radio protocol")
            parts.append("%s.kind=?" % alias)
            values.append(canonical)
        text = str(data.get("text", data.get("search", "")) or "").strip()[:256]
        if text:
            names, words = _name_search(text, alias)
            parts.append("(%s.address LIKE ? ESCAPE '\\' OR (%s))" % (alias, names))
            values.extend((_search_terms(text)[0], *words))
        for key, expression in (("start", "COALESCE(%s.end_epoch,%s.epoch)>=?" % (alias, alias)),
                                ("end", "COALESCE(%s.epoch,%s.end_epoch)<=?" % (alias, alias))):
            if data.get(key) is not None:
                value = _number(data[key])
                if value is None:
                    raise ValueError("Time filters require finite UTC timestamps")
                parts.append(expression)
                values.append(value)
        if data.get("start") is not None and data.get("end") is not None and float(data["start"]) > float(data["end"]):
            raise ValueError("Start time must not follow end time")
        bounds = data.get("bounds")
        center = data.get("center")
        if center is not None:
            if len(center) not in (2, 3):
                raise ValueError("Place requires latitude, longitude and radius")
            lat, lon = _number(center[0]), _number(center[1])
            radius = _number(center[2] if len(center) == 3 else data.get("radius_m"))
            if lat is None or lon is None or radius is None or not -90 <= lat <= 90 or not -180 <= lon <= 180 or radius < 0:
                raise ValueError("Invalid place or radius")
            parts.append("%s.lat BETWEEN ? AND ? AND distance_m(%s.lat,%s.lon,?,?)<=?" % (alias, alias, alias))
            latitude_delta = radius / 110000
            values.extend((max(-90, lat - latitude_delta), min(90, lat + latitude_delta), lat, lon, radius))
        if bounds is not None:
            if len(bounds) != 4 or any(_number(v) is None for v in bounds):
                raise ValueError("Bounds require south, west, north and east")
            south, west, north, east = map(float, bounds)
            if not -90 <= south <= north <= 90 or not -180 <= west <= 180 or not -180 <= east <= 180:
                raise ValueError("Invalid map bounds")
            parts.append("%s.lat BETWEEN ? AND ?" % alias)
            values.extend((south, north))
            parts.append(("(%s.lon>=? OR %s.lon<=?)" if west > east else "(%s.lon>=? AND %s.lon<=?)") % (alias, alias))
            values.extend((west, east))
        return " AND ".join(parts) or "1", values

    def devices(self, filters=None, limit=200, offset=0, cancel=None):
        limit, offset = _page(limit, offset)
        result = {"rows": [], "total": 0, "offset": offset, "limit": limit}
        data = dict(filters or {})
        types = devicetypes.filter_values(data.pop("device_type", "all"))
        kind = data.pop("kind", data.pop("protocol", ""))
        cached, cached_values = self._filters({"kind": kind}, alias="d")
        if types:
            cached += " AND d.device_type IN (%s)" % ",".join("?" for _ in types)
            cached_values.extend(types)
        source = data.pop("source", data.pop("path", None))
        source_id = data.pop("source_id", None)
        text = str(data.get("text", data.get("search", "")) or "").strip()[:256]
        context = {key: value for key, value in data.items() if key not in ("text", "search")}
        where, values = self._filters(context)
        with self._connection(cancel=cancel) as con:
            ready = self._types_ready(con)
            result["classification_status"] = "ready" if ready else "pending"
            search_ready = self._search_ready(con)
            result["search_status"] = "ready" if search_ready else "pending"
            if types and not ready:
                result["error"] = "Type hints are not ready. Update the local index to prepare them."
                return result
            if con is None:
                return result
            # Cached all-history summaries remain constant while selecting a
            # contextual subset. Counts describe all indexed history, not just it.
            tables = "devices d"
            if source or source_id is not None:
                if source:
                    saved = con.execute("SELECT id FROM sources WHERE path=?", (self._path(source),)).fetchone()
                    if saved is None:
                        return result
                    source_id = saved["id"]
                # Start with this source's indexed references instead of asking
                # every archive identity whether one of its rows came from it.
                inner, inner_values = self._filters(dict(context, kind=kind))
                tables += (" JOIN (SELECT DISTINCT o.kind,o.address FROM refs r JOIN observations o "
                           "ON o.id=r.observation_id WHERE r.source_id=? AND " + inner +
                           ") matched ON matched.kind=d.kind AND matched.address=d.address")
                clause, values = cached, [int(source_id), *inner_values, *cached_values]
            elif where == "1" and not text:
                # The initial Bluetooth list and protocol switches need only
                # the small cached device table, including its cached totals.
                clause, values = cached, cached_values
            elif set(data) <= {"text", "search"}:
                text = data.get("text", data.get("search", ""))
                address_term = _search_terms(text)[0]
                canonical = address(_search_address(str(text or "").strip()[:256]))
                address_match = "d.address=?" if canonical else "d.address LIKE ? ESCAPE '\\'"
                # Enumerating protocol keys makes an exact address a primary-key
                # lookup. Original text still matches address-looking names.
                possible_address = bool(re.fullmatch(r"[0-9a-fA-F:.\-\s]+", str(text or "").strip()))
                matched = ("SELECT d.kind,d.address FROM devices d WHERE d.kind IN ('WIFI','BLE','BT') AND " +
                           address_match + " UNION ") if possible_address else ""
                args = [canonical or address_term] if possible_address else []
                if search_ready:
                    names, words = _name_search(text, "a")
                    matched += "SELECT DISTINCT a.kind,a.address FROM search_aliases a WHERE " + names
                    args.extend(words)
                else:
                    # Keep old indexes correct while the existing sync worker
                    # prepares their cache; queries never perform hidden writes.
                    names, words = _name_search(text, "d")
                    aliases, old_words = _name_search(text, "o")
                    matched += ("SELECT d.kind,d.address FROM devices d WHERE d.name!='' AND ((" + names +
                                ") OR EXISTS(SELECT 1 FROM observations o WHERE o.kind=d.kind "
                                "AND o.address=d.address AND " + aliases + "))")
                    args.extend((*words, *old_words))
                query = ("WITH matched AS (" + matched + "), eligible AS (SELECT d.* FROM matched m "
                         "JOIN devices d ON d.kind=m.kind AND d.address=m.address WHERE " + cached +
                         "), page AS (SELECT * FROM eligible ORDER BY CASE WHEN address=? THEN 0 ELSE 1 END,"
                         "last DESC,kind,address LIMIT ? OFFSET ?) "
                         "SELECT counted.total AS _match_total,page.* FROM (SELECT COUNT(*) AS total FROM eligible) counted "
                         "LEFT JOIN page ON 1 ORDER BY CASE WHEN page.address=? THEN 0 ELSE 1 END,"
                         "page.last DESC,page.kind,page.address")
                rows = con.execute(query, (*args, *cached_values, canonical, limit, offset, canonical))
                for saved in rows:
                    row = dict(saved)
                    result["total"] = row.pop("_match_total")
                    if row["kind"] is not None:
                        result["rows"].append(devicetypes.decorate(row, ready))
                return result
            else:
                clause = cached + " AND EXISTS(SELECT 1 FROM observations o WHERE o.kind=d.kind AND o.address=d.address AND %s)" % where
                values = [*cached_values, *values]
            # Context requires actual observations there; names can be learned
            # elsewhere in the archive for the same recorded protocol/address.
            searched, search_values = self._identity_search(text, search_ready)
            clause += " AND " + searched
            values = [*values, *search_values]
            query = " FROM " + tables + " WHERE " + clause
            result["total"] = con.execute("SELECT COUNT(*)" + query, values).fetchone()[0]
            canonical = address(_search_address(data.get("text", data.get("search", ""))))
            order = "CASE WHEN d.address=? THEN 0 ELSE 1 END," if canonical else ""
            ranked = [canonical] if canonical else []
            result["rows"] = [devicetypes.decorate(row, ready) for row in con.execute("SELECT d.*" + query +
                              " ORDER BY " + order + "d.last DESC,d.kind,d.address LIMIT ? OFFSET ?",
                              (*values, *ranked, limit, offset))]
            return result

    @staticmethod
    def _identity_search(text, ready, alias="d"):
        """Archive-wide names select identities; they never supply context facts."""
        text = str(text or "").strip()[:256]
        if not text:
            return "1", []
        canonical = address(_search_address(text))
        address_match = "%s.address=?" % alias if canonical else "%s.address LIKE ? ESCAPE '\\'" % alias
        names, words = _name_search(text, alias)
        old_names, old_words = _name_search(text, "a")
        table = "search_aliases" if ready else "observations"
        predicate = ("(" + address_match + " OR (" + alias + ".name!='' AND ((" + names +
                     ") OR EXISTS(SELECT 1 FROM " + table + " a WHERE a.kind=" + alias +
                     ".kind AND a.address=" + alias + ".address AND " + old_names + "))))")
        return predicate, [canonical or _search_terms(text)[0], *words, *old_words]

    def trail(self, source, limit=1000, cancel=None):
        """A bounded sample of one log's actual timed receiver positions.

        Multiple signals at the same recorded fix form one point. Sampling
        retains the first and last fix and never constructs missing positions.
        Source hashes fence record IDs against a later index replacement.
        """
        name = self._path(source)
        limit = max(2, min(MAP_LIMIT, int(limit)))
        result = {"source": name, "source_sha": None, "points": [], "total": 0, "limit": limit,
                  "sampled": False, "status": "unavailable", "error": "This log is not indexed yet."}
        with self._connection(cancel=cancel) as con:
            saved = con.execute("SELECT id,sha,present,status,error FROM sources WHERE path=?", (name,)).fetchone() if con else None
            if saved is None:
                return result
            result.update(source_sha=saved["sha"], source_present=bool(saved["present"]),
                          source_status=saved["status"], status="ready", error="")
            grouped = ("SELECT MIN(o.id) AS id,o.epoch,o.lat,o.lon,COUNT(DISTINCT o.id) AS records "
                       "FROM refs r JOIN observations o ON o.id=r.observation_id WHERE r.source_id=? "
                       "AND o.record_type='observation' AND o.epoch IS NOT NULL AND o.lat IS NOT NULL "
                       "GROUP BY o.epoch,o.lat,o.lon")
            total = con.execute("SELECT COUNT(*) FROM (" + grouped + ")", (saved["id"],)).fetchone()[0]
            result.update(total=total, sampled=total > limit)
            if not total:
                return result
            stride = max(1, math.ceil((total - 1) / (limit - 1)))
            query = ("WITH fixes AS (" + grouped + "), ordered AS (SELECT *,ROW_NUMBER() OVER(ORDER BY epoch,id)-1 AS ordinal "
                     "FROM fixes) SELECT f.*,o.kind,o.address,o.record_type,"
                     "(SELECT MIN(r.line) FROM refs r WHERE r.source_id=? AND r.observation_id=f.id) AS line "
                     "FROM ordered f JOIN observations o ON o.id=f.id WHERE f.ordinal % ?=0 OR f.ordinal=? "
                     "ORDER BY f.ordinal LIMIT ?")
            result["points"] = [dict(row, source=name, source_sha=saved["sha"], first=row["epoch"], last=row["epoch"])
                                for row in con.execute(query, (saved["id"], saved["id"], stride, total - 1, limit))]
            return result

    def near_event(self, source, record_id, *, source_sha=None, radius_m=100, window_seconds=30,
                   kind="bluetooth", text="", device_type="all", limit=200, offset=0, cancel=None):
        """Signals recorded near one source's selected time/place, plus prior evidence.

        The device list is local to that log and event. Its ordinary device
        totals and a subsequent history() call still describe the whole archive.
        Earlier evidence ends strictly before the anchor's recorded timestamp;
        names never substitute for an address/protocol identity.
        """
        name = self._path(source)
        types = devicetypes.filter_values(device_type)
        limit, offset = _page(limit, offset)
        window = _number(window_seconds)
        identity = _number(record_id, integer=True)
        if window is None or not 0 <= window <= 86400 or identity is None or not 0 < identity < 2 ** 63:
            raise ValueError("Select a recorded trail point and a time window from 0 to 86400 seconds")
        result = {"source": name, "source_sha": None, "anchor": None, "rows": [], "total": 0,
                  "offset": offset, "limit": limit, "radius_m": radius_m, "window_seconds": window,
                  "status": "unavailable", "error": "This log or trail point is not indexed yet."}
        with self._connection(cancel=cancel) as con:
            ready = self._types_ready(con)
            result["classification_status"] = "ready" if ready else "pending"
            search_ready = self._search_ready(con)
            result["search_status"] = "ready" if search_ready else "pending"
            if types and not ready:
                result["error"] = "Type hints are not ready. Update the local index to prepare them."
                return result
            saved = con.execute("SELECT id,sha,present,status FROM sources WHERE path=?", (name,)).fetchone() if con else None
            if saved is None:
                return result
            result.update(source_sha=saved["sha"], source_present=bool(saved["present"]), source_status=saved["status"])
            if source_sha is not None and source_sha != saved["sha"]:
                result.update(status="stale", error="The indexed log changed. Refresh its trail and select the point again.")
                return result
            anchor = con.execute("SELECT o.id,o.epoch,o.lat,o.lon,MIN(r.line) AS line FROM observations o "
                                 "JOIN refs r ON r.observation_id=o.id WHERE r.source_id=? AND o.id=? "
                                 "AND o.record_type='observation' AND o.epoch IS NOT NULL AND o.lat IS NOT NULL "
                                 "GROUP BY o.id", (saved["id"], identity)).fetchone()
            if anchor is None:
                return result
            result.update(anchor=dict(anchor, source=name, source_sha=saved["sha"]), status="ready", error="")
            where, values = self._filters({"source": name, "kind": kind,
                                           "center": (anchor["lat"], anchor["lon"], radius_m)})
            # A direct epoch range lets SQLite use observations_time for the
            # time window. Unknown timestamps and summary ranges are not fixes.
            where += " AND o.epoch BETWEEN ? AND ? AND o.record_type IN ('observation','summary_point')"
            values.extend((anchor["epoch"] - window, anchor["epoch"] + window))
            context = ("SELECT o.kind,o.address,COUNT(*) AS context_records,"
                       "SUM(o.record_type='observation') AS context_observations,"
                       "SUM(o.record_type='summary_point') AS context_summary_samples,"
                       "MIN(o.epoch) AS context_first,MAX(o.epoch) AS context_last "
                       "FROM observations o WHERE " + where + " GROUP BY o.kind,o.address")
            typed = "d.device_type IN (%s)" % ",".join("?" for _ in types) if types else "1"
            searched, search_values = self._identity_search(text, search_ready)
            joined = " FROM context c JOIN devices d ON d.kind=c.kind AND d.address=c.address WHERE " + typed + " AND " + searched
            result["total"] = con.execute("WITH context AS (" + context + ") SELECT COUNT(*)" + joined,
                                          (*values, *types, *search_values)).fetchone()[0]
            canonical = address(_search_address(text))
            order = "CASE WHEN d.address=? THEN 0 ELSE 1 END," if canonical else ""
            ranked = [canonical] if canonical else []
            rows = con.execute("WITH context AS (" + context + ") SELECT d.*,c.context_records,c.context_observations,"
                               "c.context_summary_samples,c.context_first,c.context_last" + joined + " "
                               "ORDER BY " + order + "CASE d.kind WHEN 'BLE' THEN 0 WHEN 'BT' THEN 1 ELSE 2 END,"
                               "c.context_last DESC,d.address LIMIT ? OFFSET ?", (*values, *types, *search_values, *ranked, limit, offset))
            result["rows"] = [devicetypes.decorate(row, ready) for row in rows]
            for row in result["rows"]:
                _check(cancel)
                earlier = "o.kind=? AND o.address=? AND COALESCE(o.end_epoch,o.epoch)<?"
                args = (row["kind"], row["address"], anchor["epoch"])
                counts = con.execute("SELECT COUNT(*) AS earlier_records,"
                    "COALESCE(SUM(o.record_type='observation'),0) AS earlier_observations,"
                    "COALESCE(SUM(o.record_type='summary'),0) AS earlier_summaries,"
                    "COALESCE(SUM(o.record_type='summary_point'),0) AS earlier_summary_samples,"
                    "MAX(COALESCE(o.end_epoch,o.epoch)) AS earlier_last FROM observations o WHERE " + earlier, args).fetchone()
                row.update(dict(counts))
                sources = con.execute("SELECT COUNT(DISTINCT r.source_id) AS earlier_sources "
                    "FROM refs r JOIN observations o ON o.id=r.observation_id WHERE " + earlier, args).fetchone()
                row.update(dict(sources))
                previous = con.execute("SELECT o.id FROM observations o WHERE " + earlier +
                    " ORDER BY COALESCE(o.end_epoch,o.epoch) DESC,o.id DESC LIMIT 1", args).fetchone()
                row["earlier_record_id"] = previous["id"] if previous else None
                # An identical copy of the selected log contributes references,
                # not independent evidence from another drive. Exclude every
                # record also present in this source from the prior-log jump.
                other = earlier + " AND NOT EXISTS(SELECT 1 FROM refs current WHERE current.observation_id=o.id AND current.source_id=?)"
                other_args = (*args, saved["id"])
                counts = con.execute("SELECT COUNT(*) AS earlier_other_records,"
                    "COALESCE(SUM(o.record_type='observation'),0) AS earlier_other_observations,"
                    "COALESCE(SUM(o.record_type='summary'),0) AS earlier_other_summaries,"
                    "COALESCE(SUM(o.record_type='summary_point'),0) AS earlier_other_summary_samples,"
                    "MAX(COALESCE(o.end_epoch,o.epoch)) AS earlier_other_last FROM observations o WHERE " + other,
                    other_args).fetchone()
                row.update(dict(counts))
                row["earlier_other_sources"] = con.execute("SELECT COUNT(DISTINCT r.source_id) "
                    "FROM refs r JOIN observations o ON o.id=r.observation_id WHERE " + other, other_args).fetchone()[0]
                previous = con.execute("SELECT o.id FROM observations o WHERE " + other +
                    " ORDER BY COALESCE(o.end_epoch,o.epoch) DESC,o.id DESC LIMIT 1", other_args).fetchone()
                row["earlier_other_record_id"] = previous["id"] if previous else None
            return result

    def _provenance(self, con, rows, filters=None):
        preferred = self._path(filters["source"]) if filters and filters.get("source") else None
        preferred_id = filters.get("source_id") if filters else None
        result = []
        for saved in rows:
            row = dict(saved)
            count = con.execute("SELECT COUNT(DISTINCT source_id) FROM refs WHERE observation_id=?", (row["id"],)).fetchone()[0]
            references = [dict(r) for r in con.execute(
                "SELECT s.id AS source_id,s.path AS source,r.line,s.present AS source_present,s.status AS source_status "
                "FROM refs r JOIN sources s ON s.id=r.source_id WHERE r.observation_id=? "
                "ORDER BY CASE WHEN s.path=? OR s.id=? THEN 0 ELSE 1 END,s.present DESC,s.path,r.line LIMIT 32",
                (row["id"], preferred, preferred_id))]
            if references:
                row.update(references[0])
            else:
                row.update(source="", line=None, source_present=False, source_status="missing")
            row.update(source_count=count, provenance=references)
            row["details"] = json.loads(row.get("details") or "{}")
            row.pop("digest", None)
            result.append(row)
        return result

    @staticmethod
    def _visit_cte(where):
        return """
        WITH eligible AS (SELECT o.* FROM observations o WHERE %s AND o.epoch IS NOT NULL AND o.record_type='observation'),
        ordered AS (
          SELECT *,MAX(COALESCE(end_epoch,epoch)) OVER(ORDER BY epoch,id
             ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING) AS prior_end FROM eligible
        ), grouped AS (
          SELECT *,SUM(CASE WHEN prior_end IS NULL OR epoch-prior_end>%d THEN 1 ELSE 0 END)
            OVER(ORDER BY epoch,id) AS visit FROM ordered
        ), summaries AS (
          SELECT g.visit,MIN(g.epoch) AS first,MAX(COALESCE(g.end_epoch,g.epoch)) AS last,
            COUNT(DISTINCT CASE WHEN g.record_type='observation' THEN g.id END) AS observations,
            COUNT(DISTINCT CASE WHEN g.record_type='summary' THEN g.id END) AS summaries,
            MAX(g.rssi) AS rssi,COUNT(DISTINCT r.source_id) AS sources,MIN(r.source_id) AS source_id,MAX(CASE WHEN g.lat IS NOT NULL THEN g.id END) AS point_id
          FROM grouped g JOIN refs r ON r.observation_id=g.id GROUP BY g.visit
        )
        """ % (where, VISIT_GAP)

    def history(self, kind, mac, filters=None, limit=200, offset=0, cancel=None):
        kind, mac = protocol(kind), address(mac)
        if kind not in KINDS or not mac:
            raise ValueError("Select a valid Wi-Fi or Bluetooth address")
        limit, offset = _page(limit, offset)
        result = {"device": None, "rows": [], "total": 0, "offset": offset, "limit": limit,
                  "points": [], "points_total": 0, "points_limit": MAP_LIMIT,
                  "visits": [], "visits_total": 0, "visits_limit": VISIT_LIMIT,
                  "unknown_time": 0, "visit_gap_seconds": VISIT_GAP}
        where, values = self._filters(filters)
        where = "o.kind=? AND o.address=? AND " + where
        values = [kind, mac, *values]
        with self._connection(cancel=cancel) as con:
            if con is None:
                return result
            summary = con.execute("SELECT * FROM devices WHERE kind=? AND address=?", (kind, mac)).fetchone()
            if summary is None:
                return result
            device = devicetypes.decorate(summary, self._types_ready(con))
            device["names"] = [r[0] for r in con.execute("SELECT DISTINCT name FROM observations WHERE kind=? AND address=? "
                                                       "AND name!='' ORDER BY name LIMIT 100", (kind, mac))]
            device["names_total"] = con.execute("SELECT COUNT(DISTINCT name) FROM observations WHERE kind=? AND address=? AND name!=''",
                                                (kind, mac)).fetchone()[0]
            device["identity_note"] = ("Matches share the recorded address and protocol; this does not establish a physical device or owner. " +
                                       ("This Wi-Fi address is locally administered and may be randomized." if kind == "WIFI" and device["random"] else
                                        "Bluetooth addresses may be randomized; different addresses are not automatically combined." if kind != "WIFI" else
                                        "Names and signal strength are attributes, not identity keys."))
            result["device"] = device
            counts = con.execute("SELECT COUNT(*) AS n,COALESCE(SUM(o.epoch IS NULL),0) AS unknown FROM observations o WHERE " + where, values).fetchone()
            result["total"], result["unknown_time"] = counts["n"], counts["unknown"]
            rows = con.execute("SELECT o.* FROM observations o WHERE " + where +
                               " ORDER BY o.epoch DESC,o.id DESC LIMIT ? OFFSET ?", (*values, limit, offset)).fetchall()
            result["rows"] = self._provenance(con, rows, filters)
            point_where = where + " AND o.lat IS NOT NULL"
            grouped = " FROM observations o WHERE " + point_where + " GROUP BY ROUND(o.lat,5),ROUND(o.lon,5)"
            result["points_total"] = con.execute("SELECT COUNT(*) FROM (SELECT 1" + grouped + ")", values).fetchone()[0]
            cells = con.execute("SELECT MAX(o.id) AS id,COUNT(*) AS records,MIN(o.epoch) AS first,"
                                "MAX(COALESCE(o.end_epoch,o.epoch)) AS last,SUM(o.record_type='observation') AS observations" +
                                grouped + " ORDER BY last DESC,id DESC LIMIT ?", (*values, MAP_LIMIT)).fetchall()
            for cell in cells:
                point = dict(con.execute("SELECT id,kind,address,name,epoch,end_epoch,lat,lon,record_type FROM observations WHERE id=?", (cell["id"],)).fetchone())
                point.update(dict(cell))
                result["points"].append(point)
            cte = self._visit_cte(where)
            result["visits_total"] = con.execute(cte + "SELECT COUNT(*) FROM summaries", values).fetchone()[0]
            result["visits"] = [dict(row) for row in con.execute(cte +
                "SELECT s.first,s.last,s.observations,s.summaries,s.sources,s.rssi,o.lat,o.lon,p.path AS source FROM summaries s "
                "LEFT JOIN observations o ON o.id=s.point_id LEFT JOIN sources p ON p.id=s.source_id "
                "ORDER BY s.first DESC LIMIT ?", (*values, VISIT_LIMIT))]
            return result

    def glances(self, keys, cancel=None):
        """The archive totals of each (protocol, address) that is indexed, with where it was last located.

        Every key is a primary-key lookup, and its latest place an index walk, so a bookmark list stays quick on a
        large archive. {"devices": {key: row}, "last_sync": epoch seconds or None}."""
        result = {"devices": {}, "last_sync": None}
        with self._connection(cancel=cancel) as con:
            if con is None:
                return result
            saved = con.execute("SELECT value FROM metadata WHERE key='last_sync'").fetchone()
            result["last_sync"] = float(saved[0]) if saved else None
            ready = self._types_ready(con)
            for kind, mac in keys:
                _check(cancel)
                row = con.execute("SELECT * FROM devices WHERE kind=? AND address=?", (kind, mac)).fetchone()
                if row is None:
                    continue
                place = con.execute("SELECT lat,lon FROM observations WHERE kind=? AND address=? AND lat IS NOT NULL "
                                    "ORDER BY epoch DESC,id DESC LIMIT 1", (kind, mac)).fetchone() if row["located"] else None
                result["devices"][kind, mac] = dict(devicetypes.decorate(row, ready), lat=place["lat"] if place else None,
                                                    lon=place["lon"] if place else None)
        return result

    def before(self, kind, mac, when=None, cancel=None):
        """What the archive holds of one signal from before a moment (the start of the drive that runs):
        {"records", "visits", "first", "last", "lat", "lon", "last_sync"}. `visits` is 0 when only summaries are left."""
        filters = {"end": when} if when is not None else None
        found = self.history(kind, mac, filters, limit=1, cancel=cancel)
        with self._connection(cancel=cancel) as con:
            saved = con.execute("SELECT value FROM metadata WHERE key='last_sync'").fetchone() if con else None
        visits = found["visits"]
        latest = visits[0] if visits else found["rows"][0] if found["rows"] else {}
        return {"records": found["total"], "visits": found["visits_total"],
                "first": visits[-1]["first"] if visits and len(visits) == found["visits_total"] else None,
                "last": latest.get("last") or latest.get("end_epoch") or latest.get("epoch"),
                "lat": latest.get("lat"), "lon": latest.get("lon"), "last_sync": float(saved[0]) if saved else None}

    def record(self, kind, mac, record_id=None, start=None, end=None, filters=None, limit=200, cancel=None):
        """Resolve an off-page map/timeline selection without loading every row."""
        kind, mac = protocol(kind), address(mac)
        if kind not in KINDS or not mac:
            raise ValueError("Select a valid Wi-Fi or Bluetooth address")
        limit, _ = _page(limit, 0)
        result = {"row": None, "offset": 0, "index": 0, "limit": limit}
        base, args = self._filters(filters)
        base = "o.kind=? AND o.address=? AND " + base
        args = [kind, mac, *args]
        chosen, selected = base, list(args)
        if record_id is not None:
            chosen += " AND o.id=?"
            selected.append(int(record_id))
        else:
            interval, values = self._filters({"start": start, "end": end})
            chosen += " AND " + interval
            selected.extend(values)
        with self._connection(cancel=cancel) as con:
            if con is None:
                return result
            row = con.execute("SELECT o.* FROM observations o WHERE " + chosen + " ORDER BY o.epoch DESC,o.id DESC LIMIT 1", selected).fetchone()
            if row is None:
                return result
            if row["epoch"] is None:
                before = "(o.epoch IS NOT NULL OR o.id>?)"
                extra = [row["id"]]
            else:
                before = "(o.epoch>? OR (o.epoch=? AND o.id>?))"
                extra = [row["epoch"], row["epoch"], row["id"]]
            number = con.execute("SELECT COUNT(*) FROM observations o WHERE " + base + " AND " + before, [*args, *extra]).fetchone()[0]
            result.update(row=self._provenance(con, [row], filters)[0], index=number, offset=number // limit * limit)
            return result

    def verify_source(self, path, cancel=None):
        """A source hyperlink must refer to the exact indexed file snapshot."""
        name = self._path(path)
        with self._connection(cancel=cancel) as con:
            row = con.execute("SELECT sha,status,present FROM sources WHERE path=?", (name,)).fetchone() if con else None
        if row is None or not row["present"]:
            return {"ready": False, "error": "The original source is unavailable; retained history remains visible."}
        if row["status"] != "ready":
            return {"ready": False, "error": "This source has an indexing error; refresh before opening its matching record."}
        try:
            before = _stamp(Path(name))
            digest = _hash(Path(name), cancel)
            if _stamp(Path(name)) != before or digest != row["sha"]:
                return {"ready": False, "error": "The source changed since it was indexed; refresh Device History first."}
        except (OSError, ValueError, EOFError, zlib.error) as exc:
            return {"ready": False, "error": str(exc) or "The original source could not be read."}
        return {"ready": True, "error": ""}
