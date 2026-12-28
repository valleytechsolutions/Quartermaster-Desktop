#!/usr/bin/env bash
# Installs Quartermaster Desktop for you, adds it to your apps menu and your desktop, and installs or updates it in
# place when run again. Works on Parrot OS, Kali, Debian, Ubuntu, Raspberry Pi OS, Armbian, Fedora,
# Arch Linux and the systems built on it (Omarchy, EndeavourOS, Manjaro, CachyOS, Garuda).
#
#   From a copy of the repository:   ./install.sh
#   Or straight from GitHub:         curl -fsSL https://raw.githubusercontent.com/valleytechsolutions/Quartermaster-Desktop/main/install.sh | bash
#
# Run it as your own user, not with sudo: it asks for your password when it needs it.
# QMDESK_NO_HELPER=1 skips the radio helper. QMDESK_NO_DESKTOP_ICON=1 skips the desktop icon.
# QMDESK_NO_MESHTASTICD=1 skips setting up meshtasticd for a USB LoRa stick that is plugged in.

if [ -z "${BASH_VERSION:-}" ]; then
    # Started with sh: run again with bash, which this installer is written for.
    if [ -f "$0" ]; then exec bash "$0" "$@"; fi
    echo "Run it with bash:  curl -fsSL https://raw.githubusercontent.com/valleytechsolutions/Quartermaster-Desktop/main/install.sh | bash" >&2
    exit 1
fi
set -u
REPO="https://github.com/valleytechsolutions/Quartermaster-Desktop.git"
# Releases are cut from main. Always take main, whatever branch GitHub shows first.
BRANCH="${QMDESK_BRANCH:-main}"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
HOME_DIR="$DATA/quartermaster-desktop"
APP="$HOME_DIR/app"
VENV="$HOME_DIR/venv"
BIN="$HOME/.local/bin"
MENU="$DATA/applications"
ICONS="$DATA/icons/hicolor"
ENTRY="quartermaster-desktop.desktop"

say() { printf '\n\033[1;33m==>\033[0m \033[1m%s\033[0m\n' "$*"; }
note() { printf '    %s\n' "$*"; }
warn() { printf '\033[1;33m    ! %s\033[0m\n' "$*"; }
fail() { printf '\n\033[1;31mInstall stopped:\033[0m %s\n' "$*" >&2; exit 1; }

if [ "$(id -u)" = "0" ]; then
    fail "run it as your own user, without sudo: ./install.sh  (it asks for your password when it needs it)"
fi
# Which package manager: apt on Debian and its kin, dnf on Fedora and its kin, pacman on Arch and its kin.
if command -v apt-get >/dev/null; then
    PM=apt
elif command -v dnf >/dev/null; then
    PM=dnf
elif command -v pacman >/dev/null; then
    PM=pacman
else
    fail "this installer needs a Debian based system (Parrot, Kali, Debian, Ubuntu, Raspberry Pi OS, Armbian), Fedora or Arch (Omarchy, EndeavourOS, Manjaro)."
