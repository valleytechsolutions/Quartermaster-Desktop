"""Listen: hear the radio with an RTL-SDR stick, receive only. rtl_fm (from the rtl-sdr package the installer adds)
tunes and demodulates; its sound goes through this module to the speaker, so the volume, the signal meter and a
recording all come from the same samples.

Nothing is ever sent: an RTL-SDR stick cannot transmit, and rtl_fm only receives. No Qt here.
"""

import math
import os
import re
from pathlib import Path
import shutil
import subprocess
import threading
import time
import wave

from . import WINDOWS, distro

BINARY = "rtl_fm"
INSTALL_HINT = "rtl_fm is missing. Install it with: " + distro.install("rtl-sdr")
NO_SPEAKER = "No sound player found. Install one with: " + distro.install("alsa-utils")
if os.name == "nt":
    from .windows_tools import missing as missing_tool
    INSTALL_HINT = missing_tool("rtl_fm")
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
    "am_radio": ("AM broadcast", "AM radio", ["1.0"], "am", 0,
                 "Broadcast AM: type the station in MHz, such as 1.01 for 1010 AM. It needs an RTL-SDR Blog V3, V4 "
                 "or V4 Lite, or a HackRF, and a long wire antenna."),
    "custom": ("Any frequency", "Custom", ["446.0"], "fm", 0,
               "Any frequency from 24 to 1766 MHz, in the mode you pick. A receiver that hears shortwave goes lower."),
}
PRESET_ORDER = ("air_guard", "airband", "air_custom", "noaa", "marine16", "marine", "frs", "ham2m", "fm_radio",
                "am_radio", "custom")
GAINS = ("auto", "0", "10", "20", "30", "40", "49.6")
LOW_MHZ, HIGH_MHZ = 24.0, 1766.0
HF_LOW_MHZ = 0.5            # what an RTL-SDR Blog V3 (direct sampling), V4 or V4 Lite (upconverter) reaches
LOW_HZ = int(LOW_MHZ * 1e6)

NO_HF = "Below 24 MHz needs an RTL-SDR Blog V3, V4 or V4 Lite, or a HackRF"
MIXED_HF = "Listen below 24 MHz on its own, not in one scan with higher frequencies"
NO_DIRECT = "This rtl_fm cannot hear below 24 MHz with a Blog V3. Update the RTL-SDR tools"
NO_TUNE = "The receiver could not tune to this frequency"
NO_RATE = "The receiver could not set the sample rate this mode needs"
DRIVER_NOT_SEEN = {"v4": "Blog V4 driver not confirmed, so only static would play. Update the RTL-SDR tools for this "
                         "model, then check it on the Stick tab",
                   "v4l": "Blog V4 Lite driver not confirmed, so only static would play. Update the RTL-SDR tools for "
                          "this model, then check it on the Stick tab"}
DRIVER_SEEN = {"v4": "RTL-SDR Blog V4 Detected", "v4l": "RTL-SDR Blog V4 Lite Detected"}
DRIVER_WAIT = 8.0           # how long a V4's driver has to say its name before its sound is called static

# The TV driver of the system is asked about first: librtlsdr says that it holds the stick and then, as with a
# stick another program has, that it could not claim it.
DRIVER_WORDS = ("kernel driver is active",)
BUSY_WORDS = ("usb_claim_interface", "resource busy", "error -6")
GONE_WORDS = ("no supported devices", "device not found", "failed to open")
DENIED_WORDS = ("usb_open error -3", "access denied", "insufficient permissions")


def model_of(label):
    """"v3", "v4", "v4l" or "": which RTL-SDR Blog stick this is, from the name it gives itself on USB."""
    label = str(label or "").lower()
    if "blog" not in label:
        return ""
    if "v4l" in label or "v4 lite" in label:
        return "v4l"
    return "v4" if re.search(r"\bv4\b", label) else "v3" if re.search(r"\bv3\b", label) else ""


def below_hf(freqs):
    """Whether these rtl_fm frequencies are below what an ordinary stick tunes. ValueError when only some are."""
    low = [int(part) < LOW_HZ for freq in freqs for part in str(freq).split(":")[:2]]
    if any(low) and not all(low):
        raise ValueError(MIXED_HF)
    return bool(low) and all(low)


def setup_error(line):
    """A setting the receiver refused, in words, or "": rtl_fm goes on sending sound after it, and it is static."""
    low = str(line).lower()
    if "failed to set center freq" in low:
        return NO_TUNE
    return NO_RATE if "failed to set sample rate" in low else ""


