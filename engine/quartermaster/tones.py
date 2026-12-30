"""Alert tones: a small library of synthesized sounds, played one at a time with aplay off every scan thread.

The tone queue rules come from Dragon Detector (MIT, Valleytech Custom Solutions).
"""

import hashlib
import heapq
import importlib.util
import io
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import time
import wave

RATE = 22050
VOLUMES = {"high": 0.7, "medium": 0.4, "low": 0.2}
REPEAT_SECONDS, EXPIRE_SECONDS = 4.0, 10.0
PREEMPT, PREVIEW = 95, 1000
RETRY_SECONDS = (2.0, 10.0, 60.0)
PREPARE_MAX = 64
RETIRE_SECONDS = .25


def _seg(f0, f1, ms, kind="sine", level=1.0, curve="lin"):
    return (f0, f1, ms, kind, level, curve)


def _rest(ms):
    return (0, 0, ms, "sine", 0.0, "lin")


TONES = {
    "siren": ("Siren", [_seg(620, 1480, 600, "tri", 1.0, "exp"), _seg(1480, 620, 600, "tri", 1.0, "exp")]),
    "yelp": ("Yelp", [_seg(650, 1650, 170, "tri"), _seg(1650, 650, 170, "tri")] * 4),
    "chirp": ("Chirp", [_seg(2000, 3400, 55), _rest(45)] * 3 + [_seg(3300, 1900, 180, curve="exp")]),
    "shutter": ("Shutter", [_seg(0, 0, 10, "noise"), _rest(45), _seg(0, 0, 14, "noise", 0.8), _rest(70),
                            _seg(700, 2600, 320, "sine", 0.55, "exp")]),
    "ping": ("Ping", [_seg(2093, 2093, 180, "glass"), _seg(2637, 2637, 320, "glass")]),
    "blip": ("Blip", [_seg(880, 880, 50, level=0.55), _rest(35), _seg(1320, 1320, 70, level=0.55)]),
}
TONES["silent"] = ("Silent", [])
TONES["beep"] = ("Recon beep", [_seg(1760, 1760, 90, level=0.4), _rest(40), _seg(2349, 2349, 120, level=0.4)])
ORDER = ("siren", "yelp", "chirp", "shutter", "ping", "blip", "silent")


MY = "my:"
MY_SECONDS = 6.0
# Decode before an ordinary alert's ten-second queue deadline. A damaged or slow
# custom file must not hold the audio worker for longer than the alert can live.
MY_DECODE_TIMEOUT = 5.0
MY_RETRY_SECONDS = 60.0
MY_FALLBACK = "beep"
SOUNDS = "tones"        # the folder, next to logs
MY_LIMIT = 20
MY_BYTES = 4 * 1024 * 1024
MY_ENDINGS = (".wav", ".mp3")       # a WAV wins over an MP3 of the same name
# A name copied in by hand may hold any letters but no slashes, and may not start with a dot (a hidden file).
MY_NAME = re.compile(r"[^\x00-\x1f/\\.][^\x00-\x1f/\\]{0,47}")
_CUSTOM_CACHE = re.compile(r"my-v2-[0-9a-f]{16}-(?:high|medium|low)\.wav\Z")
_folder = None
_ffmpeg = []


class SoundCancelled(ValueError):
    """Preparation was intentionally cancelled; it is not a broken sound file."""


def use_folder(folder):
    """Where your own sounds are: the app's tones folder."""
    global _folder
    _folder = Path(folder) if folder else None


def folder():
    return _folder


def ffmpeg():
    """The ffmpeg that turns an MP3 into samples, looked for once, or None."""
    if not _ffmpeg:
        _ffmpeg.append(shutil.which("ffmpeg"))
    return _ffmpeg[0]


def my_name(text):
    """A file name made from what was typed, or "": letters, digits, spaces, dots, dashes and underscores."""
    text = re.sub(r"[^A-Za-z0-9 _.-]+", "", str(text or "")).strip(" ._-")[:32].strip()
    return text if MY_NAME.fullmatch(text) else ""


