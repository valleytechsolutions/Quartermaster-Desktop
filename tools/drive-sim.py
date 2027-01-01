#!/usr/bin/env python3
"""Drives a simulated road past simulated access points and counts what each way of scanning hears.

    python tools/drive-sim.py [--minutes 6] [--seeds 3]

The time a scan takes comes from Linux itself: mac80211's own scan of these channels was timed in a virtual machine
(75 ms an active channel, 120 ms a passive one, 80 ms to start). A chip that scans in its firmware, such as the
MT7921AU, has times of its own, so this compares ways of scanning, not adapters. Kismet is modelled from its settings
for wardriving: 98 channels of 20 MHz, five a second, listening only, each adapter starting at another place in the
list. The dual-band ESP32 wardriver is modelled from its source: 40 channels, 80 to 120 ms each, one in eight of its
time on Bluetooth. It cannot hear 6 GHz.
"""

import argparse
import math
from pathlib import Path
import random
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engine"))
from quartermaster.radio import channel_conductor as cc          # noqa: E402

ACTIVE, PASSIVE, START = .075, .12, .08
G2 = [2407 + 5 * c for c in range(1, 12)]
G5 = [5000 + 5 * c for c in (36, 40, 44, 48, 149, 153, 157, 161, 165)]
DFS = [5000 + 5 * c for c in (*range(52, 65, 4), *range(100, 145, 4), 169, 173, 177)]
G6 = [5950 + 5 * c for c in range(1, 234, 4)]
ALL = G2 + G5 + DFS + G6
SILENT = set(DFS) | set(G6)


def cost(freqs):
    return START + sum(PASSIVE if f in SILENT else ACTIVE for f in freqs)


class Road:
    """Access points beside a road. Each is in earshot from `came` to `left`, best in the middle."""

    def __init__(self, seconds, speed, density, seed):
        rng = random.Random(seed)
        weights = [cc.usual(f) * rng.lognormvariate(0, .5) for f in ALL]
        self.by_freq = {f: [] for f in ALL}
        self.twins = {}
        self.count = int(density * speed * seconds / 1000)
        for index in range(self.count):
            freq = rng.choices(ALL, weights)[0]
            reach = {"2.4": 90, "5": 60, "6": 45}[cc.band(freq)] * rng.uniform(.5, 1.3)
            aside = rng.uniform(8, reach * .98)
            half = math.sqrt(reach * reach - aside * aside) / speed
            middle = rng.uniform(0, seconds)
            # Most 6 GHz access points have a 2.4 or 5 GHz twin in the same box, whose beacon names their channel.
            if cc.band(freq) == "6" and rng.random() < .8:
                twin = rng.choices(G2 + G5, weights[:len(G2 + G5)])[0]
                wide = rng.uniform(1, 1.6) * half
                self.twins.setdefault(twin, []).append((middle - wide, middle + wide, freq))
            self.by_freq[freq].append((middle - half, middle + half, index))
        for rows in self.by_freq.values():
            rows.sort()
        self.rng = rng

    def named(self, freq, now):
        return {six for came, left, six in self.twins.get(freq, ()) if came < now < left and self.rng.random() < .8}

    def listen(self, freq, start, length, found):
        """Networks heard on a channel from start, for length seconds."""
        fresh = heard = 0
        for came, left, index in self.by_freq[freq]:
            if came > start + length:
                break
            if left < start:
                continue
            inside = min(left, start + length) - max(came, start)
            # Near the edge of earshot frames get lost. A probe is answered within milliseconds; a beacon comes
            # every 102 ms, so a longer stay hears more of them.
            edge = max(0, 1 - abs(start - (came + left) / 2) / max(.01, (left - came) / 2))
            frame = .35 + .6 * min(1, edge * 2.5)
            tries = (inside / .1024) + (1.5 if freq not in SILENT and length < .15 else 0)
            if self.rng.random() < 1 - (1 - frame) ** max(0, tries):
                heard += 1
                if index not in found:
                    found[index] = freq
                    fresh += 1
        return heard, fresh


def sweep(road, seconds, lists):
    """Whole sweeps, one after the other, of the channels each radio has."""
    found = {}
    for freqs in lists:
        at = 0.0
        while at < seconds:
            at += START
            for f in freqs:
                stay = PASSIVE if f in SILENT else ACTIVE
                road.listen(f, at, stay, found)
                at += stay
    return found


