# Quartermaster Desktop — start here

This is the Windows x64 portable application. Python, Qt/PySide6, QtWebEngine,
the Quartermaster engine and its Python runtime libraries are included.
**You do not need to install Python or run pip to use this ZIP.**

## Open or update the app

1. Extract the entire ZIP into a normal folder.
2. Keep `Quartermaster-Desktop.exe` and `_internal` together. Do not launch from
   inside the ZIP, or copy the EXE out on its own.
3. Double-click `Quartermaster-Desktop.exe`. Open Logs to import saved recordings,
   or Hardware to inspect connected devices.
4. To update, press **Update** at the bottom of the side bar. The app downloads and
   checks the new version, then closes and reopens in it, and your shortcuts follow.
   To update by hand instead, close the app, extract the new release into a separate
   folder and run its EXE. Logs, accounts, maps and settings are stored separately;
   deleting the old application folder does not delete them.

If the app will not open, re-extract the complete release ZIP first. Installing
a separate Python or moving DLLs from another program into `_internal` is not
the repair path for the portable package.

The standard data root is `%USERPROFILE%\quartermaster`. Engine settings use
`%APPDATA%\quartermaster\config.json`, while upload credentials default to
`%USERPROFILE%\.config\quartermaster\accounts.json`. `QUARTERMASTER_CONFIG` and
`QUARTERMASTER_ACCOUNTS` can override those respective paths. Desktop preferences are under
`%APPDATA%\Quartermaster Desktop`; maps/cache use
`%LOCALAPPDATA%\Quartermaster Desktop`.

## Install only what your hardware needs

| Use | Additional setup |
| --- | --- |
| Import, analyze and search saved logs | None. No radio, GPS or upload account is required. |
| Wi-Fi / BLE | Working Windows adapter drivers, Wi-Fi/Bluetooth enabled and Windows location access when requested. Windows controls Wi-Fi scan channels. |
| USB GPS / serial companion node | Manufacturer's USB serial driver if necessary; confirm its COM port. Choose GPS in Settings or the companion in LoRa. |
| RTL-SDR / Nooelec NESDR | WinUSB for the selected receiver interface, plus RTL-SDR command tools and matching DLLs. Sensors also needs rtl_433; Radio playback needs ffplay. |
| Elecrow MeshStick | WSL 2, a Linux distro, usbipd-win attachment and a compatible host service. This USB-to-SPI device is not a COM-port companion. |
| Offline maps | Download an area in Settings → Offline maps before travel. The built-in renderer is default; optional MapLibre is bundled. |
| Uploads | Configure your own WiGLE, WDGWars and Wardrift credentials in Settings. Local import/search does not require uploading. |

Desktop does not automatically replace USB drivers, flash radio firmware,
install WSL or restart Windows. The portable ZIP does not contain SDR command
tools, radio firmware, Docker or platform credentials.

## RTL-SDR: driver, tools, then reception

1. Follow [Nooelec's receiver setup](https://www.nooelec.com/store/qs) or your
   receiver manufacturer's guide. In [Zadig](https://zadig.akeo.ie/), verify the
   selected receiver and USB ID before choosing WinUSB. For a composite RTL
   receiver, select its radio interface, normally Interface 0.
2. Extract the x64 [RTL-SDR tools](https://github.com/rtlsdrblog/rtl-sdr-blog/releases)
   with their matching DLLs into
   `%LOCALAPPDATA%\Quartermaster Desktop\tools\rtl-sdr`.
   `rtl_test.exe` and `rtlsdr.dll` or `librtlsdr.dll` must be together. A `tools`
   folder beside the app or programs on PATH are also supported.
3. Add [rtl_433](https://github.com/merbanan/rtl_433/releases) under
   `tools\rtl_433` for Sensors, and an [FFmpeg build with ffplay](https://ffmpeg.org/download.html)
   under `tools\ffmpeg\bin` for playback. Keep each archive's supplied DLLs.
4. Restart Desktop, close other receiver software and use **RTL-SDR → Stick →
   Check**. USB detection alone is not a sample-reception test.

Missing device: inspect cable/port and Device Manager. Missing driver: complete
the driver step. Missing programs: check extraction paths and architecture.
Busy or ambiguous receiver: close competing software and test one receiver at a
time. Successful samples but no sound: check ffplay, speaker output, mute and
squelch. See the [complete Windows SDR guide](https://github.com/valleytechsolutions/Quartermaster-Desktop/wiki/Windows-SDR).

## MeshStick: choose one protocol host

Use the [MeshStick bridge guide](https://github.com/valleytechsolutions/Quartermaster-Desktop/wiki/MeshStick-Bridge)
and its source scripts for WSL preparation. Microsoft's
[USB attachment instructions](https://learn.microsoft.com/windows/wsl/connect-usb)
cover usbipd-win and selected-device passthrough. Docker Engine runs inside WSL;
Docker Desktop is not required. Keep an active WSL session while using the host.

Connect Desktop to the matching companion endpoint: Meshtastic
`127.0.0.1:4403` or MeshCore `127.0.0.1:5000`. One host owns the stick at a time.
Match the antenna, region, channel and modem settings to the peer. First setup
is receive-only; enable transmission deliberately. Saved Meshtastic Transmit
and identity survive validated bridge restarts; the bridge has no automatic
startup after a Windows reboot. Receiving a known message and confirming a
reply on a second radio are separate from a successful TCP connection.

## Validation and support boundaries

| Hardware exercised during Windows integration | Evidence | What that does not establish |
| --- | --- | --- |
| Nooelec NESDR Nano 2 / R820T | Windows enumeration and an installed-app, four-second sample check with zero lost samples. | Aircraft reception, antenna performance or sustained RF sensitivity. |
| Elecrow MeshStick, Meshtastic LongFast | A second radio confirmed a two-way text exchange; saved identity/Transmit survived three bridge service/container restarts. | A full Windows reboot, automatic bridge startup or physical MeshCore acceptance. |

These are checks on particular hardware, not a guarantee for every host or unit.
Windows native HackRF reception is not implemented; its experimental aircraft
backend is Linux-only. ADSBee USB aircraft is an explicit experimental serial
source. USB inventory and automated tests are separate from physical acceptance.

Use the [installation/dependency matrix](https://github.com/valleytechsolutions/Quartermaster-Desktop/wiki/Install),
[Device History guide](https://github.com/valleytechsolutions/Quartermaster-Desktop/wiki/Device-History)
and [release notes](https://github.com/valleytechsolutions/Quartermaster-Desktop/releases)
for supported routes and validation limits. For a bug report include the app
version, Windows version, device model, status text and steps to reproduce.
Remove account credentials, private log contents and location data before posting.
The included `RUNTIME-VERSIONS.json` records the packaged component versions for
support; keep it with the extracted application.
