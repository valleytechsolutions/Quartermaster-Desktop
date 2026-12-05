"""Fedora: the install commands the app shows, the firmware check through rpm, the Update terminal, and the
installers' dnf paths."""

import os
from pathlib import Path
import subprocess

from quartermaster import hardware

from qmdesk import distro, hwpages, updater

ROOT = Path(__file__).resolve().parent.parent


def release(tmp_path, text):
    path = tmp_path / "os-release"
    path.write_text(text)
    return path


def test_family_from_os_release(tmp_path):
    none = lambda name: None    # noqa: E731
    cases = {
        'NAME="Fedora Linux"\nID=fedora\nVERSION_ID=45\n': distro.FEDORA,
        'ID=nobara\nID_LIKE="rhel centos fedora"\n': distro.FEDORA,
        'ID="almalinux"\nID_LIKE="rhel centos fedora"\n': distro.FEDORA,
        'ID=parrot\nID_LIKE=debian\n': distro.DEBIAN,
        'ID=kali\nID_LIKE=debian\n': distro.DEBIAN,
        'ID=ubuntu\nID_LIKE=debian\n': distro.DEBIAN,
        'ID=raspbian\nID_LIKE=debian\n': distro.DEBIAN,
    }
    for text, want in cases.items():
        assert distro.family(release(tmp_path, text), none) == want, text
        distro._CACHE.clear()
    # Unknown: whichever package manager is there.
    odd = release(tmp_path, "ID=something\n")
    assert distro.family(odd, lambda name: "/usr/bin/dnf" if name == "dnf" else None) == distro.FEDORA
    distro._CACHE.clear()
    assert distro.family(odd, lambda name: "/usr/bin/" + name) == distro.DEBIAN
    distro._CACHE.clear()
    assert distro.family(tmp_path / "missing", none) == distro.DEBIAN
    distro._CACHE.clear()


def test_install_lines_use_fedora_names():
    F, D = distro.FEDORA, distro.DEBIAN
    assert distro.install("rtl-sdr", "rtl-433", kind=F) == "sudo dnf install rtl-sdr"
    assert distro.install("rtl-433", kind=F) == ""
    assert distro.install("rtl-sdr", "rtl-433", kind=D) == "sudo apt install rtl-sdr rtl-433"
    assert distro.install("alsa-utils", kind=F) == "sudo dnf install alsa-utils"
    assert distro.install("firmware-realtek", kind=F) == "sudo dnf install realtek-firmware"
    assert distro.install("realtek-firmware", kind=F) == "sudo dnf install realtek-firmware"
    # rtl_adsb comes with rtl-sdr; readsb is not packaged for Fedora.
    assert distro.install("readsb", kind=F) == "sudo dnf install rtl-sdr"
    assert distro.install("python3-pyside6.qtwebenginewidgets", "python3-pyside6.qtwebenginecore",
                          kind=F) == "sudo dnf install python3-pyside6"
    assert distro.install("dump1090-fa", kind=F) == ""


def test_environment_override(monkeypatch):
    monkeypatch.setenv("QMDESK_DISTRO", "fedora")
    assert distro.family() == distro.FEDORA
    assert hwpages.fix_command({"package": "firmware-mediatek"}) == "sudo dnf install mt7xxx-firmware"
    monkeypatch.setenv("QMDESK_DISTRO", "debian")
    assert hwpages.fix_command({"package": "firmware-mediatek"}) == "sudo apt install firmware-mediatek"


def test_firmware_check_through_rpm(tmp_path):
    asked = []

    def runner(argv, **kw):
        asked.append(argv)
        return subprocess.CompletedProcess(argv, 0 if argv[-1] == "realtek-firmware" else 1)

    no_dpkg, no_pacman = tmp_path / "no-dpkg", tmp_path / "no-pacman"
    assert hardware.package_installed("firmware-realtek", no_dpkg, runner, no_pacman)
    assert not hardware.package_installed("firmware-atheros", no_dpkg, runner, no_pacman)
    assert asked == [["rpm", "-q", "--quiet", "realtek-firmware"], ["rpm", "-q", "--quiet", "atheros-firmware"]]

    def broken(argv, **kw):
        raise OSError("no rpm")
    assert not hardware.package_installed("firmware-realtek", no_dpkg, broken, no_pacman)

    # dpkg's own list still decides on Debian.
    info = tmp_path / "dpkg"
    info.mkdir()
    (info / "firmware-realtek.list").write_text("")
    assert hardware.package_installed("firmware-realtek", info, broken)


def test_missing_firmware_named_by_fedora(tmp_path):
    item = {"usb_id": "0bda:8812", "chip": "rtl8812au", "bound": True, "port": "1-1", "label": "Alfa"}

    def runner(argv, **kw):
        return subprocess.CompletedProcess(argv, 1, "", "")
    got = hardware.explain(item, modules=tmp_path, firmware=tmp_path, release="6.15.0", runner=runner,
                           hwmon=tmp_path, dpkg_info=tmp_path / "no-dpkg", pacman_db=tmp_path / "no-pacman")
    assert got["why"] == hardware.FIRMWARE and got["package"] == "realtek-firmware"
    assert hardware.stall_words(got)[1] == "Firmware missing. Install realtek-firmware."


def test_update_finds_fedoras_terminal():
    have = {"ptyxis": "/usr/bin/ptyxis"}
    assert updater.terminal(have.get) == ["/usr/bin/ptyxis", "--"]
    have["konsole"] = "/usr/bin/konsole"     # Fedora KDE
    assert updater.terminal(have.get) == ["/usr/bin/konsole", "-e"]


def test_installers_have_a_dnf_path():
    if os.name != "nt":
        for name in ("install.sh", "uninstall.sh", "qmdesk/assets/meshtasticd-setup.sh"):
            subprocess.run(["bash", "-n", str(ROOT / name)], check=True)
    install = (ROOT / "install.sh").read_text()
    assert "PM=dnf" in install and "merbanan/rtl_433" in install and "python3-pyside6" in install
    assert "restorecon" in install and "pkg_owns /usr/lib/quartermaster/radiod.py" in install
    assert "dpkg -S" not in install.split("pkg_owns() {", 1)[1].split("}", 1)[1]
    assert "rpm -qf" in (ROOT / "uninstall.sh").read_text()
    mesh = (ROOT / "qmdesk/assets/meshtasticd-setup.sh").read_text()
    assert "dnf copr enable -y @meshtastic/beta" in mesh
