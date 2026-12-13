"""One byte budget for the app's map caches, including both background renderers."""

from collections import OrderedDict
from threading import RLock
import weakref

CACHE_BYTES = 256 * 1024 * 1024
IDLE_MS = 90_000


class CacheBudget:
    """Global recency order, without keeping caches or their owners alive.

    Only cache bookkeeping is locked. No calls back into renderers or widgets under this lock.
    A reader holds its own reference to a value for as long as it needs to draw it.
    """

    def __init__(self):
        self.lock = RLock()
        self.entries = OrderedDict()     # (weak cache reference, local key) -> bytes
        self.used = 0
        self.pressure = False

    def set_pressure(self, pressure):
        with self.lock:
            self.pressure = pressure
            self.trim()

    def forget(self, owner):
        with self.lock:
            for entry in [e for e in self.entries if e[0] is owner]:
                self.used -= self.entries.pop(entry)

    def trim(self):
        # Keep even an oversized newest item. Otherwise repainting would keep requesting the same tile.
        limit = CACHE_BYTES // 2 if self.pressure else CACHE_BYTES
        while self.used > limit and len(self.entries) > 1:
            (owner, key), size = self.entries.popitem(last=False)
            self.used -= size
            cache = owner()
            if cache is not None:
                del cache.images[key]
                cache.used -= size


SHARED = CacheBudget()


class TileCache:
    def __init__(self, count, max_bytes=0):
        self.count = count
        self.max_bytes = max_bytes
        self.images = OrderedDict()
        self.used = 0
        self._budget = SHARED
        self._owner = weakref.ref(self, SHARED.forget)

    def __len__(self):
        return len(self.images)

    def __getitem__(self, key):
        with self._budget.lock:
            return self.images[key]

    def items(self):
        with self._budget.lock:
            return list(self.images.items())

    def values(self):
        with self._budget.lock:
            return list(self.images.values())

    def clear(self):
        with self._budget.lock:
            for key in self.images:
                del self._budget.entries[self._owner, key]
            self._budget.used -= self.used
            self.images.clear()
            self.used = 0

    def get(self, key):
        with self._budget.lock:
            value = self.images.get(key)
            if value is not None:
                self.images.move_to_end(key)
                self._budget.entries.move_to_end((self._owner, key))
            return value

    def keep(self, key, value, size=None):
        if size is None:
            size = value.sizeInBytes()
        budget = self._budget
        with budget.lock:
            entry = (self._owner, key)
            delta = size - budget.entries.pop(entry, 0)
            budget.entries[entry] = size
            budget.used += delta
            self.used += delta
            self.images[key] = value
            self.images.move_to_end(key)
            while len(self.images) > 1 and (len(self.images) > self.count or
                                            self.max_bytes and self.used > self.max_bytes):
                oldest, _ = self.images.popitem(last=False)
                dropped = budget.entries.pop((self._owner, oldest))
                budget.used -= dropped
                self.used -= dropped
            budget.trim()
