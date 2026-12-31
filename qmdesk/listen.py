"""Listen: hear the radio with an RTL-SDR stick, receive only. rtl_fm (from the rtl-sdr package the installer adds)
tunes and demodulates; its sound goes through this module to the speaker, so the volume, the signal meter and a
recording all come from the same samples.

Nothing is ever sent: an RTL-SDR stick cannot transmit, and rtl_fm only receives. No Qt here.
"""

import math
import os
from pathlib import Path
import shutil
import subprocess
import threading
import time
import wave

from . import distro

BINARY = "rtl_fm"
INSTALL_HINT = "rtl_fm is missing. Install it with: " + distro.install("rtl-sdr")
NO_SPEAKER = "No sound player found. Install one with: " + distro.install("alsa-utils")
if os.name == "nt":
    from .windows_tools import PLAYER, missing as missing_tool
    INSTALL_HINT, NO_SPEAKER = missing_tool("rtl_fm"), PLAYER
CHUNK = 4096
STOP_WAIT = 2.0
LEVEL_FLOOR_DB = -60.0

# Modes: (words, rtl_fm -M, sample rate it sends audio at, extra rtl_fm options)
MODES = {
    "am": ("AM", "am", 24000, ()),
    "fm": ("FM (narrow)", "fm", 24000, ()),
    "wbfm": ("FM broadcast (wide)", "wbfm", 32000, ()),
    "usb": ("USB", "usb", 24000, ()),
    "lsb": ("LSB", "lsb", 24000, ()),
}
MODE_ORDER = ("am", "fm", "wbfm", "usb", "lsb")

# Presets: key -> (name, short name, frequencies in MHz, mode, squelch, what it is). A list of frequencies is
# scanned: rtl_fm hops along them and stays on one while the squelch is open.
PRESETS = {
    "air_guard": ("Air emergency 121.5", "Guard 121.5", ["121.5"], "am", 0,
                  "The international aircraft emergency channel. Quiet most of the time."),
    "airband": ("Airband scan 118–137 MHz", "Airband scan", ["118-137:25k"], "am", 60,
                "Every civil airband channel in turn: towers, approach, ATIS and pilots. Stops on any voice."),
    "air_custom": ("Airband channel", "Airband", ["119.1"], "am", 0,
                   "One airband channel: type your tower or ATIS frequency, as on an airport chart."),
    "noaa": ("NOAA weather radio", "Weather", ["162.400", "162.425", "162.450", "162.475", "162.500", "162.525",
                                               "162.550"], "fm", 40,
             "The seven US weather radio channels: the strongest one near you is picked up."),
    "marine16": ("Marine channel 16", "Marine 16", ["156.8"], "fm", 0,
                 "The marine calling and distress channel."),
    "marine": ("Marine scan", "Marine scan", ["156.8", "156.45", "157.1", "156.3", "156.65", "156.55", "157.05"], "fm",
               40, "Channels 16, 9, 22A, 6, 13, 11 and 21A: calling, Coast Guard, ships and bridges."),
    "frs": ("FRS / GMRS scan", "FRS/GMRS", ["462.5625", "462.5875", "462.6125", "462.6375", "462.6625", "462.6875",
                                            "462.7125", "467.5625", "467.5875", "467.6125", "467.6375", "467.6625",
                                            "467.6875", "467.7125", "462.55", "462.575", "462.6", "462.625", "462.65",
                                            "462.675", "462.7", "462.725"], "fm", 40,
            "The 22 family radio channels walkie-talkies use."),
    "ham2m": ("2 m calling 146.52", "2 m calling", ["146.52"], "fm", 30,
              "The amateur radio 2 metre simplex calling channel."),
    "fm_radio": ("FM radio", "FM radio", ["101.1"], "wbfm", 0,
                 "Broadcast FM: type the station, such as 101.1."),
    "custom": ("Any frequency", "Custom", ["446.0"], "fm", 0,
               "Any frequency from 24 to 1766 MHz, in the mode you pick."),
}
PRESET_ORDER = ("air_guard", "airband", "air_custom", "noaa", "marine16", "marine", "frs", "ham2m", "fm_radio",
                "custom")
GAINS = ("auto", "0", "10", "20", "30", "40", "49.6")
LOW_MHZ, HIGH_MHZ = 24.0, 1766.0

# The TV driver of the system is asked about first: librtlsdr says that it holds the stick and then, as with a
# stick another program has, that it could not claim it.
DRIVER_WORDS = ("kernel driver is active",)
BUSY_WORDS = ("usb_claim_interface", "resource busy", "error -6")
GONE_WORDS = ("no supported devices", "device not found", "failed to open")
DENIED_WORDS = ("usb_open error -3", "access denied", "insufficient permissions")


