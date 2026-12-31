"""Offline maps: region files the map draws itself, with no network.

A region is cut from the free OpenStreetMap builds that Protomaps publishes as one large PMTiles file. Only the tiles
inside the area you choose are fetched, with HTTP range requests, and kept as an MBTiles file (SQLite) in the maps
folder. Any .mbtiles or .pmtiles file put in that folder works too, vector (Protomaps or OpenMapTiles schema) or
raster (PNG, JPEG, WebP).
"""

from bisect import bisect_right
import gzip
import json
import math
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import urllib.request
import weakref

from .paths import DATA

MAPS = DATA / "maps"
BUILDS = "https://build-metadata.protomaps.dev/builds.json"
BUILD_URL = "https://build.protomaps.com/%s"
USER_AGENT = "QuartermasterDesktop/0.1"
TILE_TYPES = {1: "pbf", 2: "png", 3: "jpg", 4: "webp", 5: "avif"}
LOW_ZOOM = 9            # up to this zoom, a wider area is kept, so zooming out still shows where you are
MERGE_GAP = 64 * 1024   # tiles closer than this in the build are fetched in one request
MAX_REQUEST = 8 * 1024 * 1024
_reader_guard = threading.Lock()
_reader_locks = weakref.WeakValueDictionary()
_readers = weakref.WeakSet()
_map_revision = 0


def _map_key(path):
    return os.path.normcase(str(Path(path).absolute()))


def _map_lock(path):
    key = _map_key(path)
    with _reader_guard:
        lock = _reader_locks.get(key)
        if lock is None:
            lock = _reader_locks[key] = threading.RLock()
        return lock


def _publish(part, final):
    global _map_revision
    # Windows cannot replace a SQLite file with open readers. Every MapFile
    # reading this path shares this lock, including separate renderer libraries.
    # No handle is closed during a read, and later reads reopen the final file.
    with _map_lock(final):
        key = _map_key(final)
        with _reader_guard:
            readers = [reader for reader in _readers if reader._key == key]
        for reader in readers:
            reader.close()
        os.replace(part, final)
        for reader in readers:
            try:
                reader._open()  # Bounds, zoom and schema may differ in the replacement.
            except (OSError, ValueError, sqlite3.Error):
                # Publication already succeeded. A transient reopen failure
                # must not report a failed save; the next tile retries lazily.
                reader.close()
        with _reader_guard:
            _map_revision += 1


# Tile numbers in PMTiles: a Hilbert curve per zoom level.
def _rotate(n, xy, rx, ry):
    if ry == 0:
        if rx == 1:
            xy[0] = n - 1 - xy[0]
            xy[1] = n - 1 - xy[1]
        xy[0], xy[1] = xy[1], xy[0]


def zxy_to_tileid(z, x, y):
    acc = ((1 << (2 * z)) - 1) // 3
    xy = [x, y]
    d = 0
    s = (1 << z) // 2
    while s > 0:
        rx = 1 if xy[0] & s else 0
        ry = 1 if xy[1] & s else 0
        d += s * s * ((3 * rx) ^ ry)
        _rotate(s, xy, rx, ry)
        s //= 2
    return acc + d


def tileid_to_zxy(tile_id):
    z, acc = 0, 0
    while acc + (1 << (2 * z)) <= tile_id:
        acc += 1 << (2 * z)
        z += 1
    t = tile_id - acc
    n = 1 << z
    xy = [0, 0]
    s = 1
    while s < n:
        rx = 1 & (t // 2)
        ry = 1 & (t ^ rx)
        _rotate(s, xy, rx, ry)
        xy[0] += s * rx
        xy[1] += s * ry
        t //= 4
        s *= 2
    return z, xy[0], xy[1]


def tile_range(bbox, z):
    """(x0, y0, x1, y1) of the tiles covering bbox (west, south, east, north) at zoom z."""
    n = 1 << z

    def tx(lon):
        return max(0, min(n - 1, int((lon + 180.0) / 360.0 * n)))

    def ty(lat):
        lat = max(-85.0511, min(85.0511, lat))
        s = math.sin(math.radians(lat))
        return max(0, min(n - 1, int((0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)) * n)))

    return tx(bbox[0]), ty(bbox[3]), tx(bbox[2]), ty(bbox[1])


