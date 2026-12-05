#!/usr/bin/env bash
# Removes Quartermaster Desktop. Your logs, settings, upload keys, plans and offline maps are kept unless you add
# --everything. The radio helper is removed too unless another Quartermaster on this computer uses it.
set -u
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
HOME_DIR="$DATA/quartermaster-desktop"
ENTRY="quartermaster-desktop.desktop"

if [ "$(id -u)" = "0" ]; then
    echo "Run it as your own user, without sudo." >&2
    exit 1
fi
echo "Removing Quartermaster Desktop..."
rm -rf "$HOME_DIR/app" "$HOME_DIR/venv" "$HOME_DIR/app.new" "$HOME_DIR/app.old"
rm -f "$HOME/.local/bin/quartermaster-desktop" "$DATA/applications/$ENTRY" \
      "$DATA/icons/hicolor/256x256/apps/quartermaster-desktop.png"
desk="$(xdg-user-dir DESKTOP 2>/dev/null || echo "$HOME/Desktop")"
rm -f "$desk/$ENTRY"
command -v update-desktop-database >/dev/null && update-desktop-database -q "$DATA/applications" >/dev/null 2>&1
for kde in kbuildsycoca6 kbuildsycoca5; do
    command -v "$kde" >/dev/null && { "$kde" >/dev/null 2>&1; break; }
done

# The radio helper, unless a Quartermaster package owns it.
owned() {
    if command -v dpkg >/dev/null 2>&1; then dpkg -S "$1" >/dev/null 2>&1
    elif command -v pacman >/dev/null 2>&1; then pacman -Qo "$1" >/dev/null 2>&1
    elif command -v rpm >/dev/null 2>&1; then rpm -qf "$1" >/dev/null 2>&1
    else return 1; fi
}
if [ -e /etc/systemd/system/quartermaster-radio.socket ] && ! owned /usr/lib/quartermaster/radiod.py; then
    echo "Removing the radio helper (asks for your password)..."
    sudo systemctl disable --now quartermaster-radio.socket quartermaster-radio.service >/dev/null 2>&1
    sudo rm -f /etc/systemd/system/quartermaster-radio.socket /etc/systemd/system/quartermaster-radio.service \
               /etc/udev/rules.d/70-quartermaster.rules /usr/lib/quartermaster/radiod.py
    sudo rmdir /usr/lib/quartermaster 2>/dev/null
    sudo systemctl daemon-reload
fi

# The LoRa rules: ModemManager kept off the radios, and meshtasticd started when a stick is plugged in.
# meshtasticd itself is Meshtastic's and stays.
if [ -e /etc/udev/rules.d/99-quartermaster-meshtasticd.rules ] || [ -e /etc/udev/rules.d/71-quartermaster-lora.rules ]; then
    sudo rm -f /etc/udev/rules.d/99-quartermaster-meshtasticd.rules /etc/udev/rules.d/71-quartermaster-lora.rules
    sudo udevadm control --reload-rules >/dev/null 2>&1 || true
fi

# The Hackberry app's battery gauge access. The i2c group stays: Raspberry Pi OS has it of its own.
if [ -e /etc/modules-load.d/quartermaster-hackberry.conf ] || [ -e /etc/udev/rules.d/72-quartermaster-i2c.rules ]; then
    sudo rm -f /etc/modules-load.d/quartermaster-hackberry.conf /etc/udev/rules.d/72-quartermaster-i2c.rules
    sudo udevadm control --reload-rules >/dev/null 2>&1 || true
fi
rm -f "${XDG_CONFIG_HOME:-$HOME/.config}/autostart/$ENTRY" "${XDG_CONFIG_HOME:-$HOME/.config}/quartermaster-desktop/device"

if [ "${1:-}" = "--everything" ]; then
    rm -rf "$HOME_DIR" "$HOME/.config/quartermaster-desktop" "$HOME/.cache/quartermaster-desktop"
    echo "Removed the app, its settings, offline maps and map cache. Your logs in ~/quartermaster were kept."
else
    echo "Done. Your logs (~/quartermaster), settings and offline maps were kept."
    echo "To remove the desktop settings and offline maps as well: $0 --everything"
fi
