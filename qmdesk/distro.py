"""Which family of Linux this is, and the install command the app shows for a missing tool.

The app names Debian packages everywhere (Parrot, Kali, Debian, Ubuntu, Raspberry Pi OS and Armbian all use them).
On Fedora, and its kin such as Nobara, Ultramarine and the RHEL rebuilds, the same tools have other package names and
are installed with dnf. On Arch, and the systems built on it (Omarchy, EndeavourOS, Manjaro, CachyOS, Garuda), they
are installed with pacman, and a few only from the AUR. install() turns the Debian names into the line that works
here."""

import os
from pathlib import Path
import shutil

DEBIAN, FEDORA, ARCH = "debian", "fedora", "arch"

# Debian package -> Fedora package. A name missing here is the same on both. None: Fedora has no package for it.
FEDORA_NAMES = {
    "rtl-433": None,                        # not in Fedora; built from source (see RTL433_SOURCE)
    "readsb": "rtl-sdr",                    # rtl_adsb, in rtl-sdr, is what the app starts when readsb is not there
    "dump1090-fa": None,
    "dump1090-mutability": None,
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

# Debian package -> Arch package. A name missing here is the same on both. None: Arch has no package for it.
ARCH_NAMES = {
    "rtl-433": "rtl_433",
    "readsb": "rtl-sdr",                    # rtl_adsb comes with rtl-sdr; readsb and dump1090 are AUR only
    "dump1090-fa": None,
    "dump1090-mutability": None,
    "meshtasticd": None,
    "usb-modeswitch": "usb_modeswitch",
    "network-manager": "networkmanager",
    "gpsd-clients": "gpsd",
    "python3-serial": "python-pyserial",
    "python3-pil": "python-pillow",
    "python3-numpy": "python-numpy",
    "python3-dbus": "python-dbus",
    "python3-cryptography": "python-cryptography",
    "fonts-inter": "inter-font",
    "fonts-dejavu-core": "ttf-dejavu",
    "firmware-realtek": "linux-firmware-realtek",
    "firmware-atheros": "linux-firmware-atheros",
    "firmware-mediatek": "linux-firmware-mediatek",
    "firmware-misc-nonfree": "linux-firmware-other",
    "python3-pyside6.qtwidgets": "pyside6",
    "python3-pyside6.qtwebenginewidgets": "pyside6",
    "python3-pyside6.qtwebenginecore": "qt6-webengine",
}

# The AUR packages behind the names above that Arch itself does not carry.
AUR_NAMES = {"dump1090-fa": "dump1090-fa", "dump1090-mutability": "dump1090-fa", "meshtasticd": "meshtasticd"}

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
    """FEDORA for Fedora and the systems built from it (dnf), ARCH for Arch and its kin (pacman), else DEBIAN."""
    env = os.environ.get("QMDESK_DISTRO", "").lower()
    if env in (DEBIAN, FEDORA, ARCH):
        return env
    key = (str(path), which)
    if key in _CACHE:
        return _CACHE[key]
    fields = os_release(path)
    ids = {fields.get("ID", "").lower()} | set(fields.get("ID_LIKE", "").lower().split())
    if ids & {"fedora", "rhel", "centos"}:
        found = FEDORA
    elif ids & {"arch", "archarm", "omarchy", "endeavouros", "manjaro", "cachyos", "garuda", "artix"}:
        found = ARCH
    elif ids & {"debian", "ubuntu", "raspbian"}:
        found = DEBIAN
    elif which("apt-get"):
        found = DEBIAN
    elif which("dnf"):
        found = FEDORA
    elif which("pacman"):
        found = ARCH
    else:
        found = DEBIAN
    _CACHE[key] = found
    return found


def package(name, kind=None):
    """This system's name for a Debian package, or None when it has none."""
    kind = kind or family()
    if kind == FEDORA:
        return FEDORA_NAMES.get(name, name)
    if kind == ARCH:
        return ARCH_NAMES.get(name, name)
    return name


def install(*names, kind=None):
    """The command that installs these (Debian named) packages here, such as "sudo dnf install rtl-sdr". On Arch a
    package only the AUR has is named with an AUR helper (yay), after the pacman line when there is one."""
    kind = kind or family()
    found, aur = [], []
    for name in names:
        got = package(name, kind)
        if got and got not in found:
            found.append(got)
        elif got is None and kind == ARCH and AUR_NAMES.get(name) and AUR_NAMES[name] not in aur:
            aur.append(AUR_NAMES[name])
    lines = []
    if found:
        if kind == ARCH:
            lines.append("sudo pacman -S " + " ".join(found))
        else:
            lines.append("sudo %s install %s" % ("dnf" if kind == FEDORA else "apt", " ".join(found)))
    if aur:
        lines.append("yay -S " + " ".join(aur))
    return "  and  ".join(lines)


def dump1090_hint(kind=None):
    """How to get dump1090 here: "install it with  <line>", or where to find it when this system has no package."""
    line = install("dump1090-mutability", kind=kind)
    return ("install it with  " + line) if line else "build it from https://github.com/flightaware/dump1090"
