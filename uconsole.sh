#!/usr/bin/env bash
# Quartermaster Desktop, uConsole app: the one-line install for the ClockworkPi uConsole (Compute Module 4 or 5), on
# Raspberry Pi OS, Debian or Kali (64-bit).
#
#   curl -fsSL https://raw.githubusercontent.com/valleytechsolutions/Quartermaster-Desktop/main/uconsole.sh | bash
#
# It runs the normal installer (install.sh), then tells the app it is on a uConsole, so it starts in Handheld mode:
# every page and feature, laid out for the 1280 x 720 screen, with the maps and animations drawn at a pace the
# Compute Module keeps up with. Run it again to update; the Update button in the app works as well.
#
# Run it as your own user, not with sudo: it asks for your password when it needs it.
# QMDESK_AUTOSTART=1 also opens the app when you log in. The settings of install.sh (QMDESK_NO_HELPER and the rest)
# work here too.

if [ -z "${BASH_VERSION:-}" ]; then
    if [ -f "$0" ]; then exec bash "$0" "$@"; fi
    echo "Run it with bash:  curl -fsSL https://raw.githubusercontent.com/valleytechsolutions/Quartermaster-Desktop/main/uconsole.sh | bash" >&2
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

printf '\n\033[1;33m  Quartermaster Desktop: uConsole app\033[0m\n  for the ClockworkPi uConsole\n'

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
        fail "this is a 32-bit system. Put a 64-bit system on the uConsole: the app's window toolkit (Qt 6) only comes for 64-bit ARM." ;;
    *) warn "This is not an ARM computer ($arch). Carrying on, but this installer is made for the uConsole." ;;
esac
model="$(tr -d '\0' < /proc/device-tree/model 2>/dev/null || true)"
case "$model" in
    *"Compute Module 4"*|*"Compute Module 5"*|*uConsole*|*Clockwork*) note "Found ${model}." ;;
    "") warn "Could not read the board's model. Carrying on." ;;
    *) warn "This is a ${model}, not the Compute Module of a uConsole. Carrying on." ;;
esac
sudo -v || fail "sudo is needed to install the system packages."

# 2. The app, through the normal installer: from this folder when it holds the app, else a fresh copy from GitHub.
here=""
case "${BASH_SOURCE[0]:-}" in
    */*|uconsole.sh) here="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)" ;;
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
if ! echo uconsole > "$marker" || ! mv -fT "$marker" "$CONF/device"; then
    rm -f "$marker"
    fail "could not save $CONF/device."
fi

# 3. The battery: the uConsole's AXP228 power chip has a kernel driver on the ClockworkPi and community images, so
# the app reads it like a laptop's. This only checks.
say "Checking the battery"
battery=""
for d in /sys/class/power_supply/*; do
    [ -f "$d/type" ] && [ "$(cat "$d/type" 2>/dev/null)" = "Battery" ] && { battery="$(basename "$d")"; break; }
done
if [ -n "$battery" ]; then
    note "The battery ($battery) shows in the app's top bar."
else
    warn "No battery was found in /sys/class/power_supply. The uConsole's own kernel (ClockworkPi or community image) has the driver for it."
fi

# 4. Bluetooth: off by default on Kali. The app scans with it.
if command -v systemctl >/dev/null && ! systemctl is-enabled -q bluetooth 2>/dev/null; then
    say "Turning Bluetooth on"
    sudo systemctl enable --now bluetooth >/dev/null 2>&1 || warn "Bluetooth did not start. Scanning goes on with Wi-Fi only."
fi

# 5. Open the app when you log in, if asked.
if [ "${QMDESK_AUTOSTART:-0}" = "1" ]; then
    entry="${XDG_DATA_HOME:-$HOME/.local/share}/applications/quartermaster-desktop.desktop"
    if [ -f "$entry" ]; then
        mkdir -p "${XDG_CONFIG_HOME:-$HOME/.config}/autostart"
        cp "$entry" "${XDG_CONFIG_HOME:-$HOME/.config}/autostart/quartermaster-desktop.desktop"
        note "It opens by itself when you log in."
    fi
fi

say "The uConsole app is ready"
note "Open Quartermaster Desktop from the apps menu. Check Handheld mode in Settings > Display."
note "Keys: Alt+N and Alt+P go to the next and the last page, F5 starts the wardrive, F1 shows every shortcut."
note "Wi-Fi: the Compute Module's own Wi-Fi scans, but a USB Wi-Fi adapter on an external antenna hears much more."
note "GPS: a USB GPS is found by itself. For a GPS on an expansion board, choose Other port in Settings > GPS and type its port (/dev/ttyS0 or /dev/ttyAMA0)."
echo
