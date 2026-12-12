#!/usr/bin/env bash
# Quartermaster Desktop, Hackberry app: the one-line install for the HackberryPi CM5 handheld, on Raspberry Pi OS,
# Debian or Kali (64-bit).
#
#   curl -fsSL https://raw.githubusercontent.com/valleytechsolutions/Quartermaster-Desktop/main/hackberry.sh | bash
#
# It runs the normal installer (install.sh), then sets up what the HackberryPi adds: its battery gauge on the I2C
# bus, Bluetooth (off on a fresh Kali), and a check of the screen overlay. The app itself then lays every page out
# for the 720 x 720 screen. Run it again to update; the Update button in the app works as well.
#
# Run it as your own user, not with sudo: it asks for your password when it needs it.
# QMDESK_AUTOSTART=1 also opens the app when you log in. The settings of install.sh (QMDESK_NO_HELPER and the rest)
# work here too.

if [ -z "${BASH_VERSION:-}" ]; then
    if [ -f "$0" ]; then exec bash "$0" "$@"; fi
    echo "Run it with bash:  curl -fsSL https://raw.githubusercontent.com/valleytechsolutions/Quartermaster-Desktop/main/hackberry.sh | bash" >&2
    exit 1
fi
set -u
REPO="https://github.com/valleytechsolutions/Quartermaster-Desktop.git"
BRANCH="${QMDESK_BRANCH:-main}"
export QMDESK_BRANCH="$BRANCH"
CONF="${XDG_CONFIG_HOME:-$HOME/.config}/quartermaster-desktop"

say() { printf '\n\033[1;33m==>\033[0m \033[1m%s\033[0m\n' "$*"; }
note() { printf '    %s\n' "$*"; }
warn() { printf '\033[1;33m    ! %s\033[0m\n' "$*"; }
fail() { printf '\n\033[1;31mInstall stopped:\033[0m %s\n' "$*" >&2; exit 1; }

printf '\n\033[1;33m  Quartermaster Desktop: Hackberry app\033[0m\n  for the HackberryPi CM5\n'

if [ "$(id -u)" = "0" ]; then
    fail "run it as your own user, without sudo (it asks for your password when it needs it)."
fi
command -v apt-get >/dev/null || fail "this installer needs Raspberry Pi OS, Debian or Kali."

# 1. The right computer and the right system.
if [ "$(getconf LONG_BIT 2>/dev/null)" = "32" ]; then
    fail "this installer needs a 64-bit operating system, even when the kernel is 64-bit."
fi
arch="$(uname -m)"
case "$arch" in
    aarch64|arm64) ;;
    armv7l|armv6l|armhf)
        fail "this is a 32-bit system. Put the 64-bit Raspberry Pi OS or Kali on the HackberryPi: the app's window toolkit (Qt 6) only comes for 64-bit ARM." ;;
    *) warn "This is not an ARM computer ($arch). Carrying on, but this installer is made for the HackberryPi CM5." ;;
esac
model="$(tr -d '\0' < /proc/device-tree/model 2>/dev/null || true)"
case "$model" in
    *"Compute Module 5"*) note "Found ${model}." ;;
    "") warn "Could not read the board's model. Carrying on." ;;
    *) warn "This is a ${model}, not the Compute Module 5 of a HackberryPi. Carrying on." ;;
esac
sudo -v || fail "sudo is needed to install the system packages."

