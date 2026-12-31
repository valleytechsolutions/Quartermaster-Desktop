"""RDS: the station's name, what it plays and its kind of programme, which FM stations send as data under the sound.

feed() takes the 57 kHz subcarrier at 19 kHz, sixteen samples for each bit. The bits are differential, so it does not
matter which way up the carrier was locked. A block that fails its check is thrown away, never guessed at. No Qt here.
"""

import math

import numpy as np

BIT = 16
POLY = 0x5B9
OFFSETS = {"A": 0x0FC, "B": 0x198, "C": 0x168, "C'": 0x350, "D": 0x1B4}
ORDER = ("A", "B", "C", "D")
# What a programme type number means in North America (RBDS), and elsewhere (RDS).
PTY_US = ("", "News", "Information", "Sports", "Talk", "Rock", "Classic rock", "Adult hits", "Soft rock", "Top 40",
          "Country", "Oldies", "Soft", "Nostalgia", "Jazz", "Classical", "Rhythm and blues", "Soft R&B", "Language",
          "Religious music", "Religious talk", "Personality", "Public", "College", "Spanish talk", "Spanish music",
          "Hip hop", "", "", "Weather", "Emergency test", "Emergency")
PTY_WORLD = ("", "News", "Current affairs", "Information", "Sport", "Education", "Drama", "Culture", "Science",
             "Varied", "Pop", "Rock", "Easy listening", "Light classical", "Serious classical", "Other music",
             "Weather", "Finance", "Children", "Social affairs", "Religion", "Phone in", "Travel", "Leisure", "Jazz",
             "Country", "National music", "Oldies", "Folk", "Documentary", "Alarm test", "Alarm")


def remainder(word, bits):
    """word modulo the RDS polynomial."""
    for at in range(bits - 1, 9, -1):
        if word >> at & 1:
            word ^= POLY << (at - 10)
    return word & 0x3FF


def block(data, name):
    """The 26 bits of a block as sent: 16 of data, 10 of check."""
    return data << 10 | (remainder(data << 10, 26) ^ OFFSETS[name])


SYNDROME = {offset: name for name, offset in OFFSETS.items()}


def printable(code):
    return chr(code) if 32 <= code < 127 else " "


