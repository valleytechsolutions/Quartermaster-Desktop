# Install

Quartermaster Desktop runs on **Parrot OS, Kali, Debian 12 and 13 (trixie), Ubuntu 22.04 and later, Raspberry Pi OS
and Armbian**, on x86-64 (Intel N100 and up) and 64-bit ARM (Raspberry Pi 4 and 5, most Armbian boards).

## The short way

Open a terminal and paste:

```sh
sudo apt install -y git
git clone https://github.com/valleytechsolutions/Quartermaster-Desktop.git
cd Quartermaster-Desktop
./install.sh
```

When it finishes, **log out and back in once** if it says so (it adds you to the groups for radios, GPS and
Bluetooth). Then start **Quartermaster Desktop** from your apps menu, or type:

```sh
quartermaster-desktop --demo
```

`--demo` plays a made-up drive so you can look around with no adapter, GPS or car. Leave it off to use your own
radios.

## What the installer does

1. Installs the system packages the engine uses: `iw`, NetworkManager, BlueZ, `alsa-utils` (tones and Foxhunt
   clicks), `rtl-sdr` (aircraft), `gpsd-clients` and the Qt libraries.
2. Sets up Qt for Python (PySide6) from your system's packages, or from PyPI on systems that have none (such as
   Parrot 6 and other Debian 12 based releases), in a `.venv` folder inside the app folder.
3. Adds the app to your apps menu and puts `quartermaster-desktop` in `~/.local/bin`.
4. Installs the **radio helper**: a small root-owned service with only the network capabilities, which Maximum
   coverage scanning, Deep scan and radio tuning use. The app reaches it through a socket that only your user's group
   can open. To skip it, run `QMDESK_NO_HELPER=1 ./install.sh`.
5. Adds your user to the `quartermaster-radio`, `dialout`, `netdev`, `plugdev` and `bluetooth` groups where they
   exist.

Nothing runs at boot except the radio helper's socket, which starts the helper only when the app asks.

## Update

```sh
cd Quartermaster-Desktop
git pull
./install.sh
```

Your logs, keys, settings, plans and maps are kept: they live outside the app folder.

## Where your things are

| What | Where |
| --- | --- |
| Logs (WiGLE CSV) | `~/quartermaster/logs` |
| Settings and upload keys | `~/.config/quartermaster/` (shared with Quartermaster on a Pi) |
| Desktop-only settings | `~/.config/quartermaster-desktop/desktop.json` |
| Drive plans | `~/quartermaster/plans` |
| Offline maps | `~/.local/share/quartermaster-desktop/maps` |
| Map tiles seen online | `~/.cache/quartermaster-desktop/tiles` |

## Uninstall

```sh
rm -f ~/.local/bin/quartermaster-desktop ~/.local/share/applications/quartermaster-desktop.desktop
rm -f ~/.local/share/icons/hicolor/256x256/apps/quartermaster-desktop.png
sudo systemctl disable --now quartermaster-radio.socket   # only if no other Quartermaster uses it
rm -rf Quartermaster-Desktop
```

Your logs in `~/quartermaster/logs` are left alone.

## If something goes wrong

See [Troubleshooting](Troubleshooting.md).
