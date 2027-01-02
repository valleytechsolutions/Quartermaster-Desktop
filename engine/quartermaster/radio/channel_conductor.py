"""One pool of Wi-Fi channels for every radio of a wardrive.

A radio that is free asks for its next slice: some channels to scan in one go. It gets the channels where a second is
worth most right now, that it can tune, and that no other radio is visiting at that moment. So two radios are never on
one channel together, a radio that is plugged in or pulled out changes nothing but how soon each channel comes round
again, and no channel waits for a hand-over.

What a visit is worth grows with the networks that turn up on the channel and with the time since the last visit, until
those have driven out of earshot again. The first number starts from where access points usually are and is learned from
this drive within a minute. The second follows the speed. Whatever they say, no channel a radio may use waits longer
than about MAX_AGE seconds.

How many channels go into one slice is measured, not fixed. Some radios start a scan at once, others think for half a
second first. A short slice suits the one and wastes most of the time of the other.

Nothing here touches a radio, reads a file or needs anything outside the standard library.
"""

from dataclasses import dataclass, field
import math
import threading

SLICE_SECONDS = 4.0          # no slice takes longer, however long the radio needs to start one
MAX_SLICE = 48               # channels in one slice: inside the 64 a MediaTek request takes
MAX_AGE = 75.0               # no usable channel waits longer than this, whatever it has yielded
COSTS = {False: 0.065, True: 0.125}      # seconds a channel, until measured: active, passive
OVERHEAD = 0.15              # seconds to start a scan and read it, until measured
PULL = 0.05                  # how firmly a new measurement of the two is tied to the last one
PRIOR_RATE = 3.0             # networks a second over all channels, before this drive has said anything
PRIOR_SECONDS = 20.0         # how long that guess counts for
MEMORY = 60.0                # seconds the learned rate remembers
STAY, STAY_LEAST, STAY_MOST = 12.0, 3.0, 90.0    # seconds an access point is in earshot, until the speed is known
REACH = {"2.4": 1.0, "5": 0.7, "6": 0.5}         # and how the bands compare
HINT_SECONDS = 10.0          # how long the word of a neighbour counts
NAMED = 0.5                  # and the chance to hear an access point that one named
SOON = 15.0                  # a channel nobody has heard yet waits this long at most for the busier ones
COVERED = 4.0                # a channel something else is listening on is worth this many times less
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
    __slots__ = ("freq", "last", "busy", "events", "exposure", "heard", "total", "visits", "hinted", "named", "cover",
                 "born", "every")

    def __init__(self, freq, now):
        self.freq, self.born, self.last, self.busy = freq, now, None, None
        self.events, self.exposure = 0.0, 0.0
        self.heard, self.total, self.visits = 0, 0, 0
        self.hinted = self.cover = -math.inf
        self.named = 0
        self.every = None          # seconds between its visits, as measured


class _Cost:
    """Seconds of a scan: a start cost and a cost for each active and each passive channel, fitted to the recent ones."""
    __slots__ = ("sums", "start", "active", "passive")

    def __init__(self):
        self.start, self.active, self.passive = OVERHEAD, COSTS[False], COSTS[True]
        self.sums = [[0.0] * 4 for _ in range(3)]
        for active, passive in ((1, 0), (8, 0), (0, 1), (0, 8)):      # the guess, which real scans soon outweigh
            self._keep(active, passive, self.of(active, passive), 0.3)

    def _keep(self, active, passive, seconds, weight=1.0):
        row = (1.0, active, passive, seconds)
        for i in range(3):
            for j in range(4):
                self.sums[i][j] += weight * row[i] * row[j]

    def add(self, active, passive, seconds, keep=0.95):
        seconds = min(seconds, 3 * self.of(active, passive))      # one scan that hung says little of the next
        self.sums = [[value * keep for value in row] for row in self.sums]
        self._keep(active, passive, seconds)
        # Least squares, held lightly to the last answer: a radio that always scans alike says nothing of the parts.
        last = (self.start, self.active, self.passive)
        rows = [[value + (PULL if i == j else 0.0) for j, value in enumerate(row[:3])] + [row[3] + PULL * last[i]]
                for i, row in enumerate(self.sums)]
        for i in range(3):
            lead = rows[i][i]
            rows[i] = [value / lead for value in rows[i]]
            for k in range(3):
                if k != i:
                    rows[k] = [value - rows[k][i] * own for value, own in zip(rows[k], rows[i])]
        self.start = min(3.0, max(0.0, rows[0][3]))
        self.active, self.passive = (min(1.0, max(0.01, row[3])) for row in rows[1:])

    def each(self, passive):
        return self.passive if passive else self.active

    def of(self, active, passive=0):
        return self.start + self.active * active + self.passive * passive


