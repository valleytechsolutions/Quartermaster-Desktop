"""Arch and Omarchy: the install commands the app shows, firmware through pacman, the Update terminal, the
installers' pacman paths, the menu icon by name, the bundled Inter, a GPS on any port, and the warning when a drive
has no fix and so logs nothing (the Omarchy field report of 2026-12-04)."""

import os
from pathlib import Path
import subprocess

import pytest
from PySide6.QtWidgets import QApplication

from quartermaster import config, hardware

from qmdesk import distro, settingspage, theme, updater

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def release(tmp_path, text):
    path = tmp_path / "os-release"
    path.write_text(text)
    return path


def test_family_from_os_release(tmp_path):
    none = lambda name: None    # noqa: E731
    for text in ('NAME="Arch Linux"\nID=arch\n', 'ID=endeavouros\nID_LIKE=arch\n', 'ID=manjaro\nID_LIKE=arch\n',
                 'ID=cachyos\nID_LIKE=arch\n', 'ID=garuda\nID_LIKE=arch\n', 'ID=archarm\nID_LIKE=arch\n'):
        assert distro.family(release(tmp_path, text), none) == distro.ARCH, text
        distro._CACHE.clear()
    odd = release(tmp_path, "ID=something\n")
    assert distro.family(odd, lambda name: "/usr/bin/pacman" if name == "pacman" else None) == distro.ARCH
    distro._CACHE.clear()
    assert distro.family(release(tmp_path, "ID=parrot\nID_LIKE=debian\n"), none) == distro.DEBIAN
    distro._CACHE.clear()


def test_install_lines_use_arch_names():
    A = distro.ARCH
    assert distro.install("rtl-sdr", "rtl-433", kind=A) == "sudo pacman -S rtl-sdr rtl_433"
    assert distro.install("alsa-utils", kind=A) == "sudo pacman -S alsa-utils"
    assert distro.install("firmware-realtek", kind=A) == "sudo pacman -S linux-firmware-realtek"
    assert distro.install("readsb", kind=A) == "sudo pacman -S rtl-sdr"
    assert distro.install("python3-pyside6.qtwebenginewidgets", "python3-pyside6.qtwebenginecore",
                          kind=A) == "sudo pacman -S pyside6 qt6-webengine"
    # Only in the AUR: named with an AUR helper.
    assert distro.install("dump1090-fa", kind=A) == "yay -S dump1090-fa"
    assert distro.install("rtl-sdr", "meshtasticd", kind=A) == "sudo pacman -S rtl-sdr  and  yay -S meshtasticd"
    assert distro.dump1090_hint(A) == "install it with  yay -S dump1090-fa"
    assert distro.dump1090_hint(distro.DEBIAN) == "install it with  sudo apt install dump1090-mutability"
    assert "github.com" in distro.dump1090_hint(distro.FEDORA)


def test_environment_override(monkeypatch):
    from qmdesk import hwpages
    monkeypatch.setenv("QMDESK_DISTRO", "arch")
    assert distro.family() == distro.ARCH
    assert hwpages.fix_command({"package": "firmware-mediatek"}) == "sudo pacman -S linux-firmware-mediatek"


def test_firmware_check_through_pacman(tmp_path):
    asked = []

    def runner(argv, **kw):
        asked.append(argv)
        return subprocess.CompletedProcess(argv, 0 if argv[-1] == "linux-firmware-realtek" else 127)

    no_dpkg, pacman = tmp_path / "no-dpkg", tmp_path / "pacman-local"
    pacman.mkdir()
    assert hardware.package_installed("firmware-realtek", no_dpkg, runner, pacman)
    assert not hardware.package_installed("firmware-atheros", no_dpkg, runner, pacman)
    assert asked == [["pacman", "-T", "linux-firmware-realtek"], ["pacman", "-T", "linux-firmware-atheros"]]
    item = {"usb_id": "0bda:8812", "chip": "rtl8812au", "bound": True, "port": "1-1", "label": "Alfa"}
    got = hardware.explain(item, modules=tmp_path, firmware=tmp_path, release="6.15.0", runner=runner,
                           hwmon=tmp_path, dpkg_info=no_dpkg, pacman_db=pacman)
    assert got["why"] == hardware.FIRMWARE and got["package"] == ""     # realtek is there in this fake


