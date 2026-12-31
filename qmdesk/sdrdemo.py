"""A made-up radio band for the demo and the tests: FM stations with stereo and RDS, airband voices, two-way radios
and Morse, as the samples a receiver would send. Nothing here touches a radio. No Qt here."""

import math
import time

import numpy as np

from . import dsp, listen, rds

FM_RATE = dsp.WFM_RATE
GROUPS = 19                 # nineteen groups are a whole number of samples at 240 kHz
LOOP = GROUPS * 104 * FM_RATE * 2 // 2375
TABLE = 1 << 14
_TURN = np.exp(2j * math.pi * np.arange(TABLE) / TABLE).astype(np.complex64)


def oscillator(phase):
    """e to the i phase, phase in turns, from a table: quick, and clean enough for a demo."""
    return _TURN[(phase * TABLE).astype(np.int64) & (TABLE - 1)]


def rds_bits(pi, name, text, kind):
    """The bits of a loop of groups that spell a station's name and what it plays."""
    name, text = name.ljust(8)[:8], (text + "\r").ljust(32)[:32]
    out = []
    for i in range(GROUPS):
        if i % 2 == 0:
            at = i // 2 % 4
            words = (pi, kind << 5 | at, 0xE0E0, ord(name[at * 2]) << 8 | ord(name[at * 2 + 1]))
        else:
            at = i // 2 % 8
            four = [ord(c) for c in text[at * 4:at * 4 + 4]]
            words = (pi, 2 << 12 | kind << 5 | at, four[0] << 8 | four[1], four[2] << 8 | four[3])
        for word, letter in zip(words, rds.ORDER):
            value = rds.block(word, letter)
            out += [value >> b & 1 for b in range(25, -1, -1)]
    return out


def composite(pi=0x54A8, name="DEMO FM", text="Quartermaster demo station", kind=5, left=440.0, right=660.0,
              stereo=True):
    """One loop of an FM station's sound as sent: left and right, the pilot and RDS, at 240 kHz."""
    t = np.arange(LOOP) / FM_RATE
    seconds = LOOP / FM_RATE

    def tone(hz, size):
        return size * np.sin(2 * math.pi * round(hz * seconds) / seconds * t)
    a, b = tone(left, 0.35) + tone(left * 1.5, 0.15), tone(right, 0.35) + tone(right * 2.0, 0.1)
    signal = (a + b) / 2.0
    if stereo:
        pilot = 2 * math.pi * 19_000 * t
        signal = signal * 0.9 + 0.09 * np.sin(pilot) + 0.9 * (a - b) / 2.0 * np.sin(2 * pilot)
        state, chips = 0, []
        for bit in rds_bits(pi, name, text, kind):
            state ^= bit
            chips.append(1.0 if state else -1.0)
        place = t * 1187.5
        inside = place % 1.0
        wave = np.where(inside < 0.5, 1.0, -1.0) * np.abs(np.sin(2 * math.pi * inside))
        signal = signal + 0.05 * np.asarray(chips)[place.astype(np.int64) % len(chips)] * wave * np.sin(3 * pilot)
    return signal


class Station:
    """One transmitter: its frequency, how it is sent, how strong, and when it speaks (on, of every so many s)."""

    def __init__(self, hz, mode, db, on=1.0, every=1.0, **sound):
        self.hz, self.mode, self.level = float(hz), mode, 10 ** (db / 20.0)
        self.on, self.every, self.sound = on, every, sound
        self.turns = None

    def samples(self, start, count, rate, offset):
        t = start / rate + np.arange(count) / rate
        if self.every > self.on and t[0] % self.every >= self.on:
            return None
        carrier = (start * (offset / rate)) % 1.0 + np.arange(count) * (offset / rate)
        if self.mode == "wbfm":
            if self.turns is None:
                signal = composite(**self.sound)
                self.turns = np.cumsum(signal - signal.mean()) * 75_000.0 / FM_RATE
            where = (t * FM_RATE) % LOOP
            whole = where.astype(np.int64)
            before, after = self.turns[whole], self.turns[(whole + 1) % LOOP]
            return self.level * oscillator(carrier + before + (after - before) * (where - whole))
        voice = 0.6 * np.sin(2 * math.pi * 500 * t) + 0.3 * np.sin(2 * math.pi * 1100 * t)
        if self.mode == "am":
            return self.level * (1.0 + 0.7 * voice) * oscillator(carrier)
        if self.mode == "fm":
            tone = self.sound.get("tone", 0.0)
            turns = -2_500.0 * (0.6 * np.cos(2 * math.pi * 500 * t) / (2 * math.pi * 500) +
                                0.3 * np.cos(2 * math.pi * 1100 * t) / (2 * math.pi * 1100))
            if tone:
                turns = turns - 600.0 * np.cos(2 * math.pi * tone * t) / (2 * math.pi * tone)
            return self.level * oscillator(carrier + turns)
        if self.mode in ("usb", "lsb"):
            side = 1 if self.mode == "usb" else -1
            return self.level * (0.6 * oscillator(carrier + side * 700.0 * t) +
                                 0.4 * oscillator(carrier + side * 1500.0 * t))
        if self.mode == "carrier":
            return self.level * oscillator(carrier)
        keyed = (t % 1.2) % 0.3 < 0.1 + 0.1 * (t % 1.2 > 0.6)       # Morse
        return self.level * keyed * oscillator(carrier)


