# Settings

![Settings](screenshots/settings.png)

Settings are built from the Quartermaster release the engine comes from, so the sections, choices and defaults are
the same as on the CardputerZero and the Pi, and are saved to the same file. Settings that only apply to the
CardputerZero's hardware (LoRa and Cap power) are left out.

While a wardrive runs, the scanning, Deep scan, logging and GPS settings are locked so the log stays consistent.

## Scan profile

**Use Maximum coverage** sets everything for the most thorough scanning so no access point is missed:

- every adapter, on every band, with no pause between scans;
- the weakest signals kept (down to −100 dBm) and hidden networks logged;
- Bluetooth checked twice a second, random addresses included;
- Deep scan on, using every spare USB adapter that can listen, with direct scans and radio tuning through the radio
  helper;
- ADS-B on auto and the power guard on.

**Use defaults** puts back the settings Quartermaster ships with, which are lighter on battery.

The line under the profiles says whether the radio helper is ready. If it is not installed, run `./install.sh` again.

## Offline maps

The map source and region downloads. See [Offline maps](Offline-maps.md).