fi
sudo -v || fail "sudo is needed to install the system packages."
# A fresh Arch system (or container) has no package lists yet. pacman needs them, and Arch supports no partial
# upgrade, so the first fetch is a whole upgrade. A system that already has its lists is left as it is.
if [ "$PM" = pacman ] && ! ls /var/lib/pacman/sync/*.db >/dev/null 2>&1; then
    sudo pacman -Syu --noconfirm -q || fail "could not fetch the package lists (sudo pacman -Syu)."
fi

# Installs packages, quietly. A package this system does not have is skipped, never a stop.
pkg_install() {
    if [ "$PM" = apt ]; then
        sudo apt-get install -y -q "$@"
    elif [ "$PM" = pacman ]; then
        # pacman stops on the first name it does not know, so a failed batch is tried one package at a time.
        sudo pacman -S --needed --noconfirm -q "$@" 2>/dev/null && return 0
        local pkg ok=0
        for pkg in "$@"; do
            sudo pacman -S --needed --noconfirm -q "$pkg" >/dev/null 2>&1 && ok=1
        done
        [ "$ok" = 1 ]
    else
        # dnf 5 (Fedora 41 and newer) skips what it cannot find when asked to; dnf 4 does with strict off.
        sudo dnf install -y -q --skip-unavailable "$@" 2>/dev/null || sudo dnf install -y -q --setopt=strict=0 "$@"
    fi
}
# Whether a package is installed.
pkg_have() {
    if [ "$PM" = apt ]; then
        dpkg-query -W -f='${Status}' "$1" 2>/dev/null | grep -q "ok installed"
    elif [ "$PM" = pacman ]; then
        pacman -T "$1" >/dev/null 2>&1      # installed, by its own name or one it provides
    else
        rpm -q --quiet "$1" 2>/dev/null || rpm -q --quiet --whatprovides "$1" 2>/dev/null
    fi
}
# Whether a file belongs to an installed package (a Quartermaster package that keeps it up to date itself).
pkg_owns() {
    case "$PM" in
        apt) dpkg -S "$1" >/dev/null 2>&1 ;;
        pacman) pacman -Qo "$1" >/dev/null 2>&1 ;;
        *) rpm -qf "$1" >/dev/null 2>&1 ;;
    esac
}

# 1. Where the app comes from: this folder when it holds the app, or a fresh copy from GitHub.
here=""
case "${BASH_SOURCE[0]:-}" in
    */*|install.sh) here="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)" ;;
esac
work=""
cleanup() { [ -n "$work" ] && rm -rf "$work"; }
trap cleanup EXIT
if [ -n "$here" ] && [ -d "$here/qmdesk" ] && [ -d "$here/engine/quartermaster" ]; then
    src="$here"
else
    say "Downloading Quartermaster Desktop"
    command -v git >/dev/null || pkg_install git >/dev/null || command -v git >/dev/null || fail "could not install git."
    work="$(mktemp -d)"
    git clone -q --depth 1 --branch "$BRANCH" "$REPO" "$work/src" || fail "could not download it from GitHub. Check your connection."
    src="$work/src"
fi
version="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$src/qmdesk/__init__.py")"
say "Installing Quartermaster Desktop ${version}"

# 2. System packages. A package missing from one distribution never stops the install: it is named at the end.
say "Installing the system packages (radios, Bluetooth, GPS, sound, Qt)"
missing=""
system_qt=0
if [ "$PM" = apt ]; then
    sudo apt-get update -q || warn "Some package lists could not be refreshed. Carrying on with the ones there are."
    sudo apt-get install -y -q python3 python3-venv python3-pip || fail "could not install Python 3 (python3, python3-venv)."
    wanted="python3-serial python3-cryptography python3-dbus python3-numpy python3-pil iw iproute2 network-manager bluez
alsa-utils rtl-sdr rtl-433 gpsd-clients usb-modeswitch ca-certificates libxcb-cursor0 libegl1 libgl1 libxkbcommon-x11-0 libfontconfig1
libdbus-1-3 libxcb-icccm4 libxcb-keysyms1 libxcb-shape0 libxcb-xinerama0 libxcb-randr0 libxcb-render-util0
libxcb-image0 libnss3 fonts-inter fonts-dejavu-core"
    # shellcheck disable=SC2086
    if ! sudo apt-get install -y -q $wanted; then
        for pkg in $wanted; do
            sudo apt-get install -y -q "$pkg" >/dev/null 2>&1 || missing="$missing $pkg"
        done
    fi

    # Aircraft: dump1090 hears far more planes than rtl_adsb (qmdesk/adsbfit.py). Only the program is wanted: the
    # package's own service would hold the stick from boot, away from Radio, Spectrum and Sensors, so it is told
    # not to start before it is installed. One the system already had is left as it was set up.
    if ! command -v dump1090-mutability >/dev/null && ! command -v dump1090-fa >/dev/null \
            && ! command -v dump1090 >/dev/null; then
        echo "dump1090-mutability dump1090-mutability/auto-start boolean false" | sudo debconf-set-selections \
            >/dev/null 2>&1
        if sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -q dump1090-mutability >/dev/null 2>&1; then
            if [ -f /etc/default/dump1090-mutability ]; then
                sudo sed -i 's/^START_DUMP1090=.*/START_DUMP1090="no"/' /etc/default/dump1090-mutability
            fi
            sudo systemctl disable --now dump1090-mutability >/dev/null 2>&1 || true
        else
            missing="$missing dump1090-mutability"
        fi
    fi

    # 3. Qt for Python: from the system where it is packaged (Debian 13, Parrot 7, Kali, Ubuntu 24.04), else from PyPI.
    say "Setting up the window toolkit (Qt for Python)"
    if sudo apt-get install -y -q python3-pyside6.qtwidgets python3-pyside6.qtnetwork python3-pyside6.qtdbus \
            >/dev/null 2>&1 || sudo apt-get install -y -q python3-pyside6.qtwidgets python3-pyside6.qtnetwork \
            >/dev/null 2>&1; then
        system_qt=1
    fi
