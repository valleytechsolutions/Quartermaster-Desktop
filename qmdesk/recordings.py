"""What Radio and the Waterfall recorded: the files in one folder, what is known about each, a picture of it, and
playing it. No radio is needed for any of this. No Qt here.

A recording is an ordinary WAV file. What a WAV file has no place for (the frequency as it was tuned, where it was
made, a name, a note, a star) is kept beside them in recordings.json; without that file, a recording is still
listed by what its name says.
"""

import json
from pathlib import Path
import re
import struct
import threading
import time
import wave

import numpy as np

from . import bookmarks, dsp, listen, receiver

SOUND, IQ = "sound", "iq"
NOTES = "recordings.json"
IQ_RATE = 100_000               # two channels at this rate or more are samples of the air, not stereo sound
SETTLED = 30.0                  # a file nobody wrote to for this long is not being recorded any more
LEAD = 0.35                     # sound handed to the player ahead of time
QUIET, QUIET_FOR = 0.012, 0.6   # a stretch this quiet, for this long, is passed over
MOST_READ = 24_000_000          # samples looked at for a picture, however long the recording


def in_name(name):
    """(Hz, mode) as far as a file's name tells them, as this app and SDR++ write it."""
    hz = receiver.frequency_in(name)
    found = re.search(r"_(\d+\.\d+)MHz(?:_([a-z]+))?", name)
    if found:
        hz = int(round(float(found.group(1)) * 1e6))
    mode = found.group(2) if found and found.group(2) in dsp.MODES else ""
    return hz, mode


