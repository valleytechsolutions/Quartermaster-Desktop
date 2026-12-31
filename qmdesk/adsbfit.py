"""Which program hears the aircraft, and how it is started. A wardrive's receiver and the RTL-SDR tab's own both start
it through the engine (adsb.py, skyview.py), which asks find_rtl_adsb() for the program and rtl_command() for its
command line: both are replaced here.

dump1090 is used when it is installed, rtl_adsb otherwise. Both print each frame heard as a line of hex ("*8d...;"),
so the engine reads either the same way. dump1090 hears far more: its demodulator finds frames rtl_adsb misses, and
it mends a frame with one bit wrong (--fix) instead of dropping it. With a small antenna, that is often the difference
between planes on the map and none. rtl_adsb stays for what dump1090 cannot do: the bias tee.

The engine starts the program at a lower priority, on the last CPU (adsb.calm), so that a CardputerZero's screen
stays smooth. On a laptop that costs planes: when the computer is busy (a wardrive's map, Deep scan), a decoder held
back loses samples, and frames with them. Here it runs at normal priority on any CPU, and still ends with the app.

Each frame that fails its parity check by one bit is also mended in the engine's own decoder (modes.py), as dump1090
does: rtl_adsb has no such repair.

Kept apart from the engine (tools/sync-engine.sh), and put in place by enginefit.apply().
"""

import os
import re
import shutil
import subprocess

from . import WINDOWS

from quartermaster import adsb, modes

NAMES = ("dump1090-fa", "dump1090-mutability", "dump1090", "readsb")
GONE_WORDS = ("no supported devices", "no supported rtlsdr devices")
_help = {}
_ENGINE = {}
fixed = [0]                 # frames mended by one bit, since the app started


