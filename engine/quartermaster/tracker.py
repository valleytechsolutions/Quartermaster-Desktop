"""One record per device, with the strongest and weakest place it was heard.

The strongest sighting is the closest pass and the weakest is the farthest edge
of the device's range. The tracker also decides which sightings earn a WiGLE
row, and remembers which extremes still have to be written to the log.
"""

import bisect
import heapq
from functools import lru_cache
from itertools import islice
import math
import re
import struct
import threading
import weakref

WIFI, BLE, BT = "WIFI", "BLE", "BT"
FLOOR_RSSI = -92
EDGE_ACCURACY = 25.0
_UNKNOWN = float("inf")
RECENT_CACHE_QUERIES = 8
# Desktop displays up to 400 live rows; bound indexes to that visible budget.
RECENT_CACHE_ROWS = 400
METADATA_CACHE_ENTRIES = 256
METADATA_CACHE_TEXT = 128
_MAC = re.compile(r"(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}\Z")


@lru_cache(maxsize=METADATA_CACHE_ENTRIES)
def _metadata_value(value):
    """Share bounded, immutable radio metadata across live device records."""
    return value


def _shared_metadata(name, value):
    # Names and addresses stay outside this cache. Long/unknown capability
    # payloads retain their complete original value without entering it.
    if name == "capabilities" and type(value) is str and len(value) <= METADATA_CACHE_TEXT or \
            name == "frequency" and type(value) is int and 0 <= value <= 7125:
        return _metadata_value(value)
    return value


def distance_m(a, b):
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371000 * math.asin(math.sqrt(min(1.0, h)))


def _accuracy(value):
    if value in ("", None):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


class Ends:
    """The strongest sighting of a device, and the weakest one that may stand for the far edge of its range.

    A weak sighting counts only from FLOOR_RSSI up and with a position good to EDGE_ACCURACY meters. One whose
    accuracy is unknown counts only while the strongest sighting's accuracy is unknown as well. Between equal
    signals the smaller accuracy wins, then the earlier sighting. Points are (rssi, ., ., time, ., accuracy).
    """

    __slots__ = ("best", "edge", "blind")

    def __init__(self):
        self.best = self.edge = self.blind = None

    @staticmethod
    def _rank(point, sign):
        accuracy = _accuracy(point[5])
        return sign * point[0], _UNKNOWN if accuracy is None else accuracy, point[3]

    def _before(self, point, other, sign):
        """Whether point ranks before other. Most sightings differ in signal, which settles it at once."""
        if other is None or point[0] != other[0]:
            return other is None or sign * point[0] < sign * other[0]
        return self._rank(point, sign) < self._rank(other, sign)

    def add(self, point):
        """Take a sighting in. Returns 1 when it is the new strongest, 2 when it is the new usable weakest, 3 for
        both, 4 when it only waits as the weakest of unknown accuracy, and 0 when it changes nothing."""
        changed = 0
        if self._before(point, self.best, -1):
            self.best, changed = point, 1
        if point[0] < FLOOR_RSSI:
            return changed
        accuracy = _accuracy(point[5])
        if accuracy is None:
            if self._before(point, self.blind, 1):
                self.blind = point
                changed |= 2 if _accuracy(self.best[5]) is None else 4
        elif accuracy <= EDGE_ACCURACY and self._before(point, self.edge, 1):
            self.edge = point
            changed |= 2
        return changed

    def usable(self, point):
        """Whether a point may stand for the far edge."""
        return point is self.edge or point is self.blind and _accuracy(self.best[5]) is None

    def chosen(self):
        """The strongest sighting, then the weakest if it is another one and may be used."""
        if self.best is None:
            return []
        blind = self.blind if _accuracy(self.best[5]) is None else None
        weak = [point for point in (self.edge, blind) if point is not None]
        edge = min(weak, key=lambda point: self._rank(point, 1)) if weak else self.best
        return [self.best] if edge is self.best else [self.best, edge]

    def count(self):
        if self.best is None:
            return 0
        edge = self.edge
        blind = self.blind if _accuracy(self.best[5]) is None else None
        if edge is None or blind is not None and self._rank(blind, 1) < self._rank(edge, 1):
            edge = blind
        return 1 if edge is None or edge is self.best else 2


