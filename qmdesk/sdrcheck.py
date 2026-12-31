"""Is the RTL-SDR stick good, and how far off is it? rtl_test (from the rtl-sdr package) answers both: which tuner
the stick has and the gains it offers, whether samples get lost on the way to the computer, and how many parts per
million its clock runs fast or slow. This module runs it, ends it, and says what it said in plain words. It also
tells which of the programs the RTL-SDR tools need are installed, and whether one of them can switch a bias tee on.

Receive only, as everything an RTL-SDR stick does. No Qt here.
"""

import os
import re
import shutil
import subprocess
import threading
import time

from . import distro, listen, sdrset

BINARY = "rtl_test"
INSTALL_LINE = distro.install("rtl-sdr", "rtl-433")
INSTALL_HINT = "rtl_test is missing. Install it with: " + distro.install("rtl-sdr")
if os.name == "nt":
    from .windows_tools import SETUP, missing as missing_tool
    INSTALL_LINE, INSTALL_HINT = SETUP, missing_tool("rtl_test")
CHECK_SECONDS = 4.0         # long enough to see whether samples get lost
MEASURE_SECONDS = 120.0     # the frequency error has settled by then
STOP_WAIT = 2.0
SURE_READINGS = 6           # rtl_test gives one every ten seconds: a minute of them has settled
NO_TUNER = "no supported tuner found"

# (name shown, what it is for, the program names that count, whether the tools do without it)
PROGRAMS = (("dump1090", "Aircraft: hears far more planes than rtl_adsb, and is used when installed",
             ("dump1090-fa", "dump1090-mutability", "dump1090"), True),
            ("rtl_adsb", "Aircraft, when dump1090 is not installed (or the bias tee is on)", ("rtl_adsb",), False),
            ("rtl_fm", "Radio", ("rtl_fm",), False),
            ("rtl_power", "Spectrum", ("rtl_power",), False),
            ("rtl_tcp", "Waterfall", ("rtl_tcp",), False),
            ("rtl_433", "Sensors", ("rtl_433",), False),
            ("rtl_test", "Checking the stick, here", ("rtl_test",), False),
            ("readsb", "Aircraft, when the system already runs one", ("readsb",), True))

_PPM = re.compile(r"real sample rate:\s*(\d+)\s+current PPM:\s*(-?\d+)\s+cumulative PPM:\s*(-?\d+)")
_help = {}


def programs(which=shutil.which):
    """One row for each program: {"name", "use", "path" ("" when it is not installed), "optional"}."""
    rows = []
    for name, use, names, optional in PROGRAMS:
        path = next((found for found in (which(n) for n in names) if found), "")
        rows.append({"name": name, "use": use, "path": str(path or ""), "optional": optional})
    return rows


def missing(rows):
    """The programs the tools cannot do without that are not installed."""
    return [r["name"] for r in rows if not r["path"] and not r["optional"]]


# What a program can do, read from its own help

