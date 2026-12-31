"""Record the versions used to build the portable Windows runtime."""
import argparse
from importlib.metadata import version
import json
import platform
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from qmdesk import __version__

RUNTIME = ("PySide6-Essentials", "PySide6-Addons", "shiboken6", "pyserial", "cryptography", "numpy", "Pillow",
           "winrt-runtime", "winrt-Windows.Devices.Bluetooth.Advertisement", "winrt-Windows.Devices.Bluetooth",
           "winrt-Windows.Foundation", "winrt-Windows.Foundation.Collections", "winrt-Windows.Storage.Streams")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    report = {
        "application": "Quartermaster Desktop", "version": __version__, "source_commit": revision,
        "python": platform.python_version(), "architecture": platform.machine(),
        "runtime_component_versions": {name: version(name) for name in RUNTIME},
        "build_tool": {"PyInstaller": version("pyinstaller")},
        "setup_guide": "START-HERE.md",
        "separate_setup": ["RTL-SDR WinUSB driver", "RTL-SDR tools and DLLs", "rtl_433", "ffplay",
                           "WSL2 / usbipd-win / Linux distribution / Docker for the optional MeshStick bridge",
                           "Compatible Meshtastic or MeshCore host service or companion firmware"],
        "note": "Component versions describe the packaged runtime. Hardware drivers, optional receiver tools "
                "and mesh services require separate setup; see START-HERE.md."
    }
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print("Wrote runtime versions for Quartermaster Desktop " + __version__)


if __name__ == "__main__":
    main()