_PART_POINT = struct.Struct("!ddBd")


class _PackedPart:
    """Retired journal counts need rankings, not another copy of GPS positions.

    The actual observations already belong to the journal. Only signal, time,
    accuracy and endpoint identity decide how many of its rows remain selected.
    Keep those rankings packed while a visit is retired. A returning visit
    expands them once before adding observations; held old visits share this
    wrapper and still receive the same count updates and part reset.
    """

    __slots__ = ("_value",)

    def __init__(self, ends):
        self._value = ends
        self.freeze()

    def freeze(self):
        if isinstance(self._value, bytes):
            return
        ends = self._value
        points, indexes = [], []
        for point in (ends.best, ends.edge, ends.blind):
            if point is None:
                indexes.append(255)
                continue
            index = next((i for i, prior in enumerate(points) if prior is point), None)
            if index is None:
                index = len(points)
                points.append(point)
            indexes.append(index)
        packed = bytearray((ends.count(), *indexes))
        try:
            for point in points:
                signal, stamp = point[0], point[3]
                # Real receiver values are small numbers. Preserve an unusual
                # caller's exact numeric ranking rather than round a large int.
                if type(signal) not in (int, float) or type(stamp) not in (int, float) or \
                        float(signal) != signal or float(stamp) != stamp:
                    return
                accuracy = _accuracy(point[5])
                # NaN tuple comparisons can depend on object identity. Such
                # an unusual accuracy must retain its original Python object.
                if accuracy is not None and math.isnan(accuracy):
                    return
                packed.extend(_PART_POINT.pack(signal, stamp, accuracy is not None,
                                               0.0 if accuracy is None else accuracy))
        except (OverflowError, struct.error):
            return
        self._value = bytes(packed)

    def _expanded(self):
        if not isinstance(self._value, bytes):
            return self._value
        raw, ends = self._value, Ends()
        points = [(signal, None, None, stamp, None, accuracy if known else None)
                  for signal, stamp, known, accuracy in _PART_POINT.iter_unpack(raw[4:])]
        ends.best, ends.edge, ends.blind = (None if index == 255 else points[index] for index in raw[1:4])
        return ends

    def add(self, point):
        if isinstance(self._value, bytes):
            self._value = self._expanded()
        return self._value.add(point)

    def chosen(self):
        return self._expanded().chosen()

    def count(self):
        return self._value[0] if isinstance(self._value, bytes) else self._value.count()


class Device:
    __slots__ = ("kind", "mac", "name", "previous_name", "security", "capabilities", "channel", "frequency", "band", "first_seen",
                 "last_seen", "sightings", "rssi", "best", "worst", "logged_best", "logged_worst", "logged_at",
                 "logged_pos", "rows", "extra", "ignored", "order", "ends", "part", "part_index", "sent", "fresh",
                 "unlocated_best", "unlocated_worst", "unlocated_sightings", "local_at", "local_best", "local_worst", "__weakref__")

    def __init__(self, kind, mac, now, order=0):
        self.kind, self.mac, self.order = kind, mac, order
        self.name = self.security = self.capabilities = self.band = ""
        self.previous_name = ""            # display hint only; never an observed SSID or upload name
        self.channel = self.frequency = None
        self.first_seen = self.last_seen = now
        self.sightings = 0
        self.rssi = None
        self.best = self.worst = None      # (rssi, lat, lon, epoch, altitude, accuracy)
        self.logged_best = self.logged_worst = None
        self.logged_at = None
        self.logged_pos = None
        self.rows = 0
        self.extra = None
        self.ignored = False
        self.ends = self.part = None       # sighting extrema and open-journal row-selection rankings
        self.part_index = None             # its entry in Tracker._parted; reused only within the open part
        self.sent = ()                     # the points of ends that are logged
        self.fresh = False                 # ends has changed since its chosen points were last all handed out
        self.unlocated_best = self.unlocated_worst = None
        self.unlocated_sightings = 0
        self.local_at = self.local_best = self.local_worst = None


