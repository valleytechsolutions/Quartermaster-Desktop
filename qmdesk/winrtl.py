"""Windows receiver selection without blocking page refresh or guessing USB order.

PnP names receivers even when drivers are missing. An isolated helper loads the
selected tools' adjacent librtlsdr and reads only count/USB descriptor functions.
It never calls rtlsdr_open or invokes a selector that might start radio sampling.
"""

import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

from quartermaster import hardware, winsdr
from . import rtl_inventory

_lock = threading.Lock()
_key = None
_mapping = {}
_working = False
_finished = 0.0
_error = ""


def fingerprint(rows):
    return tuple((r.get("port"), r.get("serial"), r.get("driver"), r.get("problem")) for r in rows)


def parse_devices(text):
    return [(int(m[1]), m[2].strip()) for m in
            re.finditer(r"^\s*(\d{1,4}):[^\r\n]*, SN: ([^\r\n]{1,256})$", text, re.M)]


def numeric_index(value):
    """Windows C strtol(base=0) accepts signed, octal and hex index spellings."""
    if not re.fullmatch(r"[+-]?(?:0[xX][0-9A-Fa-f]+|0[0-7]*|[1-9][0-9]*)", value):
        return None
    unsigned = value.lstrip("+-")
    base = 16 if unsigned.lower().startswith("0x") else 8 if unsigned.startswith("0") else 10
    number = int(value, base)
    return number if -2 ** 31 <= number < 2 ** 31 else None


def selections(rows, listed, *, count=None):
    count = len(listed) if count is None else count
    if type(count) is not int or not 0 <= count <= rtl_inventory.MAX_DEVICES or \
            any(type(i) is not int or not 0 <= i < count for i, _ in listed) or len({i for i, _ in listed}) != len(listed):
        return {}
    result = {}
    for row in rows:
        serial = row.get("serial", "")
        matches = [(index, value) for index, value in listed if serial and value.casefold() == serial.casefold()]
        if len(matches) == 1 and sum(r.get("serial", "").casefold() == serial.casefold() for r in rows) == 1:
            index, value = matches[0]
            # These tools may fall back to a serial prefix/suffix if a receiver
            # disappears. Refuse known collisions before opening either radio.
            if any(other != value and (other.startswith(value) or other.endswith(value)) for _, other in listed):
                continue
            # rtl_* treats a small numeric serial as an index before trying a
            # serial match. Never silently select another receiver that way.
            numeric = numeric_index(value)
            if numeric is not None and 0 <= numeric < count:
                if len(rows) == count == 1 and index == 0:
                    result[row["port"]] = "0"
            else:
                result[row["port"]] = value
        elif len(rows) == len(listed) == count == 1 and not serial:
            result[row["port"]] = "0"
    return result


def library_for(binary):
    if not binary:
        return None
    folder = Path(binary).resolve().parent
    return next((path for name in ("rtlsdr.dll", "librtlsdr.dll") if (path := folder / name).is_file()), None)


def helper_command(library, output):
    command = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, "-m", "qmdesk"]
    return command + ["--sdr-list", str(library), "--out", str(output)]


def _probe(key, rows, library):
    global _mapping, _working, _finished, _error
    mapping, error = {}, ""
    try:
        with tempfile.TemporaryDirectory(prefix="qmdesk-rtl-inventory-") as folder:
            output = Path(folder) / "devices.json"
            command = helper_command(library, output)
            cwd = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent.parent
            done = subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                  timeout=3, stdin=subprocess.DEVNULL, cwd=str(cwd),
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if done.returncode:
                raise OSError("RTL-SDR descriptor helper failed")
            with output.open("rb") as source:
                payload = source.read(rtl_inventory.MAX_OUTPUT + 1)
            count, listed = rtl_inventory.read_result(payload)
            mapping = selections(rows, listed, count=count)
            if not count:
                error = "The RTL-SDR tools cannot enumerate this receiver. Check its WinUSB driver and USB connection."
            elif len(listed) < count:
                # A successful child can still fail to read a device's USB
                # strings temporarily. Keep it in the bounded retry path so
                # closing another SDR program does not require an app restart.
                error = "A receiver's USB identity could not be read. Close other SDR programs; checking again shortly."
    except (OSError, subprocess.SubprocessError, ValueError):
        error = "The RTL-SDR descriptor check failed or timed out. Check the installed tools and USB connection."
    finally:
        with _lock:
            if key == _key:
                _mapping, _error, _finished = mapping, error, time.monotonic()
            _working = False