def test_update_finds_omarchys_terminal():
    assert updater.terminal({"xdg-terminal-exec": "/usr/bin/xdg-terminal-exec",
                             "alacritty": "/usr/bin/alacritty"}.get) == ["/usr/bin/xdg-terminal-exec"]
    assert updater.terminal({"ghostty": "/usr/bin/ghostty"}.get) == ["/usr/bin/ghostty", "-e"]


def test_installers_have_a_pacman_path():
    if os.name != "nt":
        for name in ("install.sh", "uninstall.sh", "qmdesk/assets/meshtasticd-setup.sh"):
            subprocess.run(["bash", "-n", str(ROOT / name)], check=True)
    install = (ROOT / "install.sh").read_text()
    assert "PM=pacman" in install and "pacman -Qo" in install and "pacman -T" in install
    for pkg in ("python-pyserial", "networkmanager", "bluez-utils", "rtl_433", "usb_modeswitch", "inter-font",
                "qt6-wayland", "pyside6"):
        assert pkg in install, pkg
    assert "uucp" in install
    # PyPI has no PySide6 6.8 for Python 3.14: the pin gives way there.
    assert 'QT_SPEC="PySide6-Essentials>=6.9"' in install
    req = (ROOT / "requirements.txt").read_text()
    assert 'python_version >= "3.14"' in req and 'python_version < "3.14"' in req
    # Omarchy's launcher looks the icon up by its name.
    assert 'icon="quartermaster-desktop"' in install
    assert "Icon=quartermaster-desktop" in (ROOT / "packaging/quartermaster-desktop.desktop").read_text()
    assert "pacman -Qo" in (ROOT / "uninstall.sh").read_text()
    mesh = (ROOT / "qmdesk/assets/meshtasticd-setup.sh").read_text()
    assert "yay -S meshtasticd" in mesh and "command -v pacman" in mesh


@pytest.mark.skipif(os.name == "nt", reason="Runs the Linux installer's menu step")
def test_menu_icon_by_name_only_with_a_theme(tmp_path):
    """The step that writes the menu entry, run on its own: a bare icon name where the hicolor theme is, and the
    file's path where it is not (a launcher could not look the name up)."""
    install = (ROOT / "install.sh").read_text()
    step = install.split('icon="quartermaster-desktop"', 1)[1].split("sed -e", 1)[0]
    for theme_there in (True, False):
        data = tmp_path / ("with" if theme_there else "without")
        (data / "icons").mkdir(parents=True)
        system = data / "system"
        system.mkdir()
        if theme_there:
            (system / "icons" / "hicolor").mkdir(parents=True)
            (system / "icons" / "hicolor" / "index.theme").write_text("[Icon Theme]\n")
        # XDG_DATA_DIRS holds several folders, the theme in the last one, as on a real desktop.
        script = 'DATA=%s; ICONS=$DATA/icons/hicolor; XDG_DATA_DIRS=%s:%s/; icon="quartermaster-desktop"%s echo "$icon"' \
            % (data, tmp_path / "nothing", system, step)
        out = subprocess.run(["bash", "-c", script], capture_output=True, text=True, check=True).stdout.strip()
        assert out == ("quartermaster-desktop" if theme_there else
                       str(data / "icons/hicolor/256x256/apps/quartermaster-desktop.png")), out


def test_bundled_inter_is_loaded_only_when_missing(app, tmp_path):
    class Database:
        def __init__(self, families):
            self.have, self.added = families, []

        def families(self):
            return self.have

        def addApplicationFont(self, path):
            self.added.append(Path(path).name)
            return len(self.added) - 1

        def applicationFontFamilies(self, font_id):
            return ["Inter"]

    there = Database(["Inter", "DejaVu Sans"])
    assert theme.load_fonts(database=there) == [] and there.added == []
    missing = Database(["Adwaita Sans"])
    got = theme.load_fonts(database=missing)
    if os.name == "nt":
        assert got == []
    else:
        assert got == ["Inter"]
        assert {"Inter-Regular.otf", "Inter-SemiBold.otf", "Inter-Bold.otf"} <= set(missing.added)


