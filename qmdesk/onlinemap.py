"""The online map: OpenFreeMap's vector tiles (OpenStreetMap data in the OpenMapTiles layout, the same map data the
WDGWars map shows), drawn by our own renderer in the theme's colours and kept on disk, so every place the map has
shown stays there with no internet.

OpenFreeMap is free, asks for no key and sets no limit on map views. Its tile address carries the date of the build,
so the address is read from https://tiles.openfreemap.org/planet (TileJSON) at most once a day and remembered.
Tiles are fetched by a few threads of their own: the map never waits on the network, it shows a coarser tile until
the sharp one arrives. A tile that could not be fetched (no internet) is not asked for again for a while, and the
raster tiles seen before stand in meanwhile.
"""

import gzip
import json
import os
import threading
import time
import urllib.request
from pathlib import Path

from . import __version__
from .paths import CACHE as CACHE_ROOT

TILEJSON = "https://tiles.openfreemap.org/planet"
FALLBACK = "https://tiles.openfreemap.org/planet/20261122_124456_pt/{z}/{x}/{y}.pbf"
MAXZOOM = 14
CREDIT = "© OpenMapTiles · OpenFreeMap"
CACHE = CACHE_ROOT / "vector"
KEEP_BYTES = 600 * 1024 * 1024     # the disk cache is trimmed, oldest first, past this
STALE_DAYS = 45                    # a tile older than this is used and fetched again when there is internet
ADDRESS_S = 300                    # the map's address is asked for again after this when it was not to be had
RETRY_S = 90                       # a tile that failed is not asked for again before this
WORKERS = 4
AGENT = "QuartermasterDesktop/%s (+https://github.com/valleytechsolutions/Quartermaster-Desktop)" % __version__


def _get(url, timeout=12):
    request = urllib.request.Request(url, headers={"User-Agent": AGENT, "Accept-Encoding": "gzip"})
    with urllib.request.urlopen(request, timeout=timeout) as reply:
        data = reply.read(8 * 1024 * 1024)
    if data[:2] == b"\x1f\x8b":
        data = gzip.decompress(data)
    return data