def my_files(where=None):
    """Your own sounds' files by name, at most MY_LIMIT, in the tones folder or where. An MP3 counts only when
    ffmpeg can play it."""
    where = Path(where) if where else _folder
    if where is None:
        return {}
    endings = MY_ENDINGS if ffmpeg() else MY_ENDINGS[:1]
    found = {}
    try:
        for path in where.iterdir():
            ending = path.suffix.lower()
            if ending in endings and MY_NAME.fullmatch(path.stem) and path.is_file():
                kept = found.get(path.stem)
                if kept is None or endings.index(ending) < endings.index(kept.suffix.lower()):
                    found[path.stem] = path
                    if len(found) > MY_LIMIT:
                        del found[max(found, key=lambda name: (name.lower(), name))]
    except OSError:
        return {}
    return {stem: found[stem] for stem in sorted(found, key=lambda stem: (stem.lower(), stem))[:MY_LIMIT]}


def my_path(tone):
    """The file of one of your sounds, or None when tone is not one, or its file is gone."""
    if _folder is None or not isinstance(tone, str) or not tone.startswith(MY):
        return None
    stem = tone[len(MY):]
    return my_files().get(stem) if MY_NAME.fullmatch(stem) else None


def my_tones():
    """Your own sounds, by name, in order."""
    return tuple(MY + stem for stem in my_files())


def known(tone):
    """A tone that can play: a built-in one, or one of your sounds whose file is there."""
    return tone in TONES or my_path(tone) is not None


