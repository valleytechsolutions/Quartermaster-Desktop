"""Turning the screen: landscape, portrait either way, or upside down, on whatever Linux desktop the app runs on.

Angles are clockwise turns of the picture, the way every display tool names them:
    0    Landscape           the usual way up
    90   Portrait right      the top of the picture on the right edge of the panel
    180  Landscape flipped   upside down
    270  Portrait left       the top of the picture on the left edge of the panel

The screen is turned by the desktop's own display tool, so the whole desktop turns with the app, a touch screen
keeps working where you touch, and the choice is the same one the system settings would make:
- kscreen-doctor  KDE Plasma, on Wayland and on X11
- wlr-randr       wlroots desktops: labwc and Wayfire (Raspberry Pi OS), sway, river
- xrandr          every other X11 desktop: Xfce (Kali), MATE (Parrot), LXDE, Cinnamon, GNOME on X11, i3
                  and the touch screen is mapped again with xinput, which X11 does not do by itself.
GNOME on Wayland has no command for it that leaves other screens alone, so there the app opens GNOME's display
settings instead and says so.

Automatic follows the accelerometer of a convertible or a tablet: through iio-sensor-proxy when it runs (most
desktops start it), or straight from the kernel's IIO accelerometer otherwise.

Nothing here draws; the window and Settings call it. Every command goes through `run`, so tests replace it."""

import glob
import json
import math
import os
import re
import shutil
import subprocess
from pathlib import Path

ANGLES = (0, 90, 180, 270)
NAMES = {0: "Landscape", 90: "Portrait right", 180: "Landscape flipped", 270: "Portrait left"}
HINTS = {0: "The usual way up", 90: "The top of the picture on the right edge",
         180: "Upside down", 270: "The top of the picture on the left edge"}
# The same turns in each tool's words.
XRANDR = {0: "normal", 90: "right", 180: "inverted", 270: "left"}
KSCREEN = {0: "normal", 90: "right", 180: "inverted", 270: "left"}
KSCREEN_CODES = {1: 0, 2: 270, 4: 180, 8: 90}            # KScreen::Output::Rotation in kscreen-doctor -j
WLR = {0: "normal", 90: "90", 180: "180", 270: "270"}
# iio-sensor-proxy's AccelerometerOrientation: which edge of the panel points up, and the turn that keeps the
# picture upright.
SENSOR = {"normal": 0, "right-up": 90, "bottom-up": 180, "left-up": 270}
INTERNAL = re.compile(r"^(eDP|LVDS|DSI|DPI|panel|default)", re.I)
TIMEOUT = 8


def run(command, timeout=TIMEOUT):
    """(exit code, output). 127 when the program is missing, 124 when it hangs."""
    try:
        done = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
        return done.returncode, (done.stdout or "") + (done.stderr or "")
    except FileNotFoundError:
        return 127, "%s is not installed" % command[0]
    except subprocess.TimeoutExpired:
        return 124, "%s did not answer" % command[0]
    except OSError as e:
        return 126, str(e)


def turned(angle, by):
    """The angle after turning a further `by` degrees clockwise."""
    return (int(angle) + int(by)) % 360


def portrait(angle):
    return int(angle) % 180 == 90


def normalize(value):
    """A stored choice: "system", "auto", or one of ANGLES as text. Anything else is "system"."""
    value = str(value).strip().lower()
    if value in ("system", "auto"):
        return value
    try:
        angle = int(value) % 360
    except ValueError:
        return "system"
    return str(angle) if angle in ANGLES else "system"


def describe(angle):
    return "%s (%d°)" % (NAMES[angle], angle)


class Screen:
    """One display output, as a display tool sees it."""

    def __init__(self, name, angle=0, primary=False, internal=None, enabled=True):
        self.name, self.angle, self.primary, self.enabled = name, angle, primary, enabled
        self.internal = bool(INTERNAL.match(name)) if internal is None else internal

    def __repr__(self):
        return "Screen(%r, %d)" % (self.name, self.angle)


def pick(screens, hint=None):
    """The screen to turn: the one the app is on when that is known, else the built-in panel, else the main one."""
    screens = [s for s in screens if s.enabled]
    if not screens:
        return None
    for s in screens:
        if hint and s.name == hint:
            return s
    for test in (lambda s: s.internal, lambda s: s.primary, lambda s: True):
        for s in screens:
            if test(s):
                return s
    return None


class Tool:
    """A way to turn the screen. `name` is shown in Settings."""
    name = ""
    program = ""

    def __init__(self, runner=run, env=None):
        self.run = runner
        self.env = os.environ if env is None else env

    def usable(self):
        return bool(shutil.which(self.program))

    def screens(self):
        return []

    def rotate(self, screen, angle):
        """(ok, message)"""
        raise NotImplementedError