class OnlineVector:
    """A map file that is the whole world, fetched as it is needed. Used by vector.TileRenderer like an offline file."""

    vector = True
    minzoom = 0
    maxzoom = MAXZOOM
    credit = CREDIT
    bounds = (-180.0, -85.0, 180.0, 85.0)

    def __init__(self, folder=None, fetch=None, clock=time.time):
        self.path = Path(folder or CACHE)
        self._fetch = fetch or _get
        self.clock = clock
        self.template = None
        self._template_until = 0.0         # an address that may be out of date is used only until then
        self.ready = None                  # called (no arguments) when a tile arrives
        self.enabled = True
        self.network_enabled = True
        self._lock = threading.Lock()
        self._wake = threading.Condition(self._lock)
        self._queue = []
        self._pending = set()
        self._failed = {}                  # (z, x, y) -> when it failed
        self._threads = []
        self.fetched = self.failures = 0
        self._asked_again = float("-inf")

    # Where tiles come from
    def _template(self):
        if self.template is not None and (not self._template_until or self.clock() < self._template_until):
            return self.template
        saved = self.path / "tilejson.json"
        try:
            data = json.loads(saved.read_text())
            if self.clock() - float(data.get("when", 0)) < 86400 and "{z}" in data.get("url", ""):
                self.template = data["url"]
                self._template_until = float(data["when"]) + 86400
                return self.template
        except (OSError, ValueError, AttributeError):
            data = {}
        try:
            info = json.loads(self._fetch(TILEJSON).decode("utf-8"))
            url = info["tiles"][0]
            if "{z}" not in url or not url.startswith("https://"):
                raise ValueError(url)
            self.path.mkdir(parents=True, exist_ok=True)
            saved.write_text(json.dumps({"url": url, "when": self.clock()}))
            self.template, self._template_until = url, self.clock() + 86400
        except Exception:
            # No internet: the address used last time (whatever its age), else the one this version knows.
            # It names a build of the map that is taken down after a while, so today's is asked for again soon.
            self.template = data.get("url") if isinstance(data, dict) and data.get("url") else FALLBACK
            self._template_until = self.clock() + ADDRESS_S
        return self.template

    def _outdated(self):
        """The server no longer has the build this address names: ask for the current one, not a day later. At most
        once every ADDRESS_S, as a tile may just not exist."""
        now = self.clock()
        if now - self._asked_again < ADDRESS_S:
            return
        self._asked_again = now
        self.template = None
        try:
            (self.path / "tilejson.json").unlink()
        except OSError:
            pass

    def _file(self, z, x, y):
        return self.path / str(z) / str(x) / ("%d.pbf" % y)

    # What the renderer asks
    def covers(self, z, x, y):
        return self.enabled

    def set_network_enabled(self, enabled):
        """Keep disk tiles available while preventing new requests in offline mode."""
        with self._lock:
            self.network_enabled = bool(enabled)
            if not self.network_enabled:
                for key in self._queue:
                    self._pending.discard(key)
                self._queue.clear()

    def usable(self, z, x, y):
        """False while this tile is on neither the disk nor fetchable (it failed a moment ago)."""
        if not self.enabled:
            return False
        d = max(0, z - MAXZOOM)
        key = (z - d, x >> d, y >> d)
        if self._file(*key).exists():
            return True
        if not self.network_enabled:
            return False
        failed = self._failed.get(key)
        return failed is None or self.clock() - failed > RETRY_S

    def tile(self, z, x, y):
        """The tile's bytes from the disk, or None (asked for in the background)."""
        path = self._file(z, x, y)
        try:
            data = path.read_bytes()
            age = self.clock() - path.stat().st_mtime
        except OSError:
            data, age = None, 0
        if data is None or age > STALE_DAYS * 86400:
            self.want(z, x, y)
        if data and data[:2] == b"\x1f\x8b":
            data = gzip.decompress(data)
        return data

    def want(self, z, x, y):
        key = (z, x, y)
        with self._lock:
            if not self.network_enabled or not self.enabled:
                return
            failed = self._failed.get(key)
            if key in self._pending or (failed is not None and self.clock() - failed < RETRY_S):
                return
            self._pending.add(key)
            self._queue.append(key)
            if len(self._queue) > 200:          # far behind: what is on screen now matters, not what was
                self._pending.discard(self._queue.pop(0))
            if len(self._threads) < WORKERS:
                thread = threading.Thread(target=self._run, daemon=True, name="map-fetch")
                self._threads.append(thread)
                thread.start()
            self._wake.notify()

    def _fetch_one(self, key):
        """Fetch one tile and keep it on disk: its bytes, or None (and not asked for again for a while)."""
        data = None
        with self._lock:
            if not self.network_enabled or not self.enabled:
                self._pending.discard(key)
                return None
        try:
            url = self._template().format(z=key[0], x=key[1], y=key[2])
            if not self.network_enabled:
                with self._lock:
                    self._pending.discard(key)
                return None
            data = self._fetch(url)
            path = self._file(*key)
            path.parent.mkdir(parents=True, exist_ok=True)
            part = path.with_suffix(".part%d" % threading.get_ident())
            part.write_bytes(data)
            os.replace(part, path)
        except Exception as exc:
            data = None
            if getattr(exc, "code", None) in (404, 410):
                self._outdated()
        with self._lock:
            self._pending.discard(key)
            if data is not None:
                self._failed.pop(key, None)
                self.fetched += 1
            else:
                self._failed[key] = self.clock()
                self.failures += 1
        return data

    def fetch_now(self, z, x, y, *, network=True):
        """The tile's bytes, waiting for the network if it is not on disk: for the MapLibre engine, which asks
        from threads of its own. None when it cannot be had (no internet a moment ago, or switched off)."""
        if not self.enabled:
            return None
        d = max(0, z - MAXZOOM)
        key = (z - d, x >> d, y >> d)
        path = self._file(*key)
        try:
            data = path.read_bytes()
            if network and self.network_enabled and self.clock() - path.stat().st_mtime > STALE_DAYS * 86400:
                self.want(*key)
        except OSError:
            data = None
        if data is None:
            if not network or not self.network_enabled:
                return None
            failed = self._failed.get(key)
            if failed is not None and self.clock() - failed < RETRY_S:
                return None
            data = self._fetch_one(key)
        if data and data[:2] == b"\x1f\x8b":
            data = gzip.decompress(data)
        return data

    def _run(self):
        while True:
            with self._lock:
                while not self._queue:
                    self._wake.wait()
                key = self._queue.pop()             # newest first
            if self._fetch_one(key) is not None and self.ready is not None:
                self.ready()

    def pending(self):
        with self._lock:
            return len(self._pending)

    def size(self):
        total = 0
        for root, _dirs, files in os.walk(self.path):
            for name in files:
                try:
                    total += os.stat(os.path.join(root, name)).st_size
                except OSError:
                    pass
        return total

    def trim(self, keep=KEEP_BYTES):
        """Oldest tiles go first once the cache is past keep bytes. Run now and then, off the GUI thread."""
        files = []
        for root, _dirs, names in os.walk(self.path):
            for name in names:
                if name.endswith(".pbf"):
                    full = os.path.join(root, name)
                    try:
                        st = os.stat(full)
                    except OSError:
                        continue
                    files.append((st.st_mtime, st.st_size, full))
        total = sum(size for _t, size, _p in files)
        removed = 0
        for _t, size, full in sorted(files):
            if total <= keep:
                break
            try:
                os.remove(full)
                total -= size
                removed += 1
            except OSError:
                pass
        return removed


class OnlineLibrary:
    """What vector.TileRenderer reads for the online map: the one world-wide source."""

    def __init__(self, source):
        self.source = source

    def pick(self, z, x, y):
        return self.source if self.source.usable(z, x, y) else None


_source = None
_network_enabled = True


def set_network_enabled(enabled):
    global _network_enabled
    _network_enabled = bool(enabled)
    if _source is not None:
        _source.set_network_enabled(_network_enabled)


def source():
    global _source
    if _source is None:
        _source = OnlineVector()
        _source.set_network_enabled(_network_enabled)
        threading.Thread(target=_source.trim, daemon=True, name="map-trim").start()
    return _source