# 2. The app, through the normal installer: from this folder when it holds the app, else a fresh copy from GitHub.
here=""
case "${BASH_SOURCE[0]:-}" in
    */*|hackberry.sh) here="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)" ;;
esac
work=""
cleanup() { [ -n "$work" ] && rm -rf "$work"; }
trap cleanup EXIT
if [ -n "$here" ] && [ -f "$here/install.sh" ] && [ -d "$here/qmdesk" ]; then
    src="$here"
else
    say "Downloading Quartermaster Desktop"
    command -v git >/dev/null || sudo apt-get install -y -q git || fail "could not install git."
    work="$(mktemp -d)" || fail "could not create a download folder."
    git clone -q --depth 1 --branch "$BRANCH" "$REPO" "$work/src" || fail "could not download it from GitHub. Check your connection."
    src="$work/src"
fi
bash "$src/install.sh" || exit 1
# Keep an existing device selection intact if installation fails.
mkdir -p "$CONF" || fail "could not create $CONF."
marker="$(mktemp "$CONF/.device.XXXXXX")" || fail "could not create a device file in $CONF."
if ! echo hackberry > "$marker" || ! mv -fT "$marker" "$CONF/device"; then
    rm -f "$marker"
    fail "could not save $CONF/device."
fi

relogin=0
me="$(id -un)"

# 3. The battery gauge (a MAX17048 on I2C bus 11, beside the touch screen). The kernel has no driver for it on a
# stock image, so the app reads it straight from the bus: that needs i2c-dev, and your user in the i2c group.
say "Setting up the battery gauge"
sudo modprobe i2c-dev >/dev/null 2>&1 || true
if [ ! -f /etc/modules-load.d/quartermaster-hackberry.conf ]; then
    echo i2c-dev | sudo tee /etc/modules-load.d/quartermaster-hackberry.conf >/dev/null
fi
getent group i2c >/dev/null || sudo groupadd --system i2c
rules=/etc/udev/rules.d/72-quartermaster-i2c.rules
if [ ! -f "$rules" ]; then
    echo 'SUBSYSTEM=="i2c-dev", GROUP="i2c", MODE="0660"' | sudo tee "$rules" >/dev/null
    sudo udevadm control --reload-rules >/dev/null 2>&1
    sudo udevadm trigger --subsystem-match=i2c-dev >/dev/null 2>&1
fi
if ! id -nG "$me" | tr ' ' '\n' | grep -qx i2c; then
    sudo usermod -aG i2c "$me" && relogin=1
fi
if [ -e /dev/i2c-11 ]; then
    note "The battery shows in the app's top bar."
else
    warn "No I2C bus 11 yet: the screen overlay below is not loaded, so neither is the battery gauge."
fi

# 4. The screen. The 720 x 720 panel and its touch need their overlay in config.txt. Changing how the computer boots
# is left to you: this only checks, and says what to add.
cfg=""
for f in /boot/firmware/config.txt /boot/config.txt; do
    [ -f "$f" ] && { cfg="$f"; break; }
done
if [ -n "$cfg" ]; then
    if grep -Eq '^[[:space:]]*dtoverlay=(vc4-kms-dpi-hyperpixel4sq|hackberrypi)' "$cfg"; then
        note "The screen overlay is set in $cfg."
    else
        warn "The HackberryPi screen overlay is not in $cfg. Add these lines under [all], then restart:"
        note "    dtoverlay=vc4-kms-v3d"
        note "    dtoverlay=vc4-kms-dpi-hyperpixel4sq"
    fi
fi

# 5. Bluetooth: off by default on Kali. The app scans with it, and the HackberryPi's speaker is a Bluetooth one.
if command -v systemctl >/dev/null && ! systemctl is-enabled -q bluetooth 2>/dev/null; then
    say "Turning Bluetooth on"
    sudo systemctl enable --now bluetooth >/dev/null 2>&1 || warn "Bluetooth did not start. Scanning goes on with Wi-Fi only."
fi

# 6. Open the app when you log in, if asked.
if [ "${QMDESK_AUTOSTART:-0}" = "1" ]; then
    entry="${XDG_DATA_HOME:-$HOME/.local/share}/applications/quartermaster-desktop.desktop"
    if [ -f "$entry" ]; then
        mkdir -p "${XDG_CONFIG_HOME:-$HOME/.config}/autostart"
        cp "$entry" "${XDG_CONFIG_HOME:-$HOME/.config}/autostart/quartermaster-desktop.desktop"
        note "It opens by itself when you log in."
    fi
fi

say "The Hackberry app is ready"
note "Open Quartermaster Desktop from the apps menu. Check Handheld mode in Settings > Display."
note "Keys: Alt+N and Alt+P go to the next and the last page, F5 starts the wardrive, F1 shows every shortcut."
note "Caps Lock turns the trackpad into a scroll wheel for the lists and the map."
note "Wi-Fi: the CM5's own Wi-Fi scans, but a USB Wi-Fi adapter on an external antenna hears much more."
if [ "$relogin" = 1 ]; then
    printf '\n\033[1;33m    Log out and back in once\033[0m so the app can read the battery.\n'
fi
echo
