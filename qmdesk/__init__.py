"""Quartermaster Desktop: the Quartermaster wardriving and counter-surveillance toolkit."""

import os
import sys
from pathlib import Path

__version__ = "0.2.79"
WINDOWS = sys.platform == "win32"

# The Quartermaster engine ships in engine/ beside this package (see tools/sync-engine.sh). An engine installed
# system-wide, such as by a package, is used when the copy is not there.
_ENGINE = Path(__file__).resolve().parent.parent / "engine"
if (_ENGINE / "quartermaster").is_dir() and str(_ENGINE) not in sys.path:
    sys.path.insert(0, str(_ENGINE))

# The radio tools (iw above all, which every Wi-Fi scan uses) live in the system folders. On Debian, Parrot and their
# kin, an app started from the menu does not look there, so it would hear Bluetooth and no Wi-Fi at all.
if not WINDOWS:
    _PATH = os.environ.get("PATH", "").split(os.pathsep)
    for _folder in ("/usr/local/sbin", "/usr/sbin", "/sbin"):
        if _folder not in _PATH:
            _PATH.append(_folder)
    os.environ["PATH"] = os.pathsep.join(p for p in _PATH if p)
else:
    # Optional receive tools are installed per user or beside a portable app.
    # Never search the process working directory for executables or DLLs.
    _PATH = os.environ.get("PATH", "").split(os.pathsep)
    _tool_roots = [Path(sys.executable).resolve().parent / "tools"]
    if os.environ.get("LOCALAPPDATA"):
        _tool_roots.append(Path(os.environ["LOCALAPPDATA"]) / "Quartermaster Desktop" / "tools")
    for _root in _tool_roots:
        for _folder in (_root, _root / "rtl-sdr", _root / "rtl_433", _root / "ffmpeg" / "bin"):
            if _folder.is_dir() and str(_folder) not in _PATH:
                _PATH.append(str(_folder))
    os.environ["PATH"] = os.pathsep.join(p for p in _PATH if p)