def parse_freqs(text):
    """"121.5", "162.4, 162.55" or "118-137:25k" (MHz) as rtl_fm -f values in Hz, or raises ValueError with words
    the user can act on."""
    out = []
    for part in str(text or "").replace(";", ",").split(","):
        part = part.strip().lower().replace("mhz", "").strip()
        if not part:
            continue
        if "-" in part:
            span, _, step = part.partition(":")
            low, _, high = span.partition("-")
            step_hz = _step(step or "25k")
            low_hz, high_hz = _hz(low), _hz(high)
            if high_hz <= low_hz:
                raise ValueError("A range goes from low to high, such as 118-137")
            if (high_hz - low_hz) / step_hz > 2000:
                raise ValueError("That range has too many channels to scan: use a bigger step, such as 118-137:25k")
            out.append("%d:%d:%d" % (low_hz, high_hz, step_hz))
        else:
            out.append(str(_hz(part)))
    if not out:
        raise ValueError("Type a frequency in MHz, such as 121.5")
    return out


def _hz(text):
    try:
        mhz = float(text)
    except ValueError:
        raise ValueError("%r is not a frequency. Type it in MHz, such as 121.5" % text.strip()) from None
    if not LOW_MHZ <= mhz <= HIGH_MHZ:
        raise ValueError("An RTL-SDR stick hears %d to %d MHz" % (LOW_MHZ, HIGH_MHZ))
    return int(round(mhz * 1e6))


def _step(text):
    text = text.strip().lower()
    scale = 1
    if text.endswith("k"):
        text, scale = text[:-1], 1000
    try:
        value = int(float(text) * scale)
    except ValueError:
        raise ValueError("The step after : is in kHz, such as 25k") from None
    if value < 1000:
        raise ValueError("The step after : is in kHz, such as 25k or 8.33k")
    return value


def words_for(freqs):
    """How a list of rtl_fm frequencies reads: "121.500 MHz", "7 channels" or "118.000–137.000 MHz"."""
    if len(freqs) == 1 and ":" not in freqs[0]:
        return "%.3f MHz" % (int(freqs[0]) / 1e6)
    if len(freqs) == 1:
        low, high, _step_hz = (int(x) for x in freqs[0].split(":"))
        return "%.3f–%.3f MHz" % (low / 1e6, high / 1e6)
    return "%d channels" % len(freqs)


def scanning(freqs):
    return len(freqs) > 1 or any(":" in f for f in freqs)


def command(index, freqs, mode="am", squelch=0, gain="auto", binary=BINARY, ppm=0, bias=False):
    """The rtl_fm command line. A scan needs a squelch, or it would never leave the first channel.
    ppm: the stick's frequency error; bias: switch the bias tee on (only for an rtl_fm that has the option)."""
    words, demod, rate, extra = MODES.get(mode, MODES["am"])
    args = [binary, "-d", str(index), "-M", demod]
    for freq in freqs:
        args += ["-f", freq]
    if mode != "wbfm":
        args += ["-s", str(rate)]
    squelch = int(squelch or 0)
    if scanning(freqs) and squelch <= 0:
        squelch = 40
    if squelch > 0:
        args += ["-l", str(squelch)]
    if gain not in (None, "", "auto"):
        args += ["-g", str(gain)]
    if ppm:
        args += ["-p", str(int(ppm))]
    if bias:
        args += ["-T"]
    args += list(extra) + ["-"]
    return args


def rate_of(mode):
    return MODES.get(mode, MODES["am"])[2]


def find_player(which=shutil.which):
    """A command that plays raw signed 16-bit mono sound from its input, as a function of the sample rate."""
    if which("paplay"):
        return lambda rate: [which("paplay"), "--raw", "--rate=%d" % rate, "--format=s16le", "--channels=1",
                             "--client-name=Quartermaster Desktop", "--stream-name=Listen"]
    if which("pw-cat"):
        return lambda rate: [which("pw-cat"), "--playback", "--rate", str(rate), "--format", "s16", "--channels",
                             "1", "-"]
    if which("aplay"):
        return lambda rate: [which("aplay"), "-q", "-t", "raw", "-f", "S16_LE", "-r", str(rate), "-c", "1"]
    if which("ffplay"):
        return lambda rate: [which("ffplay"), "-nodisp", "-autoexit", "-loglevel", "error", "-f", "s16le",
                             "-ar", str(rate), "-ch_layout", "mono", "-i", "pipe:0"]
    return None


def lacks(which=shutil.which):
    """What is missing before this can start, in words that say how to install it, or ""."""
    if not which(BINARY):
        return INSTALL_HINT
    return "" if find_player(which) is not None else NO_SPEAKER


