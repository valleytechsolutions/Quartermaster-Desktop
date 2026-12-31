"""The signal processing of the Waterfall tab: samples from a receiver in, a spectrum and sound out. numpy only.

A receiver sends IQ samples: everything on the air within its sample rate of the frequency it is tuned to. Blocks of
20 ms go through one FFT (Front), and a channel is cut out of its result (Slice): shifted to the middle, filtered and
brought down to a sound rate in one step. That is overlap-save filtering, and it makes a sharp filter cost next to
nothing. A demodulator then turns the channel into stereo sound at 48 kHz. Receive only. No Qt here.
"""

import math

import numpy as np

AUDIO_RATE = 48_000
BLOCKS = 50                 # blocks a second: every rate used divides by it
WFM_RATE = 240_000          # broadcast FM is this wide before it becomes sound
RDS_RATE = 19_000           # sixteen samples for each RDS bit
EPS = 1e-20

# key: (short name, name, usual width in Hz, narrowest, widest, usual tuning step in Hz)
MODES = {
    "fm": ("NFM", "FM, narrow", 12_500, 2_500, 30_000, 12_500),
    "wbfm": ("WFM", "FM broadcast, wide", 180_000, 60_000, 230_000, 100_000),
    "am": ("AM", "AM", 8_000, 2_000, 30_000, 5_000),
    "usb": ("USB", "Upper sideband", 2_800, 300, 12_000, 100),
    "lsb": ("LSB", "Lower sideband", 2_800, 300, 12_000, 100),
    "dsb": ("DSB", "Double sideband", 5_600, 600, 24_000, 100),
    "cw": ("CW", "Morse", 500, 50, 2_000, 10),
}
MODE_ORDER = ("fm", "wbfm", "am", "usb", "lsb", "dsb", "cw")
CW_TONE = 700.0

# The tones a two-way radio sends under the voice to open its own group's squelch (CTCSS).
CTCSS = (67.0, 69.3, 71.9, 74.4, 77.0, 79.7, 82.5, 85.4, 88.5, 91.5, 94.8, 97.4, 100.0, 103.5, 107.2, 110.9, 114.8,
         118.8, 123.0, 127.3, 131.8, 136.5, 141.3, 146.2, 151.4, 156.7, 159.8, 162.2, 165.5, 167.9, 171.3, 173.8,
         177.3, 179.9, 183.5, 186.2, 189.9, 192.8, 196.6, 199.5, 203.5, 206.5, 210.7, 218.1, 225.7, 229.1, 233.6,
         241.8, 250.3, 254.1)


def clean_width(mode, width):
    _short, _name, usual, low, high, _step = MODES[mode]
    try:
        width = float(width)
    except (TypeError, ValueError):
        return usual
    return int(max(low, min(high, width))) if math.isfinite(width) and width > 0 else usual


def edges(mode, width):
    """(lowest, highest) Hz of the channel, from the frequency it is tuned to."""
    if mode == "usb":
        return 0.0, float(width)
    if mode == "lsb":
        return -float(width), 0.0
    return -width / 2.0, width / 2.0


def from_u8(raw):
    """The bytes of an RTL-SDR stick as complex samples between -1 and 1."""
    values = np.frombuffer(raw, dtype=np.uint8).astype(np.float32)
    values -= 127.4
    values *= 1.0 / 128.0
    return values.view(np.complex64)


def lowpass(cut, rate, count):
    """Taps of a low-pass filter: cut in Hz, count odd."""
    t = np.arange(count) - (count - 1) / 2.0
    taps = np.sinc(2.0 * cut / rate * t) * np.blackman(count)
    return (taps / taps.sum()).astype(np.float32)


class Fir:
    """A filter that remembers the end of the last block."""

    def __init__(self, taps):
        self.taps = np.asarray(taps, dtype=np.float32)
        self.tail = np.zeros(len(self.taps) - 1, dtype=np.float32)

    def __call__(self, block):
        whole = np.concatenate((self.tail, block))
        self.tail = whole[len(whole) - len(self.tail):]
        return np.convolve(whole, self.taps, "valid")


