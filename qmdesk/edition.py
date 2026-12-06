"""The handheld edition: the whole app, tuned for the HackberryPi CM5 and the ClockworkPi uConsole.

Both are Raspberry Pi Compute Modules (CM4 or CM5) with a small screen, drawn by the CPU. The app keeps every page,
tab and feature on them; what changes is how often things that only look nicer are drawn, so the CPU is left for
scanning and for answering a finger or a key at once:

- the maps glide, zoom and follow you at 20 frames a second instead of 30, and Recon's radar turns at 20;
- a list flicked with a finger glides at 30 frames a second instead of 60, and the boot animation plays at 30;
- Recon works out where devices are for at most 40 ms of each second on the screen thread instead of 100, so
  the radar never stops for a tenth of a second (every place is still found, over a few more seconds);
- the offline map renders its tiles on one thread instead of two, so drawing never queues behind both, and
  keeps twice as many tiles ready, so panning back over a street does not render it again;
- once the window is up, everything made at start is set aside from Python's garbage collector, and full
  collections come less often, so a busy wardrive is not held up for one.

Everywhere else (laptops, desktops, other cyberdecks) nothing here runs, and every value stays as it was. The
TUNING table holds both: what the desktop has, and what the handheld edition sets. tests/test_edition.py checks
that the desktop values are the ones in the code.

Which device: QMDESK_DEVICE (hackberry, uconsole, or none), else the device file the installers write
(hackberry.sh, uconsole.sh), else the board and the screen: a Compute Module 5 with a 720 x 720 screen is a
HackberryPi; a Compute Module 4 or 5 with a 1280 x 720 screen is a uConsole. Settings > Display > Handheld mode
can turn the tuning off on one of them, or on for any other small computer (Automatic, On, Off).
"""

import gc
import importlib
import os
from pathlib import Path

from .prefs import PATH as PREFS_PATH

HACKBERRY, UCONSOLE = "hackberry", "uconsole"
NAMES = {HACKBERRY: "HackberryPi CM5", UCONSOLE: "ClockworkPi uConsole"}
SCREENS = {HACKBERRY: (720, 720), UCONSOLE: (720, 1280)}     # sorted (short side, long side)
DEVICE_FILE = Path(PREFS_PATH).parent / "device"
MODEL = Path("/proc/device-tree/model")
CHOICES = (("auto", "Automatic"), ("on", "On"), ("off", "Off"))

# (module, name, on the desktop, in the handheld edition)
TUNING = (
    ("qmdesk.tilemap", "FRAME_MS", 33, 50),             # map glides, zooms and follows: 30 -> 20 frames a second
    ("qmdesk.reconpage", "SWEEP_FRAME_MS", 33, 50),     # the radar sweep: 30 -> 20 frames a second
    ("qmdesk.reconpage", "BAR_FRAME_MS", 40, 66),       # Recon's signal bars: 25 -> 15 steps a second
    ("qmdesk.touch", "FRAME_RATE", "Fps60", "Fps30"),   # a flicked list's glide
    ("qmdesk.boot", "FRAME_MS", 16, 33),                # the boot animation: 60 -> 30 frames a second
    ("qmdesk.vector", "RENDER_THREADS", 2, 1),          # offline map tiles rendered at once
    ("qmdesk.vector", "CACHE_TILES", 240, 480),         # rendered offline map tiles kept
    ("qmdesk.tilemap", "MEMORY_TILES", 256, 512),       # downloaded map tiles kept in memory
    ("qmdesk.locate", "SOLVE_BUDGET_S", 0.10, 0.04),    # Recon placing on the screen thread, per second
)
GC_THRESHOLD = (5000, 20, 20)    # Python's default is (2000, 10, 10) on 3.13, (700, 10, 10) before

_state = {"device": "", "tuned": False, "applied": False}


def _text(path):
    try:
        return Path(path).read_text(errors="replace").replace("\x00", "").strip()
    except OSError:
        return ""


def device(screen=None, model_path=MODEL, device_file=None, env=None):
    """"hackberry", "uconsole" or "" (anything else). screen is the (width, height) of the display, when known."""
    env = os.environ if env is None else env
    forced = env.get("QMDESK_DEVICE", "").strip().lower()
    if forced:
        return forced if forced in NAMES else ""
    marked = _text(device_file or DEVICE_FILE).lower()
    if marked in NAMES:
        return marked
    model = _text(model_path).lower()
    if "uconsole" in model or "clockwork" in model:
        return UCONSOLE
    if screen is None or not model:
        return ""
    shape = tuple(sorted(screen))
    if "compute module 5" in model and shape == SCREENS[HACKBERRY]:
        return HACKBERRY
    if ("compute module 4" in model or "compute module 5" in model) and shape == SCREENS[UCONSOLE]:
        return UCONSOLE
    return ""


def wanted(found, choice):
    """True when the handheld tuning is on: Automatic follows the device, On and Off are the person's own."""
    if choice == "on":
        return True
    if choice == "off":
        return False
    return found in NAMES


def apply(on=True):
    """Set every tuned value, before any window is built (each timer reads its value when it is made). Off puts the
    desktop values back. Returns the names changed."""
    changed = []
    for module, name, desktop, handheld in TUNING:
        mod = importlib.import_module(module)
        value = handheld if on else desktop
        if getattr(mod, name) != value:
            setattr(mod, name, value)
            changed.append("%s.%s" % (module.rsplit(".", 1)[-1], name))
    _state["applied"] = bool(on)
    return changed


def start(prefs=None, screen=None, **found_kw):
    """Called once at start, after the QApplication is made and before the window. Returns True when the handheld
    tuning is on."""
    choice = (prefs.get("handheld", "auto") if prefs is not None else "auto") or "auto"
    found = device(screen, **found_kw)
    _state["device"] = found
    _state["tuned"] = wanted(found, choice)
    if _state["tuned"]:
        apply(True)
    return _state["tuned"]


def settled():
    """Once the window is up: what was made at start is left out of every garbage collection from now on, and the
    collector runs less often. Only in the handheld edition."""
    if not _state["tuned"]:
        return False
    gc.collect()
    gc.freeze()
    gc.set_threshold(*GC_THRESHOLD)
    return True


def tuned():
    return _state["tuned"]


def device_name():
    """"hackberry", "uconsole" or "", as found at start."""
    return _state["device"]


def name():
    """The device's name, or "" on any other computer."""
    return NAMES.get(_state["device"], "")


def describe():
    """A line for Settings and About."""
    if _state["tuned"]:
        return "On%s: maps and animations drawn at 20 to 30 frames a second, so scanning and touch stay quick." % (
            " for the " + name() if name() else "")
    if name():
        return "Off on this %s: every animation at full speed." % name()
    return "Off: every animation at full speed."