def explain(lines):
    """Why an rtl-sdr program ended, in plain words, from the last lines it printed."""
    text = " ".join(lines).lower()
    if any(w in text for w in DRIVER_WORDS):
        return "The TV driver holds the stick. Run ./install.sh again to keep it off"
    if any(w in text for w in BUSY_WORDS):
        return "The RTL-SDR stick is busy with another program"
    if any(w in text for w in DENIED_WORDS):
        return "No permission to use the RTL-SDR stick. Unplug it and plug it in again, or log in again"
    if any(w in text for w in GONE_WORDS):
        return "The RTL-SDR stick was not found. Is it plugged in?"
    return lines[-1] if lines else ""


def has_direct2(binary, runner=subprocess.run):
    """Whether this rtl_fm can sample the Q branch, where a Blog V3 has its shortwave input. An older one would
    read "direct" as the other branch and hear nothing."""
    from . import sdrcheck
    return re.search(r"\bdirect2\b", sdrcheck.usage(binary, runner)) is not None


def parse_freqs(text, low=HF_LOW_MHZ, high=HIGH_MHZ, receiver="An RTL-SDR stick"):
    """"121.5", "162.4, 162.55" or "118-137:25k" (MHz) as rtl_fm -f values in Hz, or raises ValueError with words
    the user can act on."""
    out = []
    for part in str(text or "").replace(";", ",").split(","):
        part = part.strip().lower().replace("mhz", "").strip()
        if not part:
            continue
        if "-" in part:
            span, _, step = part.partition(":")
            first, _, last = span.partition("-")
            step_hz = _step(step or "25k")
            low_hz, high_hz = _hz(first, low, high, receiver), _hz(last, low, high, receiver)
            if high_hz <= low_hz:
                raise ValueError("A range goes from low to high, such as 118-137")
            if (high_hz - low_hz) / step_hz > 2000:
                raise ValueError("That range has too many channels to scan: use a bigger step, such as 118-137:25k")
            out.append("%d:%d:%d" % (low_hz, high_hz, step_hz))
        else:
            out.append(str(_hz(part, low, high, receiver)))
    if not out:
        raise ValueError("Type a frequency in MHz, such as 121.5")
    return out


def _hz(text, low, high, receiver):
    try:
        mhz = float(text)
    except ValueError:
        raise ValueError("%r is not a frequency. Type it in MHz, such as 121.5" % text.strip()) from None
    if not low <= mhz <= high:
        raise ValueError("%s hears %g to %g MHz" % (receiver, low, high))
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


def command(index, freqs, mode="am", squelch=0, gain="auto", binary=BINARY, ppm=0, bias=False, direct=False):
    """The rtl_fm command line. A scan needs a squelch, or it would never leave the first channel.
    ppm: the stick's frequency error; bias: switch the bias tee on (only for an rtl_fm that has the option);
    direct: sample the Q branch, which is how a Blog V3 hears below 24 MHz."""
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
    if direct:
        args += ["-E", "direct2"]
    args += list(extra) + ["-"]
    return args


def rate_of(mode):
    return MODES.get(mode, MODES["am"])[2]


def find_player(which=shutil.which, channels=1):
    """A command that plays raw signed 16-bit sound from its input, as a function of the sample rate."""
    count = str(channels)
    if which("paplay"):
        return lambda rate: [which("paplay"), "--raw", "--rate=%d" % rate, "--format=s16le", "--channels=" + count,
                             "--client-name=Quartermaster Desktop", "--stream-name=Listen"]
    if which("pw-cat"):
        return lambda rate: [which("pw-cat"), "--playback", "--rate", str(rate), "--format", "s16", "--channels",
                             count, "-"]
    if which("aplay"):
        return lambda rate: [which("aplay"), "-q", "-t", "raw", "-f", "S16_LE", "-r", str(rate), "-c", count]
    if which("ffplay"):
        return lambda rate: [which("ffplay"), "-nodisp", "-autoexit", "-loglevel", "error", "-f", "s16le",
                             "-ar", str(rate), "-ch_layout", "mono" if channels == 1 else "stereo", "-i", "pipe:0"]
    return None


def has_sound(which=shutil.which):
    """Whether something here can play sound: the app itself on Windows, one of the player programs elsewhere."""
    return WINDOWS or find_player(which) is not None