def usage(binary, runner=None):
    """A program's --help, asked once (never with a stick opened)."""
    runner = runner or subprocess.run
    if binary not in _help:
        try:
            done = runner([binary, "--help"], capture_output=True, text=True, timeout=5, check=False,
                          stdin=subprocess.DEVNULL, errors="replace",
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            _help[binary] = (getattr(done, "stdout", "") or "") + (getattr(done, "stderr", "") or "")
        except (OSError, subprocess.SubprocessError, ValueError):
            _help[binary] = ""
    return _help[binary]


def forget():
    _help.clear()


def is_dump1090(binary):
    name = os.path.basename(str(binary or "")).lower()
    return name.startswith("dump1090") or name in ("readsb", "readsb.exe")


def has_option(text, option):
    return re.search(r"(?<![\w-])" + re.escape(option) + r"(?=[\s=,<]|$)", text) is not None


def device_option(text):
    return next((flag for flag in ("--device-index", "--device") if has_option(text, flag)), "")


def serial_device_option(text):
    """A Windows decoder must explicitly document serial selection for its device option."""
    for flag in ("--device-index", "--device"):
        pattern = r"(?mi)^.*(?<![\w-])" + re.escape(flag) + r"(?=[\s=,<])[^\r\n]*\b(?:serial|SN)\b"
        if re.search(pattern, text):
            return flag
    return ""


def find_dump1090(which=shutil.which, runner=None):
    """An installed dump1090 that can print raw frames and pick a stick, or ""."""
    for name in NAMES:
        found = which(name)     # the app puts /usr/sbin and /usr/local/bin on its PATH (qmdesk/__init__.py)
        if found:
            text = usage(found, runner)
            native_windows = WINDOWS and str(found).lower().endswith(".exe")
            if has_option(text, "--raw") and (serial_device_option(text) if native_windows else device_option(text)):
                return found
    return ""


def wanted():
    """dump1090 unless the bias tee is on (it cannot switch it) or rtl_adsb was picked on the Stick tab."""
    from . import sdrset
    return sdrset.current.get("decoder", "auto") != "rtl_adsb" and not sdrset.current.get("bias_tee")


def find_rtl_adsb(which=shutil.which, _original=None):
    """The program the engine starts for aircraft: dump1090 when it is there and wanted, else rtl_adsb."""
    if wanted():
        found = find_dump1090(which)
        if found:
            return found
    return (_original or _ENGINE["find_rtl_adsb"])(which)


def dump1090_command(binary, prefix=()):
    from . import sdrset
    gain = sdrset.gain_value(sdrset.current["adsb_gain"])
    text = usage(binary)
    readsb = os.path.basename(str(binary)).lower() in ("readsb", "readsb.exe")
    argv = list(prefix) + _line_buffered() + [binary]
    if readsb:
        argv += ["--device-type", "rtlsdr"]
    native_windows = WINDOWS and str(binary).lower().endswith(".exe")
    option = serial_device_option(text) if native_windows else device_option(text) or "--device-index"
    if not option:
        raise OSError("This Windows aircraft decoder does not document serial receiver selection.")
    argv += [option, "0", "--raw"]
    if has_option(text, "--fix"):
        argv.append("--fix")
    argv += ["--gain", ("auto" if readsb else "-10") if gain == "auto" else gain]
    if sdrset.current["ppm"]:
        argv += ["--ppm", str(sdrset.current["ppm"])]
    if native_windows:
        from . import winrtl
        return winrtl.aircraft_command(argv, option)
    return argv


def _line_buffered(which=shutil.which):
    """Each frame is passed on as it is heard, not when a 4 KB buffer fills: with few planes that can take minutes."""
    found = None if WINDOWS else which("stdbuf")
    return [found, "-oL"] if found else []


def calm(cpu, which=shutil.which):
    """The decoder ends with the app (setpriv), but is not held back: see the module's words."""
    found = None if WINDOWS else which("setpriv")
    return [found, "--pdeathsig", "TERM"] if found else []


def program_words(which=shutil.which):
    """What hears the aircraft, for the Stick tab and the Aircraft tab: "dump1090", "rtl_adsb" or ""."""
    found = find_rtl_adsb(which)
    if not found:
        return ""
    return os.path.basename(found) if is_dump1090(found) else "rtl_adsb"


# The engine's decoder mends a long frame with one bit wrong, as dump1090 does. The parity of a frame with bit i
# flipped is the parity of the frame XOR that of bit i alone, so each wrong parity points at the one bit to flip.
# The first five bits (the kind of frame) are never changed: a mended frame stays the kind it was sent as.

def _single_bits():
    table = {}
    for bit in range(5, 112):
        data = bytearray(14)
        data[bit // 8] = 0x80 >> (bit % 8)
        table[modes.syndrome(bytes(data))] = bit
    return table


_FIX = {}


def mend(data):
    """A long DF17 or DF18 frame with its one wrong bit put right, or None when it has none to mend or more."""
    if len(data) != 14 or (data[0] >> 3) not in (17, 18):
        return None
    wrong = modes.syndrome(data)
    if not wrong:
        return None
    if not _FIX:
        _FIX.update(_single_bits())
    bit = _FIX.get(wrong)
    if bit is None:
        return None
    out = bytearray(data)
    out[bit // 8] ^= 0x80 >> (bit % 8)
    return bytes(out)


def _frame(self, data, now):
    mended = mend(data)
    if mended is not None:
        fixed[0] += 1
        data = mended
    return _ENGINE["frame"](self, data, now)


def apply():
    """Safe to call more than once."""
    if adsb.find_rtl_adsb is not find_rtl_adsb:
        _ENGINE["find_rtl_adsb"] = adsb.find_rtl_adsb
        adsb.find_rtl_adsb = find_rtl_adsb
    adsb.calm = calm
    adsb.GONE_WORDS = tuple(dict.fromkeys(tuple(adsb.GONE_WORDS) + GONE_WORDS))
    if modes.Decoder.frame is not _frame:
        _ENGINE["frame"] = modes.Decoder.frame
        modes.Decoder.frame = _frame
