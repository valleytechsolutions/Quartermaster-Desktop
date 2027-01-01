# Quartermaster Desktop wiki

The user guide for Quartermaster Desktop on Windows and Linux: installation, first drives, hardware, maps,
planning, reports and troubleshooting. Pages here are maintained in the repository's `docs/` folder.

![The Wardrive page with synthetic demo data](media/wardrive-tour.png)

## Start here

1. [Install](Install.md): the Windows ZIP or Linux installer, supported hardware, updates and data locations.
2. [Getting started](Getting-started.md): what hardware you need and your first drive.
3. [GPS](GPS.md): source selection, fix status and recording during interruptions.
4. [LG290P and RTK](LG290P-RTK.md): ordinary GNSS, optional corrections and receiver diagnostics.
5. [How the Wi-Fi channels are shared](Shared-USB-scanning.md): several adapters, 6 GHz, measurements and limits.

**Installing hardware?** Start with the [dependency matrix](Install.md#what-you-need-to-install).
The Windows ZIP bundles the app runtime; [RTL-SDR drivers and tools](Windows-SDR.md)
and the optional [MeshStick WSL host](MeshStick-Bridge.md) have separate setup steps.

## Search your saved drives

![Silent walkthrough using fictional logs and an offline sample map](screenshots/device-history-tour.gif)

Find a recording in **Logs**, open **Device history**, narrow Bluetooth results
by recorded name or likely type, and select a signal for its complete local
archive. The encounter table exposes the time, source and receiver position of
each available record. [Follow the walkthrough](Device-History.md) or
[open the static view](screenshots/device-history-types.png). All illustrated
names, identifiers and map observations are synthetic.

For new Hackberry, uConsole and TypixDeck handheld work, use
[Quartermaster Lite](https://github.com/valleytechsolutions/quartermaster-lite). Desktop retains its existing
[handheld mode](Handheld.md), [Hackberry installer](HackberryPi.md) and [uConsole installer](uConsole.md).

## Using the app

| Page | What it is for |
| --- | --- |
| [Wardrive](Wardrive.md) | Log every network and device you pass, on a live map with a heat line and heat map. |
| [Recon and Foxhunt](Recon-and-Foxhunt.md) | See what is around you on a radar, get alerts for cameras and trackers, and walk to one. |
| [What it detects](Detections.md) | Every camera, tracker, hacker tool and attack it alerts on, and what each needs. |
| [Hardware and nodes](Hardware-and-nodes.md) | Adapters, dongles and GPS found as you plug them in; adding, pairing and flashing ESP32 nodes. |
| [RTL-SDR](RTL-SDR.md) | Everything an RTL-SDR stick does, in tabs: Aircraft, Waterfall, Radio, Recordings, Spectrum, Sensors and the stick's own check and settings. |
| [Waterfall](Waterfall.md) | A live receiver with a spectrum and a waterfall: click a signal to hear it, scan, keep and record. |
| [Recordings](Recordings.md) | Everything the radio tabs recorded: find it, see it, play it and name it. |
| [Aircraft](Aircraft.md) | A live map of the planes an RTL-SDR stick hears. |
| [Radio](Listen.md) | Hear airband, weather radio, marine, family radios, ham and FM, scan and record. |
| [Sensors](Sensors.md) | Tyre sensors, weather stations and meters an RTL-SDR stick hears, and cars that follow you. |
| [LoRa](LoRa.md) | Meshtastic and MeshCore nodes a LoRa radio on USB hears, mapped and logged. |
| [Plan a drive](Plan-a-drive.md) | Draw the streets you mean to cover and see how much you have done. |
| [Analyze](Analyze.md) | After a drive: the route, security, most seen networks, vendors and every alert on the map, and a report to share. |
| [Sightings](Sightings.md) | Every alert from every drive on one map: where the Flock and Ring cameras, ALPR, skimmers and trackers are, and how often you pass them. |
| [Device History](Device-History.md) | Find recorded Wi-Fi/Bluetooth identifiers by log, time and place; filter likely Bluetooth device types and explore their complete local history. |
| [Bookmarks](Bookmarks.md) | Keep a signal for later, and see when and where you heard it before. |
| [Offline maps](Offline-maps.md) | Download the streets of an area so the maps work with no connection. |
| [Logs and uploads](Logs-and-uploads.md) | Recording library, local observations, uploads and exports to KML, GPX and GeoJSON. |
| [Stats](Stats.md) | Your own numbers, ranks and growth on WiGLE, WDGWars and Wardrift. |
| [Settings](Settings.md) | Every Quartermaster setting, the Maximum coverage profile and the map source. |
| [Screen rotation](Screen-rotation.md) | Turn the screen any way up, or let a convertible turn it by itself; every page fits portrait too. |
| [Themes](Themes.md) | Eight looks for the app, from daylight Light to the red Night Drive. |

## Help

- [Troubleshooting](Troubleshooting.md)
- [Keyboard shortcuts](Getting-started.md#keyboard)
- [Development](Development.md): tests, screenshots and taking a newer engine.
- [Contributing](../CONTRIBUTING.md): useful bug reports and changes to the app.
- [Release notes](https://github.com/valleytechsolutions/Quartermaster-Desktop/releases)