def usage(binary, runner=subprocess.run):
    """What a program prints as its help. Asked once for each program, and never with a stick opened."""
    if binary not in _help:
        try:
            done = runner([binary, "-h"], capture_output=True, text=True, timeout=5, check=False,
                          stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            _help[binary] = (getattr(done, "stdout", "") or "") + (getattr(done, "stderr", "") or "")
        except (OSError, subprocess.SubprocessError, ValueError):
            _help[binary] = ""
    return _help[binary]


def forget():
    """Ask the programs again, after one was installed or replaced."""
    _help.clear()


def has_bias_tee(binary, runner=subprocess.run):
    """Whether this program lists a bias tee option: -T for the rtl-sdr tools, the biastee setting for rtl_433.
    Older builds have neither, and are never given an option they would stop on."""
    text = usage(binary, runner)
    if os.path.basename(str(binary)).lower().removesuffix(".exe") == "rtl_433":
        return "biastee" in text.lower()
    return re.search(r"-T\b[^\n]*bias", text, re.I) is not None


def bias_tee_tools(which=shutil.which, runner=subprocess.run):
    """{program name: it can switch the bias tee on} for the programs that open a stick to listen."""
    found = {}
    for name in ("rtl_adsb", "rtl_fm", "rtl_power", "rtl_tcp", "rtl_433"):
        path = which(name)
        found[name] = bool(path) and has_bias_tee(path, runner)
    return found


# What rtl_test said

def explain(text):
    """Why a stick could not be opened, in plain words, or "" when nothing in the text says so."""
    low = text.lower()
    if os.name == "nt" and any(w in low for w in ("libusb_error_not_supported", "usb_open error -12")):
        return "Windows cannot open this receiver with its current driver. Install WinUSB for this SDR with Zadig."
    if any(w in low for w in listen.DRIVER_WORDS):
        return "The TV driver holds the stick. Run ./install.sh again to keep it off, then replug the stick."
    if any(w in low for w in listen.BUSY_WORDS):
        return "The RTL-SDR stick is busy with another program. Stop what is using it, then check again."
    if any(w in low for w in listen.DENIED_WORDS):
        return "No permission to use the RTL-SDR stick. Unplug it and plug it in again, or log in again."
    if any(w in low for w in listen.GONE_WORDS):
        return "The RTL-SDR stick was not found. Is it plugged in?"
    if NO_TUNER in low:
        # It opens and gives samples all the same, so nothing else here would say that it cannot tune.
        return "No tuner was found on this stick, so it cannot tune to anything. Unplug it, plug it in again and " \
               "check once more; if it says so again, the stick is damaged."
    return ""


def parse_ppm(line):
    """(sample rate, ppm now, ppm over the whole run) from one line of rtl_test -p, or None."""
    match = _PPM.search(line)
    return (int(match.group(1)), int(match.group(2)), int(match.group(3))) if match else None


def parse_test(text):
    """What a run of rtl_test told: the tuner, the gains it offers, the samples lost and any trouble."""
    tuner = re.search(r"Found (.+?) tuner", text)
    gains = re.search(r"Supported gain values \((\d+)\):\s*([-0-9. ]+)", text)
    device = re.search(r"Using device \d+:\s*(.+)", text)
    losses = [int(n) for n in re.findall(r"lost at least (\d+) bytes", text)]
    lines = text.splitlines()
    readings = [r for r in (parse_ppm(line) for line in lines) if r is not None]
    first = next((at for at, line in enumerate(lines) if parse_ppm(line) is not None), len(lines))
    return {"tuner": tuner.group(1).strip() if tuner else "",
            # With no tuner rtl_test still lists one made-up gain, 0.0: not one to offer for aircraft.
            "gains": gains.group(2).split() if gains and NO_TUNER not in text.lower() else [],
            "device": device.group(1).strip() if device else "",
            "losses": len(losses), "lost": sum(losses),
            "late_losses": sum("lost at least" in line for line in lines[first + 1:]),
            "sampling": "reading samples" in text.lower() or "sampling at" in text.lower() or bool(readings),
            "v4": "RTL-SDR Blog V4 Detected" in text,
            "v4l": "RTL-SDR Blog V4 Lite Detected" in text,
            "ppm": readings[-1][2] if readings else None, "readings": len(readings),
            "problem": explain(text)}


def verdict(result, seconds=CHECK_SECONDS, v4=False, v4l=False):
    """("ok", "warn" or "bad", one line of plain words) for what parse_test found."""
    if result["problem"]:
        return "bad", result["problem"]
    if v4l and not result.get("v4l"):
        return "bad", "Blog V4 Lite driver not confirmed. Update the RTL-SDR tools for this model."
    if v4 and not result.get("v4"):
        return "bad", "Blog V4 driver not confirmed. Update the RTL-SDR tools for this model."
    if not result["tuner"] and not result["sampling"]:
        return "bad", "rtl_test did not find a tuner on this stick. Unplug it, plug it in again and check once more."
    words = "%s tuner" % result["tuner"] if result["tuner"] else "The stick answers"
    if result["gains"]:
        words += ", %d gain steps up to %s dB" % (len(result["gains"]), result["gains"][-1])
    if not result["losses"]:
        return "ok", "%s, and no samples lost in %d seconds." % (words, round(seconds))
    return "warn", "%s. Samples were lost %s in %d seconds (%s bytes). Once, right at the start, is common and " \
                   "harmless; if it goes on, use another USB port or a shorter cable, without a hub." % (
                       words, "once" if result["losses"] == 1 else "%d times" % result["losses"], round(seconds),
                       "{:,}".format(result["lost"]))


def lacks(which=shutil.which):
    """What is missing before this can start, in words that say how to install it, or ""."""
    return "" if which(BINARY) else INSTALL_HINT


class Job:
    """One rtl_test on one stick. A check runs for four seconds and is then ended; a measurement of the frequency
    error (measure=True) runs for up to two minutes, or until it is stopped.
    state: idle, running, done, stopped (by you), failed or missing."""

    def __init__(self, index, measure=False, launcher=subprocess.Popen, which=shutil.which, seconds=None, device=None):
        self.device = device or {}
        self.index, self.measure = index, measure
        self.kind = "measure" if measure else "check"
        self.launcher, self.which = launcher, which
        self.seconds = seconds if seconds is not None else (MEASURE_SECONDS if measure else CHECK_SECONDS)
        self.state, self.error = "idle", ""
        self.started = self.ended = None
        self.process = None
        self._lines = []
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._by_user = False
        self._threads = []
        self._end_lock = threading.Lock()
        self._startup_failed = False

    def start(self):
        binary = self.which(BINARY)
        if not binary:
            self.state, self.error = "missing", INSTALL_HINT
            return False
        args = [binary, "-d", str(self.index)] + (["-p"] if self.measure else [])
        stdbuf = None if os.name == "nt" and str(binary).lower().endswith(".exe") else self.which("stdbuf")
        if stdbuf:
            args = [stdbuf, "-oL"] + args      # a line at a time: rtl_test keeps its lines back when piped
        try:
            self.process = self.launcher(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                         stdin=subprocess.DEVNULL, text=True, bufsize=1)
        except OSError as exc:
            self.state, self.error = "failed", "Could not start rtl_test: %s" % (exc.strerror or exc)
            return False
        self.state, self.started = "running", time.monotonic()
        try:
            for target, name in ((self._read, "stick-check"), (self._timer, "stick-check-end")):
                thread = threading.Thread(target=target, args=(self.process,), daemon=True, name=name)
                self._threads.append(thread)
                thread.start()
        except (RuntimeError, OSError):
            self._startup_failed = True
            self.error = "Could not start the RTL-SDR check workers. Try again shortly."
            self._stop.set()
            self._end(self.process)
            self._join_threads()
            return False
        return True

    def _read(self, process):
        try:
            for line in process.stdout:
                line = line.strip()
                if line:
                    with self._lock:
                        self._lines.append(line)
                        del self._lines[:-400]
        except (OSError, ValueError, UnicodeError):
            pass
        self.ended = time.monotonic()
        # EOF is not proof that the process released the receiver. Reap it
        # before making the stick available to another tool.
        self._end(process)
        self._close_output()

    def _timer(self, process):
        if not self._stop.wait(self.seconds):
            self._end(process)

    def _end(self, process):
        """rtl_test is told to stop: it prints what it still held and goes. The job is "running" until it has gone:
        until then the stick is not free, and whatever wants it next waits for this."""
        with self._end_lock:
            try:
                if process.poll() is None:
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
            if process.poll() is None:
                self.error = "The RTL-SDR check process is still stopping; its receiver remains in use."
                return False
            if self._startup_failed:
                self.state = "failed"
                self.error = "Could not start the RTL-SDR check workers. Try again shortly."
            elif self.state == "running":
                self.state = "stopped" if self._by_user else "done"
            return True

    def _close_output(self):
        stream = getattr(self.process, "stdout", None)
        if stream is not None and hasattr(stream, "close"):
            try:
                stream.close()
            except (OSError, ValueError):
                pass

    def _join_threads(self):
        for thread in self._threads:
            if thread.ident is not None and thread is not threading.current_thread():
                thread.join(timeout=STOP_WAIT)
        self._threads = [thread for thread in self._threads if thread.is_alive()]
        if not self._threads:
            self._close_output()

    def stop(self):
        """Ended by you, or because something else needs the stick: here and now."""
        self._by_user = True
        self._stop.set()
        process = self.process
        if process is not None:
            self._end(process)
        self._join_threads()

    def text(self):
        with self._lock:
            return "\n".join(self._lines)

    def status(self):
        result = parse_test(self.text())
        now = time.monotonic()
        took = ((self.ended or now) - self.started) if self.started else 0.0
        running = self.state == "running"
        if self.state in ("missing", "failed"):
            level, words = "bad", self.error
        elif running and self.error:
            level, words = "warn", self.error
        elif self.measure:
            level, words = self._measured(result, running)
        elif running:
            level, words = "", "Checking stick %d: listening for %d seconds." % (self.index + 1, round(self.seconds))
        else:
            model = self.device.get("label", "").lower()
            v4l = "v4l" in model or "v4 lite" in model
            level, words = verdict(result, max(1.0, min(took, self.seconds)),
                                   v4="rtl" in model and "v4" in model and not v4l, v4l=v4l)
        result.update(state=self.state, kind=self.kind, index=self.index, seconds=took, level=level, words=words,
                      left=max(0.0, self.seconds - took) if running else 0.0)
        return result

    def _measured(self, result, running):
        if result["problem"]:
            return "bad", result["problem"]
        if result["ppm"] is None:
            if running:
                return "", "Measuring stick %d. The first reading comes after about ten seconds." % (self.index + 1)
            return "warn", "Stopped before the first reading. Let it run for at least half a minute."
        if running:
            return "", "%+d ppm so far, from %d reading%s. It settles over a minute or two." % (
                result["ppm"], result["readings"], "" if result["readings"] == 1 else "s")
        # Only a figure that can be trusted is "ok", and only that one is offered as the correction.
        ppm, count = result["ppm"], result["readings"]
        if result["late_losses"] or result["losses"] > 1:
            return "warn", "Samples were lost while it measured, so %+d ppm cannot be trusted. Use another USB " \
                           "port or a shorter cable, without a hub, and measure again." % ppm
        if not sdrset.PPM_LOW <= ppm <= sdrset.PPM_HIGH:
            return "warn", "%+d ppm is more than a stick can be off: something disturbed the measurement. " \
                           "Measure again." % ppm
        if count < SURE_READINGS:
            return "warn", "%+d ppm after %d reading%s: not settled yet. Measure again and let it run for a " \
                           "minute or more." % (ppm, count, "" if count == 1 else "s")
        return "ok", "The stick runs %+d ppm off." % ppm


# Demo mode and tests: what rtl_test would print, with no radio.

DEMO_HEAD = ("Found 1 device(s):", "  0:  Realtek, RTL2838UHIDIR, SN: 00000001", "",
             "Using device 0: Generic RTL2832U OEM", "Found Rafael Micro R820T tuner",
             "Supported gain values (29): 0.0 0.9 1.4 2.7 3.7 7.7 8.7 12.5 14.4 15.7 16.6 19.7 20.7 22.9 25.4 "
             "28.0 29.7 32.8 33.8 36.4 37.2 38.6 40.2 42.1 43.4 43.9 44.5 48.0 49.6",
             "[R82XX] PLL not locked!", "Sampling at 2048000 S/s.", "",
             "Info: This tool will continuously read from the device, and report if",
             "samples get lost. If you observe no further output, everything is fine.", "",
             "Reading samples in async mode...")
DEMO_PPM = (47, 43, 41, 40, 39, 39, 38, 38, 38, 38, 38, 38)
DEMO_USAGE = "Usage:\t[-d device_index (default: 0)]\n\t[-g tuner_gain (default: automatic)]\n" \
             "\t[-p ppm_error (default: 0)]\n\t[-T enable bias-T on GPIO PIN 0 (works for rtl-sdr.com v3 dongles)]\n"


class _DemoLines:
    def __init__(self, process):
        self.process, self.sent = process, 0

    def __iter__(self):
        return self

    def __next__(self):
        p = self.process
        if self.sent < len(p.script):
            wait, line = p.script[self.sent]
            self.sent += 1
            if wait and p.stopped.wait(wait):
                raise StopIteration
            return line + "\n"
        if p.finite:
            raise StopIteration
        p.stopped.wait()            # nothing more to say until it is ended
        raise StopIteration


class DemoProcess:
    """Stands in for rtl_test: the lines of a healthy R820T stick, and with -p a frequency error that settles."""

    def __init__(self, args, gap=1.0, finite=False, lost=(), **_):
        self.args, self.finite = list(args), finite
        self.stopped = threading.Event()
        self.returncode = None
        script = [(0, line) for line in DEMO_HEAD]
        script += [(0, "lost at least %d bytes" % n) for n in lost]
        if "-p" in self.args:
            script += [(gap, "real sample rate: %d current PPM: %d cumulative PPM: %d" % (
                2048000 + ppm * 2, ppm + (i % 3) - 1, ppm)) for i, ppm in enumerate(DEMO_PPM)]
        self.script = script
        self.stdout = _DemoLines(self)
        self.stderr = None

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


def demo_launcher(gap=1.0, finite=False, lost=()):
    return lambda args, **kwargs: DemoProcess(args, gap=gap, finite=finite, lost=lost)


def demo_runner(args, **_):
    """The help of a current rtl-sdr tool, bias tee and all."""
    class Done:
        stdout, stderr, returncode = "", DEMO_USAGE, 1
    return Done()
