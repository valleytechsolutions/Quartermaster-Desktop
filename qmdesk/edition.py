"""Handheld display settings for the HackberryPi CM5 and ClockworkPi uConsole.

Apply before building widgets or starting a tile renderer. The installer can identify the device even on
an external screen. Otherwise use the board and panel together so a laptop with a 720p screen stays a desktop.
Desktop defaults live in the modules themselves and are checked against TUNING in tests/test_edition.py.
"""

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
    ("qmdesk.tilemap", "FRAME_MS", 33, 50),             # map follows a moving position: 30 -> 20 frames a second
    ("qmdesk.reconpage", "SWEEP_FRAME_MS", 33, 50),     # the radar sweep: 30 -> 20 frames a second
    ("qmdesk.bandlanes", "FRAME_MS", 50, 125),          # the Wardrive page's channel analyzer: 20 -> 8 frames a second
    ("qmdesk.reconpage", "BAR_FRAME_MS", 40, 66),       # Recon's signal bars: 25 -> 15 steps a second
    ("qmdesk.touch", "FRAME_RATE", "Fps60", "Fps30"),   # a flicked list's glide
    ("qmdesk.boot", "FRAME_MS", 16, 33),                # the boot animation: 60 -> 30 frames a second
    ("qmdesk.vector", "RENDER_THREADS", 2, 1),          # offline map tiles rendered at once
    ("qmdesk.vector", "CACHE_BYTES", 0, 48 * 1024 * 1024),      # decoded images per renderer
    ("qmdesk.vector", "PREPARED_BYTES", 96 * 1024 * 1024, 32 * 1024 * 1024),
    ("qmdesk.tilemap", "MEMORY_BYTES", 0, 32 * 1024 * 1024),    # raster fallback per map
    ("qmdesk.tilemap", "TILE_BATCH_MS", 0, 50),                # group tile arrivals within one frame
    ("qmdesk.receiver", "DEFAULT_RATE", 2_400_000, 1_024_000),  # the Waterfall tab: MHz worked through at once
    ("qmdesk.receiverpage", "FRAME_MS", 40, 66),        # ... and how often its pictures are drawn
    ("qmdesk.locate", "SOLVE_BUDGET_S", 0.10, 0.04),    # Recon placing on the screen thread, per second
)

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
    if "uconsole" in model:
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
    if _state["tuned"] != _state["applied"]:
        apply(_state["tuned"])
    return _state["tuned"]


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
    state = "On" if tuned() else "Off"
    if name():
        return "%s · %s" % (name(), state)
    return "%s." % state
