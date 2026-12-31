"""Radio sound on Windows, played by the app itself through the Windows sound system (winmm): no player program to
install, and no window of its own. No Qt here.

A Player stands in for the player programs used on Linux: `stdin` takes signed 16-bit samples, a write waits while
enough sound is already lined up, and `terminate` ends it at once.
"""

import ctypes
import subprocess
import threading
import time

QUEUE_SECONDS = 0.3             # sound lined up before a write waits
LEAD_SECONDS = 0.08             # gathered before it starts, and again after it ran dry, so that it does not stutter
STUCK_SECONDS = 2.0             # nothing played for this long: the output is gone
BLOCK_SECONDS = 0.1             # a longer write goes in pieces of this length

MAPPER = 0xFFFFFFFF             # the output chosen in Windows
DONE, PREPARED = 1, 2
WORDS = {2: "Windows has no speaker or headphones to play through", 4: "another program keeps the speaker to itself",
         6: "Windows has no speaker or headphones to play through"}


class Format(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("tag", ctypes.c_uint16), ("channels", ctypes.c_uint16), ("rate", ctypes.c_uint32),
                ("bytes_per_second", ctypes.c_uint32), ("align", ctypes.c_uint16), ("bits", ctypes.c_uint16),
                ("extra", ctypes.c_uint16)]


class Header(ctypes.Structure):
    _fields_ = [("data", ctypes.c_void_p), ("length", ctypes.c_uint32), ("recorded", ctypes.c_uint32),
                ("user", ctypes.c_void_p), ("flags", ctypes.c_uint32), ("loops", ctypes.c_uint32),
                ("next", ctypes.c_void_p), ("reserved", ctypes.c_void_p)]


def winmm():
    """The functions of winmm.dll that are used, with their types: a handle is wider than ctypes' own int."""
    library = ctypes.WinDLL("winmm")
    handle, header, size = ctypes.c_void_p, ctypes.POINTER(Header), ctypes.c_uint32
    for name, args in (("waveOutOpen", [ctypes.POINTER(handle), size, ctypes.POINTER(Format), handle, handle, size]),
                       ("waveOutPrepareHeader", [handle, header, size]), ("waveOutWrite", [handle, header, size]),
                       ("waveOutUnprepareHeader", [handle, header, size]), ("waveOutPause", [handle]),
                       ("waveOutRestart", [handle]), ("waveOutReset", [handle]), ("waveOutClose", [handle])):
        function = getattr(library, name)
        function.argtypes, function.restype = args, size
    return library


class Player:
    def __init__(self, rate, channels=1, library=None, sleep=time.sleep, clock=time.monotonic):
        self.library = library or winmm()
        self.sleep, self.clock = sleep, clock
        self.align = 2 * channels
        self.format = Format(1, channels, rate, rate * self.align, self.align, 16, 0)
        self.stdin = self           # what a player program would be written to through
        self.closed = False
        self._lock = threading.Lock()
        self._handle = None
        self._blocks = []           # (header, its samples), oldest first: Windows reads them until they are done
        self._paused = False
        self._open()

    def _seconds(self, size):
        return size / self.format.bytes_per_second

    def _open(self):
        handle = ctypes.c_void_p()
        error = self.library.waveOutOpen(ctypes.byref(handle), MAPPER, ctypes.byref(self.format), None, None, 0)
        if error:
            raise OSError(WORDS.get(error, "Windows could not open the speaker (error %d)" % error))
        self._handle = handle
        self._pause()

    def _pause(self):
        self.library.waveOutPause(self._handle)
        self._paused = True

    def _shut(self):
        handle, self._handle = self._handle, None
        if handle is None:
            return
        self.library.waveOutReset(handle)           # gives every block back
        for header, _ in self._blocks:
            self.library.waveOutUnprepareHeader(handle, ctypes.byref(header), ctypes.sizeof(header))
        self._blocks.clear()
        self.library.waveOutClose(handle)

    def _queued(self):
        """Seconds of sound still to be played, after the blocks that are done were given back."""
        while self._blocks and self._blocks[0][0].flags & DONE:
            header, _ = self._blocks.pop(0)
            self.library.waveOutUnprepareHeader(self._handle, ctypes.byref(header), ctypes.sizeof(header))
        return self._seconds(sum(header.length for header, _ in self._blocks))

    def write(self, data):
        step = max(self.align, int(self.format.bytes_per_second * BLOCK_SECONDS) // self.align * self.align)
        size = len(data) // self.align * self.align
        for start in range(0, size, step):
            self._put(data[start:min(start + step, size)])
        return len(data)

    def _put(self, piece):
        waited, last = self.clock(), None
        while True:
            with self._lock:
                if self.closed:
                    raise ValueError("the player is closed")
                queued = self._queued()
                if queued < QUEUE_SECONDS:
                    if not self._add(piece, queued):
                        self._renew(piece)
                    return
                if queued != last:
                    waited, last = self.clock(), queued
                elif self.clock() - waited > STUCK_SECONDS:
                    self._renew(piece)
                    return
            self.sleep(0.005)

    def _add(self, piece, queued):
        if not queued and not self._paused:
            self._pause()
        samples = ctypes.create_string_buffer(piece, len(piece))
        header = Header(data=ctypes.addressof(samples), length=len(piece))
        size = ctypes.sizeof(header)
        if self.library.waveOutPrepareHeader(self._handle, ctypes.byref(header), size):
            return False
        if self.library.waveOutWrite(self._handle, ctypes.byref(header), size):
            self.library.waveOutUnprepareHeader(self._handle, ctypes.byref(header), size)
            return False
        self._blocks.append((header, samples))
        if self._paused and queued + self._seconds(len(piece)) >= LEAD_SECONDS:
            self.library.waveOutRestart(self._handle)
            self._paused = False
        return True

    def _renew(self, piece):
        """The output went away, such as headphones pulled out: go on through the one Windows has now."""
        self._shut()
        self._open()
        if not self._add(piece, 0.0):
            self._shut()
            raise OSError("Windows stopped taking sound")

    # What a player program has
    def flush(self):
        pass

    def close(self):
        with self._lock:
            self.closed = True
            self._shut()

    terminate = kill = close

    def poll(self):
        return 0 if self.closed else None

    def wait(self, timeout=None):
        if not self.closed:
            raise subprocess.TimeoutExpired("sound", timeout)
        return 0