class KScreen(Tool):
    name = "KDE display settings (kscreen-doctor)"
    program = "kscreen-doctor"

    def screens(self):
        code, out = self.run(["kscreen-doctor", "-j"])
        if code != 0:
            return []
        try:
            start = out.index("{")
            data = json.loads(out[start:out.rindex("}") + 1])
        except ValueError:
            return []
        found = []
        for o in data.get("outputs", []):
            if not o.get("connected", True):
                continue
            found.append(Screen(str(o.get("name") or o.get("id")), KSCREEN_CODES.get(o.get("rotation"), 0),
                                bool(o.get("primary") or o.get("priority") == 1),
                                internal=(o.get("type") in (7, "Panel")) or None,     # 7: a built-in panel
                                enabled=bool(o.get("enabled", True))))
        return found

    def rotate(self, screen, angle):
        code, out = self.run(["kscreen-doctor", "output.%s.rotation.%s" % (screen.name, KSCREEN[angle])])
        if code == 0 and "error" not in out.lower():
            return True, ""
        return False, out.strip() or "kscreen-doctor said no"


class Wlr(Tool):
    name = "wlr-randr"
    program = "wlr-randr"

    def usable(self):
        return bool(self.env.get("WAYLAND_DISPLAY")) and super().usable()

    def screens(self):
        code, out = self.run(["wlr-randr", "--json"])
        if code == 0:
            try:
                return [Screen(o["name"], int(WLR_BACK.get(str(o.get("transform", "normal")), 0)),
                               enabled=bool(o.get("enabled", True)))
                        for o in json.loads(out)]
            except (ValueError, KeyError, TypeError):
                pass
        # Older wlr-randr has no --json.
        code, out = self.run(["wlr-randr"])
        if code != 0:
            return []
        found, current = [], None
        for line in out.splitlines():
            if line and not line[0].isspace():
                current = Screen(line.split()[0])
                found.append(current)
            elif current is not None:
                m = re.match(r"\s+Transform:\s*(\S+)", line)
                if m:
                    current.angle = WLR_BACK.get(m.group(1), 0)
                m = re.match(r"\s+Enabled:\s*(\S+)", line)
                if m:
                    current.enabled = m.group(1).lower() == "yes"
        return found

    def rotate(self, screen, angle):
        code, out = self.run(["wlr-randr", "--output", screen.name, "--transform", WLR[angle]])
        return (True, "") if code == 0 else (False, out.strip() or "wlr-randr said no")


WLR_BACK = {v: k for k, v in WLR.items()}


class XRandr(Tool):
    name = "xrandr"
    program = "xrandr"

    def usable(self):
        return bool(self.env.get("DISPLAY")) and not self.env.get("WAYLAND_DISPLAY") and super().usable()

    def screens(self):
        code, out = self.run(["xrandr", "--query"])
        if code != 0:
            return []
        found = []
        for line in out.splitlines():
            m = re.match(r"^(\S+) connected( primary)?\s*(\d+x\d+[+-]\d+[+-]\d+)?\s*(normal|left|inverted|right)?\b",
                         line)
            if m:
                angle = {"right": 90, "inverted": 180, "left": 270}.get(m.group(4) or "normal", 0)
                found.append(Screen(m.group(1), angle, bool(m.group(2)), enabled=bool(m.group(3))))
        return found

    def rotate(self, screen, angle):
        code, out = self.run(["xrandr", "--output", screen.name, "--rotate", XRANDR[angle]])
        if code != 0:
            return False, out.strip() or "xrandr said no"
        self.map_touch(screen)
        return True, ""

    def map_touch(self, screen):
        """X11 leaves a touch screen or pen in the old direction; tie each one to the turned screen."""
        if not shutil.which("xinput"):
            return 0
        code, out = self.run(["xinput", "list", "--name-only"])
        if code != 0:
            return 0
        mapped = 0
        for name in out.splitlines():
            name = name.strip()
            low = name.lower()
            if not name or not any(word in low for word in ("touch", "stylus", "pen", "wacom", "goodix", "elan", "ilitek")):
                continue
            if "touchpad" in low or "keyboard" in low:
                continue
            code, _ = self.run(["xinput", "map-to-output", name, screen.name])
            mapped += code == 0
        return mapped


TOOLS = (KScreen, Wlr, XRandr)


def desktop(env=None):
    env = os.environ if env is None else env
    return (env.get("XDG_CURRENT_DESKTOP") or env.get("DESKTOP_SESSION") or "").upper()


def wayland(env=None):
    env = os.environ if env is None else env
    return bool(env.get("WAYLAND_DISPLAY")) or env.get("XDG_SESSION_TYPE", "").lower() == "wayland"


def choose(runner=run, env=None):
    """The display tool for this desktop, or None."""
    env = os.environ if env is None else env
    kde = "KDE" in desktop(env)
    gnome_wayland = "GNOME" in desktop(env) and wayland(env)
    for cls in TOOLS:
        tool = cls(runner, env)
        if cls is KScreen and not kde:
            continue
        if gnome_wayland and cls is not KScreen:
            return None         # wlr-randr and xrandr cannot turn a GNOME Wayland screen
        if tool.usable():
            return tool
    return None