def deemphasis(rate, tau):
    """Undoes the treble boost of FM: 75 µs in the Americas and Korea, 50 µs elsewhere."""
    keep = math.exp(-1.0 / (rate * tau))
    taps = keep ** np.arange(max(2, int(rate * tau * 9)))
    return Fir(taps / taps.sum())


def bandpass_taps(low, high, rate, count):
    taps = lowpass(high, rate, count)
    return taps - lowpass(low, rate, count) if low > 0 else taps


class Front:
    """The FFT of the last two blocks, which every channel is cut from."""

    def __init__(self, rate):
        if rate % BLOCKS or rate % 25:
            raise ValueError("This sample rate cannot be used")
        self.rate = int(rate)
        self.hop = self.rate // BLOCKS
        self.size = self.hop * 2
        self.last = np.zeros(self.hop, dtype=np.complex64)
        self.count = 0

    def push(self, block):
        whole = np.concatenate((self.last, block))
        self.last = block
        self.count += 1
        return np.fft.fft(whole)


class Slice:
    """One channel out of a Front: offset Hz from the middle, passing low to high Hz around that."""

    def __init__(self, front, out_rate, low, high, offset=0.0):
        self.front, self.out_rate = front, int(out_rate)
        self.size = self.out_rate // (BLOCKS // 2)
        self.half = self.size // 2
        self.phase = 0.0
        self.set_offset(offset)
        self.set_band(low, high)

    def set_offset(self, offset):
        self.offset = float(offset)
        spacing = self.front.rate / self.front.size
        self.bin = int(round(self.offset / spacing))
        self.fine = self.offset - self.bin * spacing
        self.pick = (self.bin + np.fft.fftfreq(self.size, 1.0 / self.size).astype(np.int64)) % self.front.size
        # A receiver slower than the channel has nothing out there: those bins stay empty.
        beyond = np.abs(self.bin + np.fft.fftfreq(self.size, 1.0 / self.size)) >= self.front.size / 2.0
        self.empty = beyond if beyond.any() else None

    def set_band(self, low, high):
        self.low, self.high = float(low), float(high)
        count = self.half + 1
        t = (np.arange(count) - (count - 1) / 2.0) / self.out_rate
        # Kept inside what the output rate can carry, or the edge would fold over.
        most = self.out_rate / 2.0 - 4.0 * self.out_rate / count
        low, high = max(-most, self.low), min(most, self.high)
        width, middle = max(1.0, high - low), (high + low) / 2.0
        taps = np.sinc(width * t) * np.blackman(count)
        taps = taps / taps.sum() * np.exp(2j * math.pi * middle * t)
        self.shape = (np.fft.fft(taps, self.size) * (self.size / float(self.front.size))).astype(np.complex64)

    def take(self, spectrum):
        bins = spectrum[self.pick]
        if self.empty is not None:
            bins = np.where(self.empty, 0, bins)
        out = np.fft.ifft(bins * self.shape)[self.half:]
        if self.bin % 2 and self.front.count % 2:
            out = -out              # where this block starts in the turn of the oscillator
        if self.fine:
            turn = -2.0 * math.pi * self.fine / self.out_rate
            out = out * np.exp(1j * (self.phase + turn * np.arange(len(out))))
            self.phase = (self.phase + turn * len(out)) % (2.0 * math.pi)
        return out.astype(np.complex64)


class Discriminator:
    """How fast the channel's phase turns: FM to sound. 1.0 is `deviation` Hz."""

    def __init__(self, rate, deviation):
        self.scale = rate / (2.0 * math.pi * deviation)
        self.last = np.complex64(1.0)

    def __call__(self, channel):
        shifted = np.empty_like(channel)
        shifted[0] = self.last
        shifted[1:] = channel[:-1]
        self.last = channel[-1]
        return (np.angle(channel * np.conj(shifted)) * self.scale).astype(np.float32)


