"""Desktop app directories, with per-user defaults on Linux and Windows."""

import os
from pathlib import Path

from . import WINDOWS

HOME = Path.home()
if WINDOWS:
    CONFIG = Path(os.environ.get("APPDATA") or HOME / "AppData" / "Roaming") / "Quartermaster Desktop"
    DATA = Path(os.environ.get("LOCALAPPDATA") or HOME / "AppData" / "Local") / "Quartermaster Desktop"
    CACHE = DATA / "cache"
else:
    CONFIG = Path(os.environ.get("XDG_CONFIG_HOME", HOME / ".config")) / "quartermaster-desktop"
    DATA = Path(os.environ.get("XDG_DATA_HOME", HOME / ".local" / "share")) / "quartermaster-desktop"
    CACHE = Path(os.environ.get("XDG_CACHE_HOME", HOME / ".cache")) / "quartermaster-desktop"
