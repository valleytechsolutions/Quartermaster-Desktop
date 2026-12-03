"""Keeps the screen on and the computer awake while the app is open, so a drive is never cut short by a screensaver,
a blank screen or sleep. Everything is let go when the app closes.

It asks every way desktops listen, and whatever answers holds:
- org.freedesktop.ScreenSaver: Plasma, Xfce, MATE, Cinnamon, LXQt and others (no screensaver, no blanking);
- org.freedesktop.PowerManagement.Inhibit: Plasma and Xfce power management (no sleep);
- org.gnome.SessionManager: GNOME (no idle and no suspend);
- systemd-inhibit: the system itself (no idle and no sleep), whatever the desktop;
- xdg-screensaver: X11 screensavers that know none of the above.
A D-Bus hold ends by itself if the app stops, and the systemd one follows the app, so nothing is left held."""

import os
import shutil
import subprocess

from . import WINDOWS

APP = "Quartermaster Desktop"
WHY = "Wardriving and Recon keep running"
GNOME_IDLE, GNOME_SUSPEND = 8, 4
CONTINUOUS, SYSTEM_REQUIRED, DISPLAY_REQUIRED = 0x80000000, 1, 2


def execution_state(flags):
    from ctypes import WinDLL, c_uint32
    call = WinDLL("kernel32").SetThreadExecutionState
    call.argtypes, call.restype = (c_uint32,), c_uint32
    return call(flags)


class KeepAwake:
    def __init__(self):
        self.held = []          # (service, path, interface, method, cookie) to release
        self.procs = []
        self.bus = None
        self.on = False
        self.windows_held = False

    def start(self, window_id=None):
        if self.on:
            return self.ways()
        self.on = True
        if WINDOWS:
            self.windows_held = bool(execution_state(CONTINUOUS | SYSTEM_REQUIRED | DISPLAY_REQUIRED))
            return self.ways()
        try:
            from PySide6.QtDBus import QDBusConnection, QDBusInterface
            self.bus = QDBusConnection.sessionBus()
            if self.bus.isConnected():
                registered = self.bus.interface()
                for service, path, iface, method, args, release in (
                        ("org.freedesktop.ScreenSaver", "/ScreenSaver", "org.freedesktop.ScreenSaver", "Inhibit",
                         (APP, WHY), "UnInhibit"),
                        ("org.freedesktop.ScreenSaver", "/org/freedesktop/ScreenSaver", "org.freedesktop.ScreenSaver",
                         "Inhibit", (APP, WHY), "UnInhibit"),
                        ("org.freedesktop.PowerManagement", "/org/freedesktop/PowerManagement/Inhibit",
                         "org.freedesktop.PowerManagement.Inhibit", "Inhibit", (APP, WHY), "UnInhibit"),
                        ("org.gnome.SessionManager", "/org/gnome/SessionManager", "org.gnome.SessionManager",
                         "Inhibit", (APP, 0, WHY, GNOME_IDLE | GNOME_SUSPEND), "Uninhibit")):
                    if any(h[0] == service and h[2] == iface for h in self.held):
                        continue
                    if not registered.isServiceRegistered(service).value():
                        continue
                    remote = QDBusInterface(service, path, iface, self.bus)
                    if not remote.isValid():
                        continue
                    reply = remote.call(method, *args)
                    values = reply.arguments() if reply is not None else []
                    if values and isinstance(values[0], int):
                        self.held.append((service, path, iface, release, values[0]))
        except Exception:
            pass
        inhibit = shutil.which("systemd-inhibit")
        if inhibit:
            # Holds for as long as this app runs, and lets go by itself if the app is killed.
            watch = "while kill -0 %d 2>/dev/null; do sleep 5; done" % os.getpid()
            self._spawn([inhibit, "--what=idle:sleep", "--who=" + APP, "--why=" + WHY, "--mode=block",
                         "sh", "-c", watch])
        if window_id and os.environ.get("DISPLAY") and shutil.which("xdg-screensaver"):
            self._spawn(["xdg-screensaver", "suspend", str(int(window_id))], wait=True)
        return self.ways()

    def _spawn(self, command, wait=False):
        try:
            proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, start_new_session=True)
        except OSError:
            return
        if wait:
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.procs.append(proc)
        else:
            self.procs.append(proc)

    def ways(self):
        """How many ways are holding the screen on: 0 when nothing on this computer answered."""
        return int(self.windows_held) + len(self.held) + sum(1 for p in self.procs if p.poll() is None)

    def stop(self, window_id=None):
        if not self.on:
            return
        self.on = False
        if WINDOWS:
            if self.windows_held:
                execution_state(CONTINUOUS)
                self.windows_held = False
            return
        try:
            from PySide6.QtDBus import QDBusInterface
            for service, path, iface, release, cookie in self.held:
                QDBusInterface(service, path, iface, self.bus).call(release, cookie)
        except Exception:
            pass
        self.held = []
        for proc in self.procs:
            if proc.poll() is None:
                proc.terminate()
        self.procs = []
        if window_id and os.environ.get("DISPLAY") and shutil.which("xdg-screensaver"):
            self._spawn(["xdg-screensaver", "resume", str(int(window_id))], wait=True)
