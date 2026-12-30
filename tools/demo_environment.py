"""Keep documentation renderers away from the user's settings, accounts and caches.

Call before importing the app: several modules resolve their default paths at import time.
The caller owns the temporary directory's lifetime.
"""
import os
from pathlib import Path


def isolate(root):
    root = Path(root)
    for key, folder in (("APPDATA", "config"), ("LOCALAPPDATA", "data"),
                        ("XDG_CONFIG_HOME", "config"), ("XDG_DATA_HOME", "data"),
                        ("XDG_CACHE_HOME", "cache")):
        os.environ[key] = str(root / folder)
    os.environ["QUARTERMASTER_CONFIG"] = str(root / "config" / "engine.json")
    os.environ["QUARTERMASTER_ACCOUNTS"] = str(root / "config" / "accounts.json")
    os.environ["QMDESK_OFFLINE"] = "1"
    os.environ["QT_QPA_PLATFORM"] = "offscreen"

