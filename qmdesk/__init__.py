"""Quartermaster Desktop: the Quartermaster wardriving and counter-surveillance toolkit for Linux laptops,
cyberdecks and consoles."""

import sys
from pathlib import Path

__version__ = "0.2.0"

# The Quartermaster engine ships in engine/ beside this package (see tools/sync-engine.sh). An engine installed
# system-wide, such as by a package, is used when the copy is not there.
_ENGINE = Path(__file__).resolve().parent.parent / "engine"
if (_ENGINE / "quartermaster").is_dir() and str(_ENGINE) not in sys.path:
    sys.path.insert(0, str(_ENGINE))