elif [ "$PM" = pacman ]; then
    # Arch: the same tools under Arch's names. Python comes with venv and pip; qt6-base brings the X and GL
    # libraries, and qt6-wayland lets it draw natively on Wayland desktops such as Omarchy's Hyprland. Inter is not
    # just looks: the app is laid out in it (the side bar and the Recon key outgrow their boxes in a wider face).
    pkg_install python >/dev/null || command -v python3 >/dev/null || fail "could not install Python 3."
    wanted="python-pyserial python-cryptography python-dbus python-numpy python-pillow iw iproute2 networkmanager
bluez bluez-utils alsa-utils rtl-sdr rtl_433 gpsd usb_modeswitch ca-certificates qt6-wayland inter-font ttf-dejavu
hicolor-icon-theme diffutils
polkit"
    # shellcheck disable=SC2086
    pkg_install $wanted >/dev/null
    for pkg in $wanted; do
        pkg_have "$pkg" || missing="$missing $pkg"
    done

    # 3. Qt for Python: Arch packages it (pyside6), and PyPI has nothing older than 6.9 for Arch's Python.
    say "Setting up the window toolkit (Qt for Python)"
    if pkg_install pyside6 >/dev/null 2>&1 && pkg_have pyside6; then
        system_qt=1
    fi
else
    # Fedora: the same tools under Fedora's names. venv comes with python3 itself.
    pkg_install python3 python3-pip >/dev/null || command -v python3 >/dev/null || fail "could not install Python 3."
    wanted="python3-pyserial python3-cryptography python3-dbus python3-numpy python3-pillow iw iproute NetworkManager
bluez alsa-utils rtl-sdr gpsd-clients usb_modeswitch ca-certificates xcb-util-cursor mesa-libEGL mesa-libGL
libxkbcommon-x11 fontconfig dbus-libs xcb-util-wm xcb-util-keysyms xcb-util-renderutil xcb-util-image nss
rsms-inter-fonts dejavu-sans-fonts polkit"
    # shellcheck disable=SC2086
    pkg_install $wanted
    for pkg in $wanted; do
        pkg_have "$pkg" || missing="$missing $pkg"
    done

    # 3. Qt for Python: Fedora packages it (python3-pyside6); PyPI is the fallback.
    say "Setting up the window toolkit (Qt for Python)"
    if pkg_install python3-pyside6 >/dev/null 2>&1 && pkg_have python3-pyside6; then
        system_qt=1
    fi
fi
mkdir -p "$HOME_DIR"
if [ -x "$VENV/bin/python3" ] && ! "$VENV/bin/python3" -c "import sys" >/dev/null 2>&1; then
    rm -rf "$VENV"      # made by an older Python that is gone now
fi
[ -x "$VENV/bin/python3" ] || python3 -m venv --system-site-packages "$VENV" || fail "could not make the Python environment."
# PySide6 6.9 and later crash at start on Python 3.11 and older (as on Parrot 6 and Debian 12), so the copy from PyPI
# is held to 6.8, which is tested. 6.8 has no build for Python 3.14 and newer, which takes 6.9 or later. A system copy
# is used as it comes.
QT_SPEC="PySide6-Essentials>=6.7,<6.9"
"$VENV/bin/python3" -c "import sys; sys.exit(sys.version_info < (3, 14))" 2>/dev/null && QT_SPEC="PySide6-Essentials>=6.9"
if [ "$system_qt" = 1 ] && "$VENV/bin/python3" -c "import PySide6.QtWidgets" >/dev/null 2>&1 \
        && ! "$VENV/bin/python3" -m pip show -q PySide6-Essentials >/dev/null 2>&1; then
    : # the system's own Qt for Python
