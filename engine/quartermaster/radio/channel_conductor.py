"""One pool of Wi-Fi channels for every radio of a wardrive.

A radio that is free asks for its next slice: a few channels, half a second or so of scanning. It gets the channels
that are most overdue, that it can tune, and that no other radio is visiting at that moment. So two radios are never
on one channel together, a radio that is plugged in or pulled out changes nothing but how soon each channel comes
round again, and no channel waits for a hand-over.

How often a channel comes round follows the square-root rule: the visits that find the most networks in a given time
are spaced by sqrt(cost of a visit / networks that turn up on the channel each second). The second number starts from
where access points usually are and is learned from this drive within a minute. Whatever it says, every channel a
radio may use is visited at least once in MAX_AGE seconds.

Nothing here touches a radio, reads a file or needs anything outside the standard library.
"""

from dataclasses import dataclass, field
import math
import threading

SLICE_SECONDS = 0.75         # the time a slice aims for, the cost of starting it included
MAX_SLICE = 24               # channels in one slice: well inside the 64 a MediaTek request takes
MAX_AGE = 45.0               # no usable channel waits longer than this, whatever it has yielded
MIN_GAP = 0.8                # seconds: a channel is not worth a visit again sooner
FILL = 0.45                  # a channel joins a slice when it is at least this overdue, next to the most overdue one
COSTS = {False: 0.065, True: 0.125}      # seconds a channel, until measured: active, passive
OVERHEAD = 0.08              # seconds to start a scan and read it, until measured
PRIOR_RATE = 3.0             # networks a second over all channels, before this drive has said anything
PRIOR_SECONDS = 20.0         # how long that guess counts for
MEMORY = 60.0                # seconds the learned rate remembers
HINT_SECONDS = 20.0
SHARED_COVER = 2.0           # a channel something else is listening on may wait this many times longer
BUSY_LIMIT = 30.0            # a slice that was never reported back is given up after this long
PSC6 = frozenset(range(5975, 7116, 80))
_WEIGHTS = {2412: 10, 2437: 11, 2462: 10, 2467: .5, 2472: 1.2, 2484: .05,
            5180: 6, 5200: 2.5, 5220: 4.5, 5240: 2.5, 5745: 6, 5765: 2.5, 5785: 4.5, 5805: 2.5, 5825: 1,
            5260: 1.2, 5500: 1.5, 5845: .1, 5865: .1, 5885: .1}


def band(freq):
    return "2.4" if freq < 3000 else "5" if freq < 5925 else "6"


def usual(freq):
    """The share of access points usually found on a channel, in rough parts per hundred."""
    found = _WEIGHTS.get(freq)
    if found is not None:
        return found
    name = band(freq)
    return 1.2 if name == "2.4" else .45 if name == "5" else 1.0 if freq in PSC6 else .06


@dataclass(frozen=True)
class Slice:
    """What one radio scans next. Hand it back to done() when the scan has ended, well or badly."""
    radio: str
    freqs: tuple
    passive: bool
    began: float
    token: int = field(compare=False, default=0)

    @property
    def band(self):
        return band(self.freqs[0])


class _Channel:
    __slots__ = ("freq", "last", "busy", "events", "exposure", "heard", "total", "visits", "hinted", "cover", "born",
                 "gap")

    def __init__(self, freq, now):
        self.freq, self.born, self.last, self.busy = freq, now, None, None
        self.events, self.exposure = 0.0, 0.0
        self.heard, self.total, self.visits = 0, 0, 0
        self.hinted = self.cover = -math.inf
        self.gap = None            # seconds between its visits, as measured


