#!/bin/sh
# Installs what Quartermaster Desktop needs and adds it to your apps menu.
# Works on Parrot OS, Kali, Debian, Ubuntu, Raspberry Pi OS and Armbian. Run it as your own user; it asks for sudo.
set -eu
relogin=0
here="$(cd "$(dirname "$0")" && pwd)"

echo "Installing the system packages the engine uses (radios, Bluetooth, GPS, tones)..."
sudo apt-get update -q
sudo apt-get install -y -q python3 python3-venv python3-pip python3-serial python3-dbus python3-numpy python3-pil \
    iw iproute2 network-manager bluez alsa-utils rtl-sdr gpsd-clients usb-modeswitch ca-certificates \
    libxcb-cursor0 libegl1 libxkbcommon-x11-0

echo "Setting up the window toolkit (Qt for Python)..."
if sudo apt-get install -y -q python3-pyside6.qtwidgets python3-pyside6.qtnetwork 2>/dev/null; then
    python3 -m venv --system-site-packages "$here/.venv"
else
    # Older releases such as Debian 12 based Parrot 6 have no PySide6 package: take it from PyPI instead.
    python3 -m venv --system-site-packages "$here/.venv"
    "$here/.venv/bin/pip" install -q --upgrade pip
    "$here/.venv/bin/pip" install -q "PySide6-Essentials>=6.5"
fi

echo "Adding Quartermaster Desktop to your apps menu..."
mkdir -p "$HOME/.local/bin" "$HOME/.local/share/applications" "$HOME/.local/share/icons/hicolor/256x256/apps"
ln -sf "$here/bin/quartermaster-desktop" "$HOME/.local/bin/quartermaster-desktop"
cp "$here/qmdesk/assets/icon.png" "$HOME/.local/share/icons/hicolor/256x256/apps/quartermaster-desktop.png"
# Full paths in the menu entry: menus hide an entry whose command they cannot find, and ~/.local/bin is only on the
# PATH after the next login on most systems.
sed -e "s|^Exec=.*|Exec=\"$here/bin/quartermaster-desktop\"|" \
    -e "s|^Icon=.*|Icon=$HOME/.local/share/icons/hicolor/256x256/apps/quartermaster-desktop.png|" \
    "$here/packaging/quartermaster-desktop.desktop" > "$HOME/.local/share/applications/quartermaster-desktop.desktop"
chmod +x "$HOME/.local/share/applications/quartermaster-desktop.desktop"
command -v update-desktop-database >/dev/null && update-desktop-database -q "$HOME/.local/share/applications" || true
command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q -t "$HOME/.local/share/icons/hicolor" || true

# The radio helper: a small root-owned service with only the network capabilities, for the most powerful scanning
# (Deep scan, direct scans, radio tuning). The app talks to it through a socket only your user's group can open.
if [ "${QMDESK_NO_HELPER:-0}" != "1" ]; then
    echo "Installing the radio helper for Maximum coverage scanning..."
    getent group quartermaster-radio >/dev/null || sudo groupadd --system quartermaster-radio
    getent group quartermaster-usbreset >/dev/null || sudo groupadd --system quartermaster-usbreset
    if [ ! -e /usr/lib/quartermaster/radiod.py ] || ! dpkg -S /usr/lib/quartermaster/radiod.py >/dev/null 2>&1; then
        # Not owned by a Quartermaster package on this computer, so ours is the one to keep up to date.
        sudo install -D -m 0644 "$here/engine/packaging/radiod.py" /usr/lib/quartermaster/radiod.py
        sudo install -m 0644 "$here/engine/packaging/quartermaster-radio.socket" /etc/systemd/system/
        sudo install -m 0644 "$here/engine/packaging/quartermaster-radio.service" /etc/systemd/system/
        sudo install -m 0644 "$here/engine/packaging/70-quartermaster.rules" /etc/udev/rules.d/
        sudo udevadm control --reload-rules || true
        sudo systemctl daemon-reload
    fi
    sudo systemctl enable --now quartermaster-radio.socket || true
    for grp in quartermaster-radio dialout netdev plugdev; do
        if getent group "$grp" >/dev/null 2>&1 && ! id -nG "$USER" | grep -qw "$grp"; then
            sudo usermod -aG "$grp" "$USER" && relogin=1
        fi
    done
fi

# Scanning Wi-Fi needs permission: NetworkManager lets the desktop user scan. Bluetooth needs your user in the
# bluetooth group on some systems.
if getent group bluetooth >/dev/null 2>&1 && ! id -nG | grep -qw bluetooth; then
    sudo usermod -aG bluetooth "$USER" && relogin=1
fi
if [ "${relogin:-0}" = "1" ]; then
    echo "You were added to the groups for radios, GPS and Bluetooth. Log out and back in once so they apply."
fi
echo "Done. Start Quartermaster Desktop from your apps menu (under Internet or Utilities), or run:"
echo "  $here/bin/quartermaster-desktop --demo"