def area_around(lat, lon, km):
    dlat = km / 111.32
    dlon = km / (111.32 * max(0.05, math.cos(math.radians(lat))))
    return (lon - dlon, lat - dlat, lon + dlon, lat + dlat)


def grow(bbox, factor):
    cx, cy = (bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2
    hw, hh = (bbox[2] - bbox[0]) / 2 * factor, (bbox[3] - bbox[1]) / 2 * factor
    return (max(-180.0, cx - hw), max(-85.0, cy - hh), min(180.0, cx + hw), min(85.0, cy + hh))


def wanted_tiles(bbox, maxzoom):
    out = []
    for z in range(maxzoom + 1):
        x0, y0, x1, y1 = tile_range(grow(bbox, 4.0) if z <= LOW_ZOOM else bbox, z)
        out += [(z, x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)]
    return out


def unzip(data, compression=2):
    if data[:2] == b"\x1f\x8b" and compression in (0, 2):
        return gzip.decompress(data)
    return data


# Reading PMTiles, from a file or over HTTP.
def _varint(buf, pos):
    out, shift = 0, 0
    while True:
        b = buf[pos]
        pos += 1
        out |= (b & 0x7F) << shift
        if b < 0x80:
            return out, pos
        shift += 7


def parse_header(b):
    if b[:7] != b"PMTiles" or b[7] != 3:
        raise ValueError("not a PMTiles version 3 file")

    def u64(at):
        return int.from_bytes(b[at:at + 8], "little")

    def i32(at):
        return int.from_bytes(b[at:at + 4], "little", signed=True) / 1e7

    return {"root_offset": u64(8), "root_length": u64(16), "metadata_offset": u64(24), "metadata_length": u64(32),
            "leaf_offset": u64(40), "leaf_length": u64(48), "data_offset": u64(56), "data_length": u64(64),
            "internal_compression": b[97], "tile_compression": b[98], "tile_type": b[99],
            "minzoom": b[100], "maxzoom": b[101], "bounds": (i32(102), i32(106), i32(110), i32(114))}


def parse_directory(buf):
    """[(tile_id, offset, length, run_length)], sorted by tile_id. run_length 0 points to a leaf directory."""
    n, pos = _varint(buf, 0)
    ids, runs, lengths, offsets = [], [], [], []
    last = 0
    for _ in range(n):
        v, pos = _varint(buf, pos)
        last += v
        ids.append(last)
    for _ in range(n):
        v, pos = _varint(buf, pos)
        runs.append(v)
    for _ in range(n):
        v, pos = _varint(buf, pos)
        lengths.append(v)
    for i in range(n):
        v, pos = _varint(buf, pos)
        offsets.append(offsets[i - 1] + lengths[i - 1] if v == 0 and i > 0 else v - 1)
    return list(zip(ids, offsets, lengths, runs))


def find(entries, tile_id):
    i = bisect_right(entries, (tile_id, float("inf"))) - 1
    if i < 0:
        return None
    entry = entries[i]
    if entry[3] == 0 or tile_id < entry[0] + entry[3]:
        return entry
    return None


class FileSource:
    def __init__(self, path):
        self.path = str(path)

    def read(self, offset, length):
        with open(self.path, "rb") as f:
            f.seek(offset)
            return f.read(length)


class HttpSource:
    def __init__(self, url, timeout=30):
        self.url = url
        self.timeout = timeout
        self.fetched = 0

    def read(self, offset, length):
        request = urllib.request.Request(self.url, headers={"Range": "bytes=%d-%d" % (offset, offset + length - 1),
                                                            "User-Agent": USER_AGENT})
        for attempt in range(4):
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as reply:
                    # Never read a whole planet archive when a server ignores
                    # Range. A short initial read at EOF is valid; tile batches
                    # are checked for their exact length before being saved.
                    data = reply.read(length + 1)
                    if reply.status not in (200, 206) or len(data) > length or reply.status == 200 and offset:
                        raise ValueError("The map server did not honor the requested byte range")
                self.fetched += len(data)
                return data
            except OSError:
                if attempt == 3:
                    raise
                time.sleep(1.5 * (attempt + 1))


def open_source(where):
    return HttpSource(where) if str(where).startswith(("http://", "https://")) else FileSource(where)


class PMTiles:
    def __init__(self, source):
        self.source = source
        head = source.read(0, 16384)
        self.header = parse_header(head)
        h = self.header
        if h["root_offset"] + h["root_length"] <= len(head):
            root = head[h["root_offset"]:h["root_offset"] + h["root_length"]]
        else:
            root = source.read(h["root_offset"], h["root_length"])
        self.root = parse_directory(unzip(root, h["internal_compression"]))
        self._leaves = {}
        self._lock = threading.Lock()

    def metadata(self):
        h = self.header
        if not h["metadata_length"]:
            return {}
        try:
            raw = unzip(self.source.read(h["metadata_offset"], h["metadata_length"]), h["internal_compression"])
            return json.loads(raw.decode("utf-8"))
        except (ValueError, OSError):
            return {}

    def _leaf(self, offset, length):
        key = (offset, length)
        with self._lock:
            entries = self._leaves.get(key)
        if entries is None:
            h = self.header
            raw = self.source.read(h["leaf_offset"] + offset, length)
            entries = parse_directory(unzip(raw, h["internal_compression"]))
            with self._lock:
                if len(self._leaves) > 64:
                    self._leaves.clear()
                self._leaves[key] = entries
        return entries

    def locate(self, tile_id):
        """(offset in the tile data, length) or None."""
        entries = self.root
        for _ in range(4):
            entry = find(entries, tile_id)
            if entry is None:
                return None
            if entry[3] > 0:
                return entry[1], entry[2]
            entries = self._leaf(entry[1], entry[2])
        return None

    def tile(self, z, x, y):
        where = self.locate(zxy_to_tileid(z, x, y))
        if where is None:
            return None
        return self.source.read(self.header["data_offset"] + where[0], where[1])


# A region cut from a build.
def latest_build(timeout=20):
    request = urllib.request.Request(BUILDS, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as reply:
        builds = json.loads(reply.read().decode("utf-8"))
    keys = sorted(b["key"] for b in builds if str(b.get("key", "")).endswith(".pmtiles"))
    if not keys:
        raise OSError("no map build is listed")
    return BUILD_URL % keys[-1]


def build_url():
    return os.environ.get("QMDESK_PMTILES") or latest_build()


class Download:
    """Cuts one region out of a PMTiles build into an MBTiles file. Runs in its own thread; read .state to follow."""

    def __init__(self, name, bbox, maxzoom=15, folder=None, source=None):
        self.name = name
        self.bbox = bbox
        self.maxzoom = maxzoom
        self.folder = Path(folder or MAPS)
        self.source = source
        self.cancel = threading.Event()
        self.state = {"stage": "Starting", "done": 0, "total": 0, "bytes": 0, "error": None, "finished": False,
                      "path": None}
        self._thread = None

    def start(self):
        self._thread = threading.Thread(target=self._run, daemon=True, name="map-download")
        self._thread.start()
        return self

    def wait(self, timeout=None):
        if self._thread is not None:
            self._thread.join(timeout)

    def _run(self):
        try:
            self.state["path"] = str(self.extract())
        except Exception as exc:  # shown to the user as it is
            self.state["error"] = "Cancelled" if self.cancel.is_set() else str(exc) or exc.__class__.__name__
        finally:
            self.state["finished"] = True

    def extract(self):
        st = self.state
        st["stage"] = "Finding the latest map build"
        where = self.source or build_url()
        src = open_source(where)
        archive = PMTiles(src)
        h = archive.header
        maxzoom = min(self.maxzoom, h["maxzoom"])
        st["stage"] = "Reading the map index"
        wanted = wanted_tiles(self.bbox, maxzoom)
        found = {}
        for z, x, y in wanted:
            if self.cancel.is_set():
                raise OSError("Cancelled")
            hit = archive.locate(zxy_to_tileid(z, x, y))
            if hit is not None:
                found[(z, x, y)] = hit
        # One request for tiles that sit close together in the build.
        spans = sorted(set(found.values()))
        batches, cur = [], []
        for off, length in spans:
            if cur and (off - (cur[-1][0] + cur[-1][1]) > MERGE_GAP or off + length - cur[0][0] > MAX_REQUEST):
                batches.append(cur)
                cur = []
            cur.append((off, length))
        if cur:
            batches.append(cur)
        st["total"] = len(found)
        if not found:
            raise ValueError("This map build has no tiles in the selected area")
        st["stage"] = "Downloading"
        self.folder.mkdir(parents=True, exist_ok=True)
        final = self.folder / (safe_file(self.name) + ".mbtiles")
        descriptor, temporary = tempfile.mkstemp(prefix="." + final.stem + "-", suffix=".mbtiles.part", dir=self.folder)
        os.close(descriptor)
        part = Path(temporary)
        db = None
        published = False
        try:
            db = sqlite3.connect(str(part))
            db.executescript("CREATE TABLE metadata (name TEXT, value TEXT);"
                             "CREATE TABLE tiles (zoom_level INTEGER, tile_column INTEGER, tile_row INTEGER,"
                             " tile_data BLOB);")
            by_span = {}
            for key, span in found.items():
                by_span.setdefault(span, []).append(key)
            for batch in batches:
                if self.cancel.is_set():
                    raise OSError("Cancelled")
                start = batch[0][0]
                end = batch[-1][0] + batch[-1][1]
                blob = src.read(h["data_offset"] + start, end - start)
                if len(blob) != end - start:
                    raise OSError("Incomplete map tile download; the saved region was not replaced")
                rows = []
                for off, length in batch:
                    data = blob[off - start:off - start + length]
                    for z, x, y in by_span[(off, length)]:
                        rows.append((z, x, (1 << z) - 1 - y, data))
                db.executemany("INSERT INTO tiles VALUES (?, ?, ?, ?)", rows)
                st["done"] += len(rows)
                st["bytes"] += end - start
            meta = archive.metadata()
            fmt = TILE_TYPES.get(h["tile_type"], "pbf")
            info = {"name": self.name, "format": fmt, "minzoom": "0", "maxzoom": str(maxzoom),
                    "bounds": "%.5f,%.5f,%.5f,%.5f" % self.bbox, "type": "baselayer",
                    "attribution": meta.get("attribution") or "© OpenStreetMap contributors",
                    "description": "Cut by Quartermaster Desktop from %s" % where.rsplit("/", 1)[-1],
                    "created": time.strftime("%Y-%m-%d"), "compression": str(h["tile_compression"])}
            if "vector_layers" in meta:
                info["json"] = json.dumps({"vector_layers": meta["vector_layers"]})
            db.executemany("INSERT INTO metadata VALUES (?, ?)", list(info.items()))
            db.execute("CREATE UNIQUE INDEX tile_index ON tiles (zoom_level, tile_column, tile_row)")
            if self.cancel.is_set():
                raise OSError("Cancelled")
            db.commit()
            db.close()
            db = None
            if self.cancel.is_set():
                raise OSError("Cancelled")
            _publish(part, final)
            published = True
        finally:
            if db is not None:
                db.close()
            if not published:
                part.unlink(missing_ok=True)
        st["stage"] = "Done"
        return final


def safe_file(name):
    clean = "".join(c for c in name if c.isalnum() or c in " _-.").strip()[:60]
    return clean or time.strftime("Region %Y-%m-%d %H%M")


# The maps folder, as the map reads it.
class MapFile:
    def __init__(self, path):
        self.path = Path(path)
        self._key = _map_key(path)
        self.lock = _map_lock(path)
        self.db = None
        self.absent = set()         # tiles inside its bounds that it does not have: another file or source is asked
        with self.lock:
            try:
                self._open()
            except BaseException:
                self.close()
                raise
            with _reader_guard:
                _readers.add(self)

    def _open(self):
        if self.path.suffix == ".pmtiles":
            self.archive = PMTiles(FileSource(self.path))
            h = self.archive.header
            self.format = TILE_TYPES.get(h["tile_type"], "pbf")
            self.minzoom, self.maxzoom = h["minzoom"], h["maxzoom"]
            self.bounds = h["bounds"]
            self.attribution = self.archive.metadata().get("attribution", "")
            self.db = None
        else:
            self.archive = None
            self.db = sqlite3.connect("file:%s?mode=ro" % self.path, uri=True, check_same_thread=False)
            meta = dict(self.db.execute("SELECT name, value FROM metadata").fetchall())
            self.format = meta.get("format", "png")
            zooms = self.db.execute("SELECT MIN(zoom_level), MAX(zoom_level) FROM tiles").fetchone()
            self.minzoom = int(meta.get("minzoom", zooms[0] or 0))
            self.maxzoom = int(meta.get("maxzoom", zooms[1] or 14))
            try:
                self.bounds = tuple(float(v) for v in meta.get("bounds", "").split(","))
                assert len(self.bounds) == 4
            except (ValueError, AssertionError):
                self.bounds = (-180.0, -85.0, 180.0, 85.0)
            self.attribution = meta.get("attribution", "")
        self.vector = self.format in ("pbf", "mvt")

    @property
    def size(self):
        try:
            return self.path.stat().st_size
        except OSError:
            return 0

    def covers(self, z, x, y):
        if z < self.minzoom:
            return False
        if z > self.maxzoom:
            d = z - self.maxzoom
            z, x, y = self.maxzoom, x >> d, y >> d
        if (z, x, y) in self.absent:
            return False
        n = 1 << z
        west, east = x / n * 360 - 180, (x + 1) / n * 360 - 180
        north = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / n))))
        south = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (y + 1) / n))))
        b = self.bounds
        if z <= LOW_ZOOM:
            b = grow(b, 4.0)
        return west < b[2] and east > b[0] and south < b[3] and north > b[1]

    def tile(self, z, x, y):
        with self.lock:
            if self.archive is not None:
                data = self.archive.tile(z, x, y)
            else:
                if self.db is None:
                    self._open()
                row = self.db.execute("SELECT tile_data FROM tiles WHERE zoom_level=? AND tile_column=? AND "
                                      "tile_row=?", (z, x, (1 << z) - 1 - y)).fetchone()
                data = row[0] if row else None
            vector = self.vector
            if data is None:
                if len(self.absent) > 50000:
                    self.absent.clear()
                self.absent.add((z, x, y))
        return unzip(data) if data is not None and vector else data

    def close(self):
        with self.lock:
            if self.db is not None:
                self.db.close()
                self.db = None


class Library:
    """Every map file in the folder. Reloads when files come or go."""

    def __init__(self, folder=None):
        self.folder = Path(folder or MAPS)
        self.files = []
        self._seen = None
        self._checked = 0.0
        self.errors = {}

    @property
    def revision(self):
        return _map_revision

    def scan(self, force=False):
        now = time.monotonic()
        if not force and now - self._checked < 3:
            return self.files
        self._checked = now
        try:
            paths = sorted(p for p in self.folder.iterdir() if p.suffix in (".mbtiles", ".pmtiles"))
            seen = [(p, p.stat().st_mtime) for p in paths]
        except OSError:
            seen = []
        if seen != self._seen:
            self._seen = seen
            for f in self.files:
                f.close()
            files, self.errors = [], {}
            for path, _ in seen:
                try:
                    files.append(MapFile(path))
                except (OSError, ValueError, sqlite3.Error, KeyError) as exc:
                    self.errors[path.name] = str(exc)
            files.sort(key=lambda f: -f.maxzoom)
            self.files = files
        return self.files

    def pick(self, z, x, y):
        """The file to draw this tile from, or None."""
        for f in self.scan():
            if f.covers(z, x, y):
                return f
        return None
