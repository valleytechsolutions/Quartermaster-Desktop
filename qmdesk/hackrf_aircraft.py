"""Opt-in Linux HackRF reception using Quartermaster's aircraft stores and viewer.

The transport is derived from Quartermaster's GPL-3.0 aircraft/hackrf.py. This
adapter leaves the pinned engine and its RTL-SDR/system-feed defaults intact.
"""

from functools import partial
import os
import shutil
import subprocess
import sys
import threading

from quartermaster import adsb, faults, modes, skyview

from . import WINDOWS, adsbee_aircraft, hackrf

LINUX = sys.platform.startswith("linux")
SETTINGS = ("adsb_source", "adsb_hackrf_serial", "adsb_adsbee_serial")
_help = {}
_help_lock = threading.Lock()


def source(settings):
    chosen = settings.get("adsb_source")
    return chosen if chosen in ("hackrf", "adsbee") else "auto"


def serial(settings):
    try:
        return hackrf.serial_number(settings.get("adsb_hackrf_serial", ""))
    except ValueError:
        return ""


def enabled(settings):
    return source(settings) == "adsbee" or LINUX and source(settings) == "hackrf"


def available(settings):
    if source(settings) == "adsbee":
        return adsbee_aircraft.present(adsbee_aircraft.adsbee.devices(), adsbee_aircraft.serial(settings))
    return enabled(settings) and present(hackrf.devices(), serial(settings))


def present(found, chosen=""):
    try:
        hackrf.select_device(found, chosen)
        return True
    except (hackrf.Unavailable, ValueError):
        return False


def drive_options(settings):
    """Snapshot one drive's source, leaving the original factory defaults alone."""
    if source(settings) == "adsbee":
        return adsbee_aircraft.drive_options(settings)
    if not enabled(settings):
        if WINDOWS:
            from . import winrtl
            return {"receiver": partial(adsb.Receiver, launcher=winrtl.aircraft_launcher)}
        return {}
    chosen = serial(settings)
    return {"receiver": partial(Receiver, serial=chosen),
            "sdr": lambda: present(hackrf.devices(), chosen)}


def viewer(root, gps, settings, **kwargs):
    if source(settings) == "adsbee":
        return adsbee_aircraft.Viewer(root, gps, adsbee_serial=adsbee_aircraft.serial(settings), **kwargs)
    if enabled(settings):
        return Viewer(root, gps, serial=serial(settings), **kwargs)
    if WINDOWS:
        from . import winrtl
        kwargs.setdefault("launcher", winrtl.aircraft_launcher)
    return skyview.Viewer(root, gps, **kwargs)


def find_tools(which=shutil.which):
    transfer = which("hackrf_transfer")
    decoder = which("dump1090-fa") or which("dump1090")
    return hackrf.Tools(transfer, decoder) if transfer and decoder else None


def tools(which=shutil.which, cancelled=None):
    """Probe only when listening starts; cache each installed revision."""
    found = find_tools(which)
    if found is None:
        raise hackrf.Unavailable("Install hackrf and dump1090-fa for HackRF aircraft reception")
    key = [id(hackrf.probe)]
    for path in (found.transfer, found.decoder):
        try:
            info = os.stat(path)
            key.append((path, info.st_mtime_ns, info.st_size))
        except OSError:
            key.append((path, None, None))
    key = tuple(key)
    with _help_lock:
        if cancelled is not None and cancelled():
            raise hackrf.Unavailable("Check cancelled")
        if key not in _help:
            try:
                result = (hackrf.probe(found.transfer, found.decoder, cancelled=cancelled), "")
            except hackrf.Unavailable as exc:
                if cancelled is not None and cancelled():
                    raise
                result = (None, str(exc))
            if len(_help) >= 8:
                _help.pop(next(iter(_help)))
            _help[key] = result
        found, error = _help[key]
    if found is None:
        raise hackrf.Unavailable(error)
    return found


def stopped(proc, plugged):
    if not plugged:
        return adsb.NO_DONGLE, "The selected HackRF was unplugged or left HackRF USB mode"
    said = " ".join(proc.stderr_tail().values()).lower()
    if any(word in said for word in ("permission", "access denied", "error_access")):
        return adsb.DENIED, "HackRF USB permission was denied. Check its udev rules"
    if any(word in said for word in ("resource busy", "error_busy", "claim_interface")):
        return adsb.BUSY, "Another program is using this HackRF"
    return adsb.FAILED, proc.error or "HackRF reception stopped. Trying again soon"