class _Cost:
    """Seconds of a scan as a start cost and a cost per channel, fitted to the recent ones."""
    __slots__ = ("n", "x", "y", "xx", "xy", "each", "start")

    def __init__(self, passive):
        self.each, self.start = COSTS[passive], OVERHEAD
        self.n = self.x = self.y = self.xx = self.xy = 0.0
        for count in (1, 8):          # the guess, as two light measurements the real ones soon outweigh
            self.add(count, self.start + self.each * count, 1.0, fit=False)

    def add(self, count, seconds, keep=0.93, fit=True):
        for key in ("n", "x", "y", "xx", "xy"):
            setattr(self, key, getattr(self, key) * keep)
        self.n += 1
        self.x += count
        self.y += seconds
        self.xx += count * count
        self.xy += count * seconds
        if not fit:
            return
        spread = self.n * self.xx - self.x * self.x
        each = (self.n * self.xy - self.x * self.y) / spread if spread > 1e-6 * self.n * self.n else self.each
        self.each = min(1.0, max(0.01, each))
        self.start = min(1.5, max(0.0, (self.y - self.each * self.x) / self.n))

    def of(self, count):
        return self.start + self.each * count


class _Radio:
    def __init__(self, name):
        self.name, self.channels, self.duty = name, {}, 1.0
        self.costs = {False: _Cost(False), True: _Cost(True)}
        self.retry = {}               # freq: (not before, failures in a row)
        self.limit = {}               # freq: the most channels in a slice with it, since a slice with it failed
        self.current = None
        self.slices = self.failures = 0
        self.rest_until = 0.0