def open_player(rate, channels=1, which=shutil.which, launcher=subprocess.Popen, quick=False):
    """Something that plays what is written to its `stdin`, and is ended like a program. OSError says why not.
    quick: start with little sound in hand, where it comes evenly."""
    # A player program is a console program, and on Windows it brings a console window along.
    if WINDOWS and which is shutil.which:
        from . import winaudio
        return winaudio.Player(rate, channels)
    player = find_player(which, channels)
    if player is None:
        raise OSError(NO_SPEAKER)
    command = player(rate)
    name = os.path.basename(command[0])
    command += {"paplay": ["--latency-msec=200"], "aplay": ["--buffer-time=200000"]}.get(name, []) if quick else []
    return launcher(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def lacks(which=shutil.which):
    """What is missing before this can start, in words that say how to install it, or ""."""
    if not which(BINARY):
        return INSTALL_HINT
    return "" if has_sound(which) else NO_SPEAKER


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

    uses_stick = True           # it holds an RTL-SDR stick, so the other stick tools must reckon with it
    receiver = "Stick"

    def __init__(self, index, freqs, mode="am", squelch=0, gain="auto", volume=70, launcher=subprocess.Popen,
                 which=shutil.which, ppm=0, bias=False, model="", runner=subprocess.run):
        self.index, self.freqs, self.mode, self.squelch, self.gain, self.ppm = index, list(freqs), mode, squelch, \
            gain, ppm
        self.bias = bias
        self.model = model          # model_of() the stick: a V4 plays only once its own driver has said its name
        self.runner = runner
        self.rate = rate_of(mode)
        self._driver_seen = threading.Event()
        if model not in DRIVER_SEEN:
            self._driver_seen.set()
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
        binary = self.which(BINARY)
        try:
            direct = self.model == "v3" and below_hf(self.freqs)
        except ValueError as exc:
            self.state, self.error = "failed", str(exc)
            return False
        if direct and not has_direct2(binary, self.runner):
            self.state, self.error = "failed", NO_DIRECT
            return False
        try:
            self._radio = self.launcher(command(self.index, self.freqs, self.mode, self.squelch, self.gain, binary,
                                                self.ppm, self.bias, direct),
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL)
        except OSError as exc:
            self.state, self.error = "failed", "Could not start rtl_fm: %s" % (exc.strerror or exc)
            return False
        try:
            self._player = open_player(self.rate, which=self.which, launcher=self.launcher)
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
        out.setframerate(self.rate)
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
                empty = not self._wav.getnframes()
                self._wav.close()
                if empty:
                    self.recording.unlink(missing_ok=True)      # nothing was heard: no file is left behind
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
                if not self._driver_seen.is_set():
                    # A V4 with the wrong driver sends sound too, and it is static: it is neither played nor kept.
                    if self.started is not None and time.monotonic() - self.started > DRIVER_WAIT:
                        self._reject(DRIVER_NOT_SEEN[self.model])
                    continue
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
                # The words first: whoever sees that it failed finds out why.
                self.error = self._explain() or "rtl_fm stopped"
                self.state = "failed"

    def _errors(self):
        stream = self._radio.stderr
        try:
            for raw in iter(stream.readline, b""):
                line = raw.decode("utf-8", "replace").strip()
                if line:
                    self._tail.append(line)
                    del self._tail[:-12]
                    self._heed(line)
        except (OSError, ValueError):
            pass

    def _heed(self, line):
        """What rtl_fm says while it runs that decides whether its sound is worth hearing."""
        if DRIVER_SEEN.get(self.model, "\0") in line:
            self._driver_seen.set()
        why = setup_error(line)
        # A scan passes over a channel it could not tune to; one frequency that was refused is no reception.
        if why and not (why == NO_TUNE and scanning(self.freqs)):
            self._reject(why)

    def _reject(self, words):
        """End it from the inside: what comes out is not reception."""
        if self._stop.is_set():
            return
        self.state, self.error = "failed", words
        self._stop.set()
        self.level = 0.0
        self.stop_recording()
        self._end_processes()

    def _explain(self):
        return explain(self._tail)

    def status(self):
        now = time.monotonic()
        return {"state": self.state, "error": self.error, "label": self.label, "level": self.level,
                "open": self.heard_at is not None and now - self.heard_at < 1.0, "index": self.index,
                "receiver": self.receiver if not self.uses_stick else "Stick %d" % (self.index + 1),
                "checking": not self._driver_seen.is_set(),
                "recording": str(self.recording) if self.recording else "", "scanning": scanning(self.freqs),
                "seconds": now - self.started if self.started else 0, "muted": self.muted}

    def stop(self):
        self._stop.set()
        if self.state == "running":
            self.state = "stopped"
        self.stop_recording()
        self._end_processes()
        for thread in self._threads:
            if thread is not threading.current_thread():
                thread.join(timeout=0.5)

    def _end_processes(self):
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
