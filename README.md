<div align="center">
  <img src="qmdesk/assets/icon.png" width="96" alt="Quartermaster Desktop">

# Quartermaster Desktop

**Wardriving and counter-surveillance for Linux laptops, cyberdecks and consoles.**

Every feature of Quartermaster, on a full screen made for daily use.
</div>

Quartermaster Desktop runs the same engine as [Quartermaster](https://github.com/valleytechsolutions/Quartermaster)
on the CardputerZero and the Raspberry Pi: the same scanning, WiGLE logs, uploads, Recon, Drive Alerts and tones.
On top of it sits a desktop interface:

- **Wardrive** with your live numbers on top, an OpenStreetMap map of the streets you have driven with a heat line
  (where you found the most) and a density heat map of what you found, and the live list underneath.
- **Recon** with a radar of what is around you, flagged devices, "following you?" warnings, and the same alerts and
  tones.
- **Logs** in WigleWifi-1.6 CSV, with the upload state of every site, and **Uploads** to WiGLE, WDGWars and Wardrift
  with Quartermaster's own uploader.
- **Settings** with every section and choice of the Quartermaster release the engine comes from.
- It only listens. It never sends anything to the networks and devices it hears.

> This is an early build. The live aircraft map, node pairing and flashing, the device history across drives and the
> release packages come next. See [the plan](#roadmap).

## Try it

```sh
git clone https://github.com/valleytechsolutions/<this repo>.git
cd <this repo>
./install.sh
quartermaster-desktop --demo
```

`--demo` plays a made-up drive through the real engine, so you can look round with no adapter, GPS or car. Without it
the app uses your Wi-Fi adapters, Bluetooth and GPS. Logs go to `~/quartermaster/logs`, the same place as
Quartermaster on a Pi.

| Option | |
| --- | --- |
| `--demo` | A made-up drive. Nothing is uploaded. |
| `--windowed` | Start in a window instead of full screen. **F11** switches. |
| `--no-splash` | Skip the boot animation. |

Keys: **Alt+1** to **Alt+9** open the pages, **F11** full screen, **Ctrl+Q** quit. A running wardrive is saved when
you quit.

## Runs on

Parrot OS, Kali, Debian 12 and 13, Ubuntu 22.04 and later, Raspberry Pi OS and Armbian, on x86-64 and 64-bit ARM.
On 64-bit ARM systems based on Debian 12 the Qt toolkit may need a newer system; that is checked and fixed in the
release step. It is
tuned for small screens from 8 inches up and for low-power CPUs such as the Intel N100. The map is drawn without a
browser engine, and map tiles are kept on disk, so streets you have driven before show up offline.

## How it is built

| Folder | |
| --- | --- |
| `qmdesk/` | The desktop app, in Python with Qt for Python (PySide6). |
| `engine/` | The Quartermaster engine, copied from a Quartermaster release by `tools/sync-engine.sh`. Never edited by hand. |
| `tests/` | Tests that drive the real engine through a made-up drive. |

To take a newer engine: `tools/sync-engine.sh v1.3.1`, then run the tests.

```sh
python3 -m pytest -q tests
```

## Roadmap

1. **Foundation** (this build): the window, the boot animation, Wardrive with map, heat line, heat map and live list,
   Recon radar, Settings, Logs, Uploads and Hardware.
2. **The map and your history**: every device across every drive in one database, so each access point and device is
   counted once over all your drives; a stats dashboard of your totals and best streets; exclusion zones.
3. **Sky and counter-surveillance**: a live ADS-B map with each plane turning on its heading, and a fuller Recon with
   the signal finder and alert history on the map.
4. **Release**: AppImage and .deb packages on every GitHub release.

## Credits

Quartermaster Desktop is made by Valleytech Solutions. The engine is Quartermaster's, and so are its credits: Recon
and Drive Alerts build on SquachWatch-CYD (GPL-3.0), Dragon Detector (MIT), flock-you (MIT) and the other work listed
in [Quartermaster's credits](https://github.com/valleytechsolutions/Quartermaster#credits).

Maps © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors. If you drive a lot, point the app at your
own tile server with `QMDESK_TILES=https://your.server/{z}/{x}/{y}.png`, as the OpenStreetMap tile policy asks.

## License

GPL-3.0. See [LICENSE](LICENSE).