else
    [ "$system_qt" = 1 ] && warn "The system Qt for Python did not load; using the one from PyPI instead."
    "$VENV/bin/python3" -m pip install -q --upgrade pip >/dev/null 2>&1
    "$VENV/bin/python3" -m pip install -q "$QT_SPEC" \
        || fail "could not install Qt for Python (PySide6). Check your connection and run the installer again."
fi
"$VENV/bin/python3" -c "import numpy" >/dev/null 2>&1 || "$VENV/bin/python3" -m pip install -q numpy >/dev/null 2>&1 \
    || warn "numpy is missing: device places on the radar will be rougher."

# 4. The app itself, copied to its own folder so the download can be deleted. Updating swaps it in one step.
say "Copying the app to $APP"
rm -rf "$APP.new"
mkdir -p "$APP.new"
(cd "$src" && tar --exclude=.git --exclude=.venv --exclude=__pycache__ --exclude=.pytest_cache -cf - .) \
    | (cd "$APP.new" && tar -xf -) || fail "could not copy the app."
rm -rf "$APP.old"
[ -d "$APP" ] && mv "$APP" "$APP.old"
mv "$APP.new" "$APP" || fail "could not put the app in place."
rm -rf "$APP.old"

# The command, by its full path so it works before PATH knows ~/.local/bin.
mkdir -p "$BIN"
rm -f "$BIN/quartermaster-desktop"
cat > "$BIN/quartermaster-desktop" <<EOF
#!/bin/sh
# The radio tools (iw, used by every Wi-Fi scan) are in the system folders, which a menu launch does not search.
PATH="\$PATH:/usr/local/sbin:/usr/sbin:/sbin"
export PATH
cd "$APP" && exec "$VENV/bin/python3" -m qmdesk "\$@"
EOF
chmod 755 "$BIN/quartermaster-desktop"

say "Checking that it starts"
if ! QT_QPA_PLATFORM=offscreen "$BIN/quartermaster-desktop" --check; then
    fail "the app was installed but does not start. Send the lines above to the developers."
fi

# 5. The apps menu and the desktop. The command by its full path, which every menu (Plasma, MATE, GNOME, Xfce)
# accepts. The icon by its name in the icon theme: some launchers (Omarchy's quickshell) only look icons up by name
# and show a blank glyph for a path. Without the hicolor theme to look it up in, the path is the safe choice.
say "Adding it to your apps menu and desktop"
mkdir -p "$MENU" "$ICONS/256x256/apps" "$ICONS/scalable/apps"
cp "$APP/qmdesk/assets/icon.png" "$ICONS/256x256/apps/quartermaster-desktop.png"
icon="quartermaster-desktop"
hicolor=0
IFS=: read -r -a data_dirs <<< "$DATA:${XDG_DATA_DIRS:-/usr/local/share:/usr/share}"
for dir in "${data_dirs[@]}"; do
    [ -n "$dir" ] && [ -f "${dir%/}/icons/hicolor/index.theme" ] && hicolor=1
done
[ "$hicolor" = 1 ] || icon="$ICONS/256x256/apps/quartermaster-desktop.png"
sed -e "s|^Exec=.*|Exec=$BIN/quartermaster-desktop|" -e "s|^Icon=.*|Icon=$icon|" \
    "$APP/packaging/$ENTRY" > "$MENU/$ENTRY"