def inventory(rows=None, *, refresh=False):
    global _key, _mapping, _working, _finished, _error
    if refresh and rows is None:
        winsdr.usb_devices(refresh=True)
    rows = hardware.rtl_sdr_dongles() if rows is None else [dict(r) for r in rows]
    binary = shutil.which("rtl_test")
    library = library_for(binary)
    try:
        stamp = (os.stat(binary).st_mtime_ns, library.stat().st_mtime_ns) if binary and library else None
    except OSError:
        stamp = None
    key = (fingerprint(rows), binary, str(library), stamp)
    with _lock:
        if key != _key:
            _key, _mapping, _finished, _error = key, {}, 0.0, ""
        if library and any(r.get("ready") for r in rows) and not _working and (
                not _finished or (_error and time.monotonic() - _finished >= 10)):
            _working = True
            try:
                threading.Thread(target=_probe, args=(key, rows, library), daemon=True,
                                 name="rtl-device-list").start()
            except (RuntimeError, OSError):
                _working, _finished = False, time.monotonic()
                _error = "The RTL-SDR descriptor check could not start. Try again shortly."
        mapping, error, pending = dict(_mapping), _error, not _finished
    for row in rows:
        row["selector"] = mapping.get(row["port"])
        row["selection_error"] = (winsdr.problem_words(row) if not row.get("ready") else
                                  "rtl_test is missing. Install the Windows RTL-SDR tools." if not binary else
                                  "The RTL-SDR library is missing beside rtl_test. Repair the Windows RTL-SDR tools." if library is None else
                                  "Checking the receiver's USB identity; try again in a moment." if pending else
                                  error or "Receiver identity is ambiguous. Connect one RTL-SDR at a time or assign unique serials."
                                  if row["selector"] is None else "")
    return rows


def selector(index=0, rows=None):
    rows = inventory() if rows is None else rows
    if not 0 <= index < len(rows):
        raise OSError("The selected RTL-SDR is no longer connected.")
    row = rows[index]
    if row.get("selection_error") or row.get("selector") is None:
        raise OSError(row.get("selection_error") or "The RTL-SDR identity has not been checked yet.")
    return str(row["selector"])


def launcher(sticks):
    """Pin this start to the observed attachments; reject hotplug before Popen."""
    expected = fingerprint(sticks)

    def launch(args, **kwargs):
        args = list(args)
        name = os.path.basename(str(args[0])).lower().removesuffix(".exe")
        if name in ("rtl_test", "rtl_fm", "rtl_power", "rtl_433", "rtl_adsb", "rtl_tcp") and "-d" in args:
            current = inventory(refresh=True)
            if fingerprint(current) != expected:
                raise OSError("The RTL-SDR connections changed. Select the receiver again.")
            pos = args.index("-d") + 1
            value = selector(int(args[pos]), sticks)
            args[pos] = (":" + value if name == "rtl_433" and value != "0" else value)
        kwargs["creationflags"] = kwargs.get("creationflags", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        return subprocess.Popen(args, **kwargs)

    return launch


class SelectedCommand(list):
    """An aircraft command bound to one already verified attachment snapshot."""
    def __init__(self, args, rows, index, option, value):
        super().__init__(args)
        self.attachments = fingerprint(rows)
        self.receiver_index, self.option, self.value = index, option, value


def aircraft_command(args, option, index=0):
    # Aircraft builds commands on its own receiver worker. Give its initial
    # descriptor helper a bounded chance to finish, avoiding a normal startup
    # being misreported as a failed decoder with a 30-second retry delay.
    deadline = time.monotonic() + 3.25
    rows = inventory()
    while index < len(rows) and rows[index].get("selector") is None and time.monotonic() < deadline:
        with _lock:
            pending = _working
        if not pending:
            break
        time.sleep(.02)
        rows = inventory()
    value = selector(index, rows)
    command = list(args)
    command[command.index(option) + 1] = value
    return SelectedCommand(command, rows, index, option, value)


def aircraft_launcher(args, **kwargs):
    """Validate the bound attachment again immediately before a native aircraft Popen."""
    if not isinstance(args, SelectedCommand):
        raise OSError("The Windows aircraft decoder has no verified receiver selection.")
    current = inventory(refresh=True)
    if fingerprint(current) != args.attachments or selector(args.receiver_index, current) != args.value:
        raise OSError("The RTL-SDR connections changed. Start Aircraft again after selecting the receiver.")
    try:
        selected = args[args.index(args.option) + 1]
    except (ValueError, IndexError):
        raise OSError("The aircraft receiver command changed after selection.") from None
    if selected != args.value:
        raise OSError("The aircraft receiver command changed after selection.")
    kwargs["creationflags"] = kwargs.get("creationflags", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.Popen(list(args), **kwargs)
