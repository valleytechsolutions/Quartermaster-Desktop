"""Spoken directions through the speech tool the computer already has: Speech Dispatcher (spd-say), eSpeak NG,
eSpeak or Flite. Parrot, Kali, Debian, Raspberry Pi OS and Armbian ship or package at least one. Without any,
directions are only shown."""

import shutil
import subprocess
import threading

TOOLS = (("spd-say", ["spd-say", "--wait", "-r", "-10"]), ("espeak-ng", ["espeak-ng", "-s", "165"]),
         ("espeak", ["espeak", "-s", "165"]), ("flite", ["flite", "-t"]))


def find_tool():
    for name, cmd in TOOLS:
        if shutil.which(name):
            return cmd
    return None


class Voice:
    """Says one line at a time, newest first: a turn that is due now matters more than an old one."""

    def __init__(self, command=None):
        self.command = command if command is not None else find_tool()
        self._pending = []
        self._lock = threading.Lock()
        self._busy = False
        self.spoken = []          # what was said, for the tests and the demo

    @property
    def available(self):
        return bool(self.command)

    def say(self, text):
        if not text:
            return
        self.spoken.append(text)
        del self.spoken[:-20]
        if not self.command:
            return
        with self._lock:
            self._pending = [text]          # only the newest line waits
            if self._busy:
                return
            self._busy = True
        threading.Thread(target=self._run, daemon=True, name="voice").start()

    def _run(self):
        while True:
            with self._lock:
                if not self._pending:
                    self._busy = False
                    return
                text = self._pending.pop()
            try:
                subprocess.run(self.command + [text], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               timeout=20, check=False)
            except (OSError, subprocess.SubprocessError):
                with self._lock:
                    self._busy = False
                    self.command = None
                return
