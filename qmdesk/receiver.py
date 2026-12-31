"""The live receiver behind the Waterfall tab: a stream of IQ samples from an RTL-SDR stick, a stick shared over the
network or a recording, turned into a spectrum many times a second and into sound.

rtl_tcp (from the rtl-sdr package) opens the stick and hands its samples over on this computer's own loopback
address. It is asked to retune while it runs, so moving along the band is immediate; rtl_fm and rtl_power have to be
started again for every change. dsp.py does the signal processing.

Threads: one reads samples, one works on them, one feeds the sound player. The page only reads `rows` and status().
Nothing is ever sent on the air: an RTL-SDR stick cannot transmit. No Qt here.
"""

from collections import deque
import os
from pathlib import Path
import queue
import re
import shutil
import socket
import struct
import subprocess
import threading
import time
import wave

import numpy as np

from . import distro, dsp, listen, sdrset

BINARY = "rtl_tcp"
INSTALL_HINT = "rtl_tcp is missing. Install it with: " + distro.install("rtl-sdr")
if os.name == "nt":
    from .windows_tools import missing as missing_tool
    INSTALL_HINT = missing_tool("rtl_tcp")
RATES = (250_000, 1_024_000, 1_536_000, 1_920_000, 2_048_000, 2_400_000, 2_560_000, 2_880_000, 3_200_000)
SURE_RATE = 2_400_000       # above this, sticks begin to lose samples
DEFAULT_RATE = 2_400_000
NET_PORT = 1234
LOW_HZ, HF_LOW_HZ, HIGH_HZ = int(listen.LOW_MHZ * 1e6), int(listen.HF_LOW_MHZ * 1e6), int(listen.HIGH_MHZ * 1e6)
OPEN_WAIT = 12.0            # a stick can take seconds to open
QUIET_WAIT = 4.0            # no samples for this long: the receiver is gone
USB_BLOCK = 262_144         # bytes rtl_tcp gets from the stick at a time
KEEP_SECONDS = 1.0          # samples waiting to be worked on; more than this and the oldest go
TUNE_GAP = 0.05
USABLE = 0.8                # how much of the band is flat enough to judge signals in
IQ_LIMIT = 3_900_000_000    # a WAV file cannot be larger than 4 GB
IQ_SPARE = 1_000_000_000    # disk space always left alone
PIPE_STOPPED = "The receiver stopped sending"

SET_FREQ, SET_RATE, SET_GAIN_MODE, SET_GAIN, SET_PPM, SET_AGC, SET_DIRECT, SET_BIAS = 1, 2, 3, 4, 5, 8, 9, 14

GAP = 1.5                   # seconds of silence that end a signal, when each goes to a file of its own
HISS, HISS_SCAN = 0.2, 0.36     # seconds the squelch stays open after a signal is gone, left out at its end
SHORTEST = 0.4              # seconds of sound under which it was a click and is not kept


def lacks(which=shutil.which):
    """What is missing before a stick can be used here, or "". Without a sound player it still shows the band."""
    return "" if which(BINARY) else INSTALL_HINT


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def host_port(text):
    """("192.168.1.20", 1234) from what was typed. ValueError says what is wrong."""
    text = str(text or "").strip().removeprefix("rtl_tcp://").strip("/")
    host, colon, port = text.rpartition(":")
    if not colon:
        host, port = text, str(NET_PORT)
    if not host or not re.fullmatch(r"[A-Za-z0-9.\-_]+", host) or not port.isdigit() or not 0 < int(port) < 65536:
        raise ValueError("Type the address of the computer with the stick, such as 192.168.1.20:1234")
    return host, int(port)