class _PartSlots(list):
    """Reset live visits at rotation without retaining a slot for every expired visit.

    Retirement keeps a weak reference while a caller may still need the record.
    Once that caller releases it, the slot can be reused in constant time. The
    callback belongs to this container, so an old part cannot free a new part's
    identically numbered slot.
    """

    def __init__(self):
        super().__init__()
        self._free = []
        self._reference = weakref.ref(self)

    def add(self, device):
        if self._free:
            index = self._free.pop()
            self[index] = device
        else:
            index = len(self)
            self.append(device)
        return index

    def retire(self, device):
        index = device.part_index

        def released(reference, owner=self._reference, index=index):
            slots = owner()
            if slots is not None and slots[index] is reference:
                slots[index] = None
                slots._free.append(index)

        self[index] = weakref.ref(device, released)


class Tracker:
    def __init__(self, relog_seconds=30.0, relog_meters=25.0, rssi_step=4, accuracy=None, extremes=False):
        self.extremes = extremes
        self.kept = 0                      # rows the open part of the log keeps, with extremes
        self._parted = _PartSlots()        # reset handles; released evicted visits leave reusable slots
        self._gone = {}
        self._fresh = {}                   # devices whose ends changed since take_extremes last looked
        self.relog_seconds = relog_seconds
        self.relog_meters = relog_meters
        self.rssi_step = rssi_step
        self.accuracy = accuracy or (lambda fix: None)
        self.devices = {}                  # kept in order of last sighting, oldest first
        self._recent_cache = {}            # display queries, invalidated by every sighting or removal
        self._recent_generation = 0
        self._recent_rows = {kind: [] for kind in (WIFI, BLE, BT)}
        self._recent_members = {}          # at most RECENT_CACHE_ROWS candidates per known kind
        self._recent_dirty = set()         # backwards timestamps or removal may require a refill
        self.made = 0
        self.lock = threading.Lock()
        self.counts = {WIFI: 0, BLE: 0, BT: 0}
        self._held = {}                    # devices of each kind in self.devices
        self.bands = {"2.4": 0, "5": 0, "6": 0}
        self.security = {}
        self.sightings = 0
        self._last_summary = {"wifi": 0, "ble": 0, "total": 0, "bands": dict(self.bands),
                              "security": {}, "sightings": 0}

    def observe(self, kind, mac, rssi, now, fix=None, *, time_span=False, defer_log=False, **fields):
        """Record one sighting and return (device, is_new, reason).

        reason says why the sighting earns a log row: "new", "stronger", "weaker" or "moved".
        It is None when the sighting adds nothing, or when there is no usable fix. With extremes, there is no
        "moved", and "weaker" means weaker than any logged sighting that may stand for the far edge.
        With time_span, retain the earliest/latest timestamps when local reports arrive out of order.
        With defer_log, the writer must acknowledge the row through record_saved only after accepting it."""
        key = (kind, mac)
        with self.lock:
            self._recent_cache.clear()
            self._recent_generation += 1
            device = self.devices.pop(key, None)
            if device is None and _MAC.fullmatch(mac):
                canonical = mac.upper()
                if canonical != mac:
                    mac = canonical
                    key = (kind, mac)
                    device = self.devices.pop(key, None)
            new = device is None
            if new:
                device = Device(kind, mac, now, self.made)
                device.part = self._gone.pop(key, None)
                if device.part is not None:
                    device.part_index = self._parted.add(device)
                self.made += 1
                self.counts[kind] = self.counts.get(kind, 0) + 1
                self._held[kind] = self._held.get(kind, 0) + 1
                band = fields.get("band")
                if kind == WIFI and band in self.bands:
                    self.bands[band] += 1
                if kind == WIFI:
                    label = fields.get("security") or "OPEN"
                    self.security[label] = self.security.get(label, 0) + 1
            else:
                # Scan results carry newly decoded strings. Keep the address
                # already owned by this device instead of retaining a second
                # equal copy every time its last-sighting position moves.
                key = (device.kind, device.mac)
            self.devices[key] = device
            if time_span:
                device.first_seen = min(device.first_seen, now)
                device.last_seen = max(device.last_seen, now)
            else:
                device.last_seen = now
            self._remember_recent(device)
            device.sightings += 1
            self.sightings += 1
            device.rssi = rssi
            for name in ("security", "capabilities", "channel", "frequency", "band", "extra"):
                value = fields.get(name)
                if value not in (None, ""):
                    if name in ("capabilities", "frequency"):
                        value = _shared_metadata(name, value)
                    setattr(device, name, value)
            if fields.get("name"):
                device.name = fields["name"]
                device.previous_name = ""
            elif not device.name:
                device.previous_name = fields.get("previous_name", "")
            if fields.get("ignored"):
                device.ignored = True
            if device.ignored or not fix or not fix.get("valid") or rssi is None:
                return device, new, None
            point = self.point(rssi, now, fix)
            reason = None
            if device.best is None:
                device.best = device.worst = point
                reason = "new"
                if self.extremes:
                    device.ends = Ends()
                    self._edge(device, point)
            else:
                if rssi > device.best[0]:
                    device.best = point
                elif rssi < device.worst[0]:
                    device.worst = point
                if self.extremes:
                    reason = self._edge(device, point)
                    if device.logged_best is None:
                        reason = "new"
                elif device.logged_best is None:
                    reason = "new"
                elif rssi - device.logged_best >= self.rssi_step:
                    reason = "stronger"
                elif device.logged_worst - rssi >= self.rssi_step:
                    reason = "weaker"
                elif (now - device.logged_at >= self.relog_seconds
                      and distance_m(device.logged_pos, point[1:3]) >= self.relog_meters):
                    reason = "moved"
            if reason and not defer_log:
                if not self.extremes:
                    # Only track rows use movement to decide when to log again.
                    device.logged_at, device.logged_pos = now, point[1:3]
                self._logged(device, point)
            return device, new, reason

    def point(self, rssi, now, fix):
        return (rssi, fix["latitude"], fix["longitude"], now, fix.get("altMSL", fix.get("altHAE")),
                self.accuracy(fix))

    def _edge(self, device, point):
        """With extremes: take a sighting into the device's ends, and say whether it moves one by rssi_step."""
        changed = device.ends.add(point)
        if not changed:
            return None
        device.fresh = True
        self._fresh[(device.kind, device.mac)] = device
        if changed & 1 and (device.logged_best is None or point[0] - device.logged_best >= self.rssi_step):
            return "stronger"
        if changed & 2 and (device.logged_worst is None or device.logged_worst - point[0] >= self.rssi_step):
            return "weaker"
        return None

    def _logged(self, device, point):
        device.logged_best = point[0] if device.logged_best is None else max(device.logged_best, point[0])
        if self.extremes:
            self._sent(device, point)
            if not device.ends.usable(point):
                return
        else:
            device.rows += 1
        device.logged_worst = point[0] if device.logged_worst is None else min(device.logged_worst, point[0])

    def _sent(self, device, point):
        part = device.part
        if part is None:
            part = device.part = Ends()
            device.part_index = self._parted.add(device)
        before = part.count()
        part.add(point)
        self.kept += part.count() - before
        ends = device.ends
        device.sent = tuple(p for p in device.sent + (point,) if p is ends.best or p is ends.edge or p is ends.blind)

    def _done(self, device):
        if self.extremes:
            return not device.fresh or all(point in device.sent for point in device.ends.chosen())
        return (device.logged_best is not None and device.logged_worst is not None and
                device.best[0] <= device.logged_best and device.worst[0] >= device.logged_worst)

    def find(self, kind, mac):
        """The device a log row names, whose address may be written in another case."""
        return self.devices.get((kind, mac)) or (
            self.devices.get((kind, mac.upper())) if _MAC.fullmatch(mac) else None)

    def log_rows(self, device):
        """Rows the device has in the log, or will have once the open part is finished."""
        part = device.part
        return device.rows + (part.count() if part is not None else 0)

    def reset_part(self):
        """The open part of the log has ended. Returns the rows it was to keep."""
        with self.lock:
            for reference in self._parted:
                device = reference() if isinstance(reference, weakref.ReferenceType) else reference
                if device is not None:
                    device.part = None
                    device.part_index = None
            kept, self._parted, self._gone, self.kept = self.kept, _PartSlots(), {}, 0
            return kept

    def add_rows(self, counts):
        """A part of the log is finished, and holds counts[(type, mac)] rows of each device."""
        with self.lock:
            for (kind, mac), rows in counts.items():
                device = self.find(kind, mac)
                if device is not None:
                    device.rows += rows

    def new_part(self, counts):
        """The open part of the log is finished, and holds counts[(type, mac)] rows of each device."""
        self.reset_part()
        self.add_rows(counts)

    def take_extremes(self, idle_before=None):
        """Strongest and weakest sightings that no log row carries yet.

        Each is returned once, as (device, point), and counts as logged from then on.
        With idle_before, only devices not heard since that time are considered."""
        out = []
        with self.lock:
            for device in list(self._fresh.values()) if self.extremes else self.devices.values():
                if device.ignored and self.extremes:
                    del self._fresh[(device.kind, device.mac)]
                if device.best is None or device.ignored:
                    continue
                if idle_before is not None and device.last_seen > idle_before:
                    continue
                if self.extremes:
                    for point in device.ends.chosen():
                        if point not in device.sent:
                            out.append((device, point))
                            self._logged(device, point)
                    device.fresh = False
                    del self._fresh[(device.kind, device.mac)]
                    continue
                if device.logged_best is None or device.best[0] > device.logged_best:
                    out.append((device, device.best))
                    self._logged(device, device.best)
                if device.logged_worst is None or device.worst[0] < device.logged_worst:
                    out.append((device, device.worst))
                    self._logged(device, device.worst)
            if self.extremes and not self._fresh:
                # Individual removals leave the peak hash table allocated,
                # even when a large batch has been completely drained.
                self._fresh.clear()
        out.sort(key=lambda item: item[1][3])
        return out

    def _invalidate_recent(self, kind):
        for row in self._recent_rows[kind]:
            self._recent_members.pop(row[1], None)
        self._recent_rows[kind] = []
        self._recent_dirty.add(kind)

    def _remember_recent(self, device):
        """Keep small live lists bounded even while unrelated observations invalidate frame caches."""
        kind = device.kind
        if kind not in self._recent_rows or kind in self._recent_dirty:
            return
        rows = self._recent_rows[kind]
        stamp = -device.last_seen
        old = self._recent_members.get(device.order)
        if old is not None:
            if old[0] == stamp:
                return
            if stamp > old[0] and self._held[kind] > len(rows):
                # Moving an indexed device backwards can expose a previously
                # excluded candidate. Refill from a snapshot on the next query.
                self._invalidate_recent(kind)
                return
            rows.remove(old)
            del self._recent_members[device.order]
        # Discovery order is unique, so tuple comparisons never reach Device.
        # Normal forward observations belong at the front without a search.
        row = (stamp, device.order, device)
        if not rows or row < rows[0]:
            rows.insert(0, row)
        elif len(rows) < RECENT_CACHE_ROWS or row < rows[-1]:
            bisect.insort(rows, row)
        else:
            return
        self._recent_members[device.order] = row
        if len(rows) > RECENT_CACHE_ROWS:
            self._recent_members.pop(rows.pop()[1], None)

    def recent(self, limit=50, kinds=None, *, wait=True):
        """The devices heard last, newest first, and those heard in the same moment in the order they were found.

        After hours of driving there are far too many devices to walk them all for every frame.
        With wait=False, None means a recording transaction currently owns the tracker."""
        found = []
        if limit <= 0:
            return found
        kinds = None if kinds is None else frozenset(kinds)
        key = (limit, kinds) if limit <= RECENT_CACHE_ROWS else None
        if not self.lock.acquire(blocking=wait):
            return None
        try:
            cached = self._recent_cache.get(key) if key is not None else None
            if cached is not None:
                return list(cached)
            generation = self._recent_generation
            selected = frozenset(self._held) if kinds is None else kinds
            indexed = key is not None and selected <= self._recent_rows.keys()
            if indexed:
                rebuild = {kind: [] for kind in selected & self._recent_dirty}
                if rebuild:
                    for device in self.devices.values():
                        if device.kind in rebuild:
                            rebuild[device.kind].append((-device.last_seen, device.order, device))
                rows = [row for kind in selected for row in self._recent_rows[kind]]
            else:
                there = len(self.devices) if kinds is None else sum(self._held.get(kind, 0) for kind in kinds)
                for device in reversed(self.devices.values()) if there else ():
                    if len(found) >= limit and device.last_seen != found[-1].last_seen:
                        break
                    if kinds is None or device.kind in kinds:
                        found.append(device)
                        if len(found) >= there:
                            break
        finally:
            self.lock.release()
        if indexed:
            rebuild = {kind: heapq.nsmallest(RECENT_CACHE_ROWS, candidates) for kind, candidates in rebuild.items()}
            rows.extend(row for candidates in rebuild.values() for row in candidates)
            found = [row[2] for row in heapq.nsmallest(limit, rows)]
        else:
            found.sort(key=lambda d: (-d.last_seen, d.order))
            found = found[:limit]
        if key is not None and self.lock.acquire(blocking=wait):
            try:
                # Sorting a large timestamp group must not delay observations.
                # A concurrent sighting makes this result unsafe to cache.
                if generation == self._recent_generation:
                    if indexed:
                        for kind, candidates in rebuild.items():
                            self._recent_rows[kind] = candidates
                            self._recent_members.update((row[1], row) for row in candidates)
                            self._recent_dirty.discard(kind)
                    if len(self._recent_cache) >= RECENT_CACHE_QUERIES:
                        self._recent_cache.pop(next(iter(self._recent_cache)))
                    self._recent_cache[key] = tuple(found)
            finally:
                self.lock.release()
        return found

    def found(self, *, wait=True):
        """Every device in discovery order; None when wait=False and a transaction owns the tracker."""
        if not self.lock.acquire(blocking=wait):
            return None
        try:
            devices = list(self.devices.values())
        finally:
            self.lock.release()
        return sorted(devices, key=lambda d: d.order)

    def pending_extremes(self, devices=None, *, idle_before=None):
        """A bounded batch's endpoints, without marking failed writes as accepted.

        Pressure retirement uses this with extreme_saved while its owner keeps
        observations and journal rotation serialized.
        """
        out = []
        with self.lock:
            if devices is None:
                devices = list(self._fresh.values()) if self.extremes else self.devices.values()
            for device in devices:
                key = (device.kind, device.mac)
                if self.devices.get(key) is not device or device.best is None or device.ignored:
                    if self.extremes and device.ignored:
                        self._fresh.pop(key, None)
                    continue
                if idle_before is not None and device.last_seen > idle_before:
                    continue
                if self.extremes:
                    points = [point for point in device.ends.chosen() if point not in device.sent]
                    out.extend((device, point) for point in points)
                    if not points:
                        device.fresh = False
                        self._fresh.pop(key, None)
                else:
                    if device.logged_best is None or device.best[0] > device.logged_best:
                        out.append((device, device.best))
                    if (device.logged_worst is None or device.worst[0] < device.logged_worst) and \
                            device.worst != device.best:
                        out.append((device, device.worst))
            if self.extremes and not self._fresh:
                self._fresh.clear()
        out.sort(key=lambda item: item[1][3])
        return out

    def extreme_saved(self, device, point):
        """A pressure-drained endpoint was accepted by its writer, so it may be retired."""
        self.record_saved(device, point)

    def record_saved(self, device, point, *, observation=False):
        """A writer accepted this sample; this does not promise a successful later fsync."""
        with self.lock:
            if self.devices.get((device.kind, device.mac)) is not device:
                return
            if self.extremes and device.ends is not None:
                # The writer may reconstruct the equal tuple from its captured
                # fix. Ends/sent retain the actual candidate identities.
                point = next((candidate for candidate in (device.ends.best, device.ends.edge, device.ends.blind)
                              if candidate == point), point)
            if not self.extremes and (observation or device.logged_at is None):
                device.logged_at, device.logged_pos = point[3], point[1:3]
            self._logged(device, point)
            if self.extremes and self._done(device):
                device.fresh = False
                self._fresh.pop((device.kind, device.mac), None)
                if not self._fresh:
                    self._fresh.clear()

    def oldest(self, count):
        """A bounded batch in last-observation order, without copying or sorting drive history.

        The caller must serialize observation, summary persistence and retirement.
        A selected device remains live until forget_selected is called.
        """
        with self.lock:
            return list(islice(self.devices.values(), max(0, count)))

    def forget(self, limit, idle_before, *, before_remove=None, batch=None):
        """On a very long drive, free memory: past `limit` devices, drop the ones unheard for longest.

        Only devices unheard since idle_before with nothing left to log go. They are returned, and one
        heard again later simply counts as new. before_remove runs with the tracker locked and must return True
        before those records are removed; it must not re-enter this tracker. batch limits one persistence handoff.
        """
        gone = []
        with self.lock:
            spare = len(self.devices) - limit
            if spare <= 0:
                return gone
            target = spare + limit // 5
            if batch is not None:
                target = min(target, max(1, batch))
            for key, device in self.devices.items():
                if len(gone) >= target or device.last_seen > idle_before:
                    break
                if device.best is None or device.ignored or self._done(device):
                    gone.append(key)
            if gone and before_remove is not None and not before_remove([self.devices[key] for key in gone]):
                return []
            return self._remove(gone)

    def forget_selected(self, devices, *, before_remove=None):
        """Retire current, fully persisted visits in one bounded transaction."""
        with self.lock:
            keys = [(d.kind, d.mac) for d in devices if self.devices.get((d.kind, d.mac)) is d
                    and (d.best is None or d.ignored or self._done(d))]
            if keys and before_remove is not None and not before_remove([self.devices[key] for key in keys]):
                return []
            return self._remove(keys)

    def _remove(self, keys):
        """Caller holds the tracker lock and has completed any persistence handoff."""
        keys, gone = keys, [self.devices.pop(key) for key in keys]
        if gone:
            self._recent_cache.clear()
            self._recent_generation += 1
        for device in gone:
            self._held[device.kind] -= 1
            if device.part_index is not None:
                # Keep rotation's reset behavior for callers still holding a
                # summary record, without retaining its full data ourselves.
                # Reappearing addresses receive a distinct Device and index.
                self._parted.retire(device)
        for kind in {device.kind for device in gone} & self._recent_rows.keys():
            rows = self._recent_rows[kind]
            kept = [row for row in rows if (kind, row[2].mac) in self.devices]
            if len(kept) != len(rows):
                for row in rows:
                    self._recent_members.pop(row[1], None)
                self._recent_rows[kind] = kept
                self._recent_members.update((row[1], row) for row in kept)
                if self._held[kind] > len(kept):
                    self._invalidate_recent(kind)
        for key, device in zip(keys, gone):
            if device.part is not None:
                if isinstance(device.part, _PackedPart):
                    device.part.freeze()
                else:
                    device.part = _PackedPart(device.part)
                self._gone[key] = device.part
            self._fresh.pop(key, None)
        if not self._fresh:
            self._fresh.clear()
        return gone

    def summary(self, *, wait=True):
        """Exact counters normally; the last complete snapshot when a nonblocking display read is busy."""
        if self.lock.acquire(blocking=wait):
            try:
                self._last_summary = {
                    "wifi": self.counts.get(WIFI, 0), "ble": self.counts.get(BLE, 0) + self.counts.get(BT, 0),
                    "total": len(self.devices), "bands": dict(self.bands), "security": dict(self.security),
                    "sightings": self.sightings}
            finally:
                self.lock.release()
        snapshot = self._last_summary
        return dict(snapshot, bands=dict(snapshot["bands"]), security=dict(snapshot["security"]))