chmod 755 "$MENU/$ENTRY"
if [ "${QMDESK_NO_DESKTOP_ICON:-0}" != "1" ]; then
    desk="$(xdg-user-dir DESKTOP 2>/dev/null || true)"
    [ -n "$desk" ] && [ "$desk" != "$HOME" ] || desk="$HOME/Desktop"
    if [ -d "$desk" ]; then
        cp "$MENU/$ENTRY" "$desk/$ENTRY"
        chmod 755 "$desk/$ENTRY"
        # GNOME, MATE and Cinnamon only run a desktop icon marked as trusted.
        command -v gio >/dev/null && gio set "$desk/$ENTRY" metadata::trusted true >/dev/null 2>&1
    fi
fi
command -v update-desktop-database >/dev/null && update-desktop-database -q "$MENU" >/dev/null 2>&1
command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q -t "$ICONS" >/dev/null 2>&1
for kde in kbuildsycoca6 kbuildsycoca5; do
    command -v "$kde" >/dev/null && { "$kde" --noincremental >/dev/null 2>&1; break; }
done
command -v xdg-desktop-menu >/dev/null && xdg-desktop-menu forceupdate >/dev/null 2>&1

# 6. The radio helper: a small root-owned service with only the network capabilities, for Maximum coverage, Deep scan
# and radio tuning. The app reaches it through a socket only your user's group can open.
relogin=0
if [ "${QMDESK_NO_HELPER:-0}" != "1" ]; then
    say "Installing the radio helper (for Deep scan and Maximum coverage)"
    getent group quartermaster-radio >/dev/null || sudo groupadd --system quartermaster-radio
    getent group quartermaster-usbreset >/dev/null || sudo groupadd --system quartermaster-usbreset
    if [ ! -e /usr/lib/quartermaster/radiod.py ] || ! pkg_owns /usr/lib/quartermaster/radiod.py; then
        # Not owned by a Quartermaster package on this computer, so ours is the one to keep up to date.
        sudo install -D -m 0644 "$APP/engine/packaging/radiod.py" /usr/lib/quartermaster/radiod.py
        sudo install -m 0644 "$APP/engine/packaging/quartermaster-radio.socket" /etc/systemd/system/
        sudo install -m 0644 "$APP/engine/packaging/quartermaster-radio.service" /etc/systemd/system/
        sudo install -m 0644 "$APP/engine/packaging/70-quartermaster.rules" /etc/udev/rules.d/
        # Fedora (SELinux): files copied in from a home folder get the labels of where they now live.
        command -v restorecon >/dev/null && sudo restorecon -R /usr/lib/quartermaster \
            /etc/systemd/system/quartermaster-radio.socket /etc/systemd/system/quartermaster-radio.service \
            /etc/udev/rules.d/70-quartermaster.rules >/dev/null 2>&1
        sudo udevadm control --reload-rules >/dev/null 2>&1
        sudo udevadm trigger >/dev/null 2>&1
        sudo systemctl daemon-reload
        # A helper still running from an earlier install picks up the new one now, not after its next idle exit.
        sudo systemctl try-restart quartermaster-radio.service >/dev/null 2>&1 || true
    fi
    sudo systemctl enable --now quartermaster-radio.socket >/dev/null 2>&1 \
        || warn "The radio helper did not start. Normal scanning still works; Deep scan may not."
fi