def repair(path):
    """A recording cut off by a crash or a power cut says in its first bytes that it is empty: put its length right."""
    size = path.stat().st_size
    with open(path, "r+b") as f:
        head = f.read(44)
        if len(head) < 44 or head[:4] != b"RIFF" or head[36:40] != b"data":
            return False
        align = struct.unpack("<H", head[32:34])[0] or 1
        there = min((size - 44) // align * align, 0xFFFFFFFF - 36)
        if there <= 0 or struct.unpack("<I", head[40:44])[0] >= there:
            return False
        f.seek(4)
        f.write(struct.pack("<I", there + 36))
        f.seek(40)
        f.write(struct.pack("<I", there))
    return True


def look(path):
    """{"kind", "rate", "channels", "width", "seconds"} of a WAV file, or None when it cannot be read."""
    try:
        with wave.open(str(path), "rb") as f:
            rate, channels, width, frames = f.getframerate(), f.getnchannels(), f.getsampwidth(), f.getnframes()
    except (OSError, EOFError, wave.Error):
        return None
    if rate <= 0 or channels not in (1, 2) or width not in (1, 2):
        return None
    return {"kind": IQ if channels == 2 and rate >= IQ_RATE else SOUND, "rate": rate, "channels": channels,
            "width": width, "seconds": frames / float(rate)}


def called(hz, mode="", marks=()):
    """What is known to be on a frequency: a name from the frequency list, a channel of Radio, or its band."""
    if not hz:
        return ""
    reach = 60_000 if mode == "wbfm" else 3_000
    near = min((m for m in marks if abs(m["hz"] - hz) <= reach), key=lambda m: abs(m["hz"] - hz), default=None)
    if near is not None:
        return near["name"]
    band = bookmarks.band_at(hz)
    return band[2] if band is not None else ""


class Library:
    """The folder of recordings. Safe to use from the thread that records and the one that lists."""

    def __init__(self, folder, fix=None):
        self.folder = Path(folder)
        self.fix = fix
        self._lock = threading.RLock()
        self._seen = {}             # name: ((size, time), what look() found)
        self._notes = None

    # What is written down about each
    def _load(self):
        if self._notes is None:
            try:
                rows = json.loads((self.folder / NOTES).read_text("utf-8"))["recordings"]
                self._notes = {str(k): dict(v) for k, v in rows.items() if isinstance(v, dict)}
            except FileNotFoundError:
                self._notes = {}
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                self._notes = {}
                try:                # kept aside, not written over
                    (self.folder / NOTES).replace(self.folder / "recordings.broken.json")
                except OSError:
                    pass
        return self._notes

    def _save(self):
        fresh = self.folder / (NOTES + ".tmp")
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            fresh.write_text(json.dumps({"recordings": self._notes}, indent=1), "utf-8")
            fresh.replace(self.folder / NOTES)
        except OSError:
            return False
        return True

    def note(self, name, **what):
        """Write something down about a recording; an empty value is forgotten. False when it could not be kept."""
        with self._lock:
            row = self._load().setdefault(name, {})
            row.update(what)
            for key in [key for key, value in row.items() if value in ("", None, False)]:
                del row[key]
            if not row:
                del self._notes[name]
            return self._save()

    def begun(self, path, hz, mode, station="", scan=""):
        """A recording began: keep what its file has no place for."""
        what = {"hz": int(hz), "mode": mode, "station": station, "scan": scan}
        try:
            fix = self.fix() if self.fix is not None else {}
            if fix.get("valid"):
                what.update(lat=round(float(fix["latitude"]), 6), lon=round(float(fix["longitude"]), 6))
        except (KeyError, TypeError, ValueError):
            pass
        self.note(Path(path).name, **what)

    def rows(self, busy=()):
        """Every recording that can be read, newest first. busy: the files being written now, which are left out."""
        busy = {str(Path(b)) for b in busy if b}
        found = []
        try:
            paths = [p for p in self.folder.iterdir() if p.suffix.lower() == ".wav"]
        except OSError:
            paths = []
        with self._lock:
            notes = {k: dict(v) for k, v in self._load().items()} if paths else {}
        seen = {}
        for path in paths:
            if str(path) in busy:
                continue
            try:
                stat = path.stat()
                key = (stat.st_size, stat.st_mtime_ns)
                known = self._seen.get(path.name)
                if known is not None and known[0] == key:
                    what = known[1]
                else:
                    what = look(path)
                    if stat.st_size > 44 and (what is None or not what["seconds"]) and \
                            time.time() - stat.st_mtime > SETTLED and repair(path):
                        what = look(path)
                        stat = path.stat()
                        key = (stat.st_size, stat.st_mtime_ns)
                seen[path.name] = (key, what)
            except OSError:
                continue
            if what is None or not what["seconds"]:
                continue
            hz, mode = in_name(path.name)
            row = dict(what, path=str(path), name=path.name, size=stat.st_size, hz=hz, mode=mode,
                       ended=stat.st_mtime, began=began(path.name, stat.st_mtime - what["seconds"]),
                       title="", text="", star=False, station="", scan="", lat=None, lon=None)
            kept = notes.get(path.name, {})
            row.update({k: kept[k] for k in ("hz", "mode", "title", "text", "star", "station", "scan", "lat", "lon")
                        if k in kept})
            found.append(row)
        self._seen = seen
        self._forget({path.name for path in paths})
        return sorted(found, key=lambda r: (r["began"], r["name"]), reverse=True)

    def _forget(self, there):
        """Drop what was written about files that are gone, unless the person wrote some of it."""
        with self._lock:
            gone = [name for name, row in (self._notes or {}).items()
                    if name not in there and not row.keys() & {"title", "text", "star"}
                    and not (self.folder / name).exists()]
            for name in gone:
                del self._notes[name]
            if gone:
                self._save()

    def delete(self, name):
        """Delete a recording and what was written about it. OSError when it could not be."""
        path, end = self.folder / Path(name).name, time.monotonic() + 1.0
        while True:
            try:
                path.unlink(missing_ok=True)
                break
            except PermissionError:         # Windows: something has it open, such as the list being read just now
                if time.monotonic() > end:
                    raise
                time.sleep(0.02)
        with self._lock:
            if self._load().pop(name, None) is not None:
                self._save()


def began(name, otherwise):
    """When a recording was started: from its name, which a copied file keeps, or as told."""
    found = re.search(r"(?<!\d)(20\d{6}-\d{6})(?!\d)", name)
    if found:
        try:
            return time.mktime(time.strptime(found.group(1), "%Y%m%d-%H%M%S"))
        except (ValueError, OverflowError):
            pass
    return otherwise


# Pictures
def samples(raw, width):
    """WAV samples as floats from -1 to 1."""
    if width == 1:
        return (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    return np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0


def loudness(path, columns=600, stopped=lambda: False):
    """How loud each part of a sound recording is, 0 to 1. None when it was stopped."""
    with wave.open(str(path), "rb") as f:
        frames, width = f.getnframes(), f.getsampwidth()
        columns = max(1, min(columns, frames))
        out = np.zeros(columns, dtype=np.float32)
        most = max(256, MOST_READ // columns)
        for i in range(columns):
            if stopped():
                return None
            start, end = frames * i // columns, frames * (i + 1) // columns
            f.setpos(start)
            part = samples(f.readframes(min(end - start, most)), width)
            if len(part):
                out[i] = float(np.abs(part).max())
    return out


def waterfall(path, columns=400, lines=96, stopped=lambda: False):
    """An IQ recording as a picture: dB, time from left to right and the highest frequency on top. None when it was
    stopped."""
    size = 2048
    with wave.open(str(path), "rb") as f:
        frames, width = f.getnframes(), f.getsampwidth()
        columns = max(1, min(columns, frames // size))
        out = np.full((lines, columns), -120.0, dtype=np.float32)
        window = np.hanning(size).astype(np.float32)
        for i in range(columns):
            if stopped():
                return None
            start = frames * i // columns
            f.setpos(start)
            part = samples(f.readframes(min(size * 4, frames - start)), width)
            iq = part[0::2] + 1j * part[1::2]
            count = len(iq) // size
            if not count:
                continue
            power = np.abs(np.fft.fft(iq[:count * size].reshape(count, size) * window, axis=1)) ** 2
            row = np.fft.fftshift(power.mean(axis=0))
            edges = np.linspace(0, size, lines + 1).astype(int)
            strongest = np.maximum.reduceat(row, edges[:-1])
            out[:, i] = 10.0 * np.log10(strongest[::-1] / (size * size / 4.0) + 1e-12)
    return out


class Playback:
    """A sound recording being played. state: playing, paused, finished, stopped or failed."""

    def __init__(self, path, volume=70, skip_quiet=False, start=0.0, opener=None, clock=time.monotonic):
        self.path = Path(path)
        self.volume, self.skip_quiet = volume, skip_quiet
        self.clock = clock
        self.state, self.error = "playing", ""
        self.file = wave.open(str(self.path), "rb")
        self.rate, self.channels = self.file.getframerate(), self.file.getnchannels()
        self.length = self.file.getnframes() / float(self.rate)
        self._ask = threading.Condition()
        self._seek = start if 0.0 < start < self.length else None
        self._base, self._from = 0.0, None      # the place in the file, and since when it plays on from there
        self._given = 0.0                       # how far the player has been given sound
        self._stop = False
        if self.file.getsampwidth() != 2:
            self.file.close()
            raise ValueError("Only 16-bit sound can be played")
        try:
            self.player = (opener or open_player)(self.rate, self.channels)
        except OSError:
            self.file.close()
            raise
        self.thread = threading.Thread(target=self._run, daemon=True, name="recording-player")
        self.thread.start()

    # Any thread
    def position(self):
        with self._ask:
            return self._position()

    def _position(self):
        if self._seek is not None:
            return self._seek
        gone = 0.0 if self._from is None else self.clock() - self._from
        return max(0.0, min(self._base + gone, self._given))

    def pause(self):
        with self._ask:
            if self.state == "playing":
                self._base, self._from = self._position(), None
                self.state = "paused"

    def resume(self):
        with self._ask:
            if self.state == "paused":
                self.state = "playing"
                if self._seek is None:
                    self._seek = self._base         # what was already handed over has been played: from there again
                self._ask.notify_all()

    def seek(self, seconds):
        with self._ask:
            self._seek = max(0.0, min(float(seconds), max(0.0, self.length - 0.02)))
            self._ask.notify_all()

    def stop(self):
        with self._ask:
            self._stop = True
            if self.state in ("playing", "paused"):
                self.state = "stopped"
            self._ask.notify_all()
        self._end_player()
        if self.thread is not threading.current_thread():
            self.thread.join(timeout=2.0)

    @property
    def running(self):
        return self.state in ("playing", "paused")

    # The thread that plays
    def _run(self):
        step = max(1, self.rate // 50)
        still = 0.0
        try:
            while True:
                with self._ask:
                    while self.state == "paused" and not self._stop and self._seek is None:
                        self._ask.wait()
                    if self._stop:
                        return
                    if self._seek is not None:
                        self.file.setpos(min(int(self._seek * self.rate), self.file.getnframes()))
                        self._base = self._given = self._seek
                        self._from, self._seek, still = None, None, 0.0
                        continue
                    if self._from is None:
                        self._from = self.clock()
                raw = self.file.readframes(step)
                if not raw:
                    if self._wait(self._given + LEAD / 2):
                        continue            # a tap on the picture while the last of it played
                    with self._ask:
                        if self._stop:
                            return
                        if self.state == "playing" and self._seek is None:
                            self.state = "finished"
                            return
                    continue
                sound = np.frombuffer(raw, dtype="<i2").astype(np.float32)
                long = len(raw) / (2.0 * self.channels * self.rate)
                still = still + long if float(np.abs(sound).max(initial=0.0)) < QUIET * 32768.0 else 0.0
                with self._ask:
                    self._given += long
                    if self.skip_quiet and still > QUIET_FOR:
                        self._base += long
                        continue
                sound *= listen.volume_gain(self.volume)
                self.player.stdin.write(np.clip(sound, -32767, 32767).astype("<i2").tobytes())
                self.player.stdin.flush()
                self._wait(self._given - LEAD)
        except (OSError, ValueError, EOFError, wave.Error):
            with self._ask:
                if not self._stop:
                    self.state, self.error = "failed", "The sound stopped"
        finally:
            self.file.close()
            self._end_player()

    def _wait(self, until):
        """Wait until the recording has played up to there. True when something else was asked for meanwhile."""
        with self._ask:
            while not self._stop and self.state == "playing" and self._seek is None:
                left = until - (self._base + self.clock() - self._from)
                if left <= 0:
                    return False
                self._ask.wait(left)
            return self._stop or self._seek is not None or self.state != "playing"

    def _end_player(self):
        try:
            self.player.terminate()
            self.player.wait(timeout=1.0)
        except Exception:                   # a program that is gone already, or will not go: nothing more to do
            pass
        try:
            self.player.stdin.close()
        except (OSError, ValueError):
            pass


def open_player(rate, channels):
    return listen.open_player(rate, channels, quick=True)


class Silent:
    """A player for the demo: takes the sound and plays none."""

    def __init__(self, *_args):
        self.stdin = self

    def write(self, data):
        return len(data)

    def flush(self):
        pass

    close = terminate = flush

    def wait(self, timeout=None):
        return 0