class Net:
    """A stick behind an rtl_tcp server, on this computer or another."""

    uses_stick = False
    fixed = False               # whether it stays on one frequency
    sample_bytes = 2
    low, high = HF_LOW_HZ, HIGH_HZ
    warning = ""

    def __init__(self, host, port, center, rate, gain="auto", ppm=0, bias=False, connect=socket.create_connection):
        self.host, self.port, self.center, self.rate = host, port, int(center), int(rate)
        self.gain, self.ppm, self.bias = gain, ppm, bias
        self.words = "%s:%d" % (host, port)
        self.connect = connect
        self.error = ""
        self.sock = None
        self.closed = False
        self.direct = None

    decode = staticmethod(dsp.from_u8)

    @property
    def lag(self):
        """Seconds of samples already on their way when it is retuned: those are still from before."""
        return 0.06 + USB_BLOCK / (2.0 * self.rate)

    def set_rate(self, rate):
        self.rate = int(rate)
        self._send(SET_RATE, self.rate)

    def open(self):
        try:
            self.sock = self.connect((self.host, self.port), timeout=5.0)
        except OSError as exc:
            self.error = "Could not reach %s: %s" % (self.words, exc.strerror or exc)
            return False
        return self._greet()

    def _greet(self):
        """rtl_tcp says what it is first; anything else on that port is not a receiver."""
        try:
            self.sock.settimeout(QUIET_WAIT)
            head = b""
            while len(head) < 12:
                more = self.sock.recv(12 - len(head))
                if not more:
                    break
                head += more
        except OSError:
            head = b""
        if self.closed:
            return False
        if head[:4] != b"RTL0" or len(head) < 12:
            self.error = "What answered at %s is not an rtl_tcp receiver" % self.words
            return False
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self._send(SET_RATE, self.rate)
        self.set_ppm(self.ppm)
        self.set_gain(self.gain)
        if self.bias:
            self.set_bias(True)
        self.tune(self.center)
        return True

    def _send(self, command, value):
        if self.sock is None:
            return
        try:
            self.sock.sendall(struct.pack(">BI", command, int(value) & 0xFFFFFFFF))
        except OSError:
            pass                        # read() finds out, and says it

    def tune(self, hz):
        self.center = int(hz)
        self._send(SET_FREQ, self.center)

    def set_gain(self, gain):
        self.gain = gain
        value = sdrset.gain_value(gain)
        self._send(SET_GAIN_MODE, 0 if value == "auto" else 1)
        if value != "auto":
            self._send(SET_GAIN, round(float(value) * 10))

    def set_ppm(self, ppm):
        self.ppm = int(ppm)
        self._send(SET_PPM, self.ppm)

    def set_bias(self, on):
        self.bias = bool(on)
        self._send(SET_BIAS, int(self.bias))

    def read(self):
        try:
            more = self.sock.recv(1 << 17)
        except (TimeoutError, socket.timeout):
            self.error = self.error or "No samples came for %d seconds" % QUIET_WAIT
            return b""
        except OSError as exc:
            self.error = self.error or "%s: %s" % (PIPE_STOPPED, exc.strerror or exc)
            return b""
        if not more:
            self.error = self.error or PIPE_STOPPED
        return more

    def close(self):
        self.closed = True
        sock = self.sock
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            sock.close()