# 6b. A USB LoRa stick that is a USB-to-SPI bridge (Elecrow MeshStick, MeshToad, Glytch Mesh Mod) needs meshtasticd,
# Meshtastic's Linux service. When one is plugged in and meshtasticd is not there yet, set it up now.
if [ "${QMDESK_NO_MESHTASTICD:-0}" != "1" ] && [ "$PM" != pacman ] && ! command -v meshtasticd >/dev/null 2>&1; then
    stick=""
    for dev in /sys/bus/usb/devices/*; do
        [ "$(cat "$dev/idVendor" 2>/dev/null):$(cat "$dev/idProduct" 2>/dev/null)" = "1a86:5512" ] || continue
        stick="$(cat "$dev/product" 2>/dev/null || true)"
        [ -n "$stick" ] || stick="USB LoRa stick"
        break
    done
    if [ -n "$stick" ]; then
        case "$(printf '%s' "$stick" | tr '[:lower:]' '[:upper:]' | tr -d ' ')" in
            *MESHSTICK*) yaml="lora-usb-meshstick-1262.yaml" ;;
            *RAK19714*) yaml="lora-usb-rak19714.yaml" ;;
            *FRAMETASTIC*) yaml="lora-usb-frametastic-1262.yaml" ;;
            *PIGGY*) yaml="lora-piggystick-lr1121.yaml" ;;
            *) yaml="lora-usb-meshtoad-e22.yaml" ;;
        esac
        say "Setting up meshtasticd for the LoRa stick ($stick)"
        sudo bash "$APP/qmdesk/assets/meshtasticd-setup.sh" "$yaml" \
            || warn "meshtasticd was not set up. The LoRa page's Radio tab can try again."
    fi
fi

# meshtasticd set up before: start it whenever a stick is plugged in.
if [ "${QMDESK_NO_MESHTASTICD:-0}" != "1" ] && command -v meshtasticd >/dev/null 2>&1 \
        && ! cmp -s "$APP/qmdesk/assets/99-quartermaster-meshtasticd.rules" /etc/udev/rules.d/99-quartermaster-meshtasticd.rules; then
    sudo install -m 0644 "$APP/qmdesk/assets/99-quartermaster-meshtasticd.rules" /etc/udev/rules.d/ \
        && sudo udevadm control --reload-rules >/dev/null 2>&1
    command -v restorecon >/dev/null && sudo restorecon /etc/udev/rules.d/99-quartermaster-meshtasticd.rules >/dev/null 2>&1
fi

# 6c. Keep ModemManager off USB LoRa radios, so a radio is found as soon as it is plugged in.
rules=/etc/udev/rules.d/71-quartermaster-lora.rules
if [ "${QMDESK_NO_HELPER:-0}" != "1" ] && ! cmp -s "$APP/qmdesk/assets/71-quartermaster-lora.rules" "$rules"; then
    sudo install -m 0644 "$APP/qmdesk/assets/71-quartermaster-lora.rules" "$rules" \
        && sudo udevadm control --reload-rules >/dev/null 2>&1
    command -v restorecon >/dev/null && sudo restorecon "$rules" >/dev/null 2>&1
fi

# 7. Permission for radios, GPS and Bluetooth. Debian uses all of these groups; Fedora has dialout (serial GPS and LoRa
# radios) and gives the rest to whoever is at the screen. Arch names its serial group uucp, and polkit hands
# NetworkManager and BlueZ to whoever is at the screen. A group this system does not have is skipped.
me="$(id -un)"
groups="quartermaster-radio dialout netdev plugdev bluetooth rtlsdr"
[ "$PM" = pacman ] && groups="$groups uucp"
for grp in $groups; do
    if getent group "$grp" >/dev/null 2>&1 && ! id -nG "$me" | tr ' ' '\n' | grep -qx "$grp"; then
        sudo usermod -aG "$grp" "$me" && relogin=1
    fi
done

say "Quartermaster Desktop ${version} is installed"
note "Open it from your apps menu (Internet or Utilities), or with the icon on your desktop."
note "To update later, run this installer again. To remove it: $APP/uninstall.sh"
[ -n "$missing" ] && warn "Not available on this system, so skipped:$missing"
[ "$PM" = dnf ] && ! command -v rtl_433 >/dev/null && \
    note "Fedora has no rtl_433 package. For the Sensors page, build it from https://github.com/merbanan/rtl_433"
if [ "$PM" = pacman ]; then
    # dump1090 and meshtasticd are only in the AUR, which this installer does not build from for you.
    aur="$(basename "$(command -v yay || command -v paru || echo yay)")"
    if ! command -v dump1090 >/dev/null && ! command -v dump1090-fa >/dev/null && ! command -v readsb >/dev/null; then
        note "Aircraft use rtl_adsb. dump1090 hears more planes; it is in the AUR:  $aur -S dump1090-fa"
    fi
    command -v meshtasticd >/dev/null || \
        note "A USB LoRa stick such as the MeshStick needs meshtasticd, from the AUR:  $aur -S meshtasticd"
fi
if [ "$relogin" = 1 ]; then
    printf '\n\033[1;33m    Reboot once\033[0m so the new permissions apply to your radios, GPS and Bluetooth.\n'
fi
echo