class _Radio:
    def __init__(self, name):
        self.name, self.channels, self.duty = name, {}, 1.0
        self.cost = _Cost()
        self.retry = {}               # freq: (not before, failures in a row)
        self.limit = {}               # freq: the most channels in a slice with it, since a slice with it failed
        self.current, self.last = None, ()
        self.slices = self.failures = 0
        self.rest_until = 0.0


class Conductor:
    def __init__(self, max_age=MAX_AGE, slice_seconds=SLICE_SECONDS, weight=usual):
        self.max_age, self.slice_seconds, self.weight = max_age, slice_seconds, weight
        self.lock = threading.RLock()
        self.radios, self.channels = {}, {}
        self._token = 0
        self.stay = STAY
        self._weights = 1.0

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
        self._weights = sum(self.weight(freq) for freq in self.channels) or 1.0

    # What is known of the channels
    def hint(self, freqs, now):
        """{MHz: how many access points} that nobody has heard yet but something says are there: a 2.4 or 5 GHz beacon
        names its 6 GHz twin, say."""
        with self.lock:
            for freq, count in freqs.items():
                channel = self.channels.get(freq)
                if channel is not None and (channel.last is None or now - channel.last > HINT_SECONDS / 2):
                    channel.hinted, channel.named = now, count

    def cover(self, freqs, now, seconds=10.0):
        """Another receiver, such as a monitor adapter or a node, listens on these channels for now."""
        with self.lock:
            for freq in freqs:
                channel = self.channels.get(freq)
                if channel is not None:
                    channel.cover = max(channel.cover, now + seconds)

    def pace(self, seconds):
        """How long an access point stays in earshot: short on a fast road, long on foot."""
        with self.lock:
            self.stay = min(STAY_MOST, max(STAY_LEAST, float(seconds)))

    def _stays(self, freq):
        return self.stay * REACH[band(freq)]

    def _rate(self, channel):
        guess = PRIOR_RATE * self.weight(channel.freq) / self._weights
        return (channel.events + guess * PRIOR_SECONDS) / (channel.exposure + PRIOR_SECONDS)

    def _worth(self, channel, each, now):
        """(comes first, what a second on this channel is worth now), in new networks.

        What waits there grows with the time since the last visit and levels off, as networks drive out of earshot.
        The worth is what a visit now gains over keeping to the same rhythm: the index rule for work that never ends."""
        rate, stay = self._rate(channel), self._stays(channel.freq)
        if channel.cover > now:
            rate /= COVERED
        if channel.last is None:
            late, waits = now - channel.born > SOON, rate * stay
        else:
            age = max(0.0, now - channel.last)
            late, waits = age > self.max_age * 0.8, rate * (stay - (stay + age) * math.exp(-age / stay))
        if now - channel.hinted < HINT_SECONDS and (channel.last is None or channel.last < channel.hinted):
            waits += channel.named * NAMED
        return late, waits / each

    # The work
    def next(self, name, now):
        """The slice a radio scans now, or None when there is nothing for it: it is resting, every channel it can
        tune is being visited by others, or those that failed wait to be tried again. Ask again in a moment."""
        with self.lock:
            radio = self.radios.get(name)
            if radio is None or not radio.channels or now < radio.rest_until:
                return None
            self._free(radio)
            groups = {False: [], True: []}        # 6 GHz needs a scan of its own on many kernels and adapters
            for freq, passive in radio.channels.items():
                channel = self.channels[freq]
                if channel.busy is not None and now - channel.busy[1] < BUSY_LIMIT:
                    continue
                if freq in radio.retry and now < radio.retry[freq][0]:
                    continue
                first, worth = self._worth(channel, radio.cost.each(passive), now)
                groups[band(freq) == "6"].append((first, worth, -freq, passive))
            best = max((row[1] for rows in groups.values() for row in rows), default=None)
            if best is None:
                return None
            # Leave some for the others: the channels this radio shares are split between those that can tune them.
            fair = sum(1.0 / sum(1 for r in self.radios.values() if f in r.channels) for f in radio.channels)
            most = min(MAX_SLICE, max(1, math.ceil(fair)))
            _, freqs, passive = max((self._fill(radio, rows, best, most) for rows in groups.values() if rows),
                                    key=lambda found: found[0])
            self._token += 1
            found = Slice(name, tuple(sorted(freqs)), passive, now, self._token)
            for freq in found.freqs:
                self.channels[freq].busy = (name, now)
            radio.current, radio.last = found, found.freqs
            return found

    def _fill(self, radio, rows, best, most):
        """(worth of a second, channels, all passive) of the best slice from these channels.

        The next best channel joins as long as its own second is worth more than an average second of the slice so
        far, the start included. So a radio that starts a scan at once takes a few channels, and one that needs long
        to start takes many."""
        rows.sort(reverse=True)
        cost, gain, seconds, freqs, silent = radio.cost, 0.0, radio.cost.start, [], True
        for first, worth, minus, passive in rows:
            most = min(most, radio.limit.get(-minus, most))
            each = cost.each(passive)
            worth = max(worth, best) if first else worth
            if freqs and (len(freqs) >= most or seconds + each > self.slice_seconds or worth < gain / seconds):
                break
            freqs.append(-minus)
            gain, seconds, silent = gain + worth * each, seconds + each, silent and passive
        return gain / max(seconds, 1e-6), freqs, silent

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
            quiet = sum(radio.channels.get(freq, True) for freq in piece.freqs)
            radio.cost.add(len(piece.freqs) - quiet, quiet, seconds)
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
                if channel.last is not None:
                    channel.every = since if channel.every is None else channel.every + 0.3 * (since - channel.every)
                # What the first visit finds was there all along: it says where networks are, not how fast they come.
                found = new.get(freq, 0) * (0.25 if channel.last is None else 1.0)
                channel.events = channel.events * fade + found
                stay = self._stays(freq)
                channel.exposure = channel.exposure * fade + stay * (1 - math.exp(-since / stay))
                channel.heard = heard.get(freq, 0)
                channel.total += new.get(freq, 0)
                channel.visits += 1
                channel.last = now
            return True

    # What the screen shows
    @staticmethod
    def _parts(freqs):
        """A slice by band: a radio is on one of them at a time."""
        found = {}
        for freq in freqs:
            found.setdefault(band(freq), []).append(freq)
        return list(found.values())

    def _where(self, radio, now):
        """The channels of the band a radio works on now, as far as its usual pace tells. Radios go up in frequency."""
        if radio.current is None:
            return []
        parts = self._parts(radio.current.freqs)
        left = now - radio.current.began - radio.cost.start
        for part in parts[:-1]:
            left -= sum(radio.cost.each(radio.channels.get(freq, True)) for freq in part)
            if left < 0:
                return part
        return parts[-1]

    def _turn(self, radio, now):
        """[(MHz, seconds from now until the radio reaches it)] of the slice under way, by the radio's usual pace:
        below zero for the channels it has reached. For a live picture only, nothing is scheduled by it."""
        if radio.current is None:
            return []
        at, out = radio.current.began + radio.cost.start - now, []
        for freq in radio.current.freqs:
            out.append((freq, at))
            at += radio.cost.each(radio.channels.get(freq, True))
        return out

    def status(self, now):
        """{"bands": {"2.4": {...}}, "channels": [...], "radios": {...}}. Ages are seconds since the last visit."""
        with self.lock:
            bands, rows, where = {}, [], {r.name: self._where(r, now) for r in self.radios.values()}
            for freq in sorted(self.channels):
                c = self.channels[freq]
                age = None if c.last is None else max(0.0, now - c.last)
                rows.append({"freq": freq, "band": band(freq), "age": age, "every": c.every,
                             "heard": c.heard, "total": c.total, "visits": c.visits,
                             "radio": c.busy[0] if c.busy and freq in where.get(c.busy[0], ()) else None})
            for name in ("2.4", "5", "6"):
                mine = [r for r in rows if r["band"] == name]
                if not mine:
                    continue
                gaps = sorted(r["every"] for r in mine if r["every"] is not None)
                ages = sorted(r["age"] for r in mine if r["age"] is not None)
                bands[name] = {"channels": len(mine), "visited": len(ages),
                               "median_age": ages[len(ages) // 2] if ages else None,
                               "worst_age": ages[-1] if ages else None,
                               "every": gaps[len(gaps) // 2] if gaps else None,
                               "networks": sum(r["total"] for r in mine),
                               "active": sorted({r["radio"] for r in mine if r["radio"]})}
            radios = {r.name: {"channels": len(r.channels), "slices": r.slices, "failures": r.failures,
                               "freqs": where[r.name], "turn": self._turn(r, now),
                               "last": (self._parts(r.last) or [[]])[-1],      # where it was before it took a rest
                               "waiting": sorted(f for f, (at, _) in r.retry.items() if at > now),
                               "start_ms": round(r.cost.start * 1000),
                               "channel_ms": {"active": round(r.cost.active * 1000),
                                              "passive": round(r.cost.passive * 1000)}}
                      for r in self.radios.values()}
            return {"bands": bands, "channels": rows, "radios": radios}
