"""The Update button: finds a newer Quartermaster Desktop release on GitHub, and installs it.

The check only reads the latest release's version; nothing is downloaded until the user presses Update. Updating runs
the same one-line installer as a first install, in a terminal window so the user sees each step and can type their
password. The app closes first, so a running scan saves its log and the radio helper can be restarted, and the new
version opens by itself once the installer finishes."""

import os
from pathlib import Path
import shlex
import shutil
import subprocess
import threading

from quartermaster import updates_check

from . import __version__

REPO = "valleytechsolutions/Quartermaster-Desktop"
LATEST = "https://api.github.com/repos/%s/releases/latest" % REPO
INSTALLER = "https://raw.githubusercontent.com/%s/main/install.sh" % REPO
RELEASES = "https://github.com/%s/releases" % REPO
LAUNCHER = Path.home() / ".local" / "bin" / "quartermaster-desktop"
EVERY = 6 * 3600.0           # seconds between checks while the app is open
FIRST = 15.0                 # the first check waits until the app has settled

# Terminal windows, each with the word that comes before the command it should run.
# xdg-terminal-exec opens whichever terminal the user picked (Omarchy, and other desktops that follow the spec).
TERMINALS = (("x-terminal-emulator", "-e"), ("xdg-terminal-exec", ""), ("konsole", "-e"), ("ptyxis", "--"), ("gnome-terminal", "--"), ("kgx", "--"),
             ("xfce4-terminal", "-x"), ("mate-terminal", "-x"), ("qterminal", "-e"), ("lxterminal", "-e"),
             ("terminator", "-x"), ("tilix", "-e"), ("kitty", ""), ("alacritty", "-e"), ("ghostty", "-e"), ("foot", ""),
             ("xterm", "-e"))

UP_TO_DATE, AVAILABLE, OFFLINE, UNKNOWN = "latest", "available", "offline", "unknown"


def latest(current=__version__, opener=updates_check.fetch):
    """(state, version): AVAILABLE with the newer version, UP_TO_DATE, OFFLINE when GitHub could not be reached, or
    UNKNOWN when it answered with something unexpected."""
    # A locally labelled build follows the public version it was based on.
    current = current.split("+", 1)[0]
    reached, found = updates_check._ask(opener, LATEST, current, updates_check.github_version)
    if not reached:
        return OFFLINE, None
    if found is None:
        return UNKNOWN, None
    return (AVAILABLE if updates_check.newer(found, current) else UP_TO_DATE), found


class Checker:
    """Checks in the background now and then. `state` and `version` hold the last answer."""

    def __init__(self, current=__version__, opener=updates_check.fetch, on_found=None):
        self.current, self.opener, self.on_found = current, opener, on_found
        self.state, self.version = None, None
        self.checking = False
        self._stop = threading.Event()
        self._lock = threading.Lock()

    def start(self, first=FIRST, every=EVERY):
        threading.Thread(target=self._loop, args=(first, every), daemon=True, name="update-check").start()

    def _loop(self, first, every):
        if self._stop.wait(first):
            return
        while True:
            self.check()
            if self._stop.wait(every):
                return

    def check(self):
        with self._lock:
            self.checking = True
        try:
            state, version = latest(self.current, self.opener)
        except Exception:
            state, version = UNKNOWN, None
        with self._lock:
            # A failed check keeps a newer version found earlier.
            if state in (AVAILABLE, UP_TO_DATE) or self.state != AVAILABLE:
                self.state, self.version = state, version
            self.checking = False
        if state == AVAILABLE and self.on_found:
            self.on_found(version)
        return state, version

    def check_now(self, done):
        """Checks in the background, then calls done(state, version)."""
        threading.Thread(target=lambda: done(*self.check()), daemon=True, name="update-check-now").start()

    def stop(self):
        self._stop.set()


def terminal(which=shutil.which):
    """[program, word] of a terminal window on this computer, or None."""
    for name, word in TERMINALS:
        path = which(name)
        if path:
            return [path] + ([word] if word else [])
    return None


APP = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "quartermaster-desktop" / "app"


def script(pid, version, installer=INSTALLER, launcher=LAUNCHER, app=APP):
    """The steps the terminal window runs: wait for the app to close, install, check that the version it installed is
    the one wanted, and open it."""
    target = "version %s" % version if version else "the latest version"
    return """#!/bin/bash
echo
echo "  Updating Quartermaster Desktop to %(target)s"
echo
while kill -0 %(pid)d 2>/dev/null; do sleep 0.5; done
if curl -fsSL %(installer)s | bash; then
    got="$(sed -n 's/^__version__ = "\\(.*\\)"/\\1/p' %(init)s 2>/dev/null)"
    if [ -n %(want)s ] && [ "$got" != %(want)s ]; then
        echo
        echo "  The installer put in version ${got:-unknown}, not %(want_text)s."
        echo "  GitHub may still be catching up. Wait a minute and press Update again."
        echo "  Press Enter to open the app."
        read -r _
    fi
    echo
    echo "  Opening Quartermaster Desktop..."
    if [ -x %(launcher)s ]; then
        setsid %(launcher)s >/dev/null 2>&1 < /dev/null &
    fi
    sleep 4
else
    echo
    echo "  The update did not finish. Check the internet connection and press Update again."
    echo "  Press Enter to close this window."
    read -r _
fi
""" % {"target": target, "pid": int(pid), "installer": shlex.quote(installer), "launcher": shlex.quote(str(launcher)),
       "init": shlex.quote(str(Path(app) / "qmdesk" / "__init__.py")), "want": shlex.quote(version or ""),
       "want_text": version or "the latest"}


def command_line(installer=INSTALLER):
    """The one line a user can paste into a terminal themselves."""
    return "curl -fsSL %s | bash" % installer


def start_update(version, pid=None, folder=None, which=shutil.which, popen=subprocess.Popen):
    """Opens a terminal window that installs the update once the app (pid) has closed. True when it opened."""
    term = terminal(which)
    if term is None:
        return False
    folder = Path(folder or Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "quartermaster-desktop")
    try:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "update.sh"
        path.write_text(script(pid or os.getpid(), version))
        path.chmod(0o700)
        popen(term + ["bash", str(path)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
              stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        return False
    return True
