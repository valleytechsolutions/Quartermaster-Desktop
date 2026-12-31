"""Spectrum: what is on the air across a band, seen with an RTL-SDR stick. rtl_power (from the rtl-sdr package the
installer adds) steps the stick across the band and prints how strong each slice of it is; this module runs it, puts
its lines together into whole sweeps, keeps the strongest value each slice ever had, and finds the peaks.

Nothing is ever sent: an RTL-SDR stick cannot transmit, and rtl_power only measures. No Qt here.
"""

from collections import deque
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import threading
import time

import numpy as np

from . import distro, listen

BINARY = "rtl_power"
INSTALL_HINT = "rtl_power is missing. Install it with: " + distro.install("rtl-sdr")
if os.name == "nt":
    from .windows_tools import missing as missing_tool
    INSTALL_HINT = missing_tool("rtl_power")
LOW_HZ, HIGH_HZ = int(listen.LOW_MHZ * 1e6), int(listen.HIGH_MHZ * 1e6)
MAX_SPAN_HZ = 500_000_000    # wider than this, one sweep takes too long to be of use
MIN_SPAN_HZ = 20_000
MAX_BINS = 600               # slices across the chart: as many as a small screen can show
MIN_BIN_HZ = 1000
WHOLE_BIN_HZ = 1_000_000     # asked for slices this wide, rtl_power measures whole slices and no finer
HISTORY = 120                # sweeps kept for the waterfall
PEAK_OVER_DB = 6.0           # a peak stands this far above the noise floor
PEAK_REACH = 3               # ... and is the strongest slice among this many on each side
PEAKS = 8
CROP = "20%"                 # the edges of each step are thrown away, where the stick's filter rolls off
STOP_WAIT = 2.0
PASS_WAIT = 0.25             # told to stop once, rtl_power first finishes its pass across the band
UNPLUGGED = "The RTL-SDR stick was unplugged"

AUTO = "auto"                # a band with no one mode: Listen picks one by the frequency, as for your own range
NEW_OVER_DB = 10.0           # a signal this much stronger than the clean place had there is new
SWEEP_BANDS = ("sweep1", "sweep2", "sweep3")
# key, name, start MHz, end MHz, the mode Listen hears it in (None: nothing to hear), channel spacing in Hz
BANDS = (("fm", "FM radio", 88.0, 108.0, "wbfm", 100_000),
         ("air", "Airband", 118.0, 137.0, "am", 25_000),
         ("2m", "2 m ham", 144.0, 148.0, "fm", 5_000),
         ("marine", "Marine VHF", 156.0, 162.6, "fm", 25_000),
         ("weather", "Weather", 162.4, 162.55, "fm", 25_000),
         ("70cm", "70 cm ham", 420.0, 450.0, "fm", 12_500),
         ("ism433", "433 MHz ISM", 433.05, 434.79, "fm", 5_000),
         ("frs", "FRS / GMRS", 462.5, 467.8, "fm", 12_500),
         ("ism868", "868 MHz ISM", 863.0, 870.0, "fm", 5_000),
         ("ism915", "915 MHz ISM", 902.0, 928.0, "fm", 5_000),
         ("adsb", "ADS-B 1090", 1085.0, 1095.0, None, 0),
         # Counter-surveillance: wide sweeps for a hidden transmitter (a bug, a tracker, a wireless camera). Mark
         # a room you trust as clean, then sweep the one you do not: what is new stands out (see Clean below).
         ("sweep1", "Bug sweep 1", 25.0, 525.0, AUTO, 0),
         ("sweep2", "Bug sweep 2", 525.0, 1025.0, AUTO, 0),
         ("sweep3", "Bug sweep 3", 1025.0, 1525.0, AUTO, 0))
CUSTOM = "custom"
BAND = {key: (name, lo, hi, mode, raster) for key, name, lo, hi, mode, raster in BANDS}