def read_sound(path, *, cancel=None):
    """One of your sound files as read_wav gives it. An MP3 is played into a WAV by ffmpeg first."""
    if cancel is not None and cancel.is_set():
        raise SoundCancelled("sound preparation stopped")
    path = Path(path)
    if not path.is_file() or path.stat().st_size > MY_BYTES:
        raise ValueError("sound file is too large or not a regular file")
    if path.suffix.lower() == ".wav":
        return read_wav(path)
    command = ffmpeg()
    if command is None:
        raise ValueError("an MP3 needs ffmpeg")
    # A bounded temporary output avoids communicate() retaining arbitrary
    # decoder output or leaving a pipe-reader thread behind on Windows.
    with tempfile.TemporaryFile() as output:
        child = None
        try:
            child = subprocess.Popen([command, "-nostdin", "-v", "error", "-threads", "1", "-i", str(path),
                                      "-t", "%g" % MY_SECONDS, "-vn", "-ac", "1", "-ar", str(RATE),
                                      "-map_metadata", "-1", "-fs", str(MY_BYTES),
                                      "-threads", "1", "-f", "wav", "-"],
                                     stdout=output, stderr=subprocess.DEVNULL,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            deadline = time.monotonic() + MY_DECODE_TIMEOUT
            while child.poll() is None:
                if cancel is not None and cancel.is_set():
                    raise SoundCancelled("sound preparation stopped")
                if os.fstat(output.fileno()).st_size > MY_BYTES:
                    raise ValueError("decoded sound is too large")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired("ffmpeg", MY_DECODE_TIMEOUT)
                if cancel is not None:
                    cancel.wait(min(.05, remaining))
                else:
                    time.sleep(min(.05, remaining))
            if cancel is not None and cancel.is_set():
                raise SoundCancelled("sound preparation stopped")
            output.seek(0)
            data = output.read(MY_BYTES + 1)
            if child.returncode or not data or len(data) > MY_BYTES:
                raise ValueError("ffmpeg could not play it")
        except (OSError, subprocess.SubprocessError) as error:
            raise ValueError("ffmpeg could not play it") from error
        finally:
            if child is not None:
                try:
                    if child.poll() is None:
                        child.kill()
                    child.wait(timeout=.25)
                except (OSError, subprocess.SubprocessError):
                    pass
    # ffmpeg writes to a pipe, so its WAV header cannot say how long the sound is: read the samples after it.
    at = data.find(b"data", 12)
    if at < 0:
        raise ValueError("ffmpeg could not play it")
    header = bytearray(data[:at + 8])
    header[at + 4:at + 8] = (len(data) - at - 8).to_bytes(4, "little")
    header[4:8] = (len(data) - 8).to_bytes(4, "little")
    return read_wav(bytes(header) + data[at + 8:])


def choices():
    """Every tone to pick from, in order: the built-in ones, then your own, then Silent."""
    return ORDER[:-1] + my_tones() + ORDER[-1:]


def name(tone):
    if isinstance(tone, str) and tone.startswith(MY):
        return tone[len(MY):]
    return TONES.get(tone, ("?",))[0]


def read_wav(source):
    """A WAV file (a path or bytes) as samples from -1 to 1 at RATE, one channel, at most MY_SECONDS, the loudest
    sample at 1. Raises ValueError for anything that is not a short uncompressed WAV."""
    import numpy as np
    try:
        with wave.open(io.BytesIO(source) if isinstance(source, (bytes, bytearray)) else str(source), "rb") as w:
            channels, width, rate, frames = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
            if not 1 <= channels <= 2 or width not in (1, 2, 3, 4) or not 4000 <= rate <= 192000:
                raise ValueError("not a sound this can play")
            raw = w.readframes(min(frames, int(rate * MY_SECONDS) + 1))
    except (wave.Error, EOFError, OSError) as error:
        raise ValueError("not a WAV file") from error
    raw = raw[:len(raw) - len(raw) % (width * channels)]
    if width == 3:
        bytes3 = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3).astype(np.int64)
        values = bytes3[:, 0] | bytes3[:, 1] << 8 | bytes3[:, 2] << 16
        samples = (values - (values >> 23 << 24)).astype(float)
    else:
        samples = np.frombuffer(raw, dtype={1: np.uint8, 2: "<i2", 4: "<i4"}[width]).astype(float)
    if width == 1:
        samples -= 128
    samples = samples.reshape(-1, channels).mean(axis=1)
    if not len(samples):
        raise ValueError("an empty sound")
    if rate != RATE:
        count = max(1, int(len(samples) * RATE / rate))
        samples = np.interp(np.arange(count) * rate / RATE, np.arange(len(samples)), samples)
    samples = samples[:int(RATE * MY_SECONDS)]
    loudest = float(np.max(np.abs(samples)))
    if loudest <= 0:
        raise ValueError("a silent sound")
    samples = samples / loudest
    # A short fade at each end, so a cut-off sound never ends in a click.
    fade = min(len(samples) // 2, int(RATE * 0.01))
    if fade:
        ramp = np.linspace(0.0, 1.0, fade)
        samples[:fade] *= ramp
        samples[-fade:] *= ramp[::-1]
    return samples


def valid_selection(tone):
    """Keep a saved custom choice even when its file is temporarily missing."""
    return isinstance(tone, str) and (tone in TONES or
        tone.startswith(MY) and MY_NAME.fullmatch(tone[len(MY):]) is not None)


def render(tone, volume="high"):
    """The tone as signed 16-bit samples at RATE."""
    import numpy as np
    peak = 32767 * VOLUMES.get(volume, VOLUMES["high"])
    noise = np.random.default_rng(7)
    out, phase = [], 0.0
    for f0, f1, ms, kind, level, curve in TONES[tone][1]:
        n = int(RATE * ms / 1000)
        if n <= 0:
            continue
        t = np.arange(n) / n
        if kind == "noise":
            wave_ = noise.uniform(-1.0, 1.0, n)
        elif not f0:
            out.append(np.zeros(n))
            continue
        else:
            freq = f0 * (f1 / f0) ** t if curve == "exp" else f0 + (f1 - f0) * t
            angle = phase + np.cumsum(2 * math.pi * freq / RATE)
            phase = float(angle[-1]) % (2 * math.pi)
            if kind == "tri":
                wave_ = 2 / math.pi * np.arcsin(np.sin(angle))
            elif kind == "square":
                wave_ = np.where(np.sin(angle) >= 0, 1.0, -1.0)
            elif kind == "glass":
                wave_ = (np.sin(angle) + 0.35 * np.sin(2.76 * angle)) / 1.35 * np.exp(-5 * t)
            else:
                wave_ = np.sin(angle)
        fade = max(1, min(int(RATE * 0.004), n // 2))
        ramp = np.arange(n)
        envelope = np.minimum(1.0, np.minimum(ramp / fade, (n - ramp) / fade))
        out.append(wave_ * envelope * level)
    samples = np.concatenate(out) if out else np.zeros(0)
    return np.clip(samples * peak, -32767, 32767).astype("<i2")


def wav_bytes(tone, volume="high", *, cancel=None):
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(RATE)
        if isinstance(tone, str) and tone.startswith(MY):
            import numpy as np
            mine = my_path(tone)
            if mine is None:
                raise ValueError("custom sound is unavailable")
            samples = read_sound(mine, cancel=cancel)
            samples = np.clip(samples * (32767 * VOLUMES.get(volume, VOLUMES["high"])), -32767, 32767).astype("<i2")
        else:
            samples = render(tone, volume)
        out.writeframes(samples.tobytes())
    return buffer.getvalue()


def find_player():
    if importlib.util.find_spec("numpy") is None:
        return None
    if os.name == "nt":
        return "winsound"
    return shutil.which("aplay")


class WindowsPlayback:
    """A Windows WAV with the same lifecycle as the Linux audio process."""

    def __init__(self, path):
        import winsound
        with wave.open(str(path), "rb") as audio:
            duration = audio.getnframes() / audio.getframerate()
        self.sound = winsound
        try:
            winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        except RuntimeError as exc:
            raise OSError(str(exc)) from exc
        self.until = time.monotonic() + duration

    def poll(self):
        return None if time.monotonic() < self.until else 0

    def terminate(self):
        self.until = 0
        try:
            self.sound.PlaySound(None, 0)
        except RuntimeError as exc:
            raise OSError(str(exc)) from exc


class ToneQueue:
    """One waiting request per kind. A kind that played under four seconds ago is not asked again, a request
    left waiting ten seconds lapses, and the most important waiting kind plays first."""

    def __init__(self):
        self.pending, self.last = {}, {}

    def request(self, kind, sound, priority, now, force=False):
        if not force and now - self.last.get(kind, -REPEAT_SECONDS) < REPEAT_SECONDS:
            return False
        held = self.pending.get(kind)
        self.pending[kind] = (priority, held[1] if held else now, sound)
        return True

    def best(self, now):
        for kind in [k for k, (_, at, _) in self.pending.items() if now - at > EXPIRE_SECONDS]:
            del self.pending[kind]
        return max((item[0] for item in self.pending.values()), default=None)

    def take(self, now):
        if self.best(now) is None:
            return None
        kind = max(self.pending, key=lambda k: self.pending[k][0])
        priority, _, sound = self.pending.pop(kind)
        self.last[kind] = now
        return kind, priority, sound


class Player:
    """Plays tones with aplay on a thread of its own, one at a time. Asking never waits for anything."""

    def __init__(self, directory=None, popen=subprocess.Popen, clock=time.monotonic):
        self.command = find_player()
        self.directory = Path(directory) if directory else None
        self.popen, self.clock = popen, clock
        self.queue = ToneQueue()
        self.failed = False
        self.played = 0
        self.failures, self.retry_at = 0, 0.0
        self._child, self._child_priority = None, 0
        self._retiring_child = None
        self._retire_after = 0.0
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._thread = None
        self._stopping = False
        self._generation = 0
        self._decode_stop = threading.Event()
        self._prepare_lock = threading.Lock()
        self._prepare_pending, self._prepare_thread = {}, None
        self._custom_lock = threading.Lock()
        self._custom_busy, self._custom_retry_at = set(), {}
        self._custom_failures, self._custom_fallbacks = 0, 0
        self._step_lock = threading.Lock()

    def available(self):
        return bool(self.command) and not self.failed

    def play(self, tone, volume="high", kind=None, priority=50, preview=False):
        if not valid_selection(tone) or tone == "silent" or volume == "off" or not self.available():
            return False
        with self._lock:
            if not self._start():
                return False
            if preview:
                self.queue.pending.pop("preview", None)
            accepted = self.queue.request("preview" if preview else (kind or tone), (tone, volume),
                                          PREVIEW if preview else priority, self.clock(), force=preview)
        if accepted:
            self._wake.set()
        return accepted

    def stop(self):
        with self._lock:
            self._stopping = True
            self._generation += 1
            self._decode_stop.set()
            self.queue.pending.clear()
            self._wake.set()
            thread = self._thread
            self._end_child()
            retiring = self._retiring_child
            if retiring is not None and retiring.poll() is None:
                kill = getattr(retiring, "kill", None)
                if kill is not None:
                    try:
                        kill()
                    except OSError:
                        pass
        with self._prepare_lock:
            self._prepare_pending.clear()
            preparation = self._prepare_thread
        for worker, timeout in ((thread, 2.0), (preparation, .5)):
            if worker is not None and worker is not threading.current_thread():
                worker.join(timeout=timeout)

    def hush(self):
        """Drop the tones waiting and cut off the one playing."""
        with self._lock:
            self._generation += 1
            self._decode_stop.set()
            if not self._stopping:
                self._decode_stop = threading.Event()
            self.queue.pending.clear()
            self._end_child()
        with self._prepare_lock:
            self._prepare_pending.clear()

    def _end_child(self):
        child, self._child = self._child, None
        if child is not None and child.poll() is None:
            try:
                child.terminate()
            except OSError:
                pass
            if child.poll() is None:
                self._retiring_child = child
                self._retire_after = self.clock() + RETIRE_SECONDS

    def _run(self):
        try:
            while not self._stopping:
                self._wake.wait(.05 if self.queue.pending else None)
                self._wake.clear()
                try:
                    self.step()
                except Exception:
                    from . import faults
                    faults.note("Alert tone")
        finally:
            with self._lock:
                if self._thread is threading.current_thread():
                    self._thread = None

    def step(self):
        """Render off the request lock; cancel stale playback after hush or shutdown."""
        if not self._step_lock.acquire(blocking=False):
            return None
        try:
            return self._step()
        finally:
            self._step_lock.release()

    def _step(self):
        with self._lock:
            now = self.clock()
            if self._stopping:
                return None
            self.queue.best(now)  # Expire requests even while a backend is retiring.
            if self._retiring_child is not None:
                if self._retiring_child.poll() is None and now >= self._retire_after:
                    kill = getattr(self._retiring_child, "kill", None)
                    if kill is not None:
                        try:
                            kill()
                        except OSError:
                            pass
                    self._retire_after = now + RETRY_SECONDS[-1]
                if self._retiring_child.poll() is None:
                    return None
                self._retiring_child = None
            child = self._child
            running = child is not None and child.poll() is None
            if child is not None and not running:
                self._child = None
                if child.poll():
                    self.retry_at = now + RETRY_SECONDS[min(self.failures, len(RETRY_SECONDS)-1)]
                    self.failures += 1
                else:
                    self.failures = 0
            best = self.queue.best(now)
            if best is None or self.failed or now < self.retry_at:
                return None
            if running:
                if best < PREEMPT or best <= self._child_priority and best < PREVIEW:
                    return None
                self._end_child()
                if self._retiring_child is not None:
                    return None
            generation = self._generation
            cancel = self._decode_stop
            selected = max(self.queue.pending, key=lambda key: self.queue.pending[key][0])
            queued = self.queue.pending[selected][1]
            kind, priority, (tone, volume) = self.queue.take(now)
        try:
            path = self.path(tone, volume, cancel=cancel)
            with self._lock:
                if self._stopping or generation != self._generation or self.clock()-queued > EXPIRE_SECONDS:
                    return None
                # Publish playback atomically with the generation check. Hush
                # must see and stop a launch that has already been accepted.
                child = (WindowsPlayback(path) if os.name == "nt" else
                         self.popen([self.command, "-q", str(path)], stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, start_new_session=True))
                self._child, self._child_priority = child, priority
                self.played += 1
        except SoundCancelled:
            return None
        except (OSError, ValueError, wave.Error):
            with self._lock:
                self.retry_at = self.clock() + RETRY_SECONDS[min(self.failures, len(RETRY_SECONDS)-1)]
                self.failures += 1
                if (not self._stopping and generation == self._generation and
                        self.clock()-queued < EXPIRE_SECONDS and kind not in self.queue.pending):
                    self.queue.pending[kind] = (priority, queued, (tone, volume))
            return None
        return kind

    def path(self, tone, volume, *, cancel=None):
        if not valid_selection(tone):
            raise ValueError("unknown alert sound")
        volume = volume if volume in VOLUMES else "high"
        base = Path(os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir())
        name = "quartermaster-tones" if os.name == "nt" else "quartermaster-tones-%d" % os.getuid()
        directory = self.directory or base / name
        stem = tone
        custom = isinstance(tone, str) and tone.startswith(MY)
        cancel = self._decode_stop if cancel is None else cancel
        if custom and cancel.is_set():
            raise SoundCancelled("sound preparation stopped")
        mine = my_path(tone)
        if custom and mine is None:
            return self._custom_fallback(volume)
        if mine is not None:
            # Named after the file as it is now, so a sound replaced under the same name plays new.
            try:
                stat = mine.stat()
            except OSError:
                return self._custom_fallback(volume)
            identity = "%s|%s|%d|%d|%d" % (tone, mine.resolve(), stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size)
            stem = "my-v2-" + hashlib.sha256(identity.encode()).hexdigest()[:16]
        path = directory / ("%s-%s.wav" % (stem, volume))
        if path.exists():
            return path
        if custom:
            # Warm-up and playback can ask for the same file at once. Never start
            # another decoder or wait behind the warm-up; use a short built-in
            # alert while it finishes. Failed files have a bounded retry cadence.
            with self._custom_lock:
                fallback = stem in self._custom_busy or self.clock() < self._custom_retry_at.get(stem, 0)
                if not fallback:
                    self._custom_busy.add(stem)
            if fallback:
                return self._custom_fallback(volume)
        tmp = path.with_name("." + path.name + ".%d" % threading.get_ident())
        try:
            if path.exists():
                return path  # Another preparation completed before this claim.
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            options = {"cancel": cancel} if custom else {}
            content = wav_bytes(tone, volume, **options)
            if custom and cancel.is_set():
                raise SoundCancelled("sound preparation stopped")
            tmp.write_bytes(content)
            os.replace(tmp, path)
            if custom:
                with self._custom_lock:
                    self._custom_retry_at.pop(stem, None)
                self._trim_custom_cache(directory, path)
        except SoundCancelled:
            raise
        except (OSError, ValueError, wave.Error, EOFError):
            if not custom:
                raise
            with self._custom_lock:
                self._custom_failures += 1
                self._custom_retry_at.pop(stem, None)
                self._custom_retry_at[stem] = self.clock() + MY_RETRY_SECONDS
                while len(self._custom_retry_at) > MY_LIMIT:
                    self._custom_retry_at.pop(next(iter(self._custom_retry_at)))
            return self._custom_fallback(volume)
        finally:
            if custom:
                with self._custom_lock:
                    self._custom_busy.discard(stem)
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
        return path

    @staticmethod
    def _trim_custom_cache(directory, keep):
        """Keep at most one folder's worth of custom revisions and volumes."""
        try:
            source = folder()
            if source is not None and directory.resolve() == source.resolve():
                return  # A caller must never prune the user's source folder.
            candidates = ((path.stat().st_mtime_ns, path.name, path)
                          for path in directory.glob("my-v2-*.wav")
                          if path != keep and _CUSTOM_CACHE.fullmatch(path.name))
            retained = {record[2] for record in heapq.nlargest(max(0, MY_LIMIT * len(VOLUMES) - 1), candidates)}
            retained.add(keep)
            for path in directory.glob("my-v2-*.wav"):
                if path in retained or not _CUSTOM_CACHE.fullmatch(path.name):
                    continue
                try:
                    path.unlink()
                except OSError:
                    pass  # Windows may still have a playing WAV open.
        except OSError:
            return


    def prepare(self, wanted):
        """Warm the selected WAVs and PCM on a background thread before alerts need them.

        Returns the bounded warm-up worker, or None."""
        cancel = self._decode_stop
        bounded = {}
        for tone, volume in wanted:
            if tone != "silent" and volume != "off" and valid_selection(tone):
                pair = (tone, volume)
                bounded.pop(pair, None)
                bounded[pair] = None
                if len(bounded) > PREPARE_MAX:
                    bounded.pop(next(iter(bounded)))
        if not bounded or not self.available():
            return None

        def make():
            try:
                os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 10)
            except (AttributeError, OSError):
                pass
            try:
                while True:
                    with self._prepare_lock:
                        if self._stopping or not self._prepare_pending:
                            self._prepare_pending.clear()
                            self._prepare_thread = None
                            return
                        tone, volume = next(iter(self._prepare_pending))
                        token = self._prepare_pending.pop((tone, volume))
                    try:
                        if not token.is_set():
                            self.path(tone, volume, cancel=token)
                    except SoundCancelled:
                        pass
                    except Exception:
                        from . import faults
                        faults.note("Alert tone")
            finally:
                with self._prepare_lock:
                    if self._prepare_thread is threading.current_thread():
                        self._prepare_thread = None

        with self._prepare_lock:
            if self._stopping or cancel.is_set():
                return None
            for pair in bounded:
                self._prepare_pending.pop(pair, None)
                self._prepare_pending[pair] = cancel
            while len(self._prepare_pending) > PREPARE_MAX:
                self._prepare_pending.pop(next(iter(self._prepare_pending)))
            if self._prepare_thread is not None:
                return self._prepare_thread
            try:
                thread = threading.Thread(target=make, daemon=True, name="tones-ahead")
                self._prepare_thread = thread
                thread.start()
            except (RuntimeError, OSError):
                self._prepare_thread = None
                self._prepare_pending.clear()
                return None  # Optional warm-up. The player can still render a tone on demand.
            return thread

    def _custom_fallback(self, volume):
        with self._custom_lock:
            self._custom_fallbacks += 1
        return self.path(MY_FALLBACK, volume)

    def start(self):
        with self._lock:
            return self._start()

    def _start(self):
        if self._stopping:
            if self._thread is not None or self._prepare_thread is not None:
                return False
            self._stopping = False
            self._decode_stop.clear()
        if self._thread is None:
            worker = threading.Thread(target=self._run, daemon=True, name="tones")
            self._thread = worker
            try:
                worker.start()
            except (RuntimeError, OSError):
                self._thread = None
                return False
        return True

    def audio_status(self):
        with self._custom_lock:
            custom = {"custom_decode_failures": self._custom_failures, "custom_fallbacks": self._custom_fallbacks}
        with self._lock:
            return dict(custom, pending=len(self.queue.pending), played=self.played, failures=self.failures)
