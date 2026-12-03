"""The Foxhunt sound: clicks that come faster and higher as the signal gets stronger, like a Geiger counter.

One aplay process stays open and is fed a stream of short chunks, so the clicks keep time without starting a process
for each one. With no aplay (alsa-utils) there is simply no sound."""

import math
import shutil
import struct
import subprocess
import threading
import time

from . import WINDOWS

RATE = 22050
CHUNK_S = 0.025
WEAK, STRONG = -95.0, -40.0


def pace(rssi):
    """(clicks per second, pitch in Hz) for a signal level."""
    k = max(0.0, min(1.0, (rssi - WEAK) / (STRONG - WEAK)))
    return 0.7 + k * k * 11.0, 520.0 + k * 1300.0


def click(pitch, volume=0.45, length=0.018):
    n = int(RATE * length)
    out = bytearray()
    for i in range(n):
        env = math.exp(-i / (n / 4.0))
        out += struct.pack("<h", int(32767 * volume * env * math.sin(2 * math.pi * pitch * i / RATE)))
    return bytes(out)


class Geiger:
    def __init__(self, command=None):
        self.command = command or shutil.which("aplay")
        self.rssi = None
        self.muted = False
        self._stop = threading.Event()
        self._thread = None
        self._proc = None
        self._clicks = {}

    @property
    def available(self):
        return WINDOWS or bool(self.command)

    def start(self):
        if self._thread is not None or not self.available:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="foxhunt-sound")
        self._thread.start()

    def stop(self):
        self._stop.set()
        thread, self._thread = self._thread, None
        if thread is not None:
            thread.join(timeout=1)

    def _sound(self, pitch):
        key = int(pitch / 20) * 20
        if key not in self._clicks:
            self._clicks[key] = click(key)
        return self._clicks[key]

    def _run(self):
        if WINDOWS:
            self._windows_clicks()
            return
        try:
            self._proc = subprocess.Popen([self.command, "-q", "-t", "raw", "-f", "S16_LE", "-r", str(RATE), "-c", "1"],
                                          stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                          stderr=subprocess.DEVNULL)
        except OSError:
            return
        silence = bytes(int(RATE * CHUNK_S) * 2)
        next_click = time.monotonic()
        try:
            while not self._stop.is_set():
                now = time.monotonic()
                chunk = silence
                if self.rssi is not None and not self.muted and now >= next_click:
                    rate, pitch = pace(self.rssi)
                    sound = self._sound(pitch)
                    chunk = (sound + silence)[:len(silence)] if len(sound) < len(silence) else sound
                    next_click = now + 1.0 / rate
                self._proc.stdin.write(chunk)
                self._proc.stdin.flush()
                # Keep about one chunk ahead of the speaker.
                time.sleep(CHUNK_S * 0.9)
        except (OSError, ValueError):
            pass
        finally:
            try:
                self._proc.stdin.close()
                self._proc.terminate()
            except OSError:
                pass

    def _windows_clicks(self):
        from winsound import Beep
        next_click = time.monotonic()
        while not self._stop.wait(CHUNK_S):
            now, rssi = time.monotonic(), self.rssi
            if rssi is None or self.muted or now < next_click:
                continue
            rate, pitch = pace(rssi)
            try:
                Beep(int(pitch), 18)
            except RuntimeError:
                return
            next_click = now + 1.0 / rate