def band_range(key):
    """(start Hz, end Hz) of a band of the list."""
    _name, lo, hi, _mode, _raster = BAND[key]
    return int(round(lo * 1e6)), int(round(hi * 1e6))


def custom_range(start_mhz, end_mhz):
    """(start Hz, end Hz) from what was typed. ValueError says in plain words what is wrong with it."""
    try:
        lo, hi = float(str(start_mhz).replace(",", ".")), float(str(end_mhz).replace(",", "."))
    except ValueError:
        raise ValueError("Type a start and an end in MHz, such as 430 and 440.")
    if not (math.isfinite(lo) and math.isfinite(hi)):
        raise ValueError("Type a start and an end in MHz, such as 430 and 440.")
    lo_hz, hi_hz = int(round(lo * 1e6)), int(round(hi * 1e6))
    if lo_hz < LOW_HZ or hi_hz > HIGH_HZ:
        raise ValueError("An RTL-SDR stick tunes from %g to %g MHz." % (listen.LOW_MHZ, listen.HIGH_MHZ))
    if hi_hz <= lo_hz:
        raise ValueError("The end must be above the start.")
    if hi_hz - lo_hz > MAX_SPAN_HZ:
        raise ValueError("At most %d MHz at once: a wider look takes too long to be of use." % (MAX_SPAN_HZ // 10**6))
    if hi_hz - lo_hz < MIN_SPAN_HZ:
        raise ValueError("At least %d kHz from start to end." % (MIN_SPAN_HZ // 1000))
    return lo_hz, hi_hz


def bin_for(lo_hz, hi_hz):
    """How wide a slice is, in Hz: a round number (1, 2, 2.5 or 5 times a power of ten) that keeps a sweep to
    MAX_BINS slices at most."""
    want = max(float(MIN_BIN_HZ), (hi_hz - lo_hz) / float(MAX_BINS))
    step = 10 ** math.floor(math.log10(want))
    for times in (1, 2, 2.5, 5, 10):
        if step * times >= want - 1e-6:
            return int(round(step * times))
    return int(round(step * 10))


def cells_for(lo_hz, hi_hz, bin_hz=None):
    return max(1, int(math.ceil((hi_hz - lo_hz) / float(bin_hz or bin_for(lo_hz, hi_hz)) - 1e-9)))


def command(index, lo_hz, hi_hz, bin_hz=None, gain="auto", ppm=0, bias=False, binary=BINARY):
    """The rtl_power command line: one sweep a second, written as lines of text to its output."""
    args = [binary, "-d", str(index), "-f", "%d:%d:%d" % (lo_hz, hi_hz, bin_hz or bin_for(lo_hz, hi_hz)),
            "-i", "1", "-c", CROP]
    if gain not in (None, "", "auto"):
        args += ["-g", str(gain)]
    if ppm:
        args += ["-p", str(int(ppm))]
    if bias:
        args += ["-T"]
    return args + ["-"]


def parse_line(line):
    """(Hz low, Hz high, Hz step, the dB values) of one line rtl_power prints, or None for anything else.
    A line is: date, time, Hz low, Hz high, Hz step, samples, dB, dB, ..."""
    parts = line.strip().split(",")
    if len(parts) < 7:
        return None
    try:
        low, high, step = float(parts[2]), float(parts[3]), float(parts[4])
        values = np.array([float(x) for x in parts[6:]], dtype=float)
    except ValueError:
        return None
    if not (math.isfinite(low) and math.isfinite(high) and math.isfinite(step)) or high <= low or step <= 0:
        return None
    return low, high, step, values


class Sweeps:
    """Puts the lines of rtl_power, one for each step across the band, together into whole sweeps on one even row
    of slices. A new sweep begins when a line reaches the end of the band, or when the frequency goes back down."""

    def __init__(self, lo_hz, hi_hz, bin_hz=None):
        self.bin = bin_hz or bin_for(lo_hz, hi_hz)
        if self.bin >= WHOLE_BIN_HZ:
            # rtl_power then steps whole slices and stops at the last whole one: the band ends there, so that the
            # line that reaches it completes the sweep.
            hi_hz = lo_hz + max(1, int(hi_hz - lo_hz) // self.bin) * self.bin
        self.lo, self.hi = float(lo_hz), float(hi_hz)
        self.count = cells_for(lo_hz, hi_hz, self.bin)
        self.width = (self.hi - self.lo) / self.count
        self.freqs = self.lo + (np.arange(self.count) + 0.5) * self.width      # the middle of each slice, Hz
        self.current = None         # the last whole sweep, dB for each slice
        self.where = None           # where in each slice the strongest value was, Hz
        self.peak = None            # the strongest each slice ever was
        self.history = deque(maxlen=HISTORY)
        self.sweeps = 0
        self.progress = 0.0         # how far the sweep being made has come, 0 to 1
        self.swept_at = None
        self._lock = threading.Lock()
        self._begin()
        self._last_low = None

    def _begin(self):
        self._row = np.full(self.count, np.nan)
        self._at = np.full(self.count, np.nan)
        self._filled = False

    def feed(self, line):
        """Take one line. True when it completed a sweep."""
        parsed = parse_line(line)
        if parsed is None:
            return False
        low, high, step, values = parsed
        done = False
        if self._filled and self._last_low is not None and low <= self._last_low:
            done = self._finish()       # the frequency went back down: what was gathered is a whole sweep
        self._last_low = low
        # The values are the FFT bins around the frequency rtl_power tuned, which is the middle of the line: value
        # k of n lies at middle + (k - n / 2) steps. Counted from "Hz low" instead, every signal would read half
        # a step or a whole one too high. The last number of a line is the one before it said again: left out.
        count = values.size - 1 if values.size > 1 else 1
        middle = (low + high) / 2.0
        freqs = middle + (np.arange(count) - count / 2.0) * step if count > 1 else np.full(1, middle)
        values = values[:count]
        keep = np.isfinite(values) & (freqs >= self.lo) & (freqs < self.hi)
        if keep.any():
            freqs, values = freqs[keep], values[keep]
            cells = np.minimum(((freqs - self.lo) / self.width).astype(int), self.count - 1)
            np.fmax.at(self._row, cells, values)        # the strongest value that falls in each slice
            best = values >= self._row[cells]
            self._at[cells[best]] = freqs[best]
            self._filled = True
        self.progress = max(0.0, min(1.0, (high - self.lo) / (self.hi - self.lo)))
        if self._filled and high >= self.hi - self.width * 0.5:
            done = self._finish() or done
        return done

    def _finish(self):
        row, at = self._row, self._at
        self._begin()
        self.progress = 0.0
        valid = np.isfinite(row)
        if not valid.any():
            return False
        if not valid.all():
            # A slice nothing fell in takes what its neighbours had.
            row = np.interp(np.arange(self.count), np.flatnonzero(valid), row[valid])
            at = np.where(valid, at, self.freqs)
        with self._lock:
            self.current, self.where = row, at
            self.peak = row.copy() if self.peak is None else np.maximum(self.peak, row)
            self.history.append(row)
            self.sweeps += 1
            self.swept_at = time.time()
        return True

    def reset_peaks(self):
        with self._lock:
            self.peak = None if self.current is None else self.current.copy()

    def snapshot(self):
        """(current, peak, the sweeps of the waterfall oldest first, how many sweeps so far), safe to draw from."""
        with self._lock:
            return self.current, self.peak, list(self.history), self.sweeps

    def peaks(self, limit=PEAKS):
        with self._lock:
            row, where = self.current, self.where
        return find_peaks(row, where if where is not None else self.freqs, limit)


def noise_floor(row):
    """The level most of the band sits at: the middle value of the sweep."""
    return float(np.median(row)) if row is not None and len(row) else None


def find_peaks(row, freqs, limit=PEAKS, over=PEAK_OVER_DB, reach=PEAK_REACH):
    """The strongest signals of a sweep, strongest first: [{"hz", "db", "over" (dB above the noise floor),
    "cell"}]. A peak is the strongest slice among its neighbours and stands well clear of the floor."""
    if row is None or len(row) < 3:
        return []
    floor = noise_floor(row)
    found, taken = [], np.zeros(len(row), dtype=bool)
    for i in np.argsort(row)[::-1]:
        if row[i] - floor < over or len(found) >= limit:
            break
        a, b = max(0, i - reach), min(len(row), i + reach + 1)
        if row[i] < row[a:b].max() or taken[a:b].any():
            continue                    # the shoulder of a stronger signal beside it
        taken[i] = True
        found.append({"hz": float(freqs[i]), "db": float(row[i]), "over": float(row[i] - floor), "cell": int(i)})
    return found


def new_signals(row, clean, freqs, limit=PEAKS, over=NEW_OVER_DB, reach=PEAK_REACH):
    """What is on the air now that was not in the clean place: signals at least `over` dB stronger than the clean
    sweep had at their frequency, and clear of the noise. Strongest rise first: [{"hz", "db", "over" (dB above the
    clean sweep), "cell"}]. The same shape as find_peaks, so the list shows either."""
    if row is None or clean is None or len(row) != len(clean) or len(row) < 3:
        return []
    floor = noise_floor(row)
    rise = np.asarray(row, dtype=float) - np.asarray(clean, dtype=float)
    found, taken = [], np.zeros(len(row), dtype=bool)
    for i in np.argsort(rise)[::-1]:
        if rise[i] < over or len(found) >= limit:
            break
        if row[i] - floor < PEAK_OVER_DB:
            continue                    # louder than the clean place, but still lost in the noise
        a, b = max(0, i - reach), min(len(row), i + reach + 1)
        if row[i] < row[a:b].max() or taken[a:b].any():
            continue
        taken[i] = True
        found.append({"hz": float(freqs[i]), "db": float(row[i]), "over": float(rise[i]), "cell": int(i)})
    return found


class Clean:
    """The sweeps of places marked clean, one for each range and slice width, kept in a small file so a room swept
    yesterday can be compared with today. What is kept is the strongest each slice was while it was marked (the
    peaks held), so a signal that comes and goes there is not taken for new."""

    def __init__(self, path=None):
        self.path = Path(path) if path else None
        self.kept = {}              # key -> {"saved": epoch, "db": [..]}
        if self.path is not None:
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    self.kept = {k: v for k, v in data.items() if isinstance(v, dict) and isinstance(v.get("db"), list)}
            except (OSError, ValueError):
                pass

    @staticmethod
    def key(lo, hi, bin_hz, count):
        return "%d-%d-%d-%d" % (int(lo), int(hi), int(bin_hz), int(count))

    def get(self, lo, hi, bin_hz, count):
        """(the clean sweep as an array, when it was marked) for this range, or (None, None)."""
        item = self.kept.get(self.key(lo, hi, bin_hz, count))
        if not item or len(item["db"]) != count:
            return None, None
        return np.asarray(item["db"], dtype=float), item.get("saved")

    def mark(self, lo, hi, bin_hz, row, now=None):
        self.kept[self.key(lo, hi, bin_hz, len(row))] = {"saved": now if now is not None else time.time(),
                                                         "db": [round(float(v), 2) for v in row]}
        self._save()

    def forget(self, lo, hi, bin_hz, count):
        if self.kept.pop(self.key(lo, hi, bin_hz, count), None) is not None:
            self._save()

    def _save(self):
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name("." + self.path.name)
            tmp.write_text(json.dumps(self.kept, separators=(",", ":")), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            pass


def snap(hz, raster=0):
    """The channel a peak belongs to: the nearest step of the band's channel spacing, or the nearest kHz."""
    raster = raster or 1000
    return int(round(hz / float(raster)) * raster)


def mhz_text(hz):
    """"121.5" or "462.5625": a frequency as Listen takes it."""
    text = ("%.4f" % (hz / 1e6)).rstrip("0")
    return text + "0" if text.endswith(".") else text


def tune_for(hz, band=CUSTOM):
    """(frequency text, mode) to hear a peak with Listen, or (None, None) for a band with nothing to hear."""
    if band in BAND and BAND[band][3] != AUTO:
        _name, _lo, _hi, mode, raster = BAND[band]
        if mode is None:
            return None, None
        return mhz_text(snap(hz, raster)), mode
    mhz = hz / 1e6
    mode = "wbfm" if 87.5 <= mhz <= 108.0 else "am" if 108.0 < mhz <= 137.0 else "fm"
    return mhz_text(snap(hz)), mode


def lacks(which=shutil.which):
    """What is missing before this can start, in words that say how to install it, or ""."""
    return "" if which(BINARY) else INSTALL_HINT


class Scan:
    """One rtl_power and the sweeps it has made. state: idle, running, stopped, failed or missing."""

    def __init__(self, index, lo_hz, hi_hz, gain="auto", ppm=0, bias=False, band=CUSTOM,
                 launcher=subprocess.Popen, which=shutil.which):
        self.index, self.lo, self.hi, self.gain, self.ppm, self.bias, self.band = index, int(lo_hz), int(hi_hz), \
            gain, ppm, bias, band
        self.launcher, self.which = launcher, which
        self.data = Sweeps(self.lo, self.hi)
        self.hi = int(self.data.hi)         # a very wide look ends on a whole slice
        self.state, self.error = "idle", ""
        self.started = None
        self.process = None
        self.port = None                    # the USB port its stick is on, when the one who started it knows
        self._tail = deque(maxlen=12)
        self._threads = []
        self._stop = threading.Event()

    def start(self):
        binary = self.which(BINARY)
        if not binary:
            self.state, self.error = "missing", INSTALL_HINT
            return False
        args = command(self.index, self.lo, self.hi, self.asked_bin(), self.gain, self.ppm, self.bias, binary)
        try:
            self.process = self.launcher(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                         stdin=subprocess.DEVNULL, text=True, bufsize=1)
        except OSError as exc:
            self.state, self.error = "failed", "Could not start rtl_power: %s" % (exc.strerror or exc)
            return False
        self.state, self.error, self.started = "running", "", time.monotonic()
        self._threads = [threading.Thread(target=target, args=(self.process,), daemon=True, name=name)
                         for target, name in ((self._read, "spectrum"), (self._errors, "spectrum-err"))]
        for thread in reversed(self._threads):      # what it says of trouble is listened for first
            thread.start()
        return True

    def asked_bin(self):
        """The slice rtl_power is asked for. The chart's own, or finer on a band that has channels: half the
        channel spacing at most, so that a signal is told from the channel beside it and "Listen at" names the
        right one. The chart keeps its slices and the strongest value's own frequency in each."""
        raster = BAND[self.band][4] if self.band in BAND else 0
        return max(MIN_BIN_HZ, min(self.data.bin, raster // 2)) if raster else self.data.bin

    def _read(self, process):
        try:
            for line in process.stdout:
                if self._stop.is_set():
                    break
                self.data.feed(line)
        except (OSError, ValueError):
            pass
        if not self._stop.is_set() and self.state == "running":
            # It ended by itself: the stick was pulled, or another program has it.
            for thread in self._threads[1:]:
                thread.join(timeout=0.5)        # so what it said last is all there to explain it
            self.state = "failed"
            self.error = self._explain() or "rtl_power stopped"

    def _errors(self, process):
        stream = process.stderr
        if stream is None:
            return
        try:
            for line in stream:
                line = line.strip()
                if line:
                    self._tail.append(line)
        except (OSError, ValueError):
            pass

    def _explain(self):
        text = " ".join(self._tail).lower()
        if any(w in text for w in listen.DRIVER_WORDS):
            return "The TV driver holds the stick. Run ./install.sh again to keep it off"
        if any(w in text for w in listen.BUSY_WORDS):
            return "The RTL-SDR stick is busy with another program"
        if any(w in text for w in listen.DENIED_WORDS):
            return "No permission to use the RTL-SDR stick. Unplug it and plug it in again, or log in again"
        if any(w in text for w in listen.GONE_WORDS):
            return "The RTL-SDR stick was not found. Is it plugged in?"
        return self._tail[-1] if self._tail else ""

    def stop(self):
        """Here and now: the stick is free when this returns."""
        self._stop.set()
        if self.state == "running":
            self.state = "stopped"
        process, self.process = self.process, None
        if process is not None:
            try:
                process.terminate()
                try:
                    process.wait(timeout=PASS_WAIT)
                except subprocess.TimeoutExpired:
                    # Told once, rtl_power finishes its pass across the band first, which takes seconds on a wide
                    # one. Told twice, it lets go at the next step.
                    process.terminate()
                    process.wait(timeout=STOP_WAIT)
            except subprocess.TimeoutExpired:
                try:
                    process.kill()
                    process.wait(timeout=STOP_WAIT)
                except (OSError, subprocess.TimeoutExpired):
                    pass
            except OSError:
                pass
        for thread in self._threads:
            if thread is not threading.current_thread():
                thread.join(timeout=STOP_WAIT)
        self._threads = []

    def fail(self, words):
        """Ended from outside, for a reason to tell: its stick was pulled, and rtl_power does not end by itself
        then (it goes on printing the last thing it measured)."""
        self.stop()
        self.state, self.error = "failed", words

    def status(self):
        data = self.data
        return {"state": self.state, "error": self.error, "index": self.index, "lo": self.lo, "hi": self.hi,
                "bin": data.bin, "cells": data.count, "sweeps": data.sweeps, "progress": data.progress,
                "band": self.band, "seconds": time.monotonic() - self.started if self.started else 0.0}

    def save(self, folder, now=None):
        """Write the last sweep and the peaks held as a CSV file (MHz, dB now, dB peak). Returns its path."""
        current, peak, _history, _count = self.data.snapshot()
        if current is None:
            raise ValueError("Nothing to save yet: wait for the first sweep.")
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime(now if now is not None else time.time()))
        path = folder / ("spectrum_%s.csv" % stamp)
        peak = current if peak is None else peak
        lines = ["frequency_mhz,db,peak_db"]
        lines += ["%.6f,%.2f,%.2f" % (hz / 1e6, db, top) for hz, db, top in zip(self.data.freqs, current, peak)]
        tmp = path.with_name("." + path.name)
        tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
        os.replace(tmp, path)
        return path


# Demo mode and tests: what rtl_power would print, with no radio.

class _DemoLines:
    def __init__(self, process):
        self.process, self.waiting = process, []

    def __iter__(self):
        return self

    def __next__(self):
        p = self.process
        if not self.waiting:
            if p.sweeps is not None and p.made >= p.sweeps:
                raise StopIteration
            if p.made and p.gap and p.stopped.wait(p.gap):
                raise StopIteration
            if p.stopped.is_set():
                raise StopIteration
            self.waiting = p.sweep_lines()
        return self.waiting.pop(0)


class DemoProcess:
    """Stands in for rtl_power: a noise floor with a slow ripple, a few steady carriers and a few that come and go,
    a whole sweep every second. sweeps: how many it makes before it ends by itself (None: until it is stopped)."""

    STEADY = ((0.08, 22.0), (0.27, 13.0), (0.41, 30.0), (0.63, 9.0), (0.86, 18.0))
    FLICKER = ((0.18, 16.0), (0.52, 11.0), (0.74, 20.0))
    FLOOR = -52.0
    HOPS = 6

    def __init__(self, args, sweeps=None, gap=1.0, seed=5, **_):
        self.args = list(args)
        self.sweeps, self.gap, self.made = sweeps, gap, 0
        self.rand = np.random.default_rng(seed)
        span = self.args[self.args.index("-f") + 1].split(":") if "-f" in self.args else ("88000000", "108000000",
                                                                                         "50000")
        self.lo, self.hi, self.bin = float(span[0]), float(span[1]), float(span[2])
        # As the real one: each step takes in a fifth more than it shows, and is cut into a power of two of bins
        # no wider than what was asked for. Slices of 1 MHz and up are measured whole, one value each.
        self.whole = self.bin >= WHOLE_BIN_HZ
        self.rate = (self.hi - self.lo) / self.HOPS / 0.8
        self.size = 2
        while self.rate / self.size > self.bin:
            self.size *= 2
        self.step = self.bin if self.whole else self.rate / self.size
        self.stopped = threading.Event()
        self.returncode = None
        self.on = [False] * len(self.FLICKER)
        self.stdout = _DemoLines(self)
        self.stderr = iter(())

    def carriers(self):
        span = self.hi - self.lo
        width = max(self.step * 1.4, span * 0.0035)
        for i, (_at, _db) in enumerate(self.FLICKER):
            if self.rand.random() < 0.35:
                self.on[i] = not self.on[i]
        both = list(self.STEADY) + [c for c, on in zip(self.FLICKER, self.on) if on]
        return [(snap(self.lo + at * span, 25_000 if span > 500_000 else 1000), db, width) for at, db in both]

    def _level(self, freqs, carriers):
        level = self.FLOOR + 1.2 * np.sin(5.0 * (freqs - self.lo) / (self.hi - self.lo) + self.made * 0.15) \
            + self.rand.normal(0.0, 0.7, freqs.size)
        for hz, db, width in carriers:
            level = np.maximum(level, self.FLOOR + (db + self.rand.normal(0.0, 0.6)) *
                               np.exp(-0.5 * ((freqs - hz) / width) ** 2))
        return level

    def sweep_lines(self):
        """One line for each step across the band, laid out as rtl_power lays its own out: "Hz low" and "Hz high"
        lie evenly around the frequency it tuned, the values are the FFT bins around that frequency (so the first
        lies half a bin or a whole one under "Hz low"), and the last value is said twice."""
        self.made += 1
        carriers = self.carriers()
        stamp = time.strftime("%Y-%m-%d, %H:%M:%S", time.gmtime())
        row = "%s, %d, %d, %.2f, %d, %s\n"
        if self.whole:
            lines = []
            for hop in range(int((self.hi - self.lo) // self.bin)):
                middle = self.lo + (hop + 0.5) * self.bin
                value = self._level(np.full(1, middle), carriers)[0]
                lines.append(row % (stamp, round(middle - self.bin / 2), round(middle + self.bin / 2), self.bin, 8,
                                    "%.2f, %.2f" % (value, value)))
            return lines
        size, first = self.size, int(self.size * 0.1)
        bins = np.arange(first, size - first) - size / 2.0
        half = int(self.rate * int(size * 0.8) / (size * 2))
        lines = []
        for hop in range(self.HOPS):
            middle = self.lo + (hop + 0.5) * (self.hi - self.lo) / self.HOPS
            part = self._level(middle + bins * self.step, carriers)
            values = ", ".join("%.2f" % v for v in part) + ", %.2f" % part[-1]
            lines.append(row % (stamp, round(middle - half), round(middle + half), self.step, 8, values))
        return lines

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        self.stopped.wait(timeout)
        if not self.stopped.is_set():
            raise subprocess.TimeoutExpired(BINARY, timeout)
        self.returncode = 0
        return 0

    def terminate(self):
        self.stopped.set()
        self.returncode = 0

    kill = terminate


def demo_launcher(sweeps=None, gap=1.0, seed=5):
    return lambda args, **kwargs: DemoProcess(args, sweeps=sweeps, gap=gap, seed=seed)
