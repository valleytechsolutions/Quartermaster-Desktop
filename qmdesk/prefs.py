"""Settings of the desktop app alone, kept apart from Quartermaster's own settings file, which keeps only its own."""

import json
import os
from pathlib import Path

PATH = Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config"))) / "quartermaster-desktop" / "desktop.json"
DEFAULTS = {"plan": "", "show_plan": False, "map_source": "auto", "map_files": [],
            # Turn-by-turn: speak the directions, distances in "auto" (from the language settings), "imperial" or
            # "metric", and the plan being driven, so guidance comes back after a restart.
            "voice": True, "units": "auto", "guiding": "",
            "keep_awake": True}


class Prefs(dict):
    def __init__(self, path=PATH):
        super().__init__(DEFAULTS)
        self.path = Path(path) if path else None
        if self.path is not None:
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                self.update({k: v for k, v in data.items() if k in DEFAULTS and type(v) is type(DEFAULTS[k])})
            except (OSError, ValueError):
                pass

    def set(self, key, value):
        self[key] = value
        if self.path is None:
            return True
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            tmp = self.path.with_name("." + self.path.name)
            tmp.write_text(json.dumps(dict(self), indent=1) + "\n", encoding="utf-8")
            os.replace(tmp, self.path)
            return True
        except OSError:
            return False