class Agc:
    """Keeps voices at one loudness: quick to turn down, slow to turn up."""

    def __init__(self, target=0.25, most=20_000.0, parts=4):
        self.target, self.most, self.parts = target, most, parts
        self.level = 0.0
        self.gain = 1.0

    def __call__(self, sound):
        pieces = np.array_split(sound, self.parts)
        points = [self.gain]
        for piece in pieces:
            peak = float(np.max(np.abs(piece))) if len(piece) else 0.0
            keep = 0.2 if peak > self.level else 0.985
            self.level = keep * self.level + (1.0 - keep) * peak
            points.append(min(self.most, self.target / max(self.level, 1e-9)))
        self.gain = points[-1]
        where = np.linspace(0, len(sound), len(points))
        return (sound * np.interp(np.arange(len(sound)), where, points)).astype(np.float32)


class NoiseReduction:
    """Turns down each slice of the sound that is no stronger than the steady noise there."""

    def __init__(self, size=1920):
        self.size, self.hop = size, size // 2
        self.window = np.sqrt(np.hanning(size + 1)[:-1]).astype(np.float32)
        self.last = np.zeros(self.hop, dtype=np.float32)
        self.over = np.zeros(self.hop, dtype=np.float32)
        self.noise = self.gain = None
        self.heard = 0

    def __call__(self, sound):
        if len(sound) != self.hop:
            return sound
        frame = np.concatenate((self.last, sound))
        self.last = sound.copy()
        spectrum = np.fft.rfft(frame * self.window)
        power = np.abs(spectrum) ** 2 + EPS
        self.heard += 1
        if self.noise is None:
            self.noise = power
        elif self.heard < 20:               # the first moments say how loud the hiss is
            self.noise = 0.85 * self.noise + 0.15 * power
        else:
            # The noise follows a drop quickly and a rise slowly, so speech does not count as noise.
            self.noise = np.where(power < self.noise, 0.9 * self.noise + 0.1 * power, self.noise * 1.02)
        want = np.clip(1.0 - 4.0 * self.noise / power, 0.06, 1.0)
        want = np.convolve(want, np.ones(3) / 3.0, "same")
        self.gain = want if self.gain is None else np.where(want > self.gain, 0.5 * self.gain + 0.5 * want,
                                                            0.8 * self.gain + 0.2 * want)
        back = np.fft.irfft(spectrum * self.gain, self.size) * self.window
        out = back[:self.hop] + self.over
        self.over = back[self.hop:]
        return out.astype(np.float32)


class ToneFinder:
    """Which CTCSS tone is under the voice, or None."""

    RATE = 1000

    def __init__(self, rate=AUDIO_RATE):
        self.step = rate // self.RATE
        self.kept = np.zeros(self.RATE, dtype=np.float32)
        self.fresh = 0
        self.tone = None
        t = np.arange(self.RATE) / float(self.RATE)
        self.window = np.hanning(self.RATE)
        self.probes = np.exp(-2j * math.pi * np.outer(CTCSS, t)) * self.window

    def feed(self, sound):
        count = len(sound) // self.step
        low = sound[:count * self.step].reshape(count, self.step).mean(axis=1)
        self.kept = np.concatenate((self.kept[count:], low))
        self.fresh += count
        if self.fresh >= self.RATE // 2:
            self.fresh = 0
            found = np.abs(self.probes @ (self.kept - self.kept.mean())) / self.window.sum() * 2.0
            best = int(np.argmax(found))
            # Real tones are sent at some 10 to 20% of full swing; the others' median says what is only noise.
            self.tone = CTCSS[best] if found[best] > 0.03 and found[best] > 5.0 * np.median(found) else None
        return self.tone

    def reset(self):
        self.kept[:] = 0
        self.fresh, self.tone = 0, None


