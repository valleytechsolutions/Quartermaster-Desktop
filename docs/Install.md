# Install

The release includes a portable **Windows 10/11 x64** package and a Linux installer.
Importing, analyzing and searching saved logs needs no connected radio or GPS.
Live reception needs the dependencies for the selected hardware below.

The Linux installer supports **Parrot OS, Kali, Debian 12 and 13 (trixie), Ubuntu 22.04 and later, Raspberry Pi OS,
Armbian, Fedora (44 and later) and Arch (with Omarchy, EndeavourOS, Manjaro, CachyOS and Garuda)**, on x86-64 (Intel
and AMD) and 64-bit ARM (Raspberry Pi 4 and 5, compatible Armbian boards). The same line installs it on these systems: it
uses `apt` on the Debian family, `dnf` on Fedora and `pacman` on Arch.

On a handheld, choose the [HackberryPi CM5 installer](HackberryPi.md) or the
[ClockworkPi uConsole installer](uConsole.md). Both select [Handheld mode](Handheld.md) automatically by default.

## What you need to install

| Feature | Windows portable ZIP | Linux installation | Where to check |
| --- | --- | --- | --- |
| Saved logs, imports, reports, Device History, planning | Python, Qt/PySide6, the engine and runtime libraries are bundled. No Python, pip, radio or GPS install is needed. | Installer sets up Python, Qt and runtime packages. | Open Logs and import a recording. |
| Built-in maps | Bundled. Download map regions separately for offline travel. | Included with the app. | Settings → Offline maps. |
| Optional MapLibre maps | QtWebEngine is bundled in the supported Windows ZIP; select the renderer and restart the app. | May need matching PySide6-Addons or distribution QtWebEngine packages; follow the app's install guidance. | [Map engine](Offline-maps.md#map-engine). |
| Wi-Fi | Adapter manufacturer's driver, WLAN AutoConfig and required Windows location permission. | `iw`, NetworkManager, appropriate driver/firmware; privileged scan modes use the installed radio helper. | Hardware; [shared scanning limits](Shared-USB-scanning.md). |
| Bluetooth | Windows Bluetooth driver and Bluetooth enabled; Desktop receives BLE advertisements. | BlueZ and adapter access. | Hardware and Wardrive. |
| Serial GPS / compatible nodes | A working COM port; install the manufacturer's USB serial driver if needed. pySerial is bundled. | Serial permissions, usually `dialout` or `uucp`; gpsd is optional for a gpsd source. | Settings → GPS; Nodes. |
| RTL-SDR | **Separate WinUSB driver and RTL tools/DLLs**. Add `rtl_433` for Sensors. | Installer requests `rtl-sdr`; Sensors also needs `rtl_433`. Package availability varies. | [RTL-SDR → Stick](Windows-SDR.md). |
| Meshtastic / MeshCore serial companion | Compatible companion firmware and a working COM port. The client is bundled. | Compatible firmware and serial access. | LoRa → Radio, then Messages. |
| Elecrow MeshStick USB-to-SPI | **Separate WSL 2, usbipd-win and Linux host service**. It is not a serial companion. | Compatible MeshtasticD or explicitly configured OpenHop companion host. | [MeshStick setup](MeshStick-Bridge.md). |
| HackRF / PortaPack aircraft | Discovery does not provide native reception; the current native transport is Linux-only. | Explicit experimental receiver, `hackrf_transfer` and compatible decoder. | [HackRF setup and limits](HackRF.md). |
| ADSBee USB aircraft | Explicit experimental serial source; compatible firmware and COM port required. | Explicit experimental serial source and serial permissions. | [Aircraft](Aircraft.md); keep GPS on its own source. |
| Uploads | Your WiGLE, WDGWars and Wardrift credentials, configured separately. | Same account requirements. | Settings → Uploads; [receipts](Logs-and-uploads.md#receipts-and-interrupted-uploads). |

An installed driver, a device appearing in Hardware, and a successful reception
test are different milestones. Only the last confirms data from that receiver
on that computer. Driver installers, SDR command tools, radio firmware, WSL,
Docker, correction subscriptions and upload credentials are not included in the
Windows ZIP.

## Windows 10 and 11

Extract `Quartermaster-Desktop-Windows-x64.zip` and double-click `Quartermaster-Desktop.exe`. Keep the `_internal`
folder beside the executable. After that, press **Update** in the side bar when a new version is out: see
[Update](#update).

Use the **Windows-x64 ZIP asset**, not GitHub's Source code ZIP, for this route.
Do not run the executable from inside the archive or move it away from `_internal`.
An existing installed Python does not supply or replace the portable app's runtime.

- **Wi-Fi** uses Windows WLAN AutoConfig. If the app reports that it needs location access, open **Settings → Privacy
  & security → Location** on Windows 11 and allow desktop apps to access location. Windows and the adapter driver
  determine which bands are available.
- **Bluetooth** listens for Bluetooth LE advertisements. Turn on Bluetooth in Windows Settings.
- **GPS and nodes** use Windows COM ports. Connect a USB NMEA receiver and leave **GPS source** on **Auto**, or choose
  its COM port in Quartermaster Settings. Use **Nodes** for supported ESP32 boards that appear as a COM port.
- **LoRa messaging** uses Meshtastic or MeshCore serial companions on COM ports, or companion TCP hosts.
  A USB-to-SPI MeshStick needs a host service such as MeshtasticD in WSL 2; see
  [USB LoRa sticks and platform connection routes](meshstick.md).
- **Maps, Analyze, logs and uploads** use the same file formats and workflows as the Linux app. Logs and drive plans
  are under `%USERPROFILE%\quartermaster`. Engine settings use `%APPDATA%\quartermaster\config.json`;
  upload credentials default to `%USERPROFILE%\.config\quartermaster\accounts.json`. `QUARTERMASTER_CONFIG`
  and `QUARTERMASTER_ACCOUNTS` override those respective paths. Desktop preferences
  are under `%APPDATA%\Quartermaster Desktop`, and offline maps and the tile cache are under
  `%LOCALAPPDATA%\Quartermaster Desktop`.
- **RTL-SDR** reception, Spectrum, Radio, Sensors and Aircraft use separately installed Windows tools
  and the receiver's compatible USB driver; see [Windows RTL-SDR setup](Windows-SDR.md).
  **Deep Scan** and the native HackRF transport still require Linux backends. Windows controls
  screen orientation through Display Settings.

To remove the Windows app, delete the extracted folder. Your logs, maps and settings are stored separately.
The ZIP's **START-HERE.md** gives offline setup guidance; **RUNTIME-VERSIONS.json**
records its packaged component versions for support reports.

### Run or build from source on Windows

From the Desktop repository root, with 64-bit Python 3.12 installed, run in PowerShell:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m qmdesk --check
.\.venv\Scripts\python.exe -m qmdesk
```

To produce the portable x64 ZIP in `dist`:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-windows-build.txt
.\tools\build-windows.ps1 -Python .\.venv\Scripts\python.exe
```

The portable build includes matching QtWebEngine libraries for optional MapLibre
maps and their [upstream notices](../packaging/notices/README.md). The built-in
map renderer remains the default. Packaging checks both ordinary startup and
actual MapLibre rendering using an isolated synthetic map, with no radio or
network access.

## The short way

Open a terminal, paste this line and press Enter. In a Linux terminal, paste with **Ctrl+Shift+V**.

```sh
curl -fsSL https://raw.githubusercontent.com/valleytechsolutions/Quartermaster-Desktop/main/install.sh | bash
```

It asks for your password once, then:

1. Installs the system packages the engine uses: `iw`, NetworkManager, BlueZ, `alsa-utils` (alert tones and Foxhunt
   clicks), `rtl-sdr` (aircraft), `gpsd-clients` and the Qt libraries. Unavailable optional packages are named at the
   end. Essential Python/Qt setup or the final startup check can stop installation; resolve that error before continuing.
2. Sets up Qt for Python (PySide6) from your system's packages, or from PyPI where there are none (Parrot 6 and other
   Debian 12 based releases). On Fedora that is `python3-pyside6`, on Arch `pyside6`.
3. Copies the app to `~/.local/share/quartermaster-desktop/app`, so nothing depends on the folder you downloaded.
4. Checks that the app starts.
5. Puts **Quartermaster Desktop** in your apps menu (Internet or Utilities) and on your desktop.
6. Installs the **radio helper**: a small root-owned service with only the network capabilities, which Maximum
   coverage, Deep scan and radio tuning use. The app reaches it through a socket only your user's group can open.
7. Adds you to the `quartermaster-radio`, `dialout`, `netdev`, `plugdev`, `bluetooth` and `rtlsdr` groups where they
   exist. Fedora has `dialout` (serial GPS and LoRa radios) and gives the rest to whoever is at the screen. On Arch the
   serial group is `uucp`.

When it finishes, **log out and back in once** if it says so. Then open the app from the menu or the desktop.

Run it as your own user, not with `sudo`: it asks for your password when it needs it.

### Fedora

The one line above works on Fedora Workstation, the KDE edition and the other spins. What is different:

- Packages come from `dnf` under Fedora's names: `usb_modeswitch`, `python3-pyserial`, `python3-pyside6`,
  `realtek-firmware`, `mt7xxx-firmware` and so on. Every install hint in the app says the `dnf` line on Fedora.
- **SELinux** stays on. The installer gives the radio helper and the udev rules their proper labels (`restorecon`),
  and the helper runs under systemd like any other service, so nothing needs to be switched to permissive.
- **rtl_433** (the Sensors page) is not packaged for Fedora. Build it from
  [its source](https://github.com/merbanan/rtl_433); the installer reminds you.
- **ADS-B** uses `rtl_adsb`, which comes with `rtl-sdr`. Fedora has no `readsb` package, and none is needed.
- **USB LoRa sticks** that need `meshtasticd` (MeshStick, MeshToad) get it from Meshtastic's COPR
  (`@meshtastic/beta`). The LoRa page's Radio tab, or the installer with the stick plugged in, sets it up.
- **Update** opens Fedora's own terminal (Ptyxis on Workstation, Konsole on KDE) to install the new version.
- Some USB Wi-Fi adapters need drivers Fedora does not ship (it has no out-of-tree drivers such as the old 8812au).
  The Hardware page names the firmware package to install when only firmware is missing.

### Arch and Omarchy

The one line above works on Arch and the systems built on it, Omarchy included. What is different:

- Packages come from `pacman` under Arch's names: `python-pyserial`, `networkmanager`, `bluez-utils`, `rtl_433`,
  `usb_modeswitch`, `gpsd`, `inter-font`, `pyside6`, and `linux-firmware-realtek` and its kin for firmware. Every
  install hint in the app gives the `pacman` line on Arch.
- A system that already has its package lists is not upgraded. A brand-new one with none (a fresh container) gets
  one `pacman -Syu` first, because Arch does not support partial upgrades.
- **Qt for Python** is Arch's own `pyside6` (6.9 or later), because Arch's Python (3.14) has no older build on PyPI.
  `qt6-wayland` is installed too, so the app draws natively on Wayland (Hyprland on Omarchy).
- **Inter**, the face the app is laid out in, comes from `inter-font`. If it is missing the app loads the copy it
  ships with, so the side bar and the Recon key never overflow in a wider face.
- **dump1090** and **meshtasticd** are only in the AUR, which the installer does not build from. Without dump1090,
  aircraft come from `rtl_adsb` (in `rtl-sdr`), which works. With an AUR helper: `yay -S dump1090-fa` and
  `yay -S meshtasticd` (needed for USB-to-SPI LoRa sticks such as the MeshStick); then the LoRa page's Radio tab
  turns the stick's config on.
- **Omarchy's launcher** looks icons up by name only, so the menu entry names its icon `quartermaster-desktop`
  (installed in the hicolor theme), not a file path. Every other desktop accepts that too.
- **Update** opens your terminal through `xdg-terminal-exec` (Omarchy), or Alacritty, Ghostty, Kitty or foot.
- Deep scan and monitor mode need a USB Wi-Fi adapter on every distribution; an internal PCIe card (Intel AX200 and
  the like) does ordinary scanning only.

### From a copy of the repository

```sh
git clone https://github.com/valleytechsolutions/Quartermaster-Desktop.git
cd Quartermaster-Desktop
./install.sh
```

Options: `QMDESK_NO_HELPER=1 ./install.sh` skips the radio helper, and `QMDESK_NO_DESKTOP_ICON=1 ./install.sh` skips
the desktop icon. `QMDESK_NO_MESHTASTICD=1 ./install.sh` skips automatic Linux
MeshtasticD setup for a detected USB-to-SPI stick. These switches do not install
missing firmware or change which capabilities the hardware supports.

## macOS: source and companion-client boundary

There is no packaged macOS release or full native scanning acceptance claim.
The source supports serial and TCP Meshtastic/MeshCore companion clients, and
focused macOS CI exercises those client paths. Linux's radio helper, BlueZ and
native HackRF backend do not become macOS features by installing Python.

For source evaluation, use a virtual environment with a compatible Python and
install `requirements.txt`, then run `python -m qmdesk --check` before opening
`python -m qmdesk`. Optional MapLibre needs matching PySide6-Addons. Hardware
permissions, firmware and host services remain separate prerequisites.

Meshtastic's current native Homebrew host supports USB radios on macOS 15 and 26;
its feature table excludes direct SPI, MUI and the web interface. That upstream
host support does not certify every Quartermaster feature or USB radio. Follow
the [official macOS host instructions](https://meshtastic.org/docs/meshtasticd/installation/macos/)
and [Desktop companion connection guide](meshstick.md#macos-and-meshtastic).

## Update

Press **Update** at the bottom of the side bar, just above Quit. The app checks GitHub for a new release when it
opens and every few hours; when one is out, the button turns gold and says which version. Pressing it closes the app
(a running scan saves its log first), opens a terminal window that installs the new version, where you may be asked
for your password, and opens the app again. When no update is waiting, pressing it checks right away.

**On Windows** the app does it all itself, with no terminal window and no administrator prompt. It downloads the
release while you keep using the app, checks it against the SHA-256 on GitHub, unpacks it into
`%LOCALAPPDATA%\Programs\Quartermaster Desktop\<version>`, makes sure it starts, and then closes and reopens in it.
Shortcuts on your desktop, in the Start menu and on the taskbar that opened the version you were using, or another
version in that folder, open the new one. To keep a shortcut on an older version, put that version's number in its
name. If any
step fails, nothing changes and the app says why. The version you updated from stays on the disk; the update after
that removes it if an update installed it. Folders you unpacked yourself are never removed. This works from the first
version that has it, so 0.2.70 and earlier need one last update by hand: extract the new ZIP to a separate folder and
open it. An app run from its source code opens the releases page instead.

On Linux you can also run the install line again. The new version replaces the old one in one step. Your logs, keys, settings, plans and maps
are kept, because they live outside the app folder.

## Quit

Press **Quit** at the bottom of the side bar, or **Ctrl+Q**. If a wardrive or Recon is running, it asks first and then
saves the log. **Window** (or F11) switches between full screen and a window.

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
~/.local/share/quartermaster-desktop/app/uninstall.sh
```

It removes the app, its menu entry, desktop icon and the radio helper. Your logs in `~/quartermaster`, your settings
and offline maps are kept. Add `--everything` to remove the desktop settings and offline maps too.

## If something goes wrong

See [Troubleshooting](Troubleshooting.md).