def test_gps_source_takes_any_device_path(tmp_path):
    for good in ("/dev/ttyUSB1", "/dev/rfcomm0", "/dev/pts/7", "/dev/serial/by-id/usb-u-blox_GNSS-if00",
                 "/dev/gps0"):
        assert config.gps_port(good), good
    for bad in ("/tmp/gps", "/dev/../etc/passwd", "dev/ttyUSB0", "/dev/tty USB0", "/dev/", 7, None, "/dev/a;rm"):
        assert not config.gps_port(bad), bad
    path = tmp_path / "config.json"
    path.write_text('{"gps_source": "/dev/serial/by-id/usb-u-blox_GNSS-if00"}')
    if os.name != "nt":
        assert config.load(path)["gps_source"] == "/dev/serial/by-id/usb-u-blox_GNSS-if00"
    path.write_text('{"gps_source": "/etc/shadow"}')
    assert config.load(path)["gps_source"] == "auto"


@pytest.mark.skipif(os.name == "nt", reason="Linux device paths")
def test_settings_offer_seen_ports_and_any_port(monkeypatch):
    monkeypatch.setattr(settingspage, "WINDOWS", False)
    base = next(c for k, _, c, _ in config.SETTINGS if k == "gps_source")
    ports = [{"path": "/dev/ttyACM0", "label": "u-blox GPS"}, {"path": "/dev/ttyUSB3", "label": "Meshtastic GPS"}]
    found = settingspage.choices_for("gps_source", base, ports, "/dev/rfcomm0")
    values = [v for v, _ in found]
    assert values.count("/dev/ttyACM0") == 1 and "/dev/ttyUSB3" in values and "/dev/rfcomm0" in values
    assert "/dev/ttyS0" not in values and values[-1] == settingspage.OTHER_PORT
    assert ("/dev/ttyUSB3", "Meshtastic GPS (ttyUSB3)") in found


def test_a_drive_with_no_fix_says_it_logs_nothing(app, tmp_path, monkeypatch):
    from qmdesk import wardrive
    from qmdesk.core import Controller
    from qmdesk.window import MainWindow
    ctl = Controller(cfg=config.load(os.devnull), root=tmp_path, demo=True)
    window = MainWindow(ctl, splash=False)
    window.timer.stop()
    window.resize(1280, 800)
    window.show()
    page = window.pages["Wardrive"]
    page.toggle()
    try:
        assert ctl.wardriving
        clock = [1000.0]
        monkeypatch.setattr(page, "_clock", lambda: clock[0])
        toasts = []
        monkeypatch.setattr(window, "toast", lambda text, color=None: toasts.append(text))
        real = ctl.status
        monkeypatch.setattr(ctl, "status", lambda: dict(real(), gps={"valid": False}, waiting_for_fix=True))
        page.refresh()
        assert "not logging" not in page.gps_chip.text() and not toasts
        clock[0] += wardrive.NOFIX_WARN + 5
        page.refresh()
        assert page.gps_chip.text() == "No GPS fix · not logging" and page.gps_chip.isVisibleTo(page)
        assert page.radio_line.text().startswith("No GPS fix for 0:50")
        assert len(toasts) == 1 and "not logging" in toasts[0]
        clock[0] += 60
        page.refresh()
        assert len(toasts) == 1         # said out loud once, shown all along
        # The fix comes: all clear, and a later loss is told again.
        monkeypatch.setattr(ctl, "status", lambda: dict(real(), gps={"valid": True, "latitude": 34.7,
                                                                     "longitude": -86.6}))
        page.refresh()
        assert not page.gps_chip.isVisibleTo(page) and "No GPS fix" not in page.radio_line.text()
        monkeypatch.setattr(ctl, "status", lambda: dict(real(), gps={"valid": False}))
        page.refresh()
        clock[0] += wardrive.NOFIX_WARN + 1
        page.refresh()
        assert len(toasts) == 2
    finally:
        monkeypatch.undo()
        page.toggle()