def band():
    """What is on the air in the demo."""
    names = (("DEMO FM", "Quartermaster demo station", 5), ("NEWS 24", "News on the hour, every hour", 1),
             ("JAZZ", "Late night jazz", 14), ("CLASSIC", "Strings until midnight", 15))
    out = []
    for i, mhz in enumerate((88.5, 90.1, 91.7, 93.3, 94.7, 96.3, 97.9, 99.5, 100.3, 101.1, 101.9, 103.5, 104.9, 106.7)):
        name, text, kind = names[i % 4]
        out.append(Station(mhz * 1e6, "wbfm", -26 - 7 * (i % 3), pi=0x54A8 + i, name=name, text=text, kind=kind,
                           left=330.0 + 40 * i, right=550.0 + 30 * i, stereo=i % 5 != 3))
    for i, (mhz, on, every) in enumerate(((118.3, 3, 9), (119.1, 4, 7), (120.6, 2, 11), (121.9, 3, 8), (124.35, 5, 13),
                                          (127.85, 1, 1), (133.0, 4, 10))):
        out.append(Station(mhz * 1e6, "am", -38 - 4 * (i % 3), on, every))
    for mhz, tone, on, every in ((146.52, 0, 3, 8), (146.94, 100.0, 5, 9), (147.3, 141.3, 4, 12), (156.8, 0, 2, 9),
                                 (157.1, 0, 3, 10), (162.4, 0, 1, 1), (162.55, 0, 1, 1), (462.5625, 67.0, 3, 7),
                                 (462.6125, 0, 2, 9), (462.675, 141.3, 4, 11), (155.31, 0, 3, 7)):
        out.append(Station(mhz * 1e6, "fm", -40, on, every, tone=tone))
    out += [Station(144.2e6, "usb", -46, 6, 9), Station(144.05e6, "cw", -48), Station(433.92e6, "cw", -36, 0.4, 5)]
    return out


class Air:
    """What a receiver tuned to `center` hears of the stations around it."""

    def __init__(self, stations=None, noise_db=-43.0, seed=7):
        self.stations = band() if stations is None else list(stations)
        rng = np.random.default_rng(seed)
        size = 1 << 19
        self.noise = ((rng.standard_normal(size) + 1j * rng.standard_normal(size)) * 10 ** (noise_db / 20.0) /
                      math.sqrt(2.0)).astype(np.complex64)
        self.turn = 0

    def block(self, center, rate, start, count):
        """`count` samples from sample number `start`, as the bytes an RTL-SDR stick sends."""
        self.turn = (self.turn + 7919 * 31) % (len(self.noise) - count)
        out = self.noise[self.turn:self.turn + count].copy()
        for station in self.stations:
            offset = station.hz - center
            if abs(offset) < rate * 0.49:
                more = station.samples(start, count, rate, offset)
                if more is not None:
                    out += more
        pairs = out.view(np.float32) * 128.0 + 127.5
        return np.clip(pairs, 0, 255).astype(np.uint8).tobytes()


class Source:
    """The receiver of the demo, with the same handles as a real one (receiver.RtlTcp)."""

    uses_stick = True
    fixed = False
    sample_bytes = 2
    lag = 0.0
    index = 0
    words = "Demo receiver"
    warning = ""
    low, high = int(listen.HF_LOW_MHZ * 1e6), int(listen.HIGH_MHZ * 1e6)
    decode = staticmethod(dsp.from_u8)

    def __init__(self, center, rate, air=None, realtime=True):
        self.center, self.rate, self.air, self.realtime = int(center), int(rate), air or Air(), realtime
        self.error = ""
        self.at = 0
        self.due = None
        self.closed = False
        self.sent = []              # what it was asked for, for the tests

    def open(self):
        return True

    def read(self):
        """The next 20 ms, when they are due."""
        if self.closed:
            return b""
        count = self.rate // dsp.BLOCKS
        if self.realtime:
            now = time.monotonic()
            self.due = max(self.due or now, now - 0.2) + 1.0 / dsp.BLOCKS
            time.sleep(max(0.0, self.due - now))
        out = self.air.block(self.center, self.rate, self.at, count)
        self.at += count
        return out

    def tune(self, hz):
        self.center = int(hz)
        self.sent.append(("tune", self.center))

    def set_rate(self, rate):
        self.rate = int(rate)
        self.sent.append(("rate", self.rate))

    def set_gain(self, gain):
        self.sent.append(("gain", gain))

    def set_ppm(self, ppm):
        self.sent.append(("ppm", ppm))

    def set_bias(self, on):
        self.sent.append(("bias", on))

    def close(self):
        self.closed = True