class Stick(Net):
    """An RTL-SDR stick on this computer, through an rtl_tcp of our own."""

    uses_stick = True

    def __init__(self, index, center, rate, gain="auto", ppm=0, bias=False, model="", launcher=subprocess.Popen,
                 which=shutil.which, port=None):
        super().__init__("127.0.0.1", port or free_port(), center, rate, gain, ppm, bias)
        self.index, self.model, self.launcher, self.which = index, model, launcher, which
        self.words = "Stick %d" % (index + 1)
        self.low = HF_LOW_HZ if model else LOW_HZ
        self.process = None
        self.tail = deque(maxlen=12)
        self.driver_seen = model not in listen.DRIVER_SEEN
        self.began = time.monotonic()

    def command(self):
        args = [self.which(BINARY) or BINARY, "-a", self.host, "-p", str(self.port), "-d", str(self.index),
                "-f", str(self.center), "-s", str(self.rate), "-n", "60"]
        return args + (["-P", str(self.ppm)] if self.ppm else []) + (["-T"] if self.bias else [])

    def open(self):
        try:
            self.process = self.launcher(self.command(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                         stdin=subprocess.DEVNULL)
        except OSError as exc:
            self.error = "Could not start rtl_tcp: %s" % (exc.strerror or exc)
            return False
        if self.closed:                 # Stop came while it was starting
            self._end()
            return False
        threading.Thread(target=self._listen_to_it, daemon=True, name="receiver-words").start()
        end = time.monotonic() + OPEN_WAIT
        while time.monotonic() < end and not self.closed:
            try:
                self.sock = self.connect((self.host, self.port), timeout=1.0)
                break
            except OSError:
                if self.process.poll() is not None:
                    break               # it gave up, and has said why
                time.sleep(0.1)
        if self.sock is None:
            time.sleep(0.1)
            self.error = "" if self.closed else self.explain() or "rtl_tcp did not start"
            return False
        self.began = time.monotonic()
        return self._greet()

    def _listen_to_it(self):
        try:
            for raw in iter(self.process.stdout.readline, b""):
                line = raw.decode("utf-8", "replace").strip()
                if line:
                    self.tail.append(line)
                if listen.DRIVER_SEEN.get(self.model, "\0") in line:
                    self.driver_seen = True
        except (OSError, ValueError):
            pass

    def explain(self):
        lines = [line for line in self.tail if not line.lower().startswith(("found", "using device", "tuned to"))]
        return listen.explain(lines)

    @property
    def warning(self):
        """A Blog V4 with the wrong driver tunes to the wrong place, so what is seen is not what is there."""
        late = not self.driver_seen and time.monotonic() - self.began > listen.DRIVER_WAIT
        return "Blog V4 driver not confirmed: frequencies may be wrong. Update the RTL-SDR tools" if late else ""

    def tune(self, hz):
        if self.model == "v3":
            direct = int(hz) < LOW_HZ
            if direct != self.direct and (direct or self.direct is not None):
                self._send(SET_DIRECT, 2 if direct else 0)
            self.direct = direct
        super().tune(hz)

    def read(self):
        more = super().read()
        if not more and not self.closed and self.process is not None and self.process.poll() is not None:
            self.error = self.explain() or "The RTL-SDR stick stopped. Is it plugged in?"
        return more

    def close(self):
        super().close()
        self._end()

    def _end(self):
        process = self.process
        if process is None:
            return
        try:
            process.terminate()
            process.wait(timeout=listen.STOP_WAIT)
        except (OSError, subprocess.SubprocessError):
            try:
                process.kill()
                process.wait(timeout=1.0)
            except (OSError, subprocess.SubprocessError):
                pass


class Recording:
    """An IQ recording played as if it were on the air, over and over."""

    uses_stick = False
    fixed = True
    lag = 0.0
    warning = ""

    def __init__(self, path):
        self.path = Path(path)
        self.words = self.path.name
        self.error = ""
        self.closed = False
        self._reading = threading.Lock()
        try:
            self.file = wave.open(str(self.path), "rb")
        except (OSError, EOFError, wave.Error) as exc:
            raise ValueError("Not a recording this can play: it reads 8 and 16-bit WAV files of IQ samples") from exc
        width, self.rate = self.file.getsampwidth(), self.file.getframerate()
        why = ""
        if self.file.getnchannels() != 2 or width not in (1, 2):
            why = "That is a sound file, not IQ samples" if self.file.getnchannels() == 1 else \
                "Only 8 and 16-bit IQ recordings can be played"
        elif not 100_000 <= self.rate <= 20_000_000 or self.rate % dsp.BLOCKS:
            why = "That is a sound file, not IQ samples" if self.rate < 100_000 else \
                "This sample rate cannot be played"
        elif self.file.getnframes() < self.rate // 5:
            why = "That recording is too short"
        if why:
            self.file.close()
            raise ValueError(why)
        self.sample_bytes = 2 * width
        self.center = frequency_in(self.path.name)
        self.low, self.high = self.center - self.rate // 2, self.center + self.rate // 2
        self.seconds = self.file.getnframes() / float(self.rate)
        self.due = None

    def open(self):
        return True

    def decode(self, raw):
        if self.sample_bytes == 2:
            return dsp.from_u8(raw)
        return (np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0).view(np.complex64)

    def read(self):
        if self.closed:
            return b""
        count = self.rate // dsp.BLOCKS
        now = time.monotonic()
        self.due = max(self.due or now, now - 0.2) + 1.0 / dsp.BLOCKS
        time.sleep(max(0.0, self.due - now))
        try:
            with self._reading:
                if self.closed:
                    return b""
                raw = self.file.readframes(count)
                if len(raw) < count * self.sample_bytes:
                    self.file.rewind()
                    raw = self.file.readframes(count)
        except (OSError, ValueError, EOFError, wave.Error, AttributeError):
            self.error = "" if self.closed else "The recording could not be read"
            return b""
        return raw

    def position(self):
        try:
            return self.file.tell() / float(self.rate)
        except (OSError, ValueError, AttributeError):
            return 0.0

    def tune(self, hz):
        pass

    set_gain = set_ppm = set_bias = set_rate = tune

    def close(self):
        self.closed = True
        with self._reading:
            self.file.close()               # Windows deletes no file that is open


def frequency_in(name):
    """The frequency in a recording's name, as SDR++ and this app write it ("..._101100000Hz..."), or 0."""
    found = re.search(r"(\d{5,11})\s*Hz", name, re.I)
    return int(found.group(1)) if found else 0


def iq_name(folder, center, now=None):
    return Path(folder) / ("baseband_%dHz_%s.wav" % (center, time.strftime("%Y%m%d-%H%M%S", time.localtime(now))))


def sound_name(folder, hz, mode, now=None):
    return Path(folder) / ("listen_%s_%.3fMHz_%s.wav" % (time.strftime("%Y%m%d-%H%M%S", time.localtime(now)), hz / 1e6,
                                                         mode))


def fresh(path):
    """The same name, with a number when there is such a file already."""
    n, out = 2, path
    while out.exists():
        out = path.with_name("%s-%d%s" % (path.stem, n, path.suffix))
        n += 1
    return out


class IqWriter:
    """IQ samples to a 16-bit WAV file, on a thread of its own: a slow disk must not make the receiver stutter."""

    def __init__(self, folder, center, rate, wide):
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(folder).free < IQ_SPARE + rate * 4 * 5:
            raise OSError("Less than 1 GB of disk space is left")
        self.path, self.wide = fresh(iq_name(folder, center)), wide
        self.file = wave.open(str(self.path), "wb")
        self.file.setnchannels(2)
        self.file.setsampwidth(2)
        self.file.setframerate(rate)
        self.bytes = self.lost = 0
        self.error = ""
        self.queue = queue.Queue(maxsize=100)
        self.thread = threading.Thread(target=self._run, daemon=True, name="receiver-iq")
        self.thread.start()

    def put(self, raw):
        if self.error:
            return
        try:
            self.queue.put_nowait(raw)
        except queue.Full:
            self.lost += 1

    def _run(self):
        looked = 0
        while True:
            raw = self.queue.get()
            if raw is None:
                break
            if self.error:
                continue
            if not self.wide:
                raw = ((np.frombuffer(raw, dtype=np.uint8).astype(np.int16) - 128) * 256 + 128).astype("<i2").tobytes()
            try:
                self.file.writeframesraw(raw)
                self.bytes += len(raw)
                if self.bytes > IQ_LIMIT:
                    self.error = "The recording reached 4 GB, the most a WAV file holds"
                elif self.bytes - looked > 100_000_000:
                    looked = self.bytes
                    if shutil.disk_usage(self.path.parent).free < IQ_SPARE:
                        self.error = "The disk is nearly full"
            except (OSError, ValueError, struct.error) as exc:
                self.error = "Could not write the recording: %s" % (getattr(exc, "strerror", None) or exc)
        try:
            self.file.close()
        except (OSError, ValueError, struct.error, wave.Error):
            self.error = self.error or "The recording could not be finished"

    def close(self):
        self.queue.put(None)
        self.thread.join(timeout=5.0)
        return self.path


class Speaker:
    """The sound player, fed from a short queue: it drops what comes too fast instead of falling behind."""

    def __init__(self, launcher=subprocess.Popen, which=shutil.which):
        self.error = ""
        self.process = None
        self.queue = queue.Queue(maxsize=14)
        if not listen.has_sound(which):
            self.error = listen.NO_SPEAKER
            return
        try:
            self.process = listen.open_player(dsp.AUDIO_RATE, 2, which, launcher)
        except OSError as exc:
            self.error = "No sound: %s" % (exc.strerror or exc)
            return
        threading.Thread(target=self._run, daemon=True, name="receiver-sound").start()

    def play(self, data):
        if self.process is None or self.error:
            return
        try:
            self.queue.put_nowait(data)
        except queue.Full:
            pass

    def _run(self):
        pipe = self.process.stdin
        while True:
            data = self.queue.get()
            if data is None:
                return
            try:
                pipe.write(data)
                pipe.flush()
            except (OSError, ValueError):
                self.error = "The sound player stopped"
                return

    def close(self):
        if self.process is None:
            return
        try:
            self.queue.put_nowait(None)
        except queue.Full:
            pass
        try:
            self.process.terminate()            # first: a write that waits for the player would hold its pipe
            self.process.wait(timeout=1.0)
        except (OSError, subprocess.SubprocessError):
            try:
                self.process.kill()
            except OSError:
                pass
        try:
            self.process.stdin.close()
        except (OSError, ValueError):
            pass


class Scanner:
    """Steps through channels and stays where someone speaks. A whole window of the band is seen at once, so every
    channel inside it is judged from the same few spectra instead of tuning to them one by one."""

    LOOKS = 3                   # spectra put together before a window is judged
    SILENT = 4.0                # seconds of a carrier with nothing on it: often the stick's own clock, not a station
    SAID = 0.03                 # sound louder than this is something being sent
    PASSED = 120.0              # how long a signal that did not end is passed over, unless it ends sooner

    def __init__(self, channels, trigger=12.0, linger=2.5, longest=15.0):
        self.channels = sorted(set(channels))
        self.trigger, self.linger = float(trigger), float(linger)
        self.longest = longest      # seconds on one signal before the scan goes on, or None for as long as it lasts
        self.locked = set()
        self.passed = {}            # Hz: until when it is passed over
        self.said = 0.0             # when something was last heard on the held channel
        self.windows = []
        self.window = 0
        self.after = -1             # the last channel looked at in this window
        self.held = None            # the channel it stays on
        self.level = -200.0
        self.heard = self.since = 0.0
        self.rows = []
        self.log = deque(maxlen=200)        # what was heard: {"at", "hz", "name", "over", "seconds"}
        self.rate = None
        self.ask = ""               # "skip" or "lock": pressed on the page, done at the next spectrum

    def plan(self, rate):
        """Windows as wide as the receiver sees well: (centre, first channel, one past the last)."""
        self.rate, self.windows, first = rate, [], 0
        span = rate * USABLE
        for i in range(1, len(self.channels) + 1):
            if i == len(self.channels) or self.channels[i][0] - self.channels[first][0] > span:
                middle = (self.channels[first][0] + self.channels[i - 1][0]) // 2
                # A little to the side, so that no channel sits on the middle, where some sticks have a false signal.
                self.windows.append((middle + 37_000, first, i))
                first = i
        self.window, self.after = 0, -1

    def center(self):
        return self.windows[self.window][0]

    def _level(self, row, center, i):
        hz, _mode, width, _name = self.channels[i]
        spacing = self.rate / float(len(row))
        middle = len(row) / 2.0 + (hz - center) / spacing
        reach = max(1.0, width * 0.4 / spacing)
        low, high = int(max(0, middle - reach)), int(min(len(row), middle + reach + 1))
        return float(row[low:high].max()) if high > low else -200.0

    def skip(self, now, lock=False):
        """On to the next one; lock: and never stop there again in this scan."""
        if self.held is not None:
            if lock:
                self.locked.add(self.channels[self.held][0])
            self._leave(now)

    def hear(self, loud, now):
        """How loud the held channel is, before anything evens it out."""
        if loud >= self.SAID:
            self.said = now

    def _endless(self, now):
        """Why to go on although the signal is still there, or ""."""
        if self.channels[self.held][1] in ("am", "fm") and now - max(self.since, self.said) > self.SILENT:
            return "nothing on it"
        return "still on" if self.longest is not None and now - self.since > self.longest else ""

    def _leave(self, now):
        entry = self.log[-1] if self.log else None
        if entry is not None:
            entry["seconds"] = max(0.1, self.heard - self.since)
            entry["done"] = True
        self.after, self.held = self.held, None
        self.rows = []

    def step(self, row, center, now):
        """A new spectrum. Returns the channel to listen to from now on, or None while it looks on."""
        if self.ask:
            self.skip(now, self.ask == "lock")
            self.ask = ""
        if center != self.center():
            self.rows = []
            return self.held
        floor = dsp.floor_of(row)
        if self.held is not None:
            self.level = self._level(row, center, self.held) - floor
            if self.level >= self.trigger - 3.0:
                self.heard = now
                why = self._endless(now)
                if why:
                    self.passed[self.channels[self.held][0]] = now + self.PASSED
                    self.log[-1]["why"] = why
                    self._leave(now)
            elif now - self.heard > self.linger:
                self._leave(now)
            return self.held
        self.rows.append(row)
        if len(self.rows) < self.LOOKS:
            return None
        row = np.max(self.rows, axis=0)
        self.rows = []
        _center, first, end = self.windows[self.window]
        floor = dsp.floor_of(row)
        levels = {i: self._level(row, center, i) - floor for i in range(first, end)
                  if self.channels[i][0] not in self.locked}
        for i in list(levels):
            until = self.passed.get(self.channels[i][0])
            if until is None:
                continue
            if now >= until or levels[i] < self.trigger - 3.0:
                del self.passed[self.channels[i][0]]        # it ended, so the next one there is new
            else:
                del levels[i]
        for i in range(max(first, self.after + 1), end):
            if levels.get(i, -200.0) < self.trigger:
                continue
            # A strong station reaches into the channels beside it: it is the strongest of them that is meant.
            reach = self.channels[i][2]
            near = [j for j in range(i, end) if self.channels[j][0] - self.channels[i][0] <= reach and j in levels]
            best = max(near, key=levels.get)
            self.held, self.level, self.heard, self.since = best, levels[best], now, now
            hz, _mode, _width, name = self.channels[best]
            self.log.append({"at": time.time(), "hz": hz, "name": name, "over": levels[best], "seconds": 0.0,
                             "done": False})
            return best
        self.window, self.after = (self.window + 1) % len(self.windows), -1
        return None


class Receiver:
    """One source of samples, looked at and listened to. state: idle, starting, running, stopped or failed."""

    def __init__(self, source, vfo=None, mode="fm", width=None, squelch=None, volume=70, *, tau=75e-6, america=True,
                 launcher=subprocess.Popen, which=shutil.which, size=8192, sound=True):
        self.source, self.rate = source, source.rate
        self.center = source.center             # where the samples being worked on are from
        self.want_center = source.center
        self.vfo = int(vfo if vfo is not None else source.center)
        self.mode, self.width = mode, dsp.clean_width(mode, width)
        self.squelch = squelch                  # dB of full scale, or None for always open
        self.volume, self.muted = volume, False
        self.stereo, self.reduce_noise, self.steady = True, False, True
        self.tau, self.america = tau, america
        self.launcher, self.which, self.sound = launcher, which, sound
        self.state, self.error = "idle", ""
        self.power, self.open = -120.0, False
        self.level = 0.0
        self.lost = 0                           # samples thrown away because the computer was behind
        self.lost_at = 0.0
        self.size = size
        self.every = 2                          # one spectrum for this many blocks of 20 ms
        self.watched = True                     # whether anyone looks at the spectrum
        self.rows = deque(maxlen=64)            # (number, centre, rate, dB)
        self.scanner = None
        self.scan_note = ""
        self.recording = self.iq = None
        self.iq_note = self.record_note = ""
        self.only_open = False                  # record nothing while the squelch is shut
        self.split = False                      # each signal goes to a file of its own
        self.made = 0                           # files kept since recording was pressed
        self.began = None                       # called with (path, Hz, mode) as a sound file begins
        self._into, self._shut_for, self._wav_hz = None, 0, 0
        self._held_back = deque()               # the newest sound of a signal, which may turn out to be its hiss
        self.started = time.monotonic()
        self._orders = {}
        self._demod = None
        self._wav = None
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._raw = deque()
        self._waiting = 0
        self._skip = 0                          # bytes to throw away: from before the sample rate was changed
        self._ready = threading.Condition()
        self._marks = deque()
        self._threads = []
        self._speaker = None

    # What the page asks for. Any thread may set these; the working thread carries them out.
    def set_center(self, hz):
        if not self.source.fixed:
            self.want_center = int(max(self.source.low, min(self.source.high, hz)))

    def tune(self, hz, keep_centered=False):
        """Listen at hz. The receiver itself only moves when hz is outside what it sees."""
        hz = int(max(self.source.low, min(self.source.high, hz)))
        moved = abs(hz - self.vfo) > self.width / 2.0
        self.vfo = hz
        if keep_centered or abs(hz - self.want_center) > self.rate * 0.46:
            self.set_center(hz)
        if moved and self._demod is not None:
            self._orders["forget"] = True

    def set_mode(self, mode, width=None):
        self.mode, self.width = mode, dsp.clean_width(mode, width)

    def set_width(self, width):
        self.width = dsp.clean_width(self.mode, width)

    def set_rate(self, rate):
        if not self.source.fixed and rate != self.rate:
            self._orders["rate"] = int(rate)

    def set_gain(self, gain):
        self._orders["gain"] = gain

    def set_ppm(self, ppm):
        self._orders["ppm"] = ppm

    def set_bias(self, on):
        self._orders["bias"] = on

    # Life
    def start(self):
        self.state, self.started = "starting", time.monotonic()
        for target, name in ((self._read, "receiver-read"), (self._work, "receiver-work")):
            thread = threading.Thread(target=target, daemon=True, name=name)
            self._threads.append(thread)
            thread.start()
        return True

    def stop(self):
        self._stop.set()
        with self._ready:
            self._ready.notify_all()
        self.source.close()
        for thread in self._threads:
            if thread is not threading.current_thread():
                thread.join(timeout=3.0)
        self.stop_recording()
        self.stop_iq()
        if self._speaker is not None:
            self._speaker.close()
        if self.state in ("starting", "running"):
            self.state = "stopped"

    def fail(self, words):
        """End it because of something found out elsewhere, such as an unplugged stick."""
        if self.state in ("starting", "running"):
            self.state, self.error = "failed", words
        self.stop()

    def _read(self):
        source = self.source
        try:
            opened = source.open()
        except Exception as exc:            # whatever a driver or a file does must end up in words on the page
            opened, source.error = False, "The receiver could not start: %s" % exc
        if self._stop.is_set():
            source.close()
            return
        if opened:
            self.state = "running"
            if self.sound:
                self._speaker = Speaker(self.launcher, self.which)
        while opened and not self._stop.is_set():
            raw = source.read()
            if not raw:
                break
            most = int(self.rate * source.sample_bytes * KEEP_SECONDS)
            with self._ready:
                if self._skip:
                    gone = min(self._skip, len(raw))
                    self._skip -= gone
                    raw = raw[gone:]
                self._raw.append(raw)
                self._waiting += len(raw)
                if self._waiting > most:
                    # Whole samples go, or I and Q would change places.
                    while self._waiting > most // 2 and len(self._raw) > 1:
                        gone = self._raw.popleft()
                        odd = len(gone) % source.sample_bytes
                        if odd:
                            self._raw[0] = gone[-odd:] + self._raw[0]
                            gone = gone[:-odd]
                        self._waiting -= len(gone)
                        self.lost += len(gone) // source.sample_bytes
                    self.lost_at = time.monotonic()
                self._ready.notify()
        if not self._stop.is_set():
            self.state, self.error = "failed", source.error or PIPE_STOPPED
            self._stop.set()
            source.close()
            with self._ready:
                self._ready.notify_all()
            self.stop_recording()
            self.stop_iq()
            if self._speaker is not None:
                self._speaker.close()

    def _take(self, size):
        """The next `size` bytes, or None when it is time to stop or nothing came for a moment."""
        with self._ready:
            if self._waiting < size:
                self._ready.wait(0.1)
            if self._waiting < size or self._stop.is_set():
                return None
            parts, have = [], 0
            while have < size:
                part = self._raw.popleft()
                if have + len(part) > size:
                    cut = size - have
                    self._raw.appendleft(part[cut:])
                    part = part[:cut]
                parts.append(part)
                have += len(part)
            self._waiting -= size
        return b"".join(parts)

    def _work(self):
        front = dsp.Front(self.rate)
        spectrum = dsp.Spectrum(self.size)
        reducer = dsp.NoiseReduction()
        size = front.hop * self.source.sample_bytes
        average = None
        done = 0                    # samples worked on
        sent, sent_at = self.source.center, 0.0
        number, due = 0, 0.0
        tau, stereo = self.tau, self.stereo
        while not self._stop.is_set():
            now = time.monotonic()
            if "rate" in self._orders and self.state == "running":
                self._change_rate(self._orders.pop("rate"))
                front, spectrum = dsp.Front(self.rate), dsp.Spectrum(self.size)
                size = front.hop * self.source.sample_bytes
                self._demod, done, average = None, 0, None
                sent = self.center = self.source.center
            for key, call in (("gain", self.source.set_gain), ("ppm", self.source.set_ppm),
                              ("bias", self.source.set_bias)):
                if key in self._orders:
                    call(self._orders.pop(key))
            if self.want_center != sent and now - sent_at >= TUNE_GAP and self.state == "running":
                sent, sent_at = self.want_center, now
                self.source.tune(sent)
                with self._ready:
                    waiting = self._waiting // self.source.sample_bytes
                self._marks.append((done + waiting + int(self.source.lag * self.rate), sent))
            raw = self._take(size)
            if raw is None:
                continue
            # Samples come in lumps (half a second of them at the lowest rate). They are worked through at the
            # pace they were made, so the waterfall flows and the sound has no gaps.
            due = max(due, now - 0.1) + 1.0 / dsp.BLOCKS
            if self._waiting < self.rate * self.source.sample_bytes * 0.6 and due > now:
                self._stop.wait(min(0.03, (due - now) * 0.97))
            with self._lock:
                if self.iq is not None:
                    self.iq.put(raw)
                    if self.iq.error:
                        self.iq_note = self.iq.error
                        threading.Thread(target=self.stop_iq, daemon=True, name="receiver-iq-end").start()
            block = self.source.decode(raw)
            done += len(block)
            while self._marks and self._marks[0][0] <= done:
                self.center = self._marks.popleft()[1]
            if self.steady:
                middle = complex(block.mean())
                average = middle if average is None else 0.95 * average + 0.05 * middle
                block = block - np.complex64(average)
            number += 1
            if self.watched or self.scanner is not None:
                if self.size != spectrum.size:
                    spectrum = dsp.Spectrum(self.size)
                spectrum.feed(block)
                if number % (2 if self.scanner is not None else self.every) == 0:
                    row = spectrum.row()
                    if row is not None:
                        self.rows.append((number, self.center, self.rate, row))
                        self._scan(row)
            offset = self.vfo - self.center
            demod = self._demod
            if demod is None or demod.mode != self.mode or (tau, stereo) != (self.tau, self.stereo):
                tau, stereo = self.tau, self.stereo
                demod = dsp.Demod(front, self.mode, self.width, offset, tau, stereo)
                self._demod, reducer = demod, dsp.NoiseReduction()
            demod.set_offset(offset)
            demod.set_width(self.width)
            if self._orders.pop("forget", None):
                demod.retuned()
            seen = front.push(block)
            heard = demod.feed(seen, self._opened) if abs(offset) < self.rate / 2.0 else None
            self.power, self.open = demod.power, heard is not None
            scanner = self.scanner
            if scanner is not None and heard is not None:
                scanner.hear(float(np.std(heard[0])), time.monotonic())
            self._hear(heard, reducer)

    def _change_rate(self, rate):
        self.stop_iq()                      # one file holds one rate
        self.source.set_rate(rate)
        with self._ready:
            self.rate = rate
            whole = self.source.sample_bytes
            self._skip = int(self.source.lag * rate) * whole
            self._skip += -(self._waiting + self._skip) % whole     # whole samples, or I and Q change places
            self._raw.clear()
            self._waiting = 0
            self._marks.clear()
        if self.scanner is not None:
            self.scanner.plan(rate)
            self.set_center(self.scanner.center())
        elif abs(self.vfo - self.want_center) + self.width / 2.0 > rate / 2.0:
            # Narrower than before, and the station was out at the side: it stays in view.
            aside = rate // 8 if self.width / 2.0 < rate * 0.35 else 0
            self.set_center(self.vfo - aside if self.vfo - aside >= LOW_HZ or self.vfo < LOW_HZ else self.vfo)

    def _opened(self, power):
        now = time.monotonic()
        scanner = self.scanner
        if scanner is not None:
            return scanner.held is not None and now - scanner.heard < 0.4
        if self.squelch is None:
            return True
        # Opens at the line, and closes 2 dB under it a moment later, so it does not chatter.
        if power >= self.squelch:
            self._open_until = now + 0.25
        elif self.open and power >= self.squelch - 2.0:
            self._open_until = now + 0.1
        return now < self._open_until

    _open_until = 0.0

    def _hear(self, heard, reducer):
        if heard is None:
            left = right = np.zeros(dsp.AUDIO_RATE // dsp.BLOCKS, dtype=np.float32)
            self.level = 0.0
        else:
            left, right = heard
            if self.reduce_noise and self.mode != "wbfm":
                left = right = reducer(left)
            self.level = min(1.0, float(np.sqrt(np.mean(left ** 2))) * 2.5)
        with self._lock:
            if self._into is not None:
                self._each_signal(heard is not None)
            if self._wav is not None and (heard is not None or not self.only_open and self._into is None):
                both = np.stack((left, right), axis=1) if self._wav.getnchannels() == 2 else left
                sound = (np.clip(both, -1.0, 1.0) * 32767).astype("<i2").tobytes()
                try:
                    if self._into is None:
                        self._wav.writeframes(sound)
                    else:
                        self._held_back.append(sound)
                        while len(self._held_back) > (HISS_SCAN if self.scanner is not None else HISS) * dsp.BLOCKS:
                            self._wav.writeframes(self._held_back.popleft())
                except (OSError, ValueError, struct.error, wave.Error):
                    self._close_wav()
        if self._speaker is not None:
            gain = 0.0 if self.muted else listen.volume_gain(self.volume)
            both = np.clip(np.stack((left, right), axis=1) * gain, -1.0, 1.0)
            self._speaker.play((both * 32767).astype("<i2").tobytes())

    # Scanning
    def scan(self, channels, trigger=12.0, linger=2.5, longest=15.0):
        """Look through (Hz, mode, width, name) channels. "" when it began, or why not."""
        inside = [c for c in channels if self.source.low <= c[0] <= self.source.high]
        if not inside:
            return "None of those channels are within reach of this receiver"
        scanner = Scanner(inside, trigger, linger, longest)
        scanner.plan(self.rate)
        if self.source.fixed:
            scanner.windows = [(self.source.center, 0, len(inside))]
        self.scanner = scanner
        self.set_center(scanner.center())
        return ""

    def stop_scan(self):
        self.scanner = None

    def _scan(self, row):
        scanner = self.scanner
        if scanner is None:
            return
        found = scanner.step(row, self.center, time.monotonic())
        if found is not None:
            hz, mode, width, _name = scanner.channels[found]
            if (self.vfo, self.mode, self.width) != (hz, mode, width):
                if self.vfo != hz:
                    self._orders["forget"] = True
                self.vfo, self.mode, self.width = hz, mode, width
        elif self.scanner is scanner:
            self.set_center(scanner.center())

    # Recording
    def record(self, folder):
        """Keep what is heard as a WAV file, or as one for each signal. Returns the file, or the folder of them."""
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        with self._lock:
            self.stop_recording()
            self.made = 0
            if self.split:
                self._into = self.recording = folder
            else:
                self._new_wav(folder)
            return self.recording

    def _new_wav(self, folder):
        hz, mode = self.vfo, self.mode
        path = fresh(sound_name(folder, hz, mode))
        out = wave.open(str(path), "wb")
        out.setnchannels(2 if mode == "wbfm" else 1)
        out.setsampwidth(2)
        out.setframerate(dsp.AUDIO_RATE)
        self._wav, self.recording, self._wav_hz, self._shut_for = out, path, hz, 0
        self.made += 1
        if self.began is not None:
            self.began(path, hz, mode)

    def _each_signal(self, heard):
        """Begin a file as a signal opens the squelch, and end it once it is over or another one is tuned."""
        if self._wav is not None:
            self._shut_for = 0 if heard else self._shut_for + 1
            if self._shut_for > GAP * dsp.BLOCKS or heard and self.vfo != self._wav_hz:
                self._end_signal()
        if heard and self._wav is None:
            try:
                self._new_wav(self._into)
            except OSError as exc:
                self._into = self.recording = None
                self.record_note = "Recording stopped: %s" % (exc.strerror or exc)

    def _end_signal(self):
        if self._shut_for == 0:                 # cut off while it could be heard: there is no hiss to leave out
            try:
                self._wav.writeframes(b"".join(self._held_back))
            except (OSError, ValueError, struct.error, wave.Error):
                pass
        self._held_back.clear()
        path, short = self.recording, self._wav.getnframes() < SHORTEST * dsp.AUDIO_RATE
        self._close_wav()
        self.recording = self._into
        if short and path.exists():             # a click, not a signal
            self.made -= 1
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass

    def stop_recording(self):
        """End the recording. Returns its file, the folder when each signal had its own, or None when nothing was
        heard and so nothing was kept."""
        with self._lock:
            if self._into is not None:
                folder = self._into
                if self._wav is not None:
                    self._end_signal()
                self._into = self.recording = None
                return folder if self.made else None
            path = self.recording
            self._close_wav()
            return path if path is not None and path.exists() else None

    def _close_wav(self):
        if self._wav is not None:
            try:
                empty = not self._wav.getnframes()
                self._wav.close()
                if empty:
                    self.made -= 1
                    self.recording.unlink(missing_ok=True)      # nothing was heard: no file is left behind
            except (OSError, ValueError, struct.error, wave.Error):
                pass
        self._wav = self.recording = None

    def record_iq(self, folder):
        """Keep everything the receiver sees, to play again or to open in another program. Returns its path."""
        self.stop_iq()
        self.iq_note = ""
        writer = IqWriter(folder, self.center, self.rate, self.source.sample_bytes == 4)
        with self._lock:
            self.iq = writer
        return writer.path

    def stop_iq(self):
        with self._lock:
            writer, self.iq = self.iq, None
        return writer.close() if writer is not None else None

    # What there is to show
    def status(self):
        demod, speaker, scanner = self._demod, self._speaker, self.scanner
        now = time.monotonic()
        rds = demod.rds.info(self.america) if demod is not None and demod.rds is not None else {}
        return {"state": self.state, "error": self.error, "receiver": self.source.words, "center": self.center,
                "rate": self.rate, "vfo": self.vfo, "mode": self.mode, "width": self.width, "power": self.power,
                "open": self.open, "level": self.level, "stereo": bool(demod is not None and demod.has_stereo),
                "tone": demod.tone if demod is not None else None, "rds": rds,
                "sound": speaker.error if speaker is not None else "", "warning": self.source.warning,
                "behind": bool(self.lost_at) and now - self.lost_at < 5.0,
                "recording": str(self.recording) if self.recording else "",
                "recorded": self.made, "record_note": self.record_note,
                "iq": str(self.iq.path) if self.iq is not None else "",
                "iq_bytes": self.iq.bytes if self.iq is not None else 0,
                "scanning": scanner is not None, "held": scanner is not None and scanner.held is not None}