class Demod:
    """A channel of the receiver, as sound. feed(spectrum of the Front) gives (left, right) and sets power."""

    def __init__(self, front, mode, width, offset=0.0, tau=75e-6, stereo=True):
        self.front, self.mode, self.tau, self.stereo = front, mode, tau, stereo
        self.width = clean_width(mode, width)
        self.rate = WFM_RATE if mode == "wbfm" else AUDIO_RATE
        low, high = edges(mode, self.width)
        self.slice = Slice(front, self.rate, low, high, offset)
        self.power = -120.0         # dB of full scale, all of the channel together
        self.has_stereo = False
        self.tone = None
        self.rds = None
        self.t = 0
        if mode == "wbfm":
            self.disc = Discriminator(self.rate, 75_000.0)
            self.mpx = Front(self.rate)
            self.mono = Slice(self.mpx, AUDIO_RATE, -15_500, 15_500, 0)
            self.pilot = Slice(self.mpx, AUDIO_RATE, -60, 60, 19_000)
            self.side = Slice(self.mpx, AUDIO_RATE, -15_500, 15_500, 38_000)
            self.data = Slice(self.mpx, RDS_RATE, -2_400, 2_400, 57_000)
            self.pilot_level = 0.0
            self.soft = (deemphasis(AUDIO_RATE, tau), deemphasis(AUDIO_RATE, tau))
            from .rds import Decoder
            self.rds = Decoder()
        elif mode == "fm":
            self.disc = Discriminator(self.rate, max(2_000.0, self.width * 0.4))
            self.voice = Fir(bandpass_taps(280.0, min(3_600.0, self.width / 2.0), self.rate, 961))
            self.tones = ToneFinder(self.rate)
        elif mode == "am":
            self.carrier = None
            self.voice = Fir(bandpass_taps(60.0, min(self.width / 2.0, 20_000.0), self.rate, 961))
        else:
            self.agc = Agc()

    def set_offset(self, offset):
        if offset != self.slice.offset:
            self.slice.set_offset(offset)

    def set_width(self, width):
        width = clean_width(self.mode, width)
        if width != self.width:
            self.width = width
            self.slice.set_band(*edges(self.mode, width))
            if self.mode == "fm":
                self.disc.scale = self.rate / (2.0 * math.pi * max(2_000.0, width * 0.4))
                self.voice.taps = bandpass_taps(280.0, min(3_600.0, width / 2.0), self.rate, 961)
            elif self.mode == "am":
                self.voice.taps = bandpass_taps(60.0, min(width / 2.0, 20_000.0), self.rate, 961)

    def retuned(self):
        """Another station from here on: what was read from the last one is forgotten."""
        if self.rds is not None:
            self.rds.reset()
            self.pilot_level = 0.0
            self.has_stereo = False
        if self.mode == "fm":
            self.tones.reset()
            self.tone = None

    def feed(self, spectrum, opened=None):
        """opened(power) says whether the squelch is open; closed, the channel is measured and nothing more."""
        channel = self.slice.take(spectrum)
        self.power = 10.0 * math.log10(float(np.mean(channel.real ** 2 + channel.imag ** 2)) + 1e-14)
        if opened is not None and not opened(self.power):
            if self.mode == "fm":
                self.tones.reset()
                self.tone = None
            return None
        if self.mode == "wbfm":
            return self._broadcast(channel)
        if self.mode == "fm":
            sound = self.disc(channel)
            self.tone = self.tones.feed(sound)
            sound = self.voice(sound) * 0.6
        elif self.mode == "am":
            size = np.abs(channel)
            level = float(size.mean()) + 1e-9
            before = self.carrier if self.carrier is not None else level
            self.carrier = 0.8 * before + 0.2 * level if level < before * 4 else level
            line = np.linspace(before if level < before * 4 else level, self.carrier, len(size))
            sound = self.voice((size / line - 1.0).astype(np.float32)) * 0.6
        elif self.mode == "cw":
            turn = 2.0 * math.pi * CW_TONE / self.rate
            t = self.t + np.arange(len(channel))
            self.t = (self.t + len(channel)) % self.rate
            sound = self.agc((channel * np.exp(1j * turn * t)).real)
        else:
            sound = self.agc(channel.real)
        return sound, sound

    def _broadcast(self, channel):
        spectrum = self.mpx.push(self.disc(channel).astype(np.complex64))
        middle = self.mono.take(spectrum).real
        pilot = self.pilot.take(spectrum)
        level = float(np.mean(np.abs(pilot)))
        # A steady pilot has hardly any wobble; noise in the same slice has as much wobble as level.
        steady = float(np.abs(np.mean(pilot))) / (level + EPS)
        self.pilot_level = 0.9 * self.pilot_level + 0.1 * (level if steady > 0.9 else 0.0)
        self.has_stereo = self.pilot_level > (0.02 if self.has_stereo else 0.028)
        self.rds.feed(self.data.take(spectrum))
        left = right = middle
        if self.stereo and self.has_stereo:
            carrier = pilot * pilot
            carrier = carrier / (np.abs(carrier) + EPS)
            side = 2.0 * (self.side.take(spectrum) * np.conj(carrier)).imag
            left, right = middle + side, middle - side
        return self.soft[0](left.astype(np.float32)) * 0.8, self.soft[1](right.astype(np.float32)) * 0.8


