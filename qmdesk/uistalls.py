"""Separate, opt-in local diagnostics for UI stalls and fatal process errors."""

import faulthandler
import os
from pathlib import Path
import sys
import threading
import time

from PySide6.QtCore import QTimer

from . import __version__, edition

STALL_SECONDS = 3
MAX_BYTES = 64 * 1024


def start_crash_trace(root):
    """Keep the file open through Qt teardown. Python retains it until the handler is disabled."""
    if os.environ.get("QMDESK_CRASH_TRACE") != "1" or faulthandler.is_enabled():
        return
    path = Path(root) / "native-crash.log"
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size >= 4 * MAX_BYTES:
            path.replace(path.with_suffix(".previous.log"))
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        stream = os.fdopen(fd, "ab", buffering=0)
        try:
            stream.write(("\n%s  version=%s  Python=%s\n" %
                          (time.strftime("%Y-%m-%d %H:%M:%S"), __version__, sys.version.split()[0])).encode())
            faulthandler.enable(file=stream, all_threads=True)
        except (OSError, ValueError, RuntimeError):
            stream.close()
    except OSError:
        pass


def _where(thread_id):
    """Only application module names and line numbers. Never format locals, source lines or paths."""
    frame = sys._current_frames().get(thread_id)
    locations = []
    while frame is not None and len(locations) < 10:
        module = frame.f_globals.get("__name__", "")
        if module.startswith(("qmdesk.", "quartermaster.")):
            locations.append("%s:%d" % (module, frame.f_lineno))
        frame = frame.f_back
    return " <- ".join(locations) or "outside application Python code"


class UiTrace:
    """The GUI timer only records a timestamp. A separate thread does the sampling and writing."""

    def __init__(self, root):
        self.path = Path(root) / "ui-stalls.log"
        self.thread_id = threading.get_ident()
        self.last = time.monotonic()
        self.stalled = None
        self.done = threading.Event()
        self.timer = QTimer()
        self.timer.timeout.connect(self.beat)
        self.timer.start(500)
        self.worker = threading.Thread(target=self._run, name="ui-trace", daemon=True)
        self.worker.start()

    def beat(self):
        self.last = time.monotonic()

    def stop(self):
        self.timer.stop()
        self.done.set()
        self.worker.join(timeout=0.25)

    def _run(self):
        self._write("start version=%s device=%s handheld=%s" %
                    (__version__, edition.device_name() or "desktop", edition.tuned()))
        while not self.done.wait(0.5):
            self._sample(time.monotonic())
        self._write("closed")

    def _sample(self, now):
        last = self.last
        if self.stalled is not None and last != self.stalled:
            self._write("resumed after %.1f s" % (last - self.stalled))
            self.stalled = None
        if self.stalled is None and now - last >= STALL_SECONDS:
            self.stalled = last
            self._write("UI stalled %.1f s  %s" % (now - last, _where(self.thread_id)))

    def _write(self, message):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            line = "%s  %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), message)
            with self.path.open("ab") as stream:
                data = line.encode("utf-8")
                if stream.tell() + len(data) > MAX_BYTES:
                    stream.truncate(0)
                stream.write(data)
        except OSError:
            pass  # A missing or read-only data directory must not prevent launch.


def start(root):
    if os.environ.get("QMDESK_UI_TRACE") == "1":
        return UiTrace(root)
    return None