def pick_stick(count, aircraft=False, sensors=None):
    """Which stick to listen with: (index, "") or (None, why not). aircraft: stick 0 is listening for aircraft now;
    sensors: the index rtl_433 has now, or None. The last free stick is taken, so the first stays for aircraft."""
    if count <= 0:
        return None, "Plug in an RTL-SDR stick to listen."
    used = set()
    if aircraft:
        used.add(0)
    if sensors is not None:
        used.add(sensors)
    free = [i for i in range(count) if i not in used]
    if free:
        return free[-1], ""
    if aircraft and sensors is not None:
        return None, "Both sticks are busy, with aircraft and sensors. Stop one of them to listen."
    if aircraft:
        return None, "The only RTL-SDR stick is listening for aircraft. Stop it on the Aircraft page, or plug in a " \
                     "second stick."
    return None, "The only RTL-SDR stick is listening for sensors. Stop Sensors first, or plug in a second stick."


def level_of(samples):
    """0 to 1 from the loudness of a block of samples: -60 dBFS and quieter is 0."""
    import numpy as np
    if samples.size == 0:
        return 0.0
    rms = float(np.sqrt(np.mean(samples.astype(np.float32) ** 2))) / 32768.0
    db = 20 * math.log10(rms) if rms > 0 else LEVEL_FLOOR_DB
    return max(0.0, min(1.0, (db - LEVEL_FLOOR_DB) / -LEVEL_FLOOR_DB))


def volume_gain(volume):
    """0 to 100 as a gain: 70 plays as it comes, 100 nearly doubles it, and the curve follows the ear."""
    volume = max(0, min(100, int(volume)))
    return (volume / 70.0) ** 2 if volume else 0.0


def recording_name(folder, freqs, mode, now=None):
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
    first = freqs[0].split(":")[0]
    return Path(folder) / ("listen_%s_%.3fMHz_%s%s.wav" % (stamp, int(first) / 1e6, mode,
                                                         "_scan" if scanning(freqs) else ""))