class Spectrum:
    """The level of every slice of the band, in dB of full scale, a few times a second."""

    SIZES = (1024, 2048, 4096, 8192, 16384, 32768, 65536)

    def __init__(self, size=8192, looks=4):
        self.size, self.looks = size, looks
        n = np.arange(size) / size
        # Blackman-Harris: a strong station does not spill over its weak neighbours.
        self.window = (0.35875 - 0.48829 * np.cos(2 * math.pi * n) + 0.14128 * np.cos(4 * math.pi * n) -
                       0.01168 * np.cos(6 * math.pi * n)).astype(np.float32)
        self.scale = 1.0 / float(self.window.sum()) ** 2
        self.kept = np.zeros(0, dtype=np.complex64)

    def feed(self, block):
        """Keep the samples; only as many as one look needs."""
        most = self.size * self.looks
        self.kept = block[-most:] if len(block) >= most else np.concatenate((self.kept, block))[-most:]

    def row(self):
        """dB from the lowest frequency to the highest, or None before there are samples enough."""
        have = len(self.kept)
        if have < self.size:
            return None
        looks = max(1, min(self.looks, have // self.size))
        frames = self.kept[have - looks * self.size:].reshape(looks, self.size) * self.window
        turned = np.fft.fft(frames, axis=1)
        power = (turned.real ** 2 + turned.imag ** 2).mean(axis=0) * self.scale
        return np.fft.fftshift(10.0 * np.log10(power + EPS)).astype(np.float32)


def shrink(row, low, high, count):
    """The strongest of each of `count` steps from bin low to bin high (fractions allowed). A signal one bin wide
    must not vanish because the screen is narrower than the spectrum."""
    low, high = float(low), float(high)
    marks = low + (high - low) * np.arange(count + 1) / count
    size = len(row)
    if high - low <= count:                      # more pixels than slices: a line between them
        return np.interp(marks[:-1] + (high - low) / count / 2.0 - 0.5, np.arange(size), row, -200.0, -200.0)
    first = np.clip(np.floor(marks[:-1]).astype(np.int64), 0, size - 1)
    out = np.maximum.reduceat(row[:min(size, max(first[-1] + 1, int(math.ceil(high))))], first)
    # reduceat gives one value where steps repeat, which only happens outside the row.
    outside = (marks[1:] <= 0) | (marks[:-1] >= size)
    return np.where(outside, -200.0, out)


def floor_of(row):
    return float(np.median(row))