class Conductor:
    def __init__(self, max_age=MAX_AGE, slice_seconds=SLICE_SECONDS, weight=usual):
        self.max_age, self.slice_seconds, self.weight = max_age, slice_seconds, weight
        self.lock = threading.RLock()
        self.radios, self.channels = {}, {}
        self._token = 0
        self._targets, self._dirty, self._planned = {}, True, -math.inf

    # Who is here
    def set_radio(self, name, channels, duty=1.0, now=0.0):
        """Add a radio or change what it may do. channels: {MHz: {"passive": bool}}, as its driver and the country
        allow right now. duty below 1 leaves the radio that share of the time to rest."""
        allowed = {int(freq): bool((info or {}).get("passive")) for freq, info in channels.items()}
        with self.lock:
            radio = self.radios.get(name)
            if radio is None:
                radio = self.radios[name] = _Radio(name)
            if radio.channels != allowed:
                radio.channels = allowed
                radio.retry, radio.limit = {}, {}
                self._reconcile(now)
            radio.duty = min(1.0, max(0.05, float(duty)))
            self._dirty = True

    def remove_radio(self, name, now=0.0):
        with self.lock:
            radio = self.radios.pop(name, None)
            if radio is None:
                return
            self._free(radio)
            self._reconcile(now)

    def _free(self, radio):
        if radio.current is not None:
            for freq in radio.current.freqs:
                channel = self.channels.get(freq)
                if channel is not None and channel.busy is not None and channel.busy[0] == radio.name:
                    channel.busy = None
        radio.current = None

    def _reconcile(self, now):
        wanted = {freq for radio in self.radios.values() for freq in radio.channels}
        for freq in set(self.channels) - wanted:
            del self.channels[freq]
        for freq in wanted - set(self.channels):
            self.channels[freq] = _Channel(freq, now)
            for radio in self.radios.values():      # one that lost and regained a channel may still be scanning it
                if radio.current is not None and freq in radio.current.freqs:
                    self.channels[freq].busy = (radio.name, radio.current.began)
        self._dirty = True

    # What is known of the channels
    def hint(self, freqs, now):
        """Something says there is an access point here (a 2.4 or 5 GHz beacon names its 6 GHz twin, say)."""
        with self.lock:
            for freq in freqs:
                channel = self.channels.get(freq)
                if channel is not None and (channel.last is None or now - channel.last > HINT_SECONDS / 2):
                    channel.hinted = now

    def cover(self, freqs, now, seconds=10.0):
        """Another receiver, such as a monitor adapter or a node, listens on these channels for now."""
        with self.lock:
            for freq in freqs:
                channel = self.channels.get(freq)
                if channel is not None:
                    channel.cover = max(channel.cover, now + seconds)
            self._dirty = True

    def _rate(self, channel, total):
        guess = PRIOR_RATE * self.weight(channel.freq) / total
        return (channel.events + guess * PRIOR_SECONDS) / (channel.exposure + PRIOR_SECONDS)

    def _plan(self, now):
        """How often each channel is due, for the radios there are."""
        if not self._dirty and now - self._planned < 2.0:
            return
        self._planned, self._dirty = now, False
        self._targets = {}
        if not self.channels:
            return
        total = sum(self.weight(freq) for freq in self.channels) or 1.0
        pull, load = {}, 0.0
        for freq, channel in self.channels.items():
            able = [r for r in self.radios.values() if freq in r.channels]
            cost = min((r.costs[r.channels[freq]].of(6) / 6 / r.duty for r in able), default=COSTS[True])
            rate = self._rate(channel, total)
            pull[freq] = (math.sqrt(cost / rate), cost)
            load += math.sqrt(cost * rate)
        scale = load / max(1, len(self.radios))
        for freq, (root, _) in pull.items():
            target = max(MIN_GAP, min(self.max_age * 0.7, scale * root))
            if self.channels[freq].cover > now:
                target = min(self.max_age * 0.7, target * SHARED_COVER)
            self._targets[freq] = target

    def _urgency(self, channel, now):
        target = self._targets.get(channel.freq, self.max_age)
        if channel.last is None:
            # Never heard yet: due at once, the likeliest first, and never behind a channel that is merely due again.
            score = 1.6 + (now - channel.born) / target + min(1.0, 0.5 / target)
        else:
            score = (now - channel.last) / target
            if now - channel.last > self.max_age * 0.8:
                score += 2.0
        if now - channel.hinted < HINT_SECONDS and (channel.last is None or channel.last < channel.hinted):
            score += 2.5
        return score

    # The work
    def next(self, name, now):
        """The slice a radio scans now, or None when there is nothing for it: it is resting, every channel it can
        tune is being visited by others, or those that failed wait to be tried again. Ask again in a moment."""
        with self.lock:
            radio = self.radios.get(name)
            if radio is None or not radio.channels or now < radio.rest_until:
                return None
            self._free(radio)
            self._plan(now)
            ready = []
            for freq, passive in radio.channels.items():
                channel = self.channels[freq]
                if channel.busy is not None and now - channel.busy[1] < BUSY_LIMIT:
                    continue
                if freq in radio.retry and now < radio.retry[freq][0]:
                    continue
                ready.append((self._urgency(channel, now), -freq, passive))
            if not ready:
                return None
            ready.sort(reverse=True)
            top, lead, passive = ready[0]
            kind = (passive, band(-lead))
            if band(-lead) != "6":
                kind = (passive, "")
            cost = radio.costs[passive]
            # Leave some for the others: the channels this radio shares are split between those that can tune them.
            fair = sum(1.0 / sum(1 for r in self.radios.values() if f in r.channels) for f in radio.channels)
            most = min(MAX_SLICE, max(1, math.ceil(fair)))
            freqs, most = [], min(most, radio.limit.get(-lead, most))
            for score, minus, silent in ready:
                own = (silent, "6" if band(-minus) == "6" else "")
                if own != kind or len(freqs) >= min(most, radio.limit.get(-minus, most)):
                    continue
                most = min(most, radio.limit.get(-minus, most))
                if freqs and cost.of(len(freqs) + 1) > self.slice_seconds:
                    break
                # A slice that is mostly start cost is filled up with what is due soonest.
                if freqs and score < top * FILL and cost.start < 0.35 * cost.of(len(freqs)):
                    break
                freqs.append(-minus)
            self._token += 1
            found = Slice(name, tuple(sorted(freqs)), passive, now, self._token)
            for freq in found.freqs:
                self.channels[freq].busy = (name, now)
            radio.current = found
            return found

    def done(self, piece, now, seconds=None, ok=True, heard=None, new=None, blame=True):
        """The scan of a slice has ended. heard and new: how many networks, and how many not met before, by MHz.

        A slice that failed is halved until the channel the radio refuses stands alone; that one is tried again now
        and then, and the others go on. blame=False says the channels had no part in it: the radio was busy."""
        with self.lock:
            radio = self.radios.get(piece.radio)
            if radio is None or radio.current is None or radio.current.token != piece.token:
                return False          # the radio was pulled out, or started again, since
            self._free(radio)
            seconds = max(0.0, now - piece.began if seconds is None else seconds)
            if not ok:
                radio.failures += 1
                for freq in piece.freqs if blame else ():
                    if len(piece.freqs) > 1:
                        radio.limit[freq] = (len(piece.freqs) + 1) // 2
                    else:
                        times = radio.retry.get(freq, (0, 0))[1] + 1
                        radio.retry[freq] = (now + min(60.0, 0.5 * 2 ** min(times, 7)), times)
                return True
            radio.slices += 1
            radio.costs[piece.passive].add(len(piece.freqs), seconds)
            if radio.duty < 1.0:
                radio.rest_until = now + seconds * (1 / radio.duty - 1)
            heard, new = heard or {}, new or {}
            for freq in piece.freqs:
                radio.retry.pop(freq, None)
                radio.limit.pop(freq, None)
                channel = self.channels.get(freq)
                if channel is None:
                    continue
                since = now - (channel.last if channel.last is not None else max(channel.born, now - 5.0))
                fade = math.exp(-since / MEMORY)
                # What the first visit finds was there all along: it says where networks are, not how fast they come.
                found = new.get(freq, 0) * (0.25 if channel.last is None else 1.0)
                channel.events = channel.events * fade + found
                channel.exposure = channel.exposure * fade + since
                channel.heard = heard.get(freq, 0)
                channel.total += new.get(freq, 0)
                channel.visits += 1
                if channel.last is not None:
                    channel.gap = since if channel.gap is None else 0.7 * channel.gap + 0.3 * since
                channel.last = now
            return True

    # What the screen shows
    def targets(self, now):
        with self.lock:
            self._plan(now)
            return dict(self._targets)

    def status(self, now):
        """{"bands": {"2.4": {...}}, "channels": [...], "radios": {...}}. Ages are seconds since the last visit."""
        with self.lock:
            self._plan(now)
            bands, rows = {}, []
            for freq in sorted(self.channels):
                c = self.channels[freq]
                age = None if c.last is None else max(0.0, now - c.last)
                rows.append({"freq": freq, "band": band(freq), "age": age, "every": self._targets.get(freq),
                             "heard": c.heard, "total": c.total, "visits": c.visits, "gap": c.gap,
                             "radio": c.busy[0] if c.busy else None})
            for name in ("2.4", "5", "6"):
                mine = [r for r in rows if r["band"] == name]
                if not mine:
                    continue
                gaps = sorted(r["gap"] for r in mine if r["gap"] is not None)
                ages = sorted(r["age"] for r in mine if r["age"] is not None)
                bands[name] = {"channels": len(mine), "visited": len(ages),
                               "median_age": ages[len(ages) // 2] if ages else None,
                               "worst_age": ages[-1] if ages else None,
                               "every": gaps[len(gaps) // 2] if gaps else None,
                               "networks": sum(r["total"] for r in mine),
                               "active": sorted({r["radio"] for r in mine if r["radio"]})}
            radios = {r.name: {"channels": len(r.channels), "slices": r.slices, "failures": r.failures,
                               "freqs": list(r.current.freqs) if r.current else [],
                               "waiting": sorted(f for f, (at, _) in r.retry.items() if at > now),
                               "channel_ms": {"active": round(r.costs[False].each * 1000),
                                              "passive": round(r.costs[True].each * 1000)}}
                      for r in self.radios.values()}
            return {"bands": bands, "channels": rows, "radios": radios}