class Listener:
    """One rtl_fm, its sound pumped to a player. state: idle, running, stopped, failed or missing."""

    def __init__(self, index, freqs, mode="am", squelch=0, gain="auto", volume=70, launcher=subprocess.Popen,
                 which=shutil.which, ppm=0, bias=False):
        self.index, self.freqs, self.mode, self.squelch, self.gain, self.ppm = index, list(freqs), mode, squelch, \
            gain, ppm
        self.bias = bias
        self.launcher, self.which = launcher, which
        self.volume = volume
        self.muted = False
        self.state, self.error = "idle", ""
        self.level = 0.0            # how loud the last block was, 0 to 1
        self.heard_at = None        # monotonic time sound last came through the squelch
        self.started = None
        self.bytes = 0
        self.recording = None       # the WAV file being written, or None
        self._wav = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._radio = self._player = None
        self._threads = []
        self._tail = []

    @property
    def label(self):
        return "%s %s" % (words_for(self.freqs), MODES.get(self.mode, MODES["am"])[0])

    def start(self):
        why = lacks(self.which)
        if why:
            self.state, self.error = "missing", why
            return False
        binary, player = self.which(BINARY), find_player(self.which)
        rate = rate_of(self.mode)
        try:
            self._radio = self.launcher(command(self.index, self.freqs, self.mode, self.squelch, self.gain, binary,
                                                self.ppm, self.bias),
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL)
        except OSError as exc:
            self.state, self.error = "failed", "Could not start rtl_fm: %s" % (exc.strerror or exc)
            return False
        try:
            self._player = self.launcher(player(rate), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL)
        except OSError as exc:
            self._player = None
            self.error = "No sound: %s" % (exc.strerror or exc)
        self.state, self.started = "running", time.monotonic()
        for target, name in ((self._pump, "listen-sound"), (self._errors, "listen-errors")):
            thread = threading.Thread(target=target, daemon=True, name=name)
            thread.start()
            self._threads.append(thread)
        return True

    def set_volume(self, volume):
        self.volume = max(0, min(100, int(volume)))

    def set_muted(self, muted):
        """Mute only speaker playback; tuning, metering and WAV recording continue."""
        self.muted = bool(muted)

    def record(self, folder):
        """Start writing what is heard to a WAV file in folder. Returns its path."""
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        path = recording_name(folder, self.freqs, self.mode)
        out = wave.open(str(path), "wb")
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate_of(self.mode))
        with self._lock:
            self._close_wav()
            self._wav, self.recording = out, path
        return path

    def stop_recording(self):
        with self._lock:
            path = self.recording
            self._close_wav()
        return path

    def _close_wav(self):
        if self._wav is not None:
            try:
                self._wav.close()
            except (OSError, wave.Error):
                pass
        self._wav = self.recording = None

    def _pump(self):
        import numpy as np
        radio, player = self._radio, self._player
        stream = radio.stdout
        left = b""
        try:
            while not self._stop.is_set():
                chunk = stream.read1(CHUNK) if hasattr(stream, "read1") else stream.read(CHUNK)
                if not chunk:
                    break
                chunk, left = left + chunk, b""
                if len(chunk) % 2:
                    chunk, left = chunk[:-1], chunk[-1:]
                samples = np.frombuffer(chunk, dtype="<i2")
                self.bytes += len(chunk)
                level = level_of(samples)
                self.level = level
                if level > 0.05:
                    self.heard_at = time.monotonic()
                with self._lock:
                    if self._wav is not None:
                        try:
                            self._wav.writeframes(chunk)
                        except (OSError, wave.Error):
                            self._close_wav()
                if player is not None and player.stdin is not None:
                    gain = 0.0 if self.muted else volume_gain(self.volume)
                    out = chunk if abs(gain - 1.0) < 0.01 else \
                        np.clip(samples.astype(np.float32) * gain, -32767, 32767).astype("<i2").tobytes()
                    try:
                        player.stdin.write(out)
                    except (BrokenPipeError, OSError, ValueError):
                        player = None
                        self.error = self.error or "The sound player stopped"
        except (OSError, ValueError):
            pass
        finally:
            self.level = 0.0
            if not self._stop.is_set() and self.state == "running":
                self.state = "failed"
                self.error = self._explain() or "rtl_fm stopped"

    def _errors(self):
        stream = self._radio.stderr
        try:
            for raw in iter(stream.readline, b""):
                line = raw.decode("utf-8", "replace").strip()
                if line:
                    self._tail.append(line)
                    del self._tail[:-12]
        except (OSError, ValueError):
            pass

    def _explain(self):
        text = " ".join(self._tail).lower()
        if any(w in text for w in DRIVER_WORDS):
            return "The TV driver holds the stick. Run ./install.sh again to keep it off"
        if any(w in text for w in BUSY_WORDS):
            return "The RTL-SDR stick is busy with another program"
        if any(w in text for w in DENIED_WORDS):
            return "No permission to use the RTL-SDR stick. Unplug it and plug it in again, or log in again"
        if any(w in text for w in GONE_WORDS):
            return "The RTL-SDR stick was not found. Is it plugged in?"
        return self._tail[-1] if self._tail else ""

    def status(self):
        now = time.monotonic()
        return {"state": self.state, "error": self.error, "label": self.label, "level": self.level,
                "open": self.heard_at is not None and now - self.heard_at < 1.0, "index": self.index,
                "recording": str(self.recording) if self.recording else "", "scanning": scanning(self.freqs),
                "seconds": now - self.started if self.started else 0, "muted": self.muted}

    def stop(self):
        self._stop.set()
        if self.state == "running":
            self.state = "stopped"
        self.stop_recording()
        for proc in (self._radio, self._player):
            if proc is None:
                continue
            try:
                if proc is self._player and proc.stdin is not None:
                    proc.stdin.close()
            except OSError:
                pass
            try:
                proc.terminate()
                proc.wait(timeout=STOP_WAIT)
            except (OSError, subprocess.SubprocessError):
                try:
                    proc.kill()
                except OSError:
                    pass
        for thread in self._threads:
            thread.join(timeout=0.5)


def demo_launcher(seconds=None):
    """For the demo and tests: an rtl_fm that sends a quiet hiss with a tone now and then, and a player that takes
    anything. seconds: how much sound it sends at once and then stops; None sends it for ever, in real time."""
    import io

    class Endless:
        """Sound in real time until the fake rtl_fm is stopped."""

        def __init__(self, owner):
            self.owner, self.t = owner, 0

        def read1(self, size):
            import numpy as np
            if self.owner.ended:
                return b""
            count = max(1, size // 2)
            time.sleep(count / 24000.0)
            t = (self.t + np.arange(count)) / 24000.0
            self.t += count
            tone = (np.sin(2 * math.pi * 440 * t) * 6000 * ((t % 4) > 2)).astype("<i2")
            return tone.tobytes()

    class Fake:
        def __init__(self, args, **kwargs):
            self.args, self.ended = args, False
            self.stdin = io.BytesIO() if kwargs.get("stdin") == subprocess.PIPE else None
            if args and os.path.basename(args[0]) == BINARY:
                if seconds is None:
                    self.stdout = Endless(self)
                else:
                    import numpy as np
                    t = np.arange(int(24000 * seconds)) / 24000.0
                    sound = (np.sin(2 * math.pi * 440 * t) * 6000 * (t > seconds / 2)).astype("<i2")
                    self.stdout = io.BytesIO(sound.tobytes())
                self.stderr = io.BytesIO(b"Found 1 device(s):\nTuned to 121500000 Hz.\n")
            else:
                self.stdout = self.stderr = None

        def terminate(self):
            self.ended = True

        def kill(self):
            self.ended = True

        def wait(self, timeout=None):
            return 0

    return Fake
