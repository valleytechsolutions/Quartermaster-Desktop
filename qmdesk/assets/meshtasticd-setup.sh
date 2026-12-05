#!/usr/bin/env bash
# Sets up meshtasticd, Meshtastic's Linux service, for a LoRa stick that is a USB-to-SPI bridge (a CH341 in SPI
# mode): the Elecrow MeshStick, the MeshToad, the Glytch Mesh Mod, the RAK19714 and their kin. Such a stick has no
# firmware of its own: meshtasticd runs the radio on it, and Quartermaster Desktop talks to meshtasticd on its API
# port (TCP 4403), as the Meshtastic apps do.
#
# Run as root (Quartermaster asks for your password with pkexec):   meshtasticd-setup.sh [config file]
#   config file: one of meshtasticd's /etc/meshtasticd/available.d files, such as lora-usb-meshstick-1262.yaml.
#   Without one, meshtasticd finds the stick by itself from the name it gives over USB (its "autoconf").
#
# It installs meshtasticd from Meshtastic's own package repository when it is missing (Debian, Parrot, Kali,
# Raspberry Pi OS and Armbian through openSUSE's build service; Ubuntu through its Launchpad PPA; Fedora through
# Meshtastic's COPR; on Arch it must already be there, from the AUR), turns on the
# stick's config, reloads the USB permissions and starts the service. Run again, it only puts right what is missing.

set -euo pipefail
CONFIG="${1:-}"
say() { printf '\n==> %s\n' "$*"; }
fail() { printf '\nSetup stopped: %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" = "0" ] || fail "this needs root. Run it with sudo or pkexec."
command -v apt-get >/dev/null || command -v dnf >/dev/null || command -v pacman >/dev/null \
    || fail "this needs a Debian, Fedora or Arch based system (Debian, Parrot, Kali, Ubuntu, Raspberry Pi OS, Fedora, Arch)."
case "$CONFIG" in
    "" ) ;;
    *[!A-Za-z0-9._-]* | *..* ) fail "that is not a meshtasticd config file name: $CONFIG" ;;
esac

# Which of Meshtastic's repositories fits this system.
repo_name() {
    . /etc/os-release
    local id="${ID:-}" like="${ID_LIKE:-}" major=""
    if [ -r /etc/debian_version ]; then
        local deb
        deb="$(cat /etc/debian_version)"
        case "$deb" in
            [0-9]*) major="${deb%%.*}" ;;
            *bookworm*) major=12 ;;
            *trixie*) major=13 ;;
            *) major=13 ;;           # testing, sid, kali-rolling: the newest Debian build fits best
        esac
    fi
    if [ "$id" = "parrot" ] && [ -n "${VERSION_ID:-}" ]; then
        case "${VERSION_ID%%.*}" in 5|6) major=12 ;; *) major=13 ;; esac
    fi
    [ -n "$major" ] || major=13
    [ "$major" -lt 12 ] && fail "Debian $major is older than meshtasticd supports (12 and newer)."
    [ "$major" -gt 13 ] && major=13
    if [ "$id" = "raspbian" ] && [ "$(dpkg --print-architecture)" = "armhf" ]; then
        echo "Raspbian_$major"
    else
        echo "Debian_$major"
    fi
}

if ! command -v meshtasticd >/dev/null 2>&1 && [ ! -x /usr/bin/meshtasticd ] && [ ! -x /usr/sbin/meshtasticd ]; then
    . /etc/os-release
    if ! command -v apt-get >/dev/null && ! command -v dnf >/dev/null; then
        # Arch: meshtasticd is only in the AUR, which is built as a normal user, never as root.
        fail "meshtasticd is in the AUR on Arch. Install it as yourself (yay -S meshtasticd), then press Set up again."
    elif ! command -v apt-get >/dev/null; then
        say "Adding Meshtastic's package repository for Fedora (copr @meshtastic/beta)"
        dnf install -y -q 'dnf-command(copr)' >/dev/null 2>&1 || true
        dnf copr enable -y @meshtastic/beta || fail "could not add Meshtastic's COPR repository."
        say "Installing meshtasticd"
        dnf install -y -q meshtasticd
    elif [ "${ID:-}" = "ubuntu" ] || { [ "${ID:-}" != "debian" ] && printf '%s' "${ID_LIKE:-}" | grep -qw ubuntu; }; then
        say "Adding Meshtastic's package archive for Ubuntu (ppa:meshtastic/beta)"
        apt-get install -y -q software-properties-common
        add-apt-repository -y ppa:meshtastic/beta
        say "Installing meshtasticd"
        apt-get update -q
        apt-get install -y -q meshtasticd
    else
        repo="$(repo_name)"
        say "Adding Meshtastic's package repository ($repo)"
        command -v curl >/dev/null || apt-get install -y -q curl
        command -v gpg >/dev/null || apt-get install -y -q gnupg
        url="https://download.opensuse.org/repositories/network:/Meshtastic:/beta/$repo/"
        echo "deb $url /" > /etc/apt/sources.list.d/network:Meshtastic:beta.list
        curl -fsSL "https://download.opensuse.org/repositories/network:Meshtastic:beta/$repo/Release.key" \
            | gpg --dearmor --yes -o /etc/apt/trusted.gpg.d/network_Meshtastic_beta.gpg
        say "Installing meshtasticd"
        apt-get update -q
        apt-get install -y -q meshtasticd
    fi
fi
command -v meshtasticd >/dev/null 2>&1 || [ -x /usr/bin/meshtasticd ] || [ -x /usr/sbin/meshtasticd ] \
    || fail "meshtasticd did not install."

# The stick's config. Only one radio config may be on at a time; one already on is left as it is.
mkdir -p /etc/meshtasticd/config.d
if [ -n "$CONFIG" ]; then
    on="$(grep -l '^Lora:' /etc/meshtasticd/config.d/*.yaml 2>/dev/null | head -n 1 || true)"
    if [ -z "$on" ]; then
        if [ -f "/etc/meshtasticd/available.d/$CONFIG" ]; then
            say "Turning on $CONFIG"
            cp "/etc/meshtasticd/available.d/$CONFIG" /etc/meshtasticd/config.d/
        else
            echo "    $CONFIG is not in this meshtasticd; it will find the stick by itself."
        fi
    else
        echo "    A radio config is already on: $(basename "$on"). It is kept."
    fi
fi

say "Letting meshtasticd use the stick"
# A stick plugged in later (or again) starts meshtasticd afresh, with no password.
rule="$(dirname "$0")/99-quartermaster-meshtasticd.rules"
[ -f "$rule" ] && install -m 0644 "$rule" /etc/udev/rules.d/99-quartermaster-meshtasticd.rules
# Fedora (SELinux): give the new rule file its proper label.
command -v restorecon >/dev/null 2>&1 && restorecon /etc/udev/rules.d/99-quartermaster-meshtasticd.rules 2>/dev/null || true
udevadm control --reload-rules >/dev/null 2>&1 || true
udevadm trigger --subsystem-match=usb >/dev/null 2>&1 || true

say "Starting meshtasticd"
systemctl daemon-reload
systemctl enable meshtasticd >/dev/null 2>&1 || true
systemctl restart meshtasticd
sleep 3
if systemctl is-active --quiet meshtasticd; then
    say "meshtasticd is running. Quartermaster connects to it by itself in a few seconds."
    echo "    If the stick is new, set its region on the LoRa page's Radio tab before you send."
else
    journalctl -u meshtasticd -b --no-pager -n 25 2>/dev/null || true
    fail "meshtasticd did not stay running. Its log is above."
fi
