"""What each aircraft is: its exact type (Boeing 737-800, Cessna 172), registration, owner and year, by its ICAO
address, from a free aircraft list kept on this computer.

ADS-B itself only says a rough class (light, large, heavy, helicopter). The model comes from a list of every
registered aircraft, which is too large and changes too often to ship with the app. Aircraft > "Get aircraft types"
saves one (the free tar1090 list, about 10 MB), or put your own beside it as aircraft.csv or aircraft.csv.gz: the
tar1090 format (hex;registration;type;flags;description;year;owner) or the OpenSky Network aircraft database (a CSV
with an icao24 column) both work. It is turned into a small database once, then looked up as planes are heard.
Works with no signal. No Qt here."""

import csv
import gzip
import io
import os
from pathlib import Path
import re
import sqlite3
import threading
import urllib.request

from .oui import DATA

DB = DATA / "aircraft.sqlite"
SOURCES = (DATA / "aircraft.csv.gz", DATA / "aircraft.csv")
TAR1090_URL = "https://github.com/wiedehopf/tar1090-db/raw/csv/aircraft.csv.gz"
CACHE = 4000
_HEX = re.compile(r"^[0-9a-f]{6}$")
# OpenSky column names, and the field each fills.
OPENSKY = {"icao24": "hex", "registration": "reg", "typecode": "type", "model": "model",
           "manufacturername": "maker", "owner": "owner", "operator": "operator", "built": "year",
           "operatoricao": "_icao"}


def _text(value, limit=60):
    return str(value or "").strip().strip("'\"")[:limit]


def _year(value):
    found = re.search(r"(19|20)\d\d", str(value or ""))
    return found.group(0) if found else ""


def rows(lines):
    """Records (hex, reg, type, desc, military, year, owner) from the lines of either list."""
    lines = iter(lines)
    first = next(lines, "")
    if not first:
        return
    if "icao24" in first.lower():
        reader = csv.reader([first], skipinitialspace=True)
        names = [_text(n).lower() for n in next(reader)]
        for parts in csv.reader(lines, skipinitialspace=True):
            got = {OPENSKY[n]: _text(v) for n, v in zip(names, parts) if n in OPENSKY}
            code = got.get("hex", "").lower()
            if not _HEX.match(code):
                continue
            model = got.get("model", "")
            maker = got.get("maker", "")
            if maker and model and not model.upper().startswith(maker.upper().split()[0]):
                desc = "%s %s" % (maker, model)
            else:
                desc = model or maker
            yield (code, got.get("reg", ""), got.get("type", "")[:4].upper(), desc, 0, _year(got.get("year")),
                   got.get("operator") or got.get("owner", ""))
        return

    def tar1090(line):
        parts = line.rstrip("\r\n").split(";")
        code = parts[0].strip().lower() if parts else ""
        if not _HEX.match(code):
            return None
        parts += [""] * (7 - len(parts))
        flags = parts[3].strip()
        return (code, _text(parts[1], 12), _text(parts[2], 4).upper(), _text(parts[4]),
                1 if flags[:1] == "1" else 0, _year(parts[5]), _text(parts[6]))

    for line in [first]:
        found = tar1090(line)
        if found:
            yield found
    for line in lines:
        found = tar1090(line)
        if found:
            yield found


def _lines(path):
    path = Path(path)
    with open(path, "rb") as raw:
        gz = raw.read(2) == b"\x1f\x8b"
    stream = gzip.open(path, "rb") if gz else open(path, "rb")
    with stream:
        for line in io.TextIOWrapper(stream, encoding="utf-8", errors="replace"):
            yield line


def build(source, target=DB):
    """Turn a list into the database. Returns how many aircraft it holds; raises OSError or ValueError."""
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".part")
    tmp.unlink(missing_ok=True)
    con = sqlite3.connect(str(tmp))
    try:
        con.execute("CREATE TABLE planes (hex TEXT PRIMARY KEY, reg TEXT, type TEXT, desc TEXT, military INTEGER, "
                    "year TEXT, owner TEXT) WITHOUT ROWID")
        batch, count = [], 0
        for record in rows(_lines(source)):
            batch.append(record)
            if len(batch) >= 5000:
                con.executemany("INSERT OR REPLACE INTO planes VALUES (?,?,?,?,?,?,?)", batch)
                count += len(batch)
                batch = []
        con.executemany("INSERT OR REPLACE INTO planes VALUES (?,?,?,?,?,?,?)", batch)
        count += len(batch)
        con.commit()
    finally:
        con.close()
    if count < 100:
        tmp.unlink(missing_ok=True)
        raise ValueError("The aircraft list had no aircraft in it")
    os.replace(tmp, target)
    return count


class Aircraft:
    """Looks aircraft up by address, from any thread. Empty answers until a list is there."""

    def __init__(self, db=DB, sources=SOURCES):
        self.db, self.sources = Path(db), tuple(Path(s) for s in sources)
        self._con = None
        self._cache = {}
        self._lock = threading.Lock()
        self._tried = False
        self.count = 0

    def _open(self):
        if self._con is not None or self._tried:
            return self._con
        self._tried = True
        try:
            if self.db.exists():
                self._con = sqlite3.connect("file:%s?mode=ro" % self.db, uri=True, check_same_thread=False)
                self.count = self._con.execute("SELECT COUNT(*) FROM planes").fetchone()[0]
        except (OSError, ValueError, sqlite3.Error):
            self._con = None
        return self._con

    def available(self):
        with self._lock:
            return self._open() is not None

    def find(self, code):
        """{"reg", "type", "desc", "military", "year", "owner"} for an address, or {} when it is not listed."""
        code = str(code or "").strip().lower()
        if not _HEX.match(code):
            return {}
        with self._lock:
            if code in self._cache:
                return self._cache[code]
            con = self._open()
            found = {}
            if con is not None:
                try:
                    row = con.execute("SELECT reg, type, desc, military, year, owner FROM planes WHERE hex = ?",
                                      (code,)).fetchone()
                except sqlite3.Error:
                    row = None
                if row:
                    found = dict(zip(("reg", "type", "desc", "military", "year", "owner"), row))
            if len(self._cache) >= CACHE:
                self._cache.clear()
            self._cache[code] = found
            return found

    def prepare(self):
        """Build the database from a list put beside it that is newer. Slow for a big list: call it off the window's
        thread (the app does, at start). True when it built one."""
        try:
            newest = max((s for s in self.sources if s.exists()), key=lambda s: s.stat().st_mtime, default=None)
            if newest is None or (self.db.exists() and newest.stat().st_mtime <= self.db.stat().st_mtime):
                return False
            build(newest, self.db)
        except (OSError, ValueError, sqlite3.Error):
            return False
        self.reload()
        return True

    def reload(self):
        with self._lock:
            if self._con is not None:
                self._con.close()
            self._con, self._tried, self._cache, self.count = None, False, {}, 0

    def download(self, url=TAR1090_URL, timeout=120):
        """Save the free list and build the database. Returns how many aircraft it holds. Raises OSError."""
        request = urllib.request.Request(url, headers={"User-Agent": "QuartermasterDesktop"})
        target = self.sources[0]
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".part")
        with urllib.request.urlopen(request, timeout=timeout) as reply, open(tmp, "wb") as out:
            while True:
                block = reply.read(1 << 16)
                if not block:
                    break
                out.write(block)
        try:
            count = build(tmp, self.db)
        except ValueError as exc:
            tmp.unlink(missing_ok=True)
            raise OSError(str(exc)) from exc
        os.replace(tmp, target)
        self.reload()
        return count


AIRCRAFT = Aircraft()