def settings_command(env=None):
    """The desktop's own display settings, for when the app cannot turn the screen itself."""
    d = desktop(env)
    options = []
    if "KDE" in d:
        options += [["systemsettings", "kcm_kscreen"], ["kcmshell6", "kcm_kscreen"], ["kcmshell5", "kcm_kscreen"]]
    if "GNOME" in d or "UNITY" in d or "BUDGIE" in d:
        options += [["gnome-control-center", "display"]]
    if "XFCE" in d:
        options += [["xfce4-display-settings"]]
    if "MATE" in d:
        options += [["mate-display-properties"]]
    if "CINNAMON" in d:
        options += [["cinnamon-settings", "display"]]
    if "LXQT" in d:
        options += [["lxqt-config-monitor"]]
    options += [["wdisplays"], ["arandr"], ["lxrandr"], ["raindrop"]]
    for command in options:
        if shutil.which(command[0]):
            return command
    return None


class Display:
    """What Settings and the window use: where the screen stands, and turning it."""

    def __init__(self, runner=run, env=None):
        self.runner = runner
        self.env = os.environ if env is None else env
        self.windows = os.name == "nt" and env is None
        self.tool = None if self.windows else choose(runner, self.env)

    @property
    def can_rotate(self):
        return self.tool is not None

    def why_not(self):
        if self.windows:
            return "Set Display orientation in Windows Settings."
        if self.tool is not None:
            return ""
        if "GNOME" in desktop(self.env) and wayland(self.env):
            return ("GNOME on Wayland only lets its own settings turn the screen. Use Open display settings, "
                    "then Orientation.")
        if wayland(self.env):
            return "This Wayland desktop has no display command the app knows. Install wlr-randr, or use its settings."
        return "No display tool was found. Install x11-xserver-utils (xrandr), or use the desktop's settings."

    def screen(self, hint=None):
        if self.tool is None:
            return None
        return pick(self.tool.screens(), hint)

    def current(self, hint=None):
        s = self.screen(hint)
        return None if s is None else s.angle

    def rotate(self, angle, hint=None):
        """(ok, message, screen name). Turning to the angle it already has is fine and does nothing."""
        angle = int(angle) % 360
        if angle not in ANGLES:
            return False, "Pick 0, 90, 180 or 270 degrees", None
        if self.tool is None:
            return False, self.why_not(), None
        s = self.screen(hint)
        if s is None:
            return False, "No screen was found to turn", None
        if s.angle == angle:
            return True, "", s.name
        ok, message = self.tool.rotate(s, angle)
        return ok, message, s.name

    def open_settings(self):
        if self.windows:
            try:
                os.startfile("ms-settings:display")
                return True
            except OSError:
                return False
        command = settings_command(self.env)
        if command is None:
            return False
        try:
            subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
            return True
        except OSError:
            return False


# Automatic: which way up the device is held.

IIO = "/sys/bus/iio/devices"


def orientation_from(x, y, z=0.0, last=None):
    """The turn that keeps the picture upright, from an accelerometer reading in the panel's own axes (x to the
    right, y up, as Linux IIO and iio-sensor-proxy use them), or `last` when the device lies flat or is in between.
    Gravity has to lean well past 45 degrees before the screen turns, so it never flips back and forth."""
    flat = math.hypot(x, y)
    if flat < 1e-9 or flat < abs(z) * 0.6:
        return last
    tilt = math.degrees(math.atan2(x, -y)) % 360     # 0 when held the usual way (gravity down the panel)
    for angle in ANGLES:
        gap = min(abs(tilt - angle), 360 - abs(tilt - angle))
        if gap <= 30:
            return (360 - angle) % 360 if angle else 0
    return last


def mount_matrix(text):
    """The IIO mount matrix ("1, 0, 0; 0, -1, 0; 0, 0, 1"), or the identity."""
    try:
        rows = [[float(v) for v in row.split(",")] for row in text.strip().split(";")]
        if len(rows) == 3 and all(len(r) == 3 for r in rows):
            return rows
    except ValueError:
        pass
    return [[1, 0, 0], [0, 1, 0], [0, 0, 1]]


class Accelerometer:
    """The kernel's accelerometer, read straight from sysfs. `root` is for tests."""

    def __init__(self, root=IIO):
        self.root = Path(root)
        self.path = self._find()

    def _find(self):
        for folder in sorted(glob.glob(str(self.root / "iio:device*"))):
            folder = Path(folder)
            if (folder / "in_accel_x_raw").exists() and (folder / "in_accel_y_raw").exists():
                # Lid and base sensors of some convertibles: the base one is no help for the screen.
                if "base" in _read(folder / "label").lower() or "base" in _read(folder / "location").lower():
                    continue
                return folder
        return None

    def __bool__(self):
        return self.path is not None

    def reading(self):
        if self.path is None:
            return None
        try:
            raw = [float(_read(self.path / ("in_accel_%s_raw" % axis)) or 0) for axis in "xyz"]
        except ValueError:
            return None
        m = mount_matrix(_read(self.path / "mount_matrix") or _read(self.path / "in_accel_mount_matrix"))
        return tuple(sum(m[r][c] * raw[c] for c in range(3)) for r in range(3))


def _read(path):
    try:
        return Path(path).read_text().strip()
    except OSError:
        return ""