class Native:
    """Shared source selection and start supervision; no legacy process-group PID."""

    source = "hackrf"

    def _native_init(self, chosen, devices):
        self.serial = hackrf.serial_number(chosen) if chosen else ""
        self.hackrfs = devices or hackrf.devices
        self._hackrf_serial, self._source_detail, self._unplugged = "", "", False
        self._native_guard = threading.RLock()
        self._ending = False

    def _plugged(self):
        return present(self.hackrfs(), self._hackrf_serial or self.serial)

    def _open_native(self):
        if self.proc is not None or self._ending:
            return None
        if not LINUX:
            self.state, self._source_detail = adsb.NO_TOOLS, "Native HackRF reception requires Linux"
            return None
        found = self.hackrfs()
        try:
            device = hackrf.select_device(found, self._hackrf_serial or self.serial)
        except (hackrf.Unavailable, ValueError) as exc:
            self.state = adsb.BUSY if found and not (self._hackrf_serial or self.serial) else adsb.NO_DONGLE
            self._source_detail, self._unplugged = str(exc), True
            return None
        if self._failed_at is not None and not self._unplugged and self.mono() - self._failed_at < adsb.RETRY_SECONDS:
            return None
        self._unplugged = False
        try:
            found_tools = tools(self.which, cancelled=self._stop.is_set)
        except hackrf.Unavailable as exc:
            self.state, self._source_detail = adsb.NO_TOOLS, str(exc)
            self._failed_at = self.mono()
            return None
        if self._stop.is_set():
            return None
        try:
            proc = hackrf.Transport(found_tools, device["serial"], prefix=adsb.calm(None, self.tools),
                                    launcher=self.launcher)
        except (hackrf.Unavailable, OSError, subprocess.SubprocessError, RuntimeError) as exc:
            self.state = adsb.BUSY if isinstance(exc, hackrf.Busy) else adsb.FAILED
            self._source_detail = str(exc) if isinstance(exc, hackrf.Unavailable) else "Could not start HackRF reception"
            self._failed_at = self.mono()
            return None
        self._hackrf_serial = device["serial"]
        self._source_detail = "Listening with HackRF (experimental)"
        return proc

    def _start_listener(self, target, args, name):
        self._listener = None
        try:
            self._listener = threading.Thread(target=target, args=args, daemon=True, name=name)
            self._listener.start()
        except (RuntimeError, OSError):
            self._end()
            self.state = adsb.FAILED
            if not self._ending:
                self._source_detail = "Could not start the HackRF aircraft reader. Trying again soon"
            self._failed_at = self.mono()
            return False
        return True

    def _stop_native(self):
        """Keep references and ownership until both transport and reader stop."""
        self._ending = True
        proc, listener = self.proc, self._listener
        if proc is not None:
            proc.stop()
        if listener is not None and listener.ident is not None and listener is not threading.current_thread():
            listener.join(adsb.STOP_WAIT)
        if (proc is not None and proc.poll() is None) or (listener is not None and listener.is_alive()):
            self.state, self._source_detail = adsb.FAILED, "The HackRF receiver is still stopping"
            return False
        return True

    def status(self):
        state = super().status()
        state["detail"] = self._source_detail or state.get("detail", "")
        state["source"] = self.source
        return state


class Receiver(Native, adsb.Receiver):
    def __init__(self, *args, serial="", hackrfs=None, **kwargs):
        super().__init__(*args, **kwargs)
        self._native_init(serial, hackrfs)

    def _connect(self):
        with self._native_guard:
            proc = self._open_native()
            if proc is None:
                return
            decoder = modes.Decoder()
            fix = self.gps.snapshot()
            decoder.receiver = self._here(fix, self._time(fix))
            self.proc, self.decoder = proc, decoder
            self.feed, self.state, self._blind = None, adsb.RUNNING, False
            self._said = None
            self._start_listener(self._hear, (proc.stdout, decoder), "hackrf-aircraft")

    def _watch(self):
        if self._ending:
            self._end()
            self._failed_at = self.mono()
            return
        proc = self.proc
        if proc is None:
            return
        plugged = self._plugged()
        if not plugged:
            self._unplugged = True
            proc.stop()
        if proc.poll() is not None:
            self.state, self._source_detail = stopped(proc, plugged)
            self._end()
            self._failed_at = self.mono()

    def _end(self):
        with self._native_guard:
            if not self._stop_native():
                return
            proc = self.proc
            # Preserve the accepted final batch before stop/finish writes the log.
            if self.decoder is not None:
                try:
                    self._heard()
                except Exception:
                    faults.note("Finishing the aircraft receiver")
                finally:
                    self.decoder = None
            if proc is not None:
                proc.close()
            self.proc = self._listener = None
            self.feed = None
            self._ending = False


class Viewer(Native, skyview.Viewer):
    def __init__(self, *args, serial="", hackrfs=None, **kwargs):
        super().__init__(*args, **kwargs)
        self._native_init(serial, hackrfs)

    def _connect(self):
        if self._ending:
            self._end()
            self._failed_at = self.mono()
            if self._ending:
                return
        drive = self.drive()
        if drive is not None:
            if self.proc is not None:
                self._end()
                if self.proc is not None:
                    return
            receiver = getattr(drive, "aircraft", None)
            self.shared = True
            if receiver is None:
                self._detach()
                self.feed, self._source_detail = None, ""
                self.state = skyview.STARTING if getattr(drive, "_sky_waiting", False) else skyview.NO_DRIVE
                return
            if self._tapped is not receiver:
                self._detach()
                receiver.tap, self._tapped = self.take, receiver
            self.feed = receiver.feed if receiver.decoder is None else None
            self.state = receiver.state
            self._source_detail = receiver.status().get("detail", "")
            return
        self._detach()
        self.shared, self.feed = False, None
        proc = self.proc
        if proc is not None:
            plugged = self._plugged()
            if not plugged:
                self._unplugged = True
                proc.stop()
            if proc.poll() is not None:
                self.state, self._source_detail = stopped(proc, plugged)
                self._end()
                self._failed_at = self.mono()
            return
        with self._native_guard:
            proc = self._open_native()
            if proc is None:
                return
            self.proc, self._said, self.state = proc, None, adsb.RUNNING
            self._start_listener(self._hear, (proc.stdout,), "hackrf-viewer")

    def _end(self):
        with self._native_guard:
            if not self._stop_native():
                return
            proc = self.proc
            if proc is not None:
                proc.close()
            self.proc = self._listener = None
            self._ending = False
