<div align="center">
  <img src="qmdesk/assets/icon.png" width="88" alt="Quartermaster Desktop icon">

# Quartermaster Desktop

**Explore radio activity. Plan your route. Understand your drive.**

A native Qt desktop for wardriving, maps, radio observations and drive reports on Windows and Linux.

[Download](https://github.com/valleytechsolutions/Quartermaster-Desktop/releases/latest) · [User guide](docs/Home.md) · [Wiki](https://github.com/valleytechsolutions/Quartermaster-Desktop/wiki) · [Report a bug](https://github.com/valleytechsolutions/Quartermaster-Desktop/issues/new/choose)

[![Tests](https://github.com/valleytechsolutions/Quartermaster-Desktop/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/valleytechsolutions/Quartermaster-Desktop/actions/workflows/tests.yml)
[![Windows](https://github.com/valleytechsolutions/Quartermaster-Desktop/actions/workflows/windows.yml/badge.svg?branch=main)](https://github.com/valleytechsolutions/Quartermaster-Desktop/actions/workflows/windows.yml)
[![Latest release](https://img.shields.io/github/v/release/valleytechsolutions/Quartermaster-Desktop)](https://github.com/valleytechsolutions/Quartermaster-Desktop/releases/latest)
[![License: GPL-3.0](https://img.shields.io/badge/license-GPL--3.0-blue)](LICENSE)

![A simulated wardrive in the real desktop interface](docs/media/wardrive-tour.gif)

*Silent demo with synthetic observations and an offline sample map. [Static view](docs/media/wardrive-tour.png).*
</div>

## Start here

**Windows 10/11, x64:** download the [Windows ZIP](https://github.com/valleytechsolutions/Quartermaster-Desktop/releases/latest/download/Quartermaster-Desktop-Windows-x64.zip), extract the whole folder, and open `Quartermaster-Desktop.exe`. Keep `_internal` beside the executable. See [Windows setup](docs/Install.md#windows-10-and-11) for permissions and hardware support.

**Linux:** the installer supports Debian, Ubuntu, Raspberry Pi OS, Kali, Parrot, Armbian, Fedora and Arch-based systems on x86-64 and ARM64. Review [the installer](install.sh), then run:

```sh
curl -fsSL https://raw.githubusercontent.com/valleytechsolutions/Quartermaster-Desktop/main/install.sh | bash
```

The installer sets up the application, radio helper and menu entry. Sign out and back in, or reboot, if it adds hardware-access groups. [Install, update and uninstall instructions →](docs/Install.md)

The Windows ZIP includes Python, Qt and the optional MapLibre renderer. Receiver
drivers, RTL-SDR tools, radio firmware and the optional MeshStick WSL host are
separate installs. Use the [dependency matrix](docs/Install.md#what-you-need-to-install),
[Windows RTL-SDR guide](docs/Windows-SDR.md) and
[MeshStick bridge guide](docs/MeshStick-Bridge.md) for the exact setup route.
Each Windows package also contains an offline **START-HERE.md** guide.

For a first drive, connect your adapters and GPS, check **Hardware**, select the GPS source in **Settings**, and open **Wardrive**. Add upload credentials only for the platforms you use. [First-drive walkthrough →](docs/Getting-started.md)

## A complete drive workflow

| Work on | What you can do |
| --- | --- |
| **[Wardrive](docs/Wardrive.md)** | Follow the live map, route and device list; record Wi-Fi and Bluetooth observations with available location data. |
| **[Plan](docs/Plan-a-drive.md)** | Choose destinations or coverage squares, compare routes, organize saved plans, recover drafts, name stops and export an itinerary PDF. |
| **[Analyze](docs/Analyze.md)** | Open one wardrive at a time for route, security, vendor and alert reports, including imported logs. |
| **[Device History](docs/Device-History.md)** | Search Bluetooth and Wi-Fi identifiers across local recordings. Filter likely Bluetooth device types, inspect a log or trail point, then open every saved encounter for the selected identifier. |
| **[Bookmarks](docs/Bookmarks.md)** | Bookmark a Bluetooth or Wi-Fi signal, also during a wardrive, and see every day, time and place your own logs heard it. |
| **[Alerts and Sightings](docs/Sightings.md)** | Keep a shared reference map across drives, with filters for alert category, drive and time. |
| **[Recon and Foxhunt](docs/Recon-and-Foxhunt.md)** | Review nearby observations and follow signal changes for a selected device. Detection labels are indicators to investigate, not proof of identity. |
| **[Logs and uploads](docs/Logs-and-uploads.md)** | Drag in saved logs, folders, ZIPs or Biscuit backups; manage recordings and send supported data to WiGLE, WDGWars and Wardrift with your own accounts. Export KML, GPX or GeoJSON. |
| **[LoRa](docs/LoRa.md)** | Read and send Meshtastic or MeshCore messages using supported serial companions or an explicitly configured local host. |
| **[Hardware and nodes](docs/Hardware-and-nodes.md)** | Inspect discovered radios, select sources and manage compatible Quartermaster nodes. |
| **[Offline maps](docs/Offline-maps.md)** | Download an area ahead of time and use local maps while travelling. |

### Plan the drive you want

![Direct, Detour and Max planning in the desktop interface](docs/media/plan-tour.gif)

*Synthetic map and destinations. [Static view](docs/media/plan-tour.png).*

Use **Direct** to travel to your destinations, **Detour** to add quick coverage along the way, or **Max** to cover streets in the route's selected squares. Area plans offer **Quick**, **Thorough** and **Complete** coverage. Coverage estimates describe the route geometry; they do not guarantee RF reception. Review the route and current road conditions before driving. [Plan guide →](docs/Plan-a-drive.md)

### Follow an identifier through your local logs

![Silent walkthrough from a saved log to Bluetooth history and an earlier encounter](docs/screenshots/device-history-tour.gif)

Start with a Bluetooth or Wi-Fi search, or open a recording from Logs and select
a point on its trail. Device History shows the signals recorded nearby in time
and place, then expands a chosen identifier across your local archive. **Previous
drive** jumps to earlier evidence in another log. Use **Likely device** to find
phones, headphones, AirPods or Beats from explained recorded-name hints. Unknown
and conflicting types remain available. Imported Biscuit backups and your own
recordings share the same index. Matching an address does not establish
a device owner's identity. *Silent walkthrough uses synthetic observations.*
[Device History guide →](docs/Device-History.md)

Use **Ctrl+F** in Logs to find a recording by filename, date or imported device
details. In Device History, the labeled **Search** field accepts recorded names,
models and addresses; **All logs** expands discovery across the archive. Select
a result to open its map and **All encounters** table, with first/last and direct
page navigation. The selected encounter identifies its time, receiver location
and source. [Static view](docs/screenshots/device-history-types.png).

### GPS, RTK and interrupted reception

USB NMEA receivers, gpsd and explicitly selected Meshtastic GPS sources feed the same mapping and logging workflow. The **[Quectel LG290P profile](docs/LG290P-RTK.md)** adds receiver identification, high-baud serial support, fix-quality details and optional NTRIP correction streaming through the GPS-owned connection.

Ordinary GNSS positioning does **not** require a correction subscription. RTK requires a compatible live correction source; the receiver's reported quality determines whether it has a standalone, float or fixed solution. Corrections are off until configured.

**Record without GPS** offers **Off**, **Summary only** and **Summary + local rows**. Unlocated observations stay local; they are not assigned invented coordinates or uploaded as positioned observations. [GPS guide →](docs/GPS.md)

### Multiple adapters and adaptive scanning

On Linux every adapter draws from one pool of 2.4, 5 and 6 GHz channels: each takes the channels that have waited longest and that no other adapter is on, busy channels come round more often, and what is busy is learned during the drive. The Wardrive page shows it live, a bar for every channel. Scans by other programs and external nodes can still overlap. Windows picks the channels itself. [Setup and limits →](docs/Shared-USB-scanning.md)

### Recording and upload reliability

Final summaries account for individual device visits across memory eviction and log rotation. Storage failures
pause observation recording visibly while keeping unsaved visits for retry. Logs exposes preserved recovery
files and tracks queued upload jobs and confirmed multipart receipts. Linux Bluetooth uses bounded per-controller
recovery, and hidden-network name hints are clearly labeled. [Recording and receipt guide →](docs/Logs-and-uploads.md#receipts-and-interrupted-uploads)

## Choose the right edition

| Edition | Intended use |
| --- | --- |
| **Quartermaster Desktop** | Windows and Linux laptops, desktops and larger touch displays; detailed maps, reports and planning. |
| **[Quartermaster Lite](https://github.com/valleytechsolutions/quartermaster-lite)** | Dedicated handheld interfaces, including Hackberry, uConsole and TypixDeck profiles. New handheld-specific work belongs here. |
| **[Quartermaster](https://github.com/valleytechsolutions/Quartermaster)** | The CardputerZero and supported Raspberry Pi device interfaces; the upstream engine and device-specific integrations. |

Desktop preserves its existing [handheld compatibility](docs/Handheld.md). Engine updates are integrated selectively to retain Desktop's Qt interface and Windows backends; the editions do not promise identical hardware capabilities. [Integration notes →](engine/SCANNING_UPSTREAM.md)

## Platform and hardware support

| Capability | Windows x64 | Linux x86-64 / ARM64 |
| --- | --- | --- |
| Maps, plans, reports, imports and upload services | Supported | Supported |
| Wi-Fi discovery | Native WLAN API; driver controls scans | NetworkManager and supported USB scan backends |
| Bluetooth LE observations | Windows Bluetooth LE | BlueZ and supported adapters |
| Serial NMEA / LG290P GPS | COM ports | Serial devices / gpsd |
| Optional LG290P NTRIP corrections | Supported client | Supported client |
| Shared Wi-Fi channels between adapters | Unavailable through native WLAN API | Built-in and USB adapters, through the radio helper |
| RTL-SDR reception, Waterfall, Spectrum, Radio, Sensors and Aircraft | Compatible USB driver and separate Windows receive tools | Compatible hardware, tools and permissions |
| Meshtastic / MeshCore serial companions and TCP hosts | COM ports or explicit host connection | Serial devices or explicit host connection |
| USB-to-SPI MeshStick | Separate Linux host, including WSL 2 | Separate compatible host service |
| ADSBee USB aircraft input | Explicit serial selection | Explicit serial selection |
| Deep Scan, Wi-Fi radio tuning and native HackRF aircraft transport | Linux backends required | Compatible hardware and permissions; HackRF aircraft and Radio reception are experimental |

Radio pages include **[Aircraft](docs/Aircraft.md)**, **[Waterfall](docs/Waterfall.md)**, **[Radio](docs/Listen.md)**, **[Recordings](docs/Recordings.md)**, **[Spectrum and stick diagnostics](docs/RTL-SDR.md)**, **[Sensors](docs/Sensors.md)** and **[LoRa](docs/LoRa.md)**. [Windows SDR setup](docs/Windows-SDR.md) covers the separate tools and driver. Available bands and features depend on the adapter, driver, firmware and local regulations. Normal Wi-Fi discovery can send probe requests; monitor capture listens where supported. Optional mesh messaging and user-selected service requests transmit data.

The macOS mesh client supports serial and TCP connections; a MeshStick can use a compatible native MeshtasticD host. This is a documented source workflow, not a packaged macOS release or a claim of full desktop hardware acceptance. See [platform connection routes](docs/meshstick.md).

## Built for longer sessions

The application uses native Qt drawing for its standard maps. The Windows package also includes the optional MapLibre renderer; select it explicitly in Settings. [Offline maps](docs/Offline-maps.md) describes OpenFreeMap tiles, saved regions and renderer choices. Bounded caches, virtualized tables, inactive-page reclamation, indexed device lookups and background report reads reduce repeated work and memory pressure. Recording journals and summaries preserve recoverable data after interruptions.

Automated tests cover parsing, recording, uploads, route planning, cleanup and simulated radio coordination. Windows has separate supported and current Qt test jobs; Linux workflows exercise installer and platform behavior. These checks complement physical radio, driving and RTK acceptance tests. [Development and stability testing →](docs/Development.md)

## More to explore

- [User guide and complete topic index](docs/Home.md)
- [Settings, scan profiles and themes](docs/Settings.md)
- [Detection coverage and limitations](docs/Detections.md)
- [Troubleshooting](docs/Troubleshooting.md)
- [Release notes](https://github.com/valleytechsolutions/Quartermaster-Desktop/releases)
- [Contributing and reporting bugs](CONTRIBUTING.md)

## Credits and license

Quartermaster Desktop is maintained by Valleytech Solutions and licensed under **GPL-3.0**. See [LICENSE](LICENSE). The Quartermaster engine retains its original authors and licenses. Recon and Drive Alerts build on SquachWatch-CYD, Dragon Detector, flock-you and the projects acknowledged in [Quartermaster's credits](https://github.com/valleytechsolutions/Quartermaster#credits).

Sensors use [rtl_433](https://github.com/merbanan/rtl_433) as a separate program. Maps © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright); offline region downloads use [Protomaps](https://protomaps.com) builds. For sustained online map use, configure your own compatible tile service with `QMDESK_TILES` and follow its usage policy.

MapLibre, QtWebEngine and its Chromium dependencies retain their upstream licenses and notices. The Windows package includes the matching [QtWebEngine notice collection](packaging/notices/README.md).
