"""Load helper logic for fake-backend tests; never open a privileged connection."""
import importlib.util
import os
from pathlib import Path
import sys
from types import ModuleType
from unittest.mock import patch


_path = Path(__file__).resolve().parents[2] / "engine" / "packaging" / "radiod.py"
_spec = importlib.util.spec_from_file_location("radiod_parity", _path)
radiod = importlib.util.module_from_spec(_spec)
# These tests use in-memory sockets and identities. POSIX account/locking
# modules are never called; don't turn their absence into missing logic tests.
_missing = {name: ModuleType(name) for name in ("fcntl", "grp", "pwd")} if os.name == "nt" else {}
with patch.dict(sys.modules, _missing):
    _spec.loader.exec_module(radiod)