class Groups:
    """Bits to blocks, blocks to groups of four, and groups to words."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.window = 0
        self.seen = 0
        self.synced = False
        self.want = 0               # which block comes next
        self.left = 0
        self.last_hit = None        # (bit, block number) of the last good block while looking
        self.bad = 0
        self.good = self.total = 0
        self.group = [None] * 4
        self.pi = None
        self._pi_seen = {}
        self.pty = 0
        self.name = ""
        self._name_parts, self._name_before = [], None
        self.text = [" "] * 64
        self.text_flag = None
        self.text_done = ""
        self.traffic = False

    @staticmethod
    def _check(word):
        return SYNDROME.get(remainder(word, 26))

    def bit(self, value):
        self.window = (self.window << 1 | value) & 0x3FFFFFF
        self.seen += 1
        if self.synced:
            self.left -= 1
            if self.left == 0:
                self.left = 26
                self._block(self._check(self.window))
            return
        found = self._check(self.window)
        if found is None:
            return
        number = 2 if found == "C'" else ORDER.index(found)
        if self.last_hit is not None:
            gap = self.seen - self.last_hit[0]
            if gap % 26 == 0 and gap <= 26 * 8 and (self.last_hit[1] + gap // 26) % 4 == number:
                self.synced, self.bad = True, 0
                self.want, self.left = number, 26
                self.group = [None] * 4
                self._block(found)
                return
        self.last_hit = (self.seen, number)

    def _block(self, found):
        number = self.want
        self.want = (number + 1) % 4
        self.total += 1
        right = found is not None and (found == ORDER[number] or number == 2 and found == "C'")
        if right:
            self.good += 1
            self.bad = max(0, self.bad - 1)
            self.group[number] = self.window >> 10
        else:
            self.bad += 2
            self.group[number] = None
            if self.bad > 40:
                self.synced, self.last_hit = False, None
        if number == 3:
            self._group(self.group)
            self.group = [None] * 4

    def _group(self, group):
        a, b, _c, d = group
        if a is not None:
            self._pi_seen[a] = self._pi_seen.get(a, 0) + 1
            if self._pi_seen[a] >= 2 and self.pi != a:
                if self.pi is not None:
                    self._forget_words()
                self.pi, self._pi_seen = a, {a: 2}
        if b is None:
            return
        kind, version = b >> 12, b >> 11 & 1
        self.pty = b >> 5 & 31
        if kind == 0 and d is not None:
            self.traffic = bool(b >> 10 & 1 and b >> 4 & 1)
            at = b & 3
            pair = (printable(d >> 8), printable(d & 255))
            self._name_part(at, pair)
        elif kind == 2:
            self._radio_text(b, version, group)

    def _name_part(self, at, pair):
        """The name comes in four parts. It is shown when all four came in a row, and the same way twice: some
        stations keep changing it, and parts of two names must not end up as one."""
        if at == 0:
            self._name_parts = [pair]
        elif at == len(self._name_parts):
            self._name_parts.append(pair)
        else:
            self._name_parts = []
        if at == 3 and len(self._name_parts) == 4:
            name = "".join(a + b for a, b in self._name_parts)
            if name == self._name_before:
                self.name = name.strip()
            self._name_before = name

    def _radio_text(self, b, version, group):
        flag = b >> 4 & 1
        if flag != self.text_flag:
            self.text_flag = flag
            self.text = [None] * 64
        at = b & 15
        words, place = ((group[2], group[3]), at * 4) if version == 0 else ((group[3],), at * 2)
        for word in words:
            if word is not None:
                for code in (word >> 8, word & 255):
                    self.text[place] = "\r" if code == 13 else printable(code)
                    place += 1
            else:
                place += 2
        end = self.text.index("\r") if "\r" in self.text else 64
        if None not in self.text[:end]:
            self.text_done = "".join(self.text[:end]).strip()

    def _forget_words(self):
        self.name, self._name_parts, self._name_before = "", [], None
        self.text, self.text_flag, self.text_done = [" "] * 64, None, ""


class Decoder:
    def __init__(self):
        half = np.sin(math.pi * (np.arange(BIT // 2) + 0.5) / (BIT // 2))
        self.taps = np.concatenate((half, -half)).astype(np.float32) / BIT
        self.groups = Groups()
        self.reset()

    def reset(self):
        self.groups.reset()
        self.tail = np.zeros(BIT - 1, dtype=np.complex64)
        self.square = 0j
        self.turn = 1.0 + 0j
        self.energy = np.zeros(BIT)
        self.best = 0
        self.at = 0                 # samples so far, modulo one bit
        self.last = 0

    def feed(self, samples):
        whole = np.concatenate((self.tail, samples))
        self.tail = whole[len(whole) - (BIT - 1):]
        found = np.convolve(whole, self.taps, "valid")
        # The data turns the carrier half way round, and squaring it takes that out: what is left is the carrier.
        self.square = 0.9 * self.square + 0.1 * complex(np.sum(found * found))
        if abs(self.square) < 1e-12:
            return
        turn = np.exp(-0.5j * np.angle(self.square))
        if (turn * np.conj(self.turn)).real < 0:
            turn = -turn            # the same way up as the block before
        self.turn = turn
        line = (found * turn).real
        places = (self.at + np.arange(len(line))) % BIT
        self.energy = 0.95 * self.energy + np.bincount(places, np.abs(line), BIT)
        top = int(np.argmax(self.energy))
        if self.energy[top] > 1.05 * self.energy[self.best]:
            self.best = top
        first = (self.best - self.at) % BIT
        for value in line[first::BIT]:
            sign = 1 if value > 0 else 0
            self.groups.bit(sign ^ self.last)
            self.last = sign
        self.at = (self.at + len(line)) % BIT

    def info(self, america=True):
        """What is known of the station, or {} before anything passed its check."""
        g = self.groups
        if g.pi is None:
            return {}
        return {"pi": "%04X" % g.pi, "name": g.name,
                "text": g.text_done, "kind": (PTY_US if america else PTY_WORLD)[g.pty], "traffic": g.traffic,
                "quality": g.good / float(max(1, g.total))}