def hop(road, seconds, radios, channels=ALL, dwell=.2, retune=.005, share=1.0):
    found = {}
    order = [channels[i] for first in range(4) for i in range(first, len(channels), 4)]
    for unit in range(radios):
        at, place = 0.0, len(order) * unit // radios
        while at < seconds:
            road.listen(order[place % len(order)], at, dwell, found)
            at += (dwell + retune) / share
            place += 1
    return found


def conduct(road, seconds, lists):
    found, conductor = {}, cc.Conductor()
    for n, freqs in enumerate(lists):
        conductor.set_radio("r%d" % n, {f: {"passive": f in SILENT} for f in freqs})
    free = {"r%d" % n: 0.0 for n in range(len(lists))}
    worst = 0.0
    pending = {}
    while True:
        name = min(free, key=free.get)
        now = free[name]
        if now >= seconds:
            break
        if name in pending:
            piece, heard, new = pending.pop(name)
            conductor.done(piece, now, heard=heard, new=new)
        piece = conductor.next(name, now)
        if piece is None:
            free[name] = now + .1
            continue
        at, heard, new, named = now + START, {}, {}, set()
        for f in piece.freqs:
            stay = PASSIVE if f in SILENT else ACTIVE
            heard[f], new[f] = road.listen(f, at, stay, found)
            named |= road.named(f, at)
            at += stay
        conductor.hint(named, at)
        pending[name] = (piece, heard, new)
        free[name] = at
        if now > 60:
            worst = max([worst] + [r["age"] for r in conductor.status(now)["channels"] if r["age"] is not None])
    return found, worst


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--minutes", type=float, default=6)
    parser.add_argument("--seeds", type=int, default=3)
    args = parser.parse_args()
    seconds = args.minutes * 60
    print("%-46s %8s %6s %6s %6s" % ("Share of networks passed that were heard", "all", "2.4", "5", "6"))
    for label, speed in (("walking, 1.5 m/s", 1.5), ("town, 13 m/s (30 mph)", 13), ("road, 25 m/s (55 mph)", 25)):
        print("\n" + label)
        ways = (
            ("before: 1 tri-band, whole sweeps", lambda r: sweep(r, seconds, [ALL])),
            ("Kismet: 1 tri-band", lambda r: hop(r, seconds, 1)),
            ("ESP32 dual-band wardriver", lambda r: hop(r, seconds, 1, G2 + G5 + DFS, .1, .01, .88)),
            ("CardputerZero: built-in 2.4 + tri-band", lambda r: sweep(r, seconds, [G2, G5 + DFS + G6])),
            ("NOW: 1 tri-band", lambda r: conduct(r, seconds, [ALL])[0]),
            ("before: built-in 2.4/5 + tri-band", lambda r: sweep(r, seconds, [G2 + G5 + DFS, ALL])),
            ("Kismet: 2 tri-band", lambda r: hop(r, seconds, 2)),
            ("NOW: built-in 2.4 + tri-band", lambda r: conduct(r, seconds, [G2, ALL])[0]),
            ("NOW: built-in 2.4/5 + tri-band", lambda r: conduct(r, seconds, [G2 + G5 + DFS, ALL])[0]),
            ("NOW: 2 tri-band", lambda r: conduct(r, seconds, [ALL, ALL])[0]),
            ("NOW: 3 tri-band", lambda r: conduct(r, seconds, [ALL] * 3)[0]))
        for name, way in ways:
            got, there = dict.fromkeys(("2.4", "5", "6"), 0), dict.fromkeys(("2.4", "5", "6"), 0)
            for seed in range(args.seeds):
                road = Road(seconds, speed, 250, seed)
                for f, rows in road.by_freq.items():
                    there[cc.band(f)] += len(rows)
                for f in way(road).values():
                    got[cc.band(f)] += 1
            print("%-46s %7.1f%% %5.0f%% %5.0f%% %5.0f%%" % (
                (name, 100 * sum(got.values()) / sum(there.values())) +
                tuple(100 * got[b] / max(1, there[b]) for b in ("2.4", "5", "6"))))


if __name__ == "__main__":
    main()
