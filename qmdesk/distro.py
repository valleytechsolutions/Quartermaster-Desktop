"""Which family of Linux this is, and the install command the app shows for a missing tool.

The app names Debian packages everywhere (Parrot, Kali, Debian, Ubuntu, Raspberry Pi OS and Armbian all use them).
On Fedora, and its kin such as Nobara, Ultramarine and the RHEL rebuilds, the same tools have other package names and
are installed with dnf. install() turns the Debian names into the line that works here."""

import os
from pathlib import Path
import shutil

DEBIAN, FEDORA = "debian", "fedora"

# Debian package -> Fedora package. A name missing here is the same on both. None: Fedora has no package for it.
FEDORA_NAMES = {
    "rtl-433": None,                        # not in Fedora; built from source (see RTL433_SOURCE)
    "readsb": "rtl-sdr",                    # rtl_adsb, in rtl-sdr, is what the app starts when readsb is not there
    "dump1090-fa": None,
    "usb-modeswitch": "usb_modeswitch",
    "iproute2": "iproute",
    "network-manager": "NetworkManager",
    "python3-serial": "python3-pyserial",
    "python3-pil": "python3-pillow",
    "firmware-realtek": "realtek-firmware",
    "firmware-atheros": "atheros-firmware",
    "firmware-mediatek": "mt7xxx-firmware",
    "firmware-misc-nonfree": "linux-firmware",
    "python3-pyside6.qtwebenginewidgets": "python3-pyside6",
    "python3-pyside6.qtwebenginecore": "python3-pyside6",
}

RTL433_SOURCE = "https://github.com/merbanan/rtl_433"

_CACHE = {}


def os_release(path=Path("/etc/os-release")):
    """The fields of /etc/os-release, or {} when it cannot be read."""
    fields = {}
    try:
        text = Path(path).read_text(errors="replace")
    except OSError:
        return fields
    for line in text.splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            key, value = line.split("=", 1)
            fields[key.strip()] = value.strip().strip('"').strip("'")
    return fields


def family(path=Path("/etc/os-release"), which=shutil.which):
    """FEDORA for Fedora and the systems built from it (dnf), else DEBIAN."""
    env = os.environ.get("QMDESK_DISTRO", "").lower()
    if env in (DEBIAN, FEDORA):
        return env
    key = (str(path), which)
    if key in _CACHE:
        return _CACHE[key]
    fields = os_release(path)
    ids = {fields.get("ID", "").lower()} | set(fields.get("ID_LIKE", "").lower().split())
    if ids & {"fedora", "rhel", "centos"}:
        found = FEDORA
    elif ids & {"debian", "ubuntu", "raspbian"}:
        found = DEBIAN
    else:
        found = FEDORA if which("dnf") and not which("apt-get") else DEBIAN
    _CACHE[key] = found
    return found


def package(name, kind=None):
    """This system's name for a Debian package, or None when it has none."""
    if (kind or family()) == FEDORA:
        return FEDORA_NAMES.get(name, name)
    return name


def install(*names, kind=None):
    """The command that installs these (Debian named) packages here, such as "sudo dnf install rtl-sdr"."""
    kind = kind or family()
    found = []
    for name in names:
        got = package(name, kind)
        if got and got not in found:
            found.append(got)
    if not found:
        return ""
    return "sudo %s install %s" % ("dnf" if kind == FEDORA else "apt", " ".join(found))
